"""Public ATS job boards -> normalized :class:`Role`.

- Greenhouse: ``GET https://boards-api.greenhouse.io/v1/boards/<board>/jobs?content=true``
- Lever:      ``GET https://api.lever.co/v0/postings/<board>?mode=json``
- Ashby:      ``GET https://api.ashbyhq.com/posting-api/job-board/<board>``
- Workable:   ``GET https://apply.workable.com/api/v1/widget/accounts/<board>?details=true``
- Recruitee:  ``GET https://<board>.recruitee.com/api/offers/``
- BambooHR:   ``GET https://<board>.bamboohr.com/careers/list`` (no dates in the list;
  ``/careers/<id>/detail`` has ``datePosted``, read for a few roles: :func:`enrich_dates`)
- Rippling:   ``GET https://api.rippling.com/platform/api/ats/v1/board/<board>/jobs`` (no
  dates either; the public job page's embedded ``createdOn`` is read the same way)

All are unauthenticated read APIs the companies publish for their own careers pages
(robots.txt allows them; SmartRecruiters' API host disallows all crawlers, so it is not
here). Posting text is untrusted data (it is fenced before any model sees it)."""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote

from jobpilot.recruiting.config import ATS, ATS_CLASSIC, Company
from jobpilot.recruiting.http import Fetch, FetchError, fetch_json

MAX_DESCRIPTION = 6000


@dataclass(frozen=True)
class Role:
    key: str  # ats:board:id
    ats: str
    board: str
    company: str
    title: str
    location: str = ""
    remote: bool = False
    department: str = ""
    url: str = ""
    posted_at: str | None = None  # ISO, when the board says
    # what posted_at is: "published" (Ashby publishedAt, Greenhouse first_published),
    # "created" (Lever createdAt) or "updated" (Greenhouse updated_at, when the board
    # has no first_published): an update date is not a posting date
    date_kind: str = ""
    description: str = ""
    extra_locations: tuple[str, ...] = field(default_factory=tuple)
    valid_through: str | None = None  # ISO; JSON-LD validThrough (past: the listing closed)
    # the company's name as the board itself states it (Workable "name", Recruitee
    # "company_name"); "" when the board doesn't say (Greenhouse / Lever / Ashby lists)
    board_company: str = ""

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Role:
        d = dict(d)
        d["extra_locations"] = tuple(d.get("extra_locations") or ())
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")


def html_to_text(raw: str) -> str:
    text = html.unescape(raw or "")  # Greenhouse double-escapes its content
    text = re.sub(r"(?i)<\s*(br|/p|/li|/h\d|/div)\s*/?>", "\n", text)
    text = html.unescape(_TAG.sub(" ", text))
    lines = [_WS.sub(" ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)[:MAX_DESCRIPTION]


def _iso_ms(ms) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, UTC).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _iso(v) -> str | None:
    if not isinstance(v, str) or not v:
        return None
    try:
        return (
            datetime.fromisoformat(v.replace("Z", "+00:00"))
            .astimezone(UTC)
            .isoformat(timespec="seconds")
        )
    except ValueError:
        return None


def _remote(*texts: str) -> bool:
    return any(re.search(r"(?i)\bremote\b", t or "") for t in texts)


def _s(v, n: int = 300) -> str:
    return " ".join(str(v or "").split())[:n]


def board_url(ats: str, board: str) -> str:
    b = quote(board, safe="")
    if ats == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{b.lower()}/jobs?content=true"
    if ats == "lever":
        return f"https://api.lever.co/v0/postings/{b.lower()}?mode=json"
    if ats == "ashby":
        return f"https://api.ashbyhq.com/posting-api/job-board/{b}?includeCompensation=false"
    if ats == "workable":
        return f"https://apply.workable.com/api/v1/widget/accounts/{b.lower()}?details=true"
    if ats == "recruitee":
        return f"https://{b.lower()}.recruitee.com/api/offers/"
    if ats == "bamboohr":
        return f"https://{b.lower()}.bamboohr.com/careers/list"
    if ats == "rippling":
        return f"https://api.rippling.com/platform/api/ats/v1/board/{b.lower()}/jobs"
    raise ValueError(f"unknown ATS {ats!r}")


ATS_NAMES = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby",
             "workable": "Workable", "recruitee": "Recruitee", "bamboohr": "BambooHR",
             "rippling": "Rippling", "jsonld": "the company's own job page",
             "yc": "YC's job page"}  # fmt: skip
