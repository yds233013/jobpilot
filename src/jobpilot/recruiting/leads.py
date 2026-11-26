"""LinkedIn job search results as LEADS, verified on the company's own job board.

JobPilot never logs in to LinkedIn, never automates it and never reads its pages (its
terms forbid it; :func:`jobpilot.recruiting.web.check_url` refuses every linkedin.com URL
and the public-request allow-list has no LinkedIn host). What it may use is a web-search
result that points to a public ``linkedin.com/jobs/view/...`` page: the result's TITLE
("Quill hiring GTM Engineer in San Francisco, CA | LinkedIn") names a company and a role.

:func:`verify` then looks for the same role where the company itself publishes it: the
roles already read from boards (tracked or discovered), else the company's public board
guessed from its name on each supported ATS. A match is shown as "seen on LinkedIn,
verified on <ATS>" with the board's own date; no match is "LinkedIn only - couldn't
verify", with no date (a search snippet's "2 days ago" is not a posting date)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from jobpilot.recruiting.ats import ATS_NAMES, Role, fetch_board
from jobpilot.recruiting.config import ATS, Company
from jobpilot.recruiting.http import FetchError
from jobpilot.recruiting.roles import norm_text, tokens
from jobpilot.recruiting.web import is_linkedin

MAX_LEADS = 8  # leads kept per search
MAX_GUESSED_BOARDS = 4  # companies whose board is guessed (each: one GET per ATS)
LINKEDIN_QUERY = "site:linkedin.com/jobs/view {query}"

_TITLE_PATTERNS = (
    re.compile(r"^(?P<company>.{2,80}?) hiring (?P<title>.{2,150}?)"
               r"(?: in (?P<location>.{2,100}?))?(?:\s*[|\-–]\s*LinkedIn)?\s*$", re.I),
    re.compile(r"^(?P<title>.{2,150}?)\s+[-–]\s+(?P<company>.{2,80}?)\s*[|\-–]\s*LinkedIn\s*$",
               re.I),
    re.compile(r"^(?P<title>.{2,150}?) at (?P<company>.{2,80}?)\s*[|\-–]\s*LinkedIn\s*$", re.I),
)  # fmt: skip
_JOB_PATH = re.compile(r"^/jobs/view/[A-Za-z0-9%_.-]{1,300}/?$")
_COMPANY_SUFFIX = re.compile(r"\b(inc|llc|ltd|corp|corporation|co|labs?|hq|technologies)\b\.?")
_TITLE_STOP = {"the", "a", "an", "and", "of", "for", "to", "in", "at", "with", "&", "-"}


@dataclass(frozen=True)
class Lead:
    url: str  # the linkedin.com/jobs/view page (never read)
    title: str
    company: str
    location: str = ""


def job_view_url(url: str) -> bool:
    try:
        p = urlsplit(str(url or ""))
    except ValueError:
        return False
    return p.scheme == "https" and is_linkedin(url) and bool(_JOB_PATH.match(p.path or ""))


def lead_from_title(url: str, title: str) -> Lead | None:
    t = " ".join((title or "").split())
    for pat in _TITLE_PATTERNS:
        if m := pat.match(t):
            from jobpilot.recruiting.web import safe_field

            company = safe_field(m.group("company").strip(" ,"), 120)
            role = safe_field(m.group("title").strip(" ,"), 160)
            loc = safe_field((m.groupdict().get("location") or "").strip(" ,"), 120)
            if company and role:
                return Lead(url[:500], role[:200], company[:120], loc[:120])
    return None


# LinkedIn job IDs only grow. Search engines keep returning long-dead postings (live test
# 2026-11-06: IDs 2243926728 and 2737315506, from about 2020-21, shown as leads). An ID
# below the floor for a year ago is stale. The floor is deliberately low: about 4.0e9 in
# Aug 2024, rising at least 25M a month (the real rate is higher), so a fresh posting is
# never dropped.
_ID_ANCHOR = (datetime(2024, 8, 1), 4_000_000_000)
_ID_PER_MONTH = 25_000_000
_ID_SLACK_MONTHS = 12
_TRAILING_ID = re.compile(r"(\d{9,})/?$")


def linkedin_job_id(url: str) -> int | None:
    m = _TRAILING_ID.search(urlsplit(str(url or "")).path or "")
    return int(m.group(1)) if m else None


def stale_id_floor(now: datetime) -> int:
    at, base = _ID_ANCHOR
    months = (now.year - at.year) * 12 + (now.month - at.month) - _ID_SLACK_MONTHS
    return base + max(0, months) * _ID_PER_MONTH


def is_stale(url: str, now: datetime | None) -> bool:
    """True when the posting's LinkedIn ID says it is more than about a year old."""
    if now is None or (job_id := linkedin_job_id(url)) is None:
        return False
    return job_id < stale_id_floor(now.replace(tzinfo=None))


