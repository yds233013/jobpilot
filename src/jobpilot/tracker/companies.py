"""Company-name normalization and sender classification.

Names in the wild are messy: "Noah", "HeyNoah", "heynoah.io", "Noah Inc.",
"careers@heynoah.io". ``normalize_company`` gives a deterministic canonical key;
``company_aliases`` adds a *few* conservative variants used only for suggestions.
Aliases only ever drop a whole marketing-prefix token ("Hey"+"Noah", "join"+"honey");
they never strip letters off a word, so "Radio" is not "Rad AI" and "Getaround" is
not "Around".
"""

from __future__ import annotations

import functools
import re
import unicodedata
from collections.abc import Sequence
from typing import Literal

_LEGAL_SUFFIXES = {
    "inc", "incorporated", "llc", "llp", "ltd", "limited", "corp", "corporation", "co",
    "company", "gmbh", "plc", "sa", "ag", "bv", "pty", "pbc", "srl",
}  # fmt: skip
# Not "get"/"go": too many real names start with them (Getaround, GoDaddy).
_MARKETING_PREFIXES = ("hey", "join", "try", "use")
_MIN_ALIAS_LEN = 4
_CAMEL_PREFIX = re.compile(r"^(Hey|Join|Try|Use)(?=[A-Z][a-z])")
_DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")

FREE_MAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "outlook.com", "hotmail.com",
    "live.com", "msn.com", "icloud.com", "me.com", "mac.com", "aol.com", "proton.me",
    "protonmail.com", "pm.me", "fastmail.com", "hey.com", "zoho.com", "gmx.com",
})  # fmt: skip
# Mail from these hosts is always ATS-generated (tenant/sending domains of hosted ATSs).
ATS_HOSTED_DOMAINS = frozenset({
    "greenhouse-mail.io", "myworkdayjobs.com", "myworkday.com", "taleo.net",
    "successfactors.com", "successfactors.eu", "oraclecloud.com", "brassring.com",
    "applytojob.com", "breezy.hr", "recruitee.com", "teamtailor-mail.com", "avature.net",
    "hire.lever.co", "jobs.lever.co", "jobs.ashbyhq.com", "workablemail.com",
    "rippling-ats.com", "indeedemail.com", "pinpointhq.com",
})  # fmt: skip
# ATS / hiring vendors' own corporate domains: their automated mail is ATS mail, but a
# human there (someone you applied to *at* Workday or Greenhouse) is a real employer.
ATS_VENDOR_DOMAINS = frozenset({
    "greenhouse.io", "lever.co", "ashbyhq.com", "workday.com", "smartrecruiters.com",
    "workable.com", "jobvite.com", "bamboohr.com", "rippling.com", "gem.com", "dover.com",
    "icims.com", "jazzhr.com", "teamtailor.com", "joinhandshake.com", "wellfound.com",
    "ycombinator.com", "workatastartup.com", "indeed.com", "glassdoor.com",
    "ziprecruiter.com", "hired.com", "hackerrank.com", "codesignal.com", "karat.io",
    "karat.com", "coderpad.io", "hirevue.com", "goodtime.io", "paradox.ai", "personio.de",
})  # fmt: skip
# Pure delivery infrastructure: never a person.
NOTIFICATION_HOSTED_DOMAINS = frozenset({
    "sendgrid.net", "mailgun.org", "amazonses.com", "mcsv.net", "mailchimp.com",
    "hubspotemail.net", "facebookmail.com", "docusign.net",
    "mailsuite.com",  # email-tracking tool; live mail from it carries no A-R at all
})  # fmt: skip
# Dual-use: automated senders are notifications, humans fall through to normal matching.
NOTIFICATION_VENDOR_DOMAINS = frozenset({
    "zoom.us", "zoom.com", "linkedin.com", "docusign.com", "calendly.com", "slack.com",
    "notion.so", "google.com", "microsoft.com", "apple.com", "amazon.com", "berkeley.edu",
})  # fmt: skip
AUTOMATED_LOCAL = re.compile(
    r"^(?:no-?reply|do-?not-?reply|donotreply|notifications?|notify|alerts?|"
    r"calendar-notification|calendar|mailer-daemon|postmaster|bounces?|invitations?|"
    r"invites?|updates|news|newsletter|info-noreply|drive-shares-[\w-]*|"
    r"[\w.+-]*[-_.+]no-?reply|no-?reply[-_.+][\w.+-]*)$",
    re.I,
)
SenderClass = Literal["self", "list", "employer", "ats", "notification", "freemail", "unknown"]
LIST_DOMAINS = frozenset({"googlegroups.com", "groups.io", "lists.sourceforge.net"})
BULK_PRECEDENCE = {"bulk", "list", "junk"}


