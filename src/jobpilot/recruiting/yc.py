"""Open roles at Y Combinator companies, from YC's public job pages.

``ycombinator.com/jobs/role/...`` and ``/companies/<slug>/jobs`` need no login (robots.txt
checked 2026-11-08: only ``/companies?*``, ``/library?*`` and ``/verify/*`` are disallowed)
and carry each posting's minimum experience, visa line and age in the page's JSON. The list
of companies hiring is the public yc-oss mirror of YC's directory. No model and no web
search, so a YC search costs nothing and never touches discovery's daily budget. The whole
crawl is cached for :data:`CACHE_FOR`.

Everything in a page's JSON is untrusted (the hiring company writes the title, one-liner
and location; the list of companies comes from a community mirror), so :func:`role_from`
keeps only clean, clipped text: tags, control, invisible and direction-changing characters
go; a sentence that addresses an AI is left out (a title or company name that does is no
posting); the link must be a YC job path on www.ycombinator.com; and a slug from the
mirror must be a plain slug. The crawl is polite and bounded (:func:`crawl`): one pace per
host shared by the whole process (hosted tenants included), a total time cap, a stop after
a run of failures (DNS gone), and a crawl that only half worked is cached briefly and says
so (:func:`last_crawl`). Red-team pins: ``tests/test_harness_yc_safety.py``."""

from __future__ import annotations

import html
import json
import logging
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from jobpilot.recruiting import store
from jobpilot.recruiting.ats import Fetch, Role

log = logging.getLogger(__name__)

SITE = "https://www.ycombinator.com"
HIRING_URL = "https://yc-oss.github.io/api/companies/hiring.json"
ROLE_PAGES = (
    "software-engineer", "software-engineer/san-francisco", "software-engineer/new-york",
    "software-engineer/seattle", "software-engineer/austin", "product-manager",
    "sales-manager", "operations", "marketing", "science",
)  # fmt: skip
MAX_COMPANIES = 400  # the newest batches first; YC's own role pages cover the rest
WORKERS = 6
CACHE_FOR = timedelta(hours=12)
PARTIAL_CACHE_FOR = timedelta(minutes=30)  # a crawl cut short: try again soon
PER_HOST_INTERVAL_S = 0.2  # at most 5 request starts a second to one host, process-wide
CRAWL_DEADLINE_S = 60.0  # no page is started after this (one already going may finish)
MAX_FAILS_IN_A_ROW = 12  # then the site (or our network) is down: stop asking
PARTIAL_IF_MISSED = 0.2  # more than this share of pages unread: the crawl is partial
MAX_TITLE, MAX_COMPANY, MAX_LOCATION, MAX_ONE_LINER, MAX_FACT = 120, 80, 120, 300, 80
STATE_KEY = "yc:jobs"
ASKED = re.compile(r"(?i)\byc\b|\by[ -]?combinator\b|\bwork ?at ?a ?startup\b")

_NOT_YC = re.compile(r"(?i)\b(?:no|not|non|except|exclude|excluding|without)[- ]+(?:a\s+)?yc\b")
_DATA_PAGE = re.compile(r'data-page="([^"]+)"')
_SEASON = {"winter": 1, "spring": 2, "summer": 3, "fall": 4}
_AGE = re.compile(r"(\d+|an?)\s+(minute|hour|day|week|month|year)s?")
_AGE_DAYS = {"minute": 1 / 1440, "hour": 1 / 24, "day": 1, "week": 7, "month": 30, "year": 365}


class YCUnavailable(Exception):
    """None of YC's pages could be read."""


def asked_for(*texts) -> bool:
    """YC is where they want to look (and not "non-YC" / "not YC")."""
    return any(ASKED.search(t) and not _NOT_YC.search(t) for t in texts if isinstance(t, str))


def without_yc_words(text: str) -> str:
    """Search words with "YC" taken out: it says where to look, not what's in the title."""
    return " ".join(ASKED.sub(" ", text or "").split())


