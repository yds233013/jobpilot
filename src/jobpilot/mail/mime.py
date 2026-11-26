"""Turn a Gmail API ``format=full`` message resource into a :class:`Message`.

Pure functions, no network, so they are easy to test with synthetic payloads.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import logging
import re
from datetime import UTC, datetime
from email.header import decode_header, make_header
from email.message import Message as _EmailMessage
from email.policy import default as default_policy
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

from jobpilot.mail.auth import sender_auth_level
from jobpilot.mail.models import Message

log = logging.getLogger(__name__)

# "On Mon, Oct 5, 2026 at 9:14 AM Jane <jane@x.com> wrote:" -- one line, or wrapped onto two.
# Only counts as a quote header when the next non-blank line is quoted ("> ...").
_ATTRIBUTION = re.compile(
    r"^[ \t]*On\b[^\n]{1,300}?(?:\n[^\n]{1,300}?)?\bwrote:[ \t]*\n(?:[ \t]*\n)*[ \t]*>", re.M
)
_OUTLOOK = re.compile(
    r"^[ \t]*(?:-{2,}\s*Original Message\s*-{2,}|_{10,}|From:[^\n]*\n(?:[^\n]*\n){0,3}?Sent:)",
    re.M | re.I,
)


def b64url_decode(data: str) -> bytes:
    data = data.strip()
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (binascii.Error, ValueError):
        return b""


_LATIN1 = {"iso-8859-1", "iso8859-1", "latin-1", "latin1", "l1", "iso_8859-1"}


def decode_bytes(raw: bytes, charset: str | None) -> str:
    charset = (charset or "utf-8").strip().strip('"').lower()
    if charset in ("us-ascii", "ascii"):
        charset = "utf-8"  # a superset; mislabeled UTF-8 is common
    try:
        codecs.lookup(charset)
    except LookupError:
        charset = "utf-8"
    # Mail labelled latin-1 is very often really windows-1252 (smart quotes in 0x80-0x9F),
    # so prefer cp1252 and keep latin-1 (which never fails) as the last resort.
    order = ["windows-1252", "iso-8859-1"] if charset in _LATIN1 else [charset]
    order += [c for c in ("utf-8", "windows-1252", "iso-8859-1") if c not in order]
    for candidate in order:
        try:
            return raw.decode(candidate)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")  # pragma: no cover - latin-1 never fails


def decode_header_value(value: str) -> str:
    if "=?" not in value:
        return value
    try:
        return str(make_header(decode_header(value)))
    except Exception:  # noqa: BLE001 - HeaderParseError, binascii.Error, ...: keep raw
        return value


def _raw_headers(part: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in part.get("headers") or []:
        out.setdefault(h.get("name", "").lower(), h.get("value", ""))
    return out


def _headers(part: dict) -> dict[str, str]:
    return {k: decode_header_value(v) for k, v in _raw_headers(part).items()}


_ANGLE_ADDR = re.compile(r"<\s*([^<>\s@]+@[^<>\s@]+)\s*>")
_BARE_ADDR = re.compile(r"[^\s,;<>\"()]+@[^\s,;<>\"()]+\.[^\s,;<>\"()]+")


def _mask_quotes_and_comments(text: str) -> str:
    """Replace "quoted strings" and (nested (comments)) with spaces, keeping offsets."""
    out, depth, in_quote, escape = [], 0, False, False
    for ch in text:
        if escape:
            out.append(" ")
            escape = False
        elif ch == "\\" and (in_quote or depth):
            out.append(" ")
            escape = True
        elif in_quote:
            out.append(" ")
            in_quote = ch != '"'
        elif ch == '"' and not depth:
            out.append(" ")
            in_quote = True
        elif ch == "(":
            out.append(" ")
            depth += 1
        elif ch == ")" and depth:
            out.append(" ")
            depth -= 1
        else:
            out.append(" " if depth else ch)
    return "".join(out)


def _clean_name(text: str) -> str:
    text = re.sub(r"\([^()]*\)", " ", text)  # drop (comments) from display names
    text = text.strip().strip(",;<> \t").strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return " ".join(decode_header_value(text).split())


def _stdlib_addresses(raw: str) -> list[tuple[str, str]] | None:
    """RFC 5322 parse via ``email.headerregistry``; None if it raises or reports defects
    (it never guesses silently, e.g. on an unquoted comma or an '@' in a bare name)."""
    try:
        header = default_policy.header_factory("To", raw)
        addresses = header.addresses
    except Exception:  # noqa: BLE001 - any parser failure means "use the fallback"
        return None
    if header.defects:
        return None
    out = []
    for a in addresses:
        if "@" not in a.addr_spec or a.addr_spec.startswith("<"):
            return None
        out.append((" ".join(a.display_name.split()), a.addr_spec))
    return out


def _fallback_addresses(raw: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    masked_all = _mask_quotes_and_comments(raw)
    pos = 0
    for m in _ANGLE_ADDR.finditer(masked_all):  # angle addrs outside quotes/comments only
        segment, masked = raw[pos : m.start()], masked_all[pos : m.start()]
        name_start = 0
        bares = list(_BARE_ADDR.finditer(masked))
        for i, bare in enumerate(bares):
            # "a@x.com, Doe, Jane <j@x.com>": a separate recipient only when a , or ;
            # follows it. "support@acme.com <attacker@evil.com>": it is just the
            # display name, and the angle address is the real sender.
            gap_end = bares[i + 1].start() if i + 1 < len(bares) else len(masked)
            if not re.search(r"[,;]", masked[bare.end() : gap_end]):
                break
            found.append(("", bare.group()))
            name_start = bare.end()
        found.append((_clean_name(segment[name_start:]), m.group(1)))
        pos = m.end()
    for bare in _BARE_ADDR.finditer(masked_all[pos:]):
        found.append(("", bare.group()))
    return found


def parse_addresses(raw: str) -> list[tuple[str, str]]:
    """Parse an address-list header (raw, before RFC 2047 decoding).

    The stdlib RFC 5322 parser is tried first; only if it fails or flags defects does a
    tolerant fallback run (for real-world junk like ``Doe, Jane <jane@x.com>``). Both
    ignore anything inside quoted strings and comments when looking for the address, so
    ``"Acme <jobs@acme.com>" <attacker@evil.com>`` is attacker@evil.com. Returns
    ``(display_name, lowercased_email)`` pairs; every email contains an ``@``.
    """
    raw = raw.replace("\r", " ").replace("\n", " ")
    parsed = _stdlib_addresses(raw)
    if parsed is None:
        parsed = _fallback_addresses(raw)
    out, seen = [], set()
    for name, addr in parsed:
        addr = addr.strip().strip(".").lower()
        if "@" in addr and addr not in seen:
            seen.add(addr)
            out.append((name, addr))
    return out


def _charset(content_type: str | None) -> str | None:
    if not content_type:
        return None
    m = _EmailMessage()
    m["content-type"] = content_type
    return m.get_content_charset()


def _is_attachment(part: dict, headers: dict[str, str]) -> bool:
    disp = headers.get("content-disposition", "").lower()
    return bool(part.get("filename")) or disp.startswith("attachment")


def _collect_text(part: dict, plains: list[str], htmls: list[str]) -> None:
    mime = (part.get("mimeType") or "").lower()
    headers = _headers(part)
    if mime.startswith("multipart/") or part.get("parts"):
        for child in part.get("parts") or []:
            _collect_text(child, plains, htmls)
        return
    if _is_attachment(part, headers) or mime not in ("text/plain", "text/html"):
        return
    data = (part.get("body") or {}).get("data")
    if not data:
        return
    text = decode_bytes(b64url_decode(data), _charset(headers.get("content-type")))
    (plains if mime == "text/plain" else htmls).append(text)


def html_to_text(html: str) -> tuple[str, str]:
    """Return ``(text, quoted_text)``; Gmail/Apple/Outlook quote blocks go to ``quoted_text``."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "head", "title"]):
        tag.decompose()
    quoted: list[str] = []
    for q in soup.select("div.gmail_quote, blockquote, div#appendonsend, div.yahoo_quoted"):
        if q.parent is None:  # already removed as part of an outer quote
            continue
        quoted.append(q.get_text("\n"))
        q.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for block in soup.find_all(["p", "div", "li", "tr", "h1", "h2", "h3", "h4"]):
        block.insert_after("\n")
    return _tidy(soup.get_text()), _tidy("\n".join(quoted))


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = [ln.rstrip() for ln in text.split("\n")]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return out.strip()