# where a role's date comes from, said next to the date (:func:`date_source`)
_DATE_FIELD = {
    ("yc", "published"): "YC's job page (\"N days ago\")",
    ("greenhouse", "published"): "Greenhouse first_published",
    ("greenhouse", "updated"): "Greenhouse updated_at (a last-updated date, not when posted)",
    ("lever", "created"): "Lever createdAt",
    ("ashby", "published"): "Ashby publishedAt",
    ("workable", "published"): "Workable published_on",
    ("recruitee", "published"): "Recruitee published_at",
    ("bamboohr", "published"): "BambooHR datePosted",
    ("rippling", "created"): "Rippling createdOn",
    ("jsonld", "published"): "JSON-LD datePosted on the company's job page",
}


def date_source(role: Role) -> str:
    """What the role's date is, in words ("Lever createdAt"), or "unknown"."""
    if not role.posted_at:
        return "unknown"
    return _DATE_FIELD.get((role.ats, role.date_kind), f"{role.ats} {role.date_kind}".strip())


def parse_greenhouse(data, company: Company) -> list[Role]:
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise FetchError("greenhouse: no jobs list in the response")
    out = []
    for j in jobs:
        if not isinstance(j, dict) or not j.get("id") or not j.get("title"):
            continue
        loc = _s((j.get("location") or {}).get("name"))
        depts = ", ".join(
            _s(d.get("name"), 80) for d in j.get("departments") or [] if isinstance(d, dict)
        )
        out.append(
            Role(
                key=f"greenhouse:{company.board.lower()}:{j['id']}",
                ats="greenhouse",
                board=company.board.lower(),
                company=company.name,
                title=_s(j["title"], 200),
                location=loc,
                remote=_remote(loc),
                department=depts[:200],
                url=_s(j.get("absolute_url"), 500),
                posted_at=_iso(j.get("first_published")) or _iso(j.get("updated_at")),
                date_kind=(
                    "published"
                    if _iso(j.get("first_published"))
                    else ("updated" if _iso(j.get("updated_at")) else "")
                ),
                description=html_to_text(j.get("content") or ""),
            )
        )
    return out


def parse_lever(data, company: Company) -> list[Role]:
    if not isinstance(data, list):
        raise FetchError("lever: the response is not a list of postings")
    out = []
    for j in data:
        if not isinstance(j, dict) or not j.get("id") or not j.get("text"):
            continue
        cats = j.get("categories") or {}
        loc = _s(cats.get("location"))
        more = tuple(_s(x) for x in cats.get("allLocations") or [] if _s(x) and _s(x) != loc)
        desc = j.get("descriptionPlain") or html_to_text(j.get("description") or "")
        lists = "\n".join(
            html_to_text(x.get("content", "")) for x in j.get("lists") or [] if isinstance(x, dict)
        )
        out.append(
            Role(
                key=f"lever:{company.board.lower()}:{j['id']}",
                ats="lever",
                board=company.board.lower(),
                company=company.name,
                title=_s(j["text"], 200),
                location=loc,
                remote=_remote(loc, j.get("workplaceType", "")),
                department=_s(cats.get("team") or cats.get("department"), 200),
                url=_s(j.get("hostedUrl"), 500),
                posted_at=_iso_ms(j.get("createdAt")),
                date_kind="created" if _iso_ms(j.get("createdAt")) else "",
                description=(desc + ("\n" + lists if lists else ""))[:MAX_DESCRIPTION],
                extra_locations=more,
            )
        )
    return out