def posted_at(age: str | None, now: datetime) -> str | None:
    """"3 days" / "about 2 months" / "over 1 year" (how YC words a posting's age) as an ISO
    date, or None when it can't be read."""
    m = _AGE.search((age or "").lower())
    if not m:
        return None
    n = 1 if m.group(1) in ("a", "an") else int(m.group(1))
    return (now - timedelta(days=n * _AGE_DAYS[m.group(2)])).isoformat()


# -- untrusted page text ---------------------------------------------------------------------

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
_JOB_PATH = re.compile(r"^/companies/([a-z0-9][a-z0-9-]{0,79})/jobs/[A-Za-z0-9_-]{1,80}$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
# control characters, zero-width / invisible ones and bidi overrides (a reversed run can
# make "moc.live" read as "evil.com")
_HIDDEN = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f­͏؜ᅟᅠ឴឵᠎"
    "​-‏‪-‮⁠-⁯ㅤ︀-️﻿ﾠ"
    "\U000e0000-\U000e007f]"
)
_TAG = re.compile(r"<[^<>]{0,200}>")
# a one-liner can't pose as one of the fact lines :func:`_text` writes (new-grad fit and
# the visa line are read from those)
_FACT_LINE = re.compile(r"(?i)\b(?:minimum experience|visa|salary)\s*:")


def _clean(v, limit: int) -> str:
    """One line of plain text: no tags, no hidden characters, clipped to ``limit``."""
    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
        return ""
    t = _TAG.sub(" ", html.unescape(str(v)))
    t = " ".join(_HIDDEN.sub("", t).split())
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def _plain(v, limit: int) -> str:
    """:func:`_clean`, without any sentence that addresses an AI or poses as a fact line."""
    from jobpilot.recruiting.brief import instructiony

    t = _clean(v, 4 * limit)
    kept = [s for s in re.split(r"(?<=[.!?])\s+", t)
            if s.strip() and not instructiony(s) and not _FACT_LINE.search(s)]  # fmt: skip
    return _clean(" ".join(kept), limit)


def _fact(v) -> str:
    """A short fact (experience, visa, salary, location): all of it, or nothing."""
    from jobpilot.recruiting.brief import instructiony

    t = _clean(v, MAX_FACT * 2)
    return "" if not t or instructiony(t) else _clean(t, MAX_FACT)


def job_url(path) -> str | None:
    """The posting's link on www.ycombinator.com, or None when the page's path isn't a YC
    job path (``SITE + "@evil.io/x"`` would have been a link to evil.io)."""
    if not isinstance(path, str) or not _JOB_PATH.match(path):
        return None
    url = SITE + path
    return url if urlsplit(url).hostname == "www.ycombinator.com" else None


def _text(j: dict, company: str) -> str:
    """The posting's structured facts as sentences, for the filters to read (each field
    cleaned: :func:`_plain` / :func:`_fact`)."""
    batch = _fact(j.get("companyBatchName"))
    facts = [f"{company or 'This company'} is a Y Combinator company"
             + (f" ({batch})." if batch else "."),
             _plain(j.get("companyOneLiner"), MAX_ONE_LINER)]  # fmt: skip
    if exp := _fact(j.get("minExperience")):
        facts.append(f"Minimum experience: {exp}.")
    if visa := _fact(j.get("visa")):
        facts.append(f"Visa: {visa}.")
    if pay := _fact(j.get("salaryRange")):
        facts.append(f"Salary: {pay}.")
    return "\n".join(f for f in facts if f)


def role_from(j: dict, now: datetime) -> Role | None:
    from jobpilot.recruiting.brief import instructiony

    if not isinstance(j, dict):
        return None
    slug = str(j.get("companyUrl") or "").rsplit("/", 1)[-1]
    pid, url = _clean(j.get("id"), 40), job_url(j.get("url"))
    title, company = _clean(j.get("title"), MAX_TITLE), _clean(j.get("companyName"), MAX_COMPANY)
    if not (pid and _ID.match(pid) and title and url and _SLUG.match(slug)):
        return None
    if j.get("type") and j["type"] != "Full-time":
        return None
    if instructiony(title) or instructiony(company):  # no real posting addresses an AI
        log.warning("dropped a YC posting whose title or company addresses an AI (%s)", slug)
        return None
    where = _fact(j.get("location"))[:MAX_LOCATION]
    return Role(
        key=f"yc:{slug}:{pid}", ats="yc", board=slug,
        company=company or slug, title=title,
        location=where, remote="remote" in where.lower(),
        department=_fact(j.get("prettyRole")), url=url,
        posted_at=posted_at(_fact(j.get("createdAt")), now), date_kind="published",
        description=_text(j, company), board_company=company,
    )  # fmt: skip