def split_quoted(text: str) -> tuple[str, str]:
    """Split plain text into ``(new_content, quoted_history)``.

    History starts at an attribution line ("On ... wrote:") that is followed by quoted
    lines, at an Outlook-style header block, or at a *trailing* run of ``>`` lines.
    ``>`` lines in the middle of a message (inline replies) are kept as new content.
    """
    text = text.replace("\r\n", "\n")
    cut = len(text)
    for rx in (_ATTRIBUTION, _OUTLOOK):
        m = rx.search(text)
        if m:
            cut = min(cut, m.start())
    lines = text[:cut].split("\n")
    i = len(lines)
    while i > 0 and (not lines[i - 1].strip() or lines[i - 1].lstrip().startswith(">")):
        i -= 1
    if not any(ln.lstrip().startswith(">") for ln in lines[i:]):
        i = len(lines)  # trailing blank lines only: nothing quoted
    new = "\n".join(lines[:i])
    quoted = "\n".join(lines[i:]) + text[cut:]
    return _tidy(new), _tidy(quoted)


def _parse_date(resource: dict, headers: dict[str, str]) -> datetime:
    internal = resource.get("internalDate")
    if internal:
        try:
            return datetime.fromtimestamp(int(internal) / 1000, tz=UTC)
        except (TypeError, ValueError, OverflowError):
            pass
    if headers.get("date"):
        try:
            dt = parsedate_to_datetime(headers["date"])
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            pass
    return datetime.fromtimestamp(0, tz=UTC)