@functools.cache
def _psl():
    import tldextract

    # Bundled Public Suffix List snapshot only: never fetches, never writes a cache.
    return tldextract.TLDExtract(
        suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
    )


@functools.lru_cache(maxsize=4096)
def registrable_domain(domain: str) -> str:
    """The organizational domain per the Public Suffix List (incl. private suffixes):
    ``careers.heynoah.io`` -> ``heynoah.io``, ``a.b.or.jp`` -> ``b.or.jp``,
    ``myapp.vercel.app`` -> ``myapp.vercel.app``. Names with no known suffix (e.g.
    ``acme.example``) fall back to their last two labels."""
    d = domain.lower().strip().strip(".")
    top = _psl()(d).top_domain_under_public_suffix
    if top:
        return top
    return ".".join(d.split(".")[-2:])


def domain_in(domain: str, domains: frozenset[str]) -> bool:
    """True if ``domain`` is one of ``domains`` or a subdomain of one."""
    d = domain.lower().strip(".")
    return any(d == s or d.endswith("." + s) for s in domains)


def is_automated_local(local: str) -> bool:
    return bool(AUTOMATED_LOCAL.match(local.strip()))


def classify_sender(email: str) -> SenderClass:
    """employer | ats | notification | freemail | unknown, from the address alone.

    ``unknown`` means "can't tell": malformed, or a human at a dual-use domain
    (e.g. jane@zoom.us), who may still match an application by name or domain.
    """
    local, _, domain = email.strip().lower().rpartition("@")
    if not local or "." not in domain:
        return "unknown"
    automated = is_automated_local(local)
    if domain_in(domain, ATS_HOSTED_DOMAINS):
        return "ats"
    if domain_in(domain, NOTIFICATION_HOSTED_DOMAINS):
        return "notification"
    if domain_in(domain, ATS_VENDOR_DOMAINS):
        return "ats" if automated else "unknown"
    if domain_in(domain, NOTIFICATION_VENDOR_DOMAINS):
        return "notification" if automated else "unknown"
    if domain_in(domain, FREE_MAIL_DOMAINS):
        return "freemail"
    if local in ("mailer-daemon", "postmaster"):
        return "notification"
    return "employer"


def canonical_address(email: str) -> str:
    """Lowercase; drop +tags; drop dots in Gmail local parts (Gmail ignores them)."""
    local, _, domain = email.strip().lower().rpartition("@")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def is_list_domain(domain: str) -> bool:
    d = domain.lower().strip(".")
    return domain_in(d, LIST_DOMAINS) or d.startswith("lists.") or ".lists." in f".{d}"