def _ashby_remote(j: dict, loc: str) -> bool:
    # Ashby sets isRemote on hybrid roles too (Ramp's NYC hybrid internships, 2026-11-02),
    # so an explicit Hybrid/OnSite workplaceType wins over the flag.
    wt = _s(j.get("workplaceType")).lower().replace("-", "").replace(" ", "")
    if wt in ("hybrid", "onsite"):
        return False
    return bool(j.get("isRemote")) or _remote(loc, wt)


def parse_ashby(data, company: Company) -> list[Role]:
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise FetchError("ashby: no jobs list in the response")
    out = []
    for j in jobs:
        if not isinstance(j, dict) or not j.get("id") or not j.get("title"):
            continue
        if j.get("isListed") is False:
            continue
        loc = _s(j.get("location"))
        more = tuple(
            _s(x.get("location"))
            for x in j.get("secondaryLocations") or []
            if isinstance(x, dict) and _s(x.get("location"))
        )
        out.append(
            Role(
                key=f"ashby:{company.board.lower()}:{j['id']}",
                ats="ashby",
                board=company.board.lower(),
                company=company.name,
                title=_s(j["title"], 200),
                location=loc,
                remote=_ashby_remote(j, loc),
                department=_s(j.get("department") or j.get("team"), 200),
                url=_s(j.get("jobUrl") or j.get("applyUrl"), 500),
                posted_at=_iso(j.get("publishedAt")),
                date_kind="published" if _iso(j.get("publishedAt")) else "",
                description=(
                    j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml") or "")
                )[:MAX_DESCRIPTION],
                extra_locations=more,
            )
        )
    return out


def _day(v) -> str | None:
    """A date-only "2026-10-30" (Workable) or "2026-10-30 16:32:58 UTC" (Recruitee)."""
    if not isinstance(v, str) or not v.strip():
        return None
    t = v.strip().replace(" UTC", "+00:00").replace(" ", "T", 1)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
        t += "T00:00:00+00:00"
    return _iso(t)


def _join(*parts) -> str:
    return ", ".join(p for p in (_s(x, 100) for x in parts) if p)


def parse_workable(data, company: Company) -> list[Role]:
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise FetchError("workable: no jobs list in the response")
    out = []
    named = _s(data.get("name"), 120)
    for j in jobs:
        if not isinstance(j, dict) or not j.get("shortcode") or not j.get("title"):
            continue
        loc = _join(j.get("city"), j.get("state"), j.get("country"))
        more = tuple(
            x for x in (_join(lc.get("city"), lc.get("region"), lc.get("country"))
                        for lc in j.get("locations") or []
                        if isinstance(lc, dict) and not lc.get("hidden")) if x and x != loc
        )  # fmt: skip
        when = _day(j.get("published_on")) or _day(j.get("created_at"))
        out.append(
            Role(
                key=f"workable:{company.board.lower()}:{_s(j['shortcode'], 40)}",
                ats="workable",
                board=company.board.lower(),
                company=company.name,
                title=_s(j["title"], 200),
                location=loc,
                remote=bool(j.get("telecommuting")) or _remote(loc),
                department=_s(j.get("department") or j.get("function"), 200),
                url=_s(j.get("url") or j.get("shortlink"), 500),
                posted_at=when,
                date_kind="published" if when else "",
                description=html_to_text(j.get("description") or ""),
                extra_locations=more,
                board_company=named,
            )
        )
    return out