def leads_from_hits(hits, now: datetime | None = None) -> list[Lead]:
    """Leads from search results on linkedin.com/jobs/view pages (by their titles).
    With ``now``, postings whose LinkedIn ID is more than about a year old are dropped."""
    out: dict[str, Lead] = {}
    for h in hits:
        if job_view_url(h.url) and not is_stale(h.url, now) and (
                lead := lead_from_title(h.url, h.title)):
            out.setdefault(lead.url, lead)
    return list(out.values())[:MAX_LEADS]


def _company_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _COMPANY_SUFFIX.sub(" ", (name or "").lower()))


def same_company(lead: Lead, role: Role) -> bool:
    a = _company_key(lead.company)
    if not a:
        return False
    for b in (_company_key(role.company), _company_key(role.board)):
        if b and (a == b or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)))):
            return True
    return False


def _title_words(t: str) -> set[str]:
    return {w for w in tokens(t) if w not in _TITLE_STOP}


def same_title(a: str, b: str) -> bool:
    x, y = _title_words(a), _title_words(b)
    if not x or not y:
        return False
    if norm_text(a) == norm_text(b):
        return True
    small, big = (x, y) if len(x) <= len(y) else (y, x)
    if len(small) >= 2 and small <= big:
        return True
    return len(x & y) / len(x | y) >= 0.6


def slugs(company: str) -> list[str]:
    base = _COMPANY_SUFFIX.sub(" ", (company or "").lower())
    words = re.findall(r"[a-z0-9]+", base)
    out = []
    for s in ("".join(words), "-".join(words)):
        if s and re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,79}", s) and s not in out:
            out.append(s)
    return out


@dataclass
class Verified:
    by_role: dict[str, Lead] = field(default_factory=dict)  # role key -> the lead
    # role keys matched on a board found by its name only: the board doesn't say which
    # company it belongs to (or names another), so it's not shown as verified
    unconfirmed: set = field(default_factory=set)
    unverified: list[Lead] = field(default_factory=list)
    new_roles: list[Role] = field(default_factory=list)  # read from a guessed board
    boards_tried: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _match(lead: Lead, pool: list[Role]) -> Role | None:
    for r in pool:
        if same_company(lead, r) and same_title(lead.title, r.title):
            return r
    return None


def board_confirms(lead: Lead, role: Role, trusted: set) -> bool:
    """The role's board is the lead's company: a board the user tracks, or one whose own
    payload names the company exactly (not just a slug that looks like the name)."""
    if (role.ats, role.board) in trusted or ("auto", role.board) in trusted:
        return True
    return bool(role.board_company) and _company_key(role.board_company) == _company_key(
        lead.company)


def verify(leads: list[Lead], pool: list[Role], *, fetch=None, sleep=None,
           max_guessed: int = MAX_GUESSED_BOARDS,
           trusted: set = frozenset()) -> Verified:  # fmt: skip
    """Each lead matched to a role on the company's own board, or left unverified.
    ``trusted``: the (ats, board) pairs the user tracks."""
    v = Verified()
    pool = list(pool)
    guessed = 0
    for lead in leads:
        hit = _match(lead, pool)
        if hit is None and guessed < max_guessed:
            for slug in slugs(lead.company)[:2]:
                guessed += 1
                v.boards_tried.append(slug)
                try:
                    _, found = fetch_board(Company(lead.company[:80], "auto", slug), fetch=fetch,
                                           sleep=sleep, ats_order=ATS)  # fmt: skip
                except FetchError as e:
                    if e.status != 404:
                        v.notes.append(f"{lead.company}: couldn't read a board ({e})")
                    continue
                found = [r for r in found if same_company(lead, r) or slug == r.board]
                pool += found
                v.new_roles += found
                if hit := _match(lead, found):
                    break
                if found:
                    break  # the company's board is there; the role just isn't on it
        if hit is not None:
            v.by_role.setdefault(hit.key, lead)
            if not board_confirms(lead, hit, set(trusted)):
                v.unconfirmed.add(hit.key)
        else:
            v.unverified.append(lead)
    return v


def seen_on(lead: Lead, role: Role, confirmed: bool = True) -> str:
    ats = ATS_NAMES.get(role.ats, role.ats)
    if confirmed:
        return f"seen on LinkedIn, verified on {ats}"
    return (f"seen on LinkedIn; found a board named {role.board} on {ats} with this title - "
            "unverified it's the same company")


LINKEDIN_ONLY = "LinkedIn only - couldn't verify on the company's own job board"