def postings(page: str) -> list[dict]:
    """The postings in a YC page's embedded JSON ([] when it has none)."""
    m = _DATA_PAGE.search(page)
    if not m:
        return []
    try:
        got = json.loads(html.unescape(m.group(1)))["props"].get("jobPostings") or []
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    return [j for j in got if isinstance(j, dict)] if isinstance(got, list) else []


def _get(url: str, fetch: Fetch | None) -> str | None:
    from jobpilot.recruiting.http import guarded_fetch

    try:
        status, _, body = (fetch or guarded_fetch)(
            url, "GET", None, {"Accept": "text/html, application/json",
                               "User-Agent": "JobPilot/1.0 (personal job search)"})  # fmt: skip
    except Exception as e:  # noqa: BLE001 - one page failing doesn't end the search
        log.info("YC page %s failed: %s", url, e)
        return None
    if status == 429 or status >= 500:
        return None  # a failure: counts toward MAX_FAILS_IN_A_ROW and a partial crawl
    if status != 200:
        return ""  # an answer (e.g. 404: no jobs page), just nothing on it
    return body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)


def _batch_order(c: dict) -> tuple[int, int]:
    season, _, year = str(c.get("batch") or "").partition(" ")
    return (int(year) if year.isdigit() else 0, _SEASON.get(season.lower(), 0))


def _slugs(text: str | None) -> list[str]:
    try:
        rows = json.loads(text) if text else []
    except ValueError:
        return []
    if not isinstance(rows, list):
        return []
    # a community mirror, not YC: a slug must be a plain slug
    rows = [c for c in rows if isinstance(c, dict) and isinstance(c.get("slug"), str)
            and _SLUG.match(c["slug"])]  # fmt: skip
    return [c["slug"] for c in sorted(rows, key=_batch_order, reverse=True)][:MAX_COMPANIES]


def hiring_slugs(fetch: Fetch | None) -> list[str]:
    """Companies YC lists as hiring, the newest batches first."""
    return _slugs(_get(HIRING_URL, fetch))


# -- the crawl: polite and bounded -------------------------------------------------------------


class Pacer:
    """Spaces request starts to one host at least ``interval`` seconds apart, across
    threads. One module-wide pacer (:data:`_PACER`) is shared by every crawl in the
    process, so hosted tenants searching at once don't multiply the load on YC."""

    def __init__(self, interval: float = PER_HOST_INTERVAL_S) -> None:
        self.interval = interval
        self._next: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, host: str, clock: Callable[[], float], sleep: Callable[[float], None]):
        with self._lock:
            now = clock()
            at = max(now, self._next.get(host, now))
            self._next[host] = at + self.interval
        if at > now:
            sleep(at - now)


_PACER = Pacer()


class _NoPace(Pacer):
    def wait(self, host, clock, sleep):  # a test's fake site: nobody to be polite to
        return None


def _pacer(fetch, pacer: Pacer | None) -> Pacer:
    """The given pacer, else the shared one for the real network (fetch None or the
    guarded fetch) and none for a test's fake fetch."""
    from jobpilot.recruiting.http import guarded_fetch

    if pacer is not None:
        return pacer
    return _PACER if fetch is None or fetch is guarded_fetch else _NoPace()


class _Run:
    """One crawl's shared state: the deadline, failures in a row, pages read / missed."""

    def __init__(self, clock, deadline_s: float) -> None:
        self.clock, self.end = clock, clock() + deadline_s
        self.lock = threading.Lock()
        self.fails_in_a_row = self.ok = self.failed = self.skipped = 0
        self.stopped = ""

    def may_start(self) -> bool:
        with self.lock:
            if not self.stopped and self.clock() >= self.end:
                self.stopped = "time cap"
            return not self.stopped

    def skip(self) -> None:
        with self.lock:
            self.skipped += 1

    def done(self, ok: bool) -> None:
        with self.lock:
            if ok:
                self.ok, self.fails_in_a_row = self.ok + 1, 0
                return
            self.failed += 1
            self.fails_in_a_row += 1
            if self.fails_in_a_row >= MAX_FAILS_IN_A_ROW and not self.stopped:
                self.stopped = f"{MAX_FAILS_IN_A_ROW} pages in a row failed"