def parse_recruitee(data, company: Company) -> list[Role]:
    offers = data.get("offers") if isinstance(data, dict) else None
    if not isinstance(offers, list):
        raise FetchError("recruitee: no offers list in the response")
    out = []
    for j in offers:
        if not isinstance(j, dict) or not j.get("id") or not j.get("title"):
            continue
        if j.get("status") not in (None, "published"):
            continue
        loc = _s(j.get("location")) or _join(j.get("city"), j.get("country"))
        when = _day(j.get("published_at"))
        desc = html_to_text((j.get("description") or "") + "<br>" + (j.get("requirements") or ""))
        out.append(
            Role(
                key=f"recruitee:{company.board.lower()}:{_s(j['id'], 20)}",
                ats="recruitee",
                board=company.board.lower(),
                company=company.name,
                title=_s(j["title"], 200),
                location=loc,
                remote=j.get("remote") is True or _remote(loc),
                department=_s(j.get("department"), 200),
                url=_s(j.get("careers_url"), 500),
                posted_at=when,
                date_kind="published" if when else "",
                description=desc,
                board_company=_s(j.get("company_name"), 120),
            )
        )
    return out


def parse_bamboohr(data, company: Company) -> list[Role]:
    jobs = data.get("result") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise FetchError("bamboohr: no result list in the response")
    out = []
    b = company.board.lower()
    for j in jobs:
        if not isinstance(j, dict) or not j.get("id") or not j.get("jobOpeningName"):
            continue
        jid = _s(j["id"], 20)
        if not jid.isdigit():
            continue
        lc = j.get("location") if isinstance(j.get("location"), dict) else {}
        loc = _join(lc.get("city"), lc.get("state"))
        out.append(
            Role(
                key=f"bamboohr:{b}:{jid}",
                ats="bamboohr",
                board=b,
                company=company.name,
                title=_s(j["jobOpeningName"], 200),
                location=loc,
                remote=bool(j.get("isRemote")) or _remote(loc),
                department=_s(j.get("departmentLabel"), 200),
                url=f"https://{b}.bamboohr.com/careers/{jid}",
            )
        )
    return out


def parse_rippling(data, company: Company) -> list[Role]:
    if not isinstance(data, list):
        raise FetchError("rippling: the response is not a list of jobs")
    out = []
    b = company.board.lower()
    for j in data:
        if not isinstance(j, dict) or not j.get("uuid") or not _s(j.get("name")):
            continue
        wl = j.get("workLocation") if isinstance(j.get("workLocation"), dict) else {}
        dept = j.get("department") if isinstance(j.get("department"), dict) else {}
        loc = _s(wl.get("label"))
        uuid = _s(j["uuid"], 40)
        out.append(
            Role(
                key=f"rippling:{b}:{uuid}",
                ats="rippling",
                board=b,
                company=company.name,
                title=_s(j["name"], 200),
                location=loc,
                remote=_remote(loc),
                department=_s(dept.get("label"), 200),
                url=_s(j.get("url"), 500) or f"https://ats.rippling.com/{b}/jobs/{uuid}",
            )
        )
    return out


PARSERS = {"greenhouse": parse_greenhouse, "lever": parse_lever, "ashby": parse_ashby,
           "workable": parse_workable, "recruitee": parse_recruitee,
           "bamboohr": parse_bamboohr, "rippling": parse_rippling}  # fmt: skip


# -- dates the list endpoints don't give (BambooHR, Rippling) -------------------------------

DETAIL_ATS = ("bamboohr", "rippling")
MAX_DETAILS = 10  # detail GETs per find_roles call
_RIPPLING_UUID = re.compile(r"^[0-9a-f-]{36}$")
_CREATED_ON = re.compile(r'"createdOn"\s*:\s*"(\d{4}-\d{2}-\d{2}T[^"]{0,40})"')


def detail_url(role: Role) -> str | None:
    rid = role.key.rsplit(":", 1)[-1]
    if role.ats == "bamboohr" and rid.isdigit():
        return f"https://{role.board}.bamboohr.com/careers/{rid}/detail"
    if role.ats == "rippling" and _RIPPLING_UUID.match(rid):
        return f"https://ats.rippling.com/{role.board}/jobs/{rid}"
    return None


