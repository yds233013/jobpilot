"""Tap-to-open LinkedIn search links, built here and only ever shown to the user.

JobPilot never reads LinkedIn (web.py and send_guard refuse linkedin.com): these are plain
keyword-search URLs the user taps and opens in their own LinkedIn app or browser, signed in
as themselves. Nothing here fetches anything; :func:`build` is pure string work.

- "Berkeley alumni at Ramp": the school's own alumni page filtered by the company when we
  know the school's LinkedIn page name (a short curated list), else a people search with
  the school and company as keywords. Only when the user's saved profile names a school.
- "Recruiters and hiring managers at Ramp": a people search.
- "Ramp jobs on LinkedIn": a jobs keyword search (role + company; no invented company ids).

Search links never belong in an outgoing draft (outreach.py flags them): they open
LinkedIn search for the user, they mean nothing to the person receiving the email."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, urlencode

BASE = "https://www.linkedin.com"
# LinkedIn school page names we are sure of (keyed like people.SCHOOL_ALIASES); any other
# school gets a keyword people search instead of a guessed page
SCHOOL_PAGES = {
    "berkeley": "uc-berkeley",
    "stanford": "stanford-university",
    "mit": "mit",
    "cmu": "carnegie-mellon-university",
    "ucla": "ucla",
    "harvard": "harvard-university",
    "gatech": "georgia-institute-of-technology",
}
# a LinkedIn search URL (people / school alumni / jobs), as opposed to a profile link
SEARCH_LINK = re.compile(
    r"(?i)(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/"
    r"(?:search/results/|jobs/search|school/[^/\s]+/people)")
PROFILE_URL = re.compile(r"(?i)\bhttps?://(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_%-]{2,100}/?")
FOR_MODEL = ("Tap-to-open LinkedIn searches, listed below your reply for the user to open "
             "themselves (JobPilot never opens LinkedIn). Don't repeat the URLs, and never put "
             "them in an email or LinkedIn note.")  # fmt: skip


@dataclass(frozen=True)
class Link:
    label: str  # "Berkeley alumni at Ramp"
    url: str


def _q(**params: str) -> str:
    return urlencode(params, quote_via=quote)


def _core_title(title: str) -> str:
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title or "")
    t = re.split(r"\s[-–—|,]\s|,", t)[0]
    return " ".join(t.split())[:80]


def school_of(rp, home=None) -> str:
    """The user's school: the first saved [recruiting] school, else the structured
    profile's (the resume they saved). "" when neither names one."""
    for s in getattr(rp, "schools", ()) or ():
        if str(s).strip():
            return str(s).strip()
    if home is not None:
        try:
            from jobpilot.recruiting import structured

            return structured.load(home).school().strip()
        except Exception:  # noqa: BLE001 - an unreadable profile: no school, no alumni link
            return ""
    return ""


def _school_key(school: str) -> tuple[str, str]:
    """(display name, curated key or "")."""
    from jobpilot.recruiting.people import SCHOOL_ALIASES, _school_entry

    display, strong, _ = _school_entry(school)
    for key, entry in SCHOOL_ALIASES.items():
        if entry[1] == strong:
            return display, key
    return display, ""


def build(company: str, role_title: str = "", school: str = "") -> list[Link]:
    company = " ".join((company or "").split())[:80]
    if not company:
        return []
    out = []
    if school:
        display, key = _school_key(school)
        page = SCHOOL_PAGES.get(key)
        url = (f"{BASE}/school/{page}/people/?{_q(keywords=company)}" if page else
               f"{BASE}/search/results/people/?{_q(keywords=f'{school} {company}')}")
        out.append(Link(f"{display} alumni at {company}", url))
    out.append(Link(f"Recruiters and hiring managers at {company}",
                    f"{BASE}/search/results/people/?"
                    + _q(keywords=f'recruiter OR "hiring manager" {company}')))
    core = _core_title(role_title)
    out.append(Link(f"{company} jobs on LinkedIn" + (f": {core}" if core else ""),
                    f"{BASE}/jobs/search/?{_q(keywords=f'{core} {company}'.strip())}"))
    return out


def for_role(role, rp, home=None) -> list[Link]:
    return build(role.company, role.title, school_of(rp, home))


def render(links: list[Link]) -> str:
    if not links:
        return ""
    lines = [f"Open on LinkedIn: {x.label}\n{x.url}" for x in links]
    return "\n".join(lines) + "\n(You open these in your own LinkedIn; JobPilot never does.)"


def tool_field(links: list[Link]) -> dict:
    if not links:
        return {}
    return {"open_on_linkedin": [x.label for x in links], "open_on_linkedin_note": FOR_MODEL}