def classify_message_sender(
    from_email: str,
    *,
    self_addresses: Sequence[str] = (),
    list_id: str | None = None,
    list_unsubscribe: str | None = None,
    precedence: str | None = None,
    trusted_company_sender: bool = False,
) -> SenderClass:
    """Classify a message's From using its headers too.

    Priority: ``self`` (my own address/aliases) > address-based ats / notification /
    freemail > ``list`` > employer / unknown. Newsletters, venues and mailing lists
    therefore never count as employers.

    ``list`` signals: strong = List-Id, ``Precedence: bulk|list|junk``, or a
    lists./googlegroups domain. Weak = List-Unsubscribe alone, which recruiting tools
    add to ordinary recruiter mail; it is ignored when ``trusted_company_sender`` (an
    authenticated sender at an application's recorded company_domain).
    """
    if not from_email or "@" not in from_email:
        return "unknown"
    mine = {canonical_address(a) for a in self_addresses if a and "@" in a}
    if canonical_address(from_email) in mine:
        return "self"
    base = classify_sender(from_email)
    if base in ("ats", "notification", "freemail"):
        return base
    domain = from_email.rpartition("@")[2]
    strong = (
        bool(list_id)
        or (precedence or "").strip().lower() in BULK_PRECEDENCE
        or is_list_domain(domain)
    )
    if strong or (list_unsubscribe and not trusted_company_sender):
        return "list"
    return base


def is_employer_domain(domain: str) -> bool:
    """True if a *human* at ``domain`` would be classified as an employer."""
    return classify_sender(f"person@{domain}") == "employer"


def _ascii_fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _domain_label(s: str) -> str | None:
    s = s.strip().lower()
    if "@" in s:
        s = s.rpartition("@")[2]
    s = re.sub(r"^[a-z]+://", "", s).split("/")[0].removeprefix("www.")
    if not _DOMAIN.match(s):
        return None
    return registrable_domain(s).split(".")[0]


def _name_tokens(raw: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", raw.lower().replace("&", " and "))
    if tokens and tokens[0] == "the" and len(tokens) > 1:
        tokens = tokens[1:]
    while len(tokens) > 1 and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    return tokens


def normalize_company(name: str) -> str:
    """Canonical lowercase alphanumeric key for a company name, email or domain."""
    raw = _ascii_fold(name or "").strip()
    label = _domain_label(raw)
    if label is not None:
        return re.sub(r"[^a-z0-9]", "", label)
    return "".join(_name_tokens(_CAMEL_PREFIX.sub("", raw)))


def company_aliases(name: str) -> set[str]:
    raw = _ascii_fold(name or "").strip()
    key = normalize_company(raw)
    out = {key} if key else set()
    label = _domain_label(raw)
    if label is not None:
        parts = label.split("-")
        joined = "".join(parts)
        for prefix in _MARKETING_PREFIXES:
            if len(parts) > 1 and parts[0] == prefix:  # hey-noah.io
                rest = "".join(parts[1:])
            elif joined.startswith(prefix):  # heynoah.io
                rest = joined[len(prefix) :]
            else:
                continue
            if len(rest) >= _MIN_ALIAS_LEN:
                out.add(rest)
    elif _CAMEL_PREFIX.match(raw):  # "HeyNoah" also matches the domain-ish "heynoah"
        out.add("".join(_name_tokens(raw)))
    if label is None and (core := company_core(raw)):
        out.add(core)
    return out


# Trailing words that name the same organization ("Hyperbolic Labs" is "Hyperbolic",
# "Vals AI" is "Vals"). Dropped only while the remaining core has >= 4 characters, so
# "Rad AI" stays "radai". Applied to names, never to domains.
CORE_SUFFIXES = frozenset({
    "labs", "lab", "ai", "inc", "hq", "technologies", "technology", "tech", "io", "app",
    "software", "systems", "group", "global", "studio", "studios",
})  # fmt: skip
_MIN_CORE_LEN = 4


def company_core(name: str) -> str:
    """Canonical key with trailing CORE_SUFFIXES words removed (see above)."""
    tokens = _name_tokens(_CAMEL_PREFIX.sub("", _ascii_fold(name or "").strip()))
    while len(tokens) > 1 and tokens[-1] in CORE_SUFFIXES:
        rest = "".join(tokens[:-1])
        if len(rest) < _MIN_CORE_LEN:
            break
        tokens = tokens[:-1]
    return "".join(tokens)


def companies_match(a: str, b: str) -> bool:
    return bool(company_aliases(a) & company_aliases(b))