def _crawl(now, fetch, *, clock, sleep, pacer, workers, deadline_s):
    run = _Run(clock, deadline_s)

    def get(url: str) -> str | None:
        if run.may_start():
            pacer.wait(urlsplit(url).hostname or "", clock, sleep)
            if run.may_start():  # the pace may have run past the deadline
                page = _get(url, fetch)
                run.done(page is not None)
                return page
        run.skip()
        return None

    urls = [f"{SITE}/jobs/role/{p}" for p in ROLE_PAGES]
    urls += [f"{SITE}/companies/{s}/jobs" for s in _slugs(get(HIRING_URL))]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        pages = list(pool.map(get, urls))
    if not any(pages):
        why = f" ({run.stopped})" if run.stopped else ""
        raise YCUnavailable(f"YC's job pages couldn't be read{why}")
    found: dict[str, Role] = {}
    for page in pages:
        for j in postings(page or ""):
            if (r := role_from(j, now)) is not None:
                found[r.key] = r
    total = len(urls) + 1
    stats = {"pages": total, "read": run.ok, "failed": run.failed, "skipped": run.skipped,
             "stopped": run.stopped,
             "partial": run.failed + run.skipped > PARTIAL_IF_MISSED * total}  # fmt: skip
    if stats["partial"]:
        log.warning("YC crawl partial: %s", stats)
    return list(found.values()), stats


def crawl(now: datetime, fetch: Fetch | None = None, *, clock=time.monotonic,
          sleep=time.sleep, pacer: Pacer | None = None, workers: int = WORKERS,
          deadline_s: float = CRAWL_DEADLINE_S) -> list[Role]:  # fmt: skip
    """Every full-time posting on the role pages and the newest hiring companies' pages:
    paced per host, no page started after ``deadline_s``, stopped after
    :data:`MAX_FAILS_IN_A_ROW` failures in a row (:class:`YCUnavailable` when nothing was
    read)."""
    return _crawl(now, fetch, clock=clock, sleep=sleep, pacer=_pacer(fetch, pacer),
                  workers=workers, deadline_s=deadline_s)[0]  # fmt: skip


def last_crawl(conn: sqlite3.Connection) -> dict:
    """How the cached crawl went: pages, read, failed, skipped, stopped, partial ({} when
    there is none). A caller showing YC roles should say so when ``partial`` is True."""
    return dict((store.get_state(conn, STATE_KEY) or {}).get("stats") or {})


def jobs(conn: sqlite3.Connection, now: datetime, fetch: Fetch | None = None, *,
         clock=time.monotonic, sleep=time.sleep, pacer: Pacer | None = None,
         workers: int = WORKERS) -> list[Role]:  # fmt: skip
    """The postings, from the last :data:`CACHE_FOR` when there is a crawl that recent
    (:data:`PARTIAL_CACHE_FOR` when that crawl was cut short)."""
    store.ensure_schema(conn)
    prev = store.get_state(conn, STATE_KEY)
    if prev:
        keep = PARTIAL_CACHE_FOR if (prev.get("stats") or {}).get("partial") else CACHE_FOR
        if prev.get("at", "") >= store.now_s(now - keep):
            return [Role.from_dict(d) for d in prev.get("roles") or []]
    found, stats = _crawl(now, fetch, clock=clock, sleep=sleep, pacer=_pacer(fetch, pacer),
                          workers=workers, deadline_s=CRAWL_DEADLINE_S)  # fmt: skip
    with store.transaction(conn):
        store.set_state(conn, STATE_KEY, {"at": store.now_s(now), "stats": stats,
                                          "roles": [r.as_dict() for r in found]})  # fmt: skip
    return found