def header_value(resource: dict, name: str) -> str | None:
    """First value of header ``name`` in a Gmail message resource (case-insensitive)."""
    for h in (resource.get("payload") or {}).get("headers") or []:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return None


def parse_message(resource: dict, *, is_full: bool = True) -> Message:
    """Parse a Gmail resource. Never raises: a message that cannot be parsed comes back
    as a minimal Message with ``parse_error`` set (and a log line), so one bad message
    can never break a search or a sync."""
    try:
        return _parse_message(resource, is_full=is_full)
    except Exception as e:  # noqa: BLE001 - isolate the bad message
        mid = str((resource or {}).get("id", "") if isinstance(resource, dict) else "")
        log.warning("could not parse message %s: %s: %s", mid or "?", type(e).__name__, e)
        res = resource if isinstance(resource, dict) else {}
        try:
            date = _parse_date(res, {})
        except Exception:  # noqa: BLE001
            date = datetime.fromtimestamp(0, tz=UTC)
        return Message(
            id=mid,
            thread_id=str(res.get("threadId", mid)),
            rfc822_message_id=None,
            from_name="",
            from_email="",
            to=[],
            cc=[],
            subject="",
            date=date,
            snippet=str(res.get("snippet", "")),
            labels=[str(x) for x in res.get("labelIds") or []],
            is_full=False,
            parse_error=f"{type(e).__name__}: {e}",
        )


_FINAL_RECIPIENT = re.compile(
    r"^(?:final|original)-recipient:\s*rfc822\s*;\s*<?([^\s<>]+@[^\s<>]+)>?", re.I | re.M
)


def _collect_dsn(part: dict, out: list[str]) -> None:
    """Final-Recipient addresses from message/delivery-status parts (RFC 3464)."""
    mime = (part.get("mimeType") or "").lower()
    for child in part.get("parts") or []:
        _collect_dsn(child, out)
    if mime != "message/delivery-status":
        return
    data = (part.get("body") or {}).get("data")
    if data:
        text = decode_bytes(b64url_decode(data), None)
        out += [m.group(1).strip().lower() for m in _FINAL_RECIPIENT.finditer(text)]


def failed_recipients_of(payload: dict, raw_headers: dict[str, str]) -> list[str]:
    found: list[str] = []
    for value in [raw_headers.get("x-failed-recipients", "")]:
        found += [a.strip().lower() for a in re.split(r"[,\s]+", value) if "@" in a]
    _collect_dsn(payload, found)
    return list(dict.fromkeys(a.strip("<>") for a in found))


def _parse_message(resource: dict, *, is_full: bool = True) -> Message:
    payload = resource.get("payload") or {}
    raw = _raw_headers(payload)
    headers = _headers(payload)
    ordered_headers = [
        (h.get("name", ""), h.get("value", "")) for h in payload.get("headers") or []
    ]
    all_headers = [(n.lower(), v) for n, v in ordered_headers]
    plains: list[str] = []
    htmls: list[str] = []
    _collect_text(payload, plains, htmls)
    if plains:
        body, quoted = split_quoted("\n".join(plains))
    elif htmls:
        text, html_quoted = html_to_text("\n".join(htmls))
        body, quoted = split_quoted(text)
        quoted = "\n".join(q for q in (quoted, html_quoted) if q)
    else:
        body, quoted = "", ""

    from_name, from_email = (parse_addresses(raw.get("from", "")) or [("", "")])[0]
    reply_to = [a for _, a in parse_addresses(raw.get("reply-to", ""))]
    return Message(
        id=resource["id"],
        thread_id=resource.get("threadId", resource["id"]),
        rfc822_message_id=headers.get("message-id") or None,
        from_name=from_name,
        from_email=from_email,
        to=[a for _, a in parse_addresses(raw.get("to", ""))],
        cc=[a for _, a in parse_addresses(raw.get("cc", ""))],
        subject=headers.get("subject", ""),
        date=_parse_date(resource, headers),
        snippet=resource.get("snippet", ""),
        body_text=body,
        quoted_text=quoted,
        labels=list(resource.get("labelIds") or []),
        in_reply_to=headers.get("in-reply-to") or None,
        references=headers.get("references", "").split(),
        reply_to=reply_to,
        authentication_results=[v for n, v in all_headers if n == "authentication-results"],
        arc_authentication_results=[v for n, v in all_headers if n == "arc-authentication-results"],
        sender_auth=sender_auth_level(ordered_headers, from_email),
        list_id=headers.get("list-id") or None,
        list_unsubscribe=headers.get("list-unsubscribe") or None,
        precedence=(headers.get("precedence") or "").strip().lower() or None,
        history_id=str(resource["historyId"]) if resource.get("historyId") else None,
        is_full=is_full,
        failed_recipients=failed_recipients_of(payload, raw),
    )