def _fetch_text(url: str, fetch: Fetch | None) -> str:
    from jobpilot.recruiting.http import guarded_fetch

    status, _, body = (fetch or guarded_fetch)(
        url, "GET", None,
        {"Accept": "application/json, text/html", "User-Agent": "JobPilot/1.0 (job search)"},
    )
    if not 200 <= status < 300:
        raise FetchError(f"HTTP {status}", status=status)
    return body.decode("utf-8", "replace")


def with_detail(role: Role, fetch: Fetch | None = None) -> Role:
    """The role with its posting date (and BambooHR's description) from its public
    detail page; unchanged when the page has none."""
    import json
    from dataclasses import replace

    url = detail_url(role)
    if url is None:
        return role
    text = _fetch_text(url, fetch)
    if role.ats == "bamboohr":
        try:
            job = ((json.loads(text) or {}).get("result") or {}).get("jobOpening") or {}
        except (ValueError, AttributeError):
            return role
        if not isinstance(job, dict):
            return role
        when = _day(job.get("datePosted"))
        return replace(role, posted_at=when or role.posted_at,
                       date_kind="published" if when else role.date_kind,
                       description=html_to_text(job.get("description") or "")
                       or role.description)  # fmt: skip
    # Rippling's job page embeds its data as JSON; the job's own createdOn comes first
    m = _CREATED_ON.search(text)
    when = _iso(m.group(1)) if m else None
    return replace(role, posted_at=when, date_kind="created") if when else role


def enrich_dates(
    roles: list[Role], fetch: Fetch | None = None, *, limit: int = MAX_DETAILS
) -> tuple[list[Role], list[str]]:
    """Read the detail page of up to ``limit`` undated BambooHR / Rippling roles. A failed
    read keeps the role, its date unknown, with a note."""
    out, notes, n = [], [], 0
    for r in roles:
        if r.ats in DETAIL_ATS and not r.posted_at and n < limit:
            n += 1
            try:
                r = with_detail(r, fetch)
            except Exception as e:  # noqa: BLE001 - the role stays, its date unknown
                notes.append(f"{r.company}: couldn't read the date of {r.title!r} ({e})")
        out.append(r)
    return out, notes


def fetch_board(
    company: Company, *, fetch: Fetch | None = None, sleep=None, resolved: str | None = None,
    ats_order: tuple[str, ...] = ATS_CLASSIC,
) -> tuple[str, list[Role]]:
    """(the ATS that answered, its roles). ``auto`` tries the remembered ATS first, then
    each of ``ats_order`` in turn; a 404 means "not on this ATS", anything else is a real
    failure."""
    kw = {"fetch": fetch}
    if sleep is not None:
        kw["sleep"] = sleep
    if company.ats != "auto":
        order = [company.ats]
    else:
        order = ([resolved] if resolved in ATS else []) + [a for a in ats_order if a != resolved]
    errors = []
    best: tuple[str, list[Role]] | None = None
    for ats in order:
        try:
            data = fetch_json(board_url(ats, company.board), **kw)
        except FetchError as e:
            if e.status == 404 and company.ats == "auto":
                errors.append(f"{ats}: not found")
                continue
            if company.ats == "auto" and best is not None:
                break
            raise FetchError(
                f"{ats}:{company.board}: {e}", status=e.status, retryable=e.retryable
            ) from e
        found = PARSERS[ats](data, company)
        if company.ats != "auto" or (resolved == ats and found):
            return ats, found
        # auto, first time: a company can have a stale board on another ATS; take the
        # one with the most open roles (remembered, so later sweeps ask it alone)
        if best is None or len(found) > len(best[1]):
            best = (ats, found)
    if best is not None:
        return best
    raise FetchError(f"{company.board}: no public board found ({'; '.join(errors)})", status=404)
