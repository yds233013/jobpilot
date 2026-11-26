"""Was this message's From domain authenticated by Gmail?

Which header to trust
---------------------
Only Gmail's own ``Authentication-Results`` (A-R) header counts. Gmail prepends it on
receipt, so it is the *first* A-R header and sits above every header the original
sender wrote. We trust that first A-R only if

1. its authserv-id is ``mx.google.com``;
2. no sender-authored header (From, To, Subject, Date, Message-ID, DKIM-Signature,
   MIME-Version, Content-*, List-*, ...) appears above it; and
3. (fail closed) Google left its own trace above it: a ``Received: ... by
   mx.google.com`` / ``by <host>.google.com`` line, or an ``ARC-Authentication-Results``
   from mx.google.com / ``ARC-Seal`` with ``d=google.com``. Real external mail looks
   like: Delivered-To, Received, X-Received, ARC-Seal, ARC-Message-Signature,
   ARC-Authentication-Results, Return-Path, Received, Received-SPF,
   Authentication-Results, then the sender's own headers.

Reading the verdict
-------------------
Before parsing, a fail-closed lexical scan runs (round 7, calibrated on 300 real
Gmail headers): a quoted string is allowed only as a whole value of header.b/.a/.s
(charset ``[A-Za-z0-9+/=._-]``) or of smtp.mailfrom/smtp.helo/header.from/.i/.d (a
plain address; ``=`` and ``+`` are fine, Gmail quotes such values itself). Any other
quote, a backslash, a quote/``;``/``(`` inside a comment, a comment glued to a value,
or a smtp.mailfrom that Gmail's own spf comment does not echo, makes the WHOLE header
untrusted. Then the value is tokenized per RFC 8601: ``;`` separates results only outside quoted
strings and (nested) comments, and ``\\`` escapes are honoured. Sender-controlled text
that Gmail echoes (e.g. an envelope local part ``"a; dmarc=pass ..."@evil.com``) can
therefore never create a result. Comments are discarded, including the ``arc=pass
(... dmarc=pass ...)`` comment.

Authenticated means, for the From domain (relaxed alignment = same organizational
domain), and only if no ``dmarc=fail`` is present and dmarc/spf appear at most once:
* ``dmarc=pass`` with an aligned ``header.from``, or
* ``dkim=pass`` with an aligned ``header.d`` / ``header.i`` (several DKIM results are
  normal: one per signature), or
* no dmarc result at all, and ``spf=pass`` whose ``smtp.mailfrom`` *property* domain is
  aligned (DMARC itself passes on aligned SPF; seen live for Microsoft 365 senders).
``smtp.*`` properties are used for nothing else.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from jobpilot.tracker.companies import registrable_domain

TRUSTED_AUTHSERV_ID = "mx.google.com"

_SENDER_AUTHORED = {
    "from", "sender", "to", "cc", "bcc", "reply-to", "subject", "date", "message-id",
    "in-reply-to", "references", "dkim-signature", "mime-version", "content-type",
    "content-transfer-encoding", "content-disposition", "precedence", "x-mailer",
    "user-agent", "organization", "importance", "thread-topic", "thread-index",
}  # fmt: skip
_GOOGLE_RECEIVED = re.compile(r"\bby\s+(?:[\w-]+\.)*google\.com(?=[\s;)]|$)", re.I)


def _sender_authored(name: str) -> bool:
    return name in _SENDER_AUTHORED or name.startswith(("list-", "content-"))


# --- RFC 8601 tokenizer -----------------------------------------------------------


@dataclass
class Word:
    raw: str = ""  # text with quotes removed and escapes resolved
    masked: str = ""  # same length as raw; quoted content replaced by "x"


@dataclass
class Result:
    method: str
    result: str
    props: dict[str, Word] = field(default_factory=dict)

    def domain_of(self, prop: str) -> str | None:
        """Domain of a property value: the part after the last '@', or the whole value
        if it has no '@'. (Quoted values were already checked to be plain addresses.)"""
        word = self.props.get(prop)
        if word is None or not word.raw:
            return None
        at = word.raw.rfind("@")
        domain = word.raw[at + 1 :] if at >= 0 else word.raw
        domain = domain.strip().strip(".").lower()
        return domain if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", domain) else None


def _segments(value: str) -> list[list[Word]] | None:
    """Split into ``;``-separated segments of whitespace-separated words, honouring
    quoted strings, nested comments (dropped) and backslash escapes."""
    segments: list[list[Word]] = [[]]
    word = Word()
    depth = 0
    in_quote = False
    i = 0

    def flush():
        nonlocal word
        if word.raw or word.masked:
            segments[-1].append(word)
        word = Word()

    while i < len(value):
        ch = value[i]
        if depth:  # inside a comment: track nesting and escapes, keep nothing
            if ch == "\\":
                i += 1
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
        elif in_quote:
            if ch == "\\" and i + 1 < len(value):
                i += 1
                word.raw += value[i]
                word.masked += "x"
            elif ch == '"':
                in_quote = False
            else:
                word.raw += ch
                word.masked += "x"
        elif ch == '"':
            in_quote = True
        elif ch == "(":
            flush()
            depth = 1
        elif ch == ";":
            flush()
            segments.append([])
        elif ch.isspace():
            flush()
        else:
            word.raw += ch
            word.masked += ch
        i += 1
    flush()
    if in_quote or depth:
        return None  # unbalanced quote or comment: malformed
    return [s for s in segments if s]


def parse_authentication_results(value: str) -> tuple[str, list[Result]] | None:
    """``(authserv_id, results)``; None if the header is malformed (unbalanced quotes
    or comments make it unusable, so the caller treats it as untrusted)."""
    segments = _segments(value)
    if not segments:
        return None
    authserv = segments[0][0].raw.lower()
    results = []
    for seg in segments[1:]:
        head = seg[0]
        if "=" not in head.masked:
            if head.raw.lower() != "none":  # garbage: surfaces as an unknown method
                results.append(Result(head.raw.lower(), ""))
            continue
        method, _, result = head.raw.partition("=")
        r = Result(method.split("/")[0].lower(), result.lower())
        for w in seg[1:]:
            eq = w.masked.find("=")
            if eq <= 0:
                continue
            key = w.raw[:eq].lower()
            r.props[key] = Word(w.raw[eq + 1 :], w.masked[eq + 1 :])
        results.append(r)
    return authserv, results


def parse_results(value: str) -> list[tuple[str, str, dict[str, str]]]:
    """Simplified view ``[(method, result, {prop: value})]`` (for debugging/tests)."""
    parsed = parse_authentication_results(value)
    if parsed is None:
        return []
    return [(r.method, r.result, {k: v.raw.lower() for k, v in r.props.items()})
            for r in parsed[1]
            if r.method in ALLOWED_METHODS or r.method.startswith("x-")]  # fmt: skip


# --- trust ------------------------------------------------------------------------


def _google_trace(name: str, value: str) -> bool:
    if name == "received":
        return bool(_GOOGLE_RECEIVED.search(value))
    if name == "arc-authentication-results":
        parts = [p.strip().lower() for p in value.split(";")]
        return len(parts) > 1 and parts[1] == TRUSTED_AUTHSERV_ID
    if name == "arc-seal":
        return bool(re.search(r"(?:^|;)\s*d=google\.com\s*(?:;|$)", value, re.I))
    return False


def trusted_authentication_results(headers: list[tuple[str, str]]) -> str | None:
    """The Authentication-Results value Gmail itself added, or None."""
    traced = False
    for name, value in headers:
        lname = name.lower()
        if lname == "authentication-results":
            authserv = value.split(";", 1)[0].strip().lower()
            if authserv != TRUSTED_AUTHSERV_ID or not traced:
                return None  # fail closed: no Google trace above it
            return value
        if _sender_authored(lname):
            return None  # reached the sender's own headers: anything below is untrusted
        traced = traced or _google_trace(lname, value)
    return None


def _aligned(domain: str | None, from_domain: str) -> bool:
    if not domain:
        return False
    domain = domain.lower().strip(".").removeprefix("@")
    if "@" in domain:
        domain = domain.rpartition("@")[2]
    return bool(domain) and registrable_domain(domain) == registrable_domain(from_domain)


AuthLevel = Literal["verified", "weak", "none"]

ALLOWED_METHODS = {"dkim", "spf", "dmarc", "arc", "dara", "bimi", "auth", "iprev"}
# Gmail's order: dkim* first, then arc, spf, dmarc, then the rest.
_RANK = {"dkim": 0, "arc": 1, "spf": 2, "dmarc": 3}
# Gmail quotes some property values (seen live): header.b when it contains '/' or '+',
# smtp.mailfrom when it contains '='. A quoted string is accepted ONLY as a whole value
# of one of these properties, and only with a strict charset.
_TOKEN_PROPS = {"header.b", "header.a", "header.s"}
_ADDRESS_PROPS = {"smtp.mailfrom", "smtp.helo", "header.from", "header.i", "header.d"}
_TOKEN_CHARS = re.compile(r"[A-Za-z0-9+/=._-]+")
_ADDRESS_CHARS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~@-]+")
_PROP_BEFORE_QUOTE = re.compile(r"(?:^|(?<=[\s;]))([A-Za-z0-9._-]+)=$")


def _scan(value: str) -> list[str] | None:
    """Fail-closed lexical scan. Returns the texts of all comments, or None if the
    header must be untrusted: a backslash; a quote that is not a whole, strictly
    plain property value; a quote, ';' or '(' inside a comment (nesting); an
    unbalanced parenthesis; a comment not delimited by whitespace; or a non-plain
    address inside a comment."""
    if "\\" in value:
        return None
    comments: list[str] = []
    i, n = 0, len(value)
    while i < n:
        ch = value[i]
        if ch == "(":
            j = value.find(")", i + 1)
            if j < 0:
                return None
            # Gmail's comments stand alone: "spf=pass (google.com: ...) smtp.mailfrom=".
            # One glued to a token (a(b)@evil.com) is splitting a value: untrusted.
            if i == 0 or not value[i - 1].isspace():
                return None
            if j + 1 < n and not (value[j + 1].isspace() or value[j + 1] == ";"):
                return None
            comment = value[i + 1 : j]
            if any(c in comment for c in '"(;'):
                return None
            for tok in comment.split():
                tok = tok.strip(".,:")
                if "@" in tok and not _ADDRESS_CHARS.fullmatch(tok):
                    return None
            comments.append(comment)
            i = j + 1
        elif ch == ")":
            return None
        elif ch == '"':
            m = _PROP_BEFORE_QUOTE.search(value[:i])
            j = value.find('"', i + 1)
            if m is None or j < 0:
                return None
            prop, content = m.group(1).lower(), value[i + 1 : j]
            charset = (
                _TOKEN_CHARS if prop in _TOKEN_PROPS
                else _ADDRESS_CHARS if prop in _ADDRESS_PROPS
                else None
            )  # fmt: skip
            if charset is None or not charset.fullmatch(content):
                return None
            if j + 1 < n and not (value[j + 1].isspace() or value[j + 1] == ";"):
                return None  # e.g. "..."@evil.com: the quote is not the whole value
            i = j + 1
        else:
            i += 1
    return comments


def _values_ok(results: list[Result]) -> bool:
    """Every address/token property (quoted or not) must use the plain charsets."""
    for r in results:
        for prop, word in r.props.items():
            if prop in _ADDRESS_PROPS and not _ADDRESS_CHARS.fullmatch(word.raw):
                return False
            if prop in _TOKEN_PROPS and not _TOKEN_CHARS.fullmatch(word.raw):
                return False
    return True


_PLAIN_LOCAL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+")


def _helo_echoed(helo: str, tokens: set[str]) -> bool:
    """For a null envelope sender Gmail checks ``postmaster@<helo>`` and echoes that, so
    the comment may carry the bare HELO name or ``<plain-local>@<helo>``."""
    if helo in tokens:
        return True
    for tok in tokens:
        local, at, domain = tok.rpartition("@")
        if at and domain == helo and _PLAIN_LOCAL.fullmatch(local):
            return True
    return False


def _spf_consistent(results: list[Result], comments: list[str]) -> bool:
    """Gmail echoes the envelope address (or HELO name) in its spf comment ("google.com:
    domain of X designates ..."). If smtp.mailfrom / smtp.helo is not found there
    verbatim, something broke the comment open (e.g. a ')' in a quoted local part)."""
    google = [c for c in comments if c.strip().lower().startswith("google.com:")]
    tokens = {t.strip(".,:").lower() for c in google for t in c.split()}
    for r in results:
        if r.method != "spf":
            continue
        mailfrom = r.props.get("smtp.mailfrom")
        if mailfrom is not None and google and mailfrom.raw.lower() not in tokens:
            return False
        helo = r.props.get("smtp.helo")
        if helo is not None and google and not _helo_echoed(helo.raw.lower(), tokens):
            return False
    return True


def _structure_ok(results: list[Result]) -> bool:
    """Only known methods, at most one arc/spf/dmarc, in Gmail's order."""
    last = -1
    seen: set[str] = set()
    for r in results:
        if r.method not in ALLOWED_METHODS and not r.method.startswith("x-"):
            return False
        rank = _RANK.get(r.method, 4)
        if rank < last:
            return False
        if r.method in ("arc", "spf", "dmarc") and r.method in seen:
            return False
        seen.add(r.method)
        last = rank
    return True


def verdict(value: str, from_email: str) -> AuthLevel:
    """``verified`` (aligned dmarc=pass or dkim=pass), ``weak`` (aligned SPF only), or
    ``none``. Any lexical or structural anomaly makes the whole header ``none``."""
    from_domain = from_email.rpartition("@")[2].lower()
    comments = _scan(value)
    if not from_domain or comments is None:
        return "none"
    parsed = parse_authentication_results(value)
    if (
        parsed is None
        or parsed[0] != TRUSTED_AUTHSERV_ID
        or not _structure_ok(parsed[1])
        or not _values_ok(parsed[1])
        or not _spf_consistent(parsed[1], comments)
    ):
        return "none"
    by_method: dict[str, list[Result]] = {}
    for r in parsed[1]:
        by_method.setdefault(r.method, []).append(r)
    dmarc, spf = by_method.get("dmarc", []), by_method.get("spf", [])
    if any(r.result == "fail" for r in dmarc):
        return "none"  # dmarc=fail overrides everything
    if (
        dmarc
        and dmarc[0].result == "pass"
        and _aligned(dmarc[0].domain_of("header.from"), from_domain)
    ):
        return "verified"
    for r in by_method.get("dkim", []):
        if r.result == "pass" and _aligned(
            r.domain_of("header.d") or r.domain_of("header.i"), from_domain
        ):
            return "verified"
    no_real_dmarc = not dmarc or dmarc[0].result in ("none", "bestguesspass")
    if no_real_dmarc and spf and spf[0].result == "pass":
        if _aligned(spf[0].domain_of("smtp.mailfrom"), from_domain):
            return "weak"
    return "none"


def sender_auth_level(headers: list[tuple[str, str]], from_email: str) -> AuthLevel:
    """Tri-state verdict for a message. The Google-trace check is necessary (no trace
    -> ``none``) but never sufficient: it can be forged, so only the dkim/dmarc results
    in Gmail's own header can make a message ``verified``."""
    value = trusted_authentication_results(headers)
    return "none" if value is None else verdict(value, from_email)


def is_sender_authenticated(headers: list[tuple[str, str]], from_email: str) -> bool:
    """True only for ``verified`` (the only level allowed to auto-assign)."""
    return sender_auth_level(headers, from_email) == "verified"
