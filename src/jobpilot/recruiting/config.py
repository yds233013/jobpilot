"""The ``[recruiting]`` table of profile.toml.

Example::

    [recruiting]
    target_roles = ["Machine Learning Engineer", "Software Engineer"]
    seniority = ["new grad", "junior"]          # intern | new grad | junior | mid | senior | staff
    locations = ["San Francisco", "New York", "Remote"]   # default: location_preferences
    schools = ["UC Berkeley"]                   # alumni search
    exclude_keywords = ["clearance"]
    # what outreach may say about you (only these, your profile and your answers)
    background = ["MS in Data Science at UC Berkeley", "built a Gmail triage agent"]
    companies = ["greenhouse:anthropic", "lever:plaid", "ashby:openai"]
    # or tables: { name = "Ramp", ats = "ashby", board = "ramp", domain = "ramp.com" }
    max_roles_per_sweep = 3
    max_people_per_role = 2
    sweep_hour = 9                              # local time of the daily background sweep
    max_usd_per_sweep = 1.0                     # model + web-search spend cap per sweep
    web_research = true         # web tool, more boards, LinkedIn leads (false: 3 boards only)
    state_note = false          # experimental: a tracker summary in the chat's per-turn note
    voice_source = "default"    # default | profile | sent_mail (opt-in) | a name registered in code
    voice_notes = ["short sentences", "signs off with just 'Yash'"]

Unknown keys are ignored with a warning (a newer JobPilot may add some). What the chat's
"learn about you" saves that older versions don't know (``company_wants``) goes to
``recruiting_extra.toml`` next to profile.toml, never into [recruiting].
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from jobpilot.errors import ConfigError

log = logging.getLogger(__name__)

ATS_CLASSIC = ("greenhouse", "lever", "ashby")
# public, unauthenticated, GET-only job APIs (robots.txt checked 2026-11-04). Not here:
# SmartRecruiters (api.smartrecruiters.com robots.txt disallows every path for all agents
# but LinkedInBot), Wellfound (login + bot wall), YC Work at a Startup (jobs need a login)
ATS = (*ATS_CLASSIC, "workable", "recruitee", "bamboohr", "rippling")
SENIORITY_LEVELS = (
    "intern",
    "new grad",
    "junior",
    "mid",
    "senior",
    "staff",
    "principal",
    "manager",
    "director",
)
_BOARD_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_DOMAIN_RE = re.compile(r"^(?=.{3,120}$)[a-z0-9-]+(\.[a-z0-9-]+)+$")
_KEYS = {
    "target_roles",
    "seniority",
    "locations",
    "schools",
    "exclude_keywords",
    "background",
    "companies",
    "max_roles_per_sweep",
    "max_people_per_role",
    "sweep_hour",
    "voice_source",
    "voice_notes",
    "company_wants",
    "min_score",
    "writer_model",
    "search_model",
    "max_usd_per_sweep",
    "web_research",
    "state_note",
}


@dataclass(frozen=True)
class Company:
    name: str
    ats: str  # greenhouse | lever | ashby | auto (try each, remember the one that answers)
    board: str
    domain: str = ""

    @property
    def key(self) -> str:
        return f"{self.ats}:{self.board.lower()}"


@dataclass(frozen=True)
class RecruitingProfile:
    target_roles: tuple[str, ...] = ()
    seniority: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()
    schools: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()
    background: tuple[str, ...] = ()
    companies: tuple[Company, ...] = ()
    max_roles_per_sweep: int = 3
    max_people_per_role: int = 2
    sweep_hour: int = 9
    voice_source: str = "default"
    voice_notes: tuple[str, ...] = ()
    company_wants: tuple[str, ...] = ()  # what the user wants in a company, their words
    ignored_keys: tuple[str, ...] = ()  # unknown [recruiting] keys (typos?), told once
    min_score: int = 40
    writer_model: str = "claude-opus-5-5"
    search_model: str = "claude-sonnet-5-5"
    max_usd_per_sweep: float = 1.0  # model + web-search spend of one background sweep
    # the web tools: the web_research chat tool, more job boards (Workable, Recruitee,
    # BambooHR, Rippling, JSON-LD career pages), LinkedIn search results as leads and the
    # date source on every role. false: the original Greenhouse/Lever/Ashby search only
    web_research: bool = True
    # experimental, default off: the chat model gets a tracker/jobs summary every turn
    # (recruiting/state_note.py; measured by `jobpilot eval horizon --arm plan_note`)
    state_note: bool = False
    user_name: str = ""
    links: dict = field(default_factory=dict)
    known_facts: str = ""  # the profile's own facts (links, authorization...), verbatim
    # set per chat request (never read from profile.toml): what the user TYPED about
    # themselves in this conversation (not saved yet: grounding for drafts and fit checks
    # only, never written anywhere), the structured profile's saved lines (onboarding /
    # resume / LinkedIn import), and what they asked drafts to leave out ("don't mention
    # the internship")
    told: tuple[str, ...] = ()
    saved_lines: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()

    @property
    def first_name(self) -> str:
        return (self.user_name.split() or [""])[0]


def _strings(raw: dict, key: str, limit: int = 40) -> tuple[str, ...]:
    v = raw.get(key, [])
    if not isinstance(v, list) or not all(isinstance(s, str) for s in v):
        raise ConfigError(f"[recruiting] {key} must be a list of strings")
    return tuple(" ".join(s.split())[:300] for s in v if s.strip())[:limit]


def _int(raw: dict, key: str, default: int, lo: int, hi: int) -> int:
    v = raw.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ConfigError(f"[recruiting] {key} must be a whole number from {lo} to {hi}")
    return v


def parse_company(item) -> Company:
    """``"greenhouse:anthropic"``, ``"anthropic"`` (ats auto) or a table."""
    if isinstance(item, str):
        ats, _, board = item.strip().rpartition(":")
        ats = ats.lower() or "auto"
        name = board
        domain = ""
    elif isinstance(item, dict):
        if unknown := set(item) - {"name", "ats", "board", "domain"}:
            raise ConfigError(f"[recruiting] companies: unknown keys {sorted(unknown)}")
        board = str(item.get("board") or item.get("name") or "").strip()
        name = str(item.get("name") or board).strip()
        ats = str(item.get("ats") or "auto").lower()
        domain = str(item.get("domain") or "").strip().lower()
    else:
        raise ConfigError("[recruiting] companies: each entry is a string or a table")
    if ats not in (*ATS, "auto"):
        raise ConfigError(f"[recruiting] companies: unknown ATS {ats!r} (use {', '.join(ATS)})")
    if not _BOARD_RE.match(board):
        raise ConfigError(f"[recruiting] companies: bad board name {board!r}")
    if domain and not _DOMAIN_RE.match(domain):
        raise ConfigError(f"[recruiting] companies: bad domain {domain!r}")
    return Company(name=name[:80] or board, ats=ats, board=board, domain=domain)


def from_profile(profile, cfg=None) -> RecruitingProfile:
    """Validate ``profile.recruiting``; defaults come from the rest of the profile."""
    raw = dict(getattr(profile, "recruiting", {}) or {})
    ignored: tuple[str, ...] = ()
    if unknown := set(raw) - _KEYS:
        # a newer JobPilot may add keys: an older reader warns and keeps working
        log.warning("ignoring unknown keys in [recruiting]: %s", ", ".join(sorted(unknown)))
        raw = {k: v for k, v in raw.items() if k in _KEYS}
        ignored = tuple(sorted(str(k) for k in unknown))
    seniority = tuple(s.lower() for s in _strings(raw, "seniority"))
    if bad := [s for s in seniority if s not in SENIORITY_LEVELS]:
        raise ConfigError(f"[recruiting] seniority: unknown {bad}; use {SENIORITY_LEVELS}")
    companies = raw.get("companies", [])
    if not isinstance(companies, list):
        raise ConfigError("[recruiting] companies must be a list")
    parsed = tuple(parse_company(c) for c in companies[:200])
    vs = raw.get("voice_source", "default")
    if not isinstance(vs, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,40}", vs.strip()):
        raise ConfigError(
            "[recruiting] voice_source must be a name: default, profile, "
            "sent_mail or a voice source registered in code (no import paths)"
        )
    if getattr(cfg, "hosted_mode", False) and vs.strip() not in ("default", "profile", "sent_mail"):
        raise ConfigError("[recruiting] voice_source: hosted mode only allows the built-ins")
    for key in ("writer_model", "search_model"):
        if key in raw and not (isinstance(raw[key], str) and raw[key].startswith("claude-")):
            raise ConfigError(f"[recruiting] {key} must be a claude-* model id")
    cap = raw.get("max_usd_per_sweep", 1.0)
    if isinstance(cap, bool) or not isinstance(cap, int | float) or not 0 < cap <= 20:
        raise ConfigError("[recruiting] max_usd_per_sweep must be a number from 0 to 20")
    web = raw.get("web_research", True)
    if not isinstance(web, bool):
        raise ConfigError("[recruiting] web_research must be true or false")
    note = raw.get("state_note", False)
    if not isinstance(note, bool):
        raise ConfigError("[recruiting] state_note must be true or false")
    return RecruitingProfile(
        web_research=web,
        state_note=note,
        ignored_keys=ignored,
        max_usd_per_sweep=float(cap),
        target_roles=_strings(raw, "target_roles"),
        seniority=seniority,
        locations=_strings(raw, "locations") or tuple(getattr(profile, "location_preferences", ())),
        schools=_strings(raw, "schools", 5),
        exclude_keywords=tuple(s.lower() for s in _strings(raw, "exclude_keywords")),
        background=_strings(raw, "background"),
        companies=parsed,
        max_roles_per_sweep=_int(raw, "max_roles_per_sweep", 3, 1, 10),
        max_people_per_role=_int(raw, "max_people_per_role", 2, 1, 6),
        sweep_hour=_int(raw, "sweep_hour", 9, 0, 23),
        voice_source=vs.strip(),
        voice_notes=_strings(raw, "voice_notes", 12),
        company_wants=_strings(raw, "company_wants"),
        min_score=_int(raw, "min_score", 40, 0, 100),
        writer_model=raw.get("writer_model", "claude-opus-5-5"),
        search_model=raw.get("search_model", "claude-sonnet-5-5"),
        user_name=str(getattr(cfg, "user_name", "") or ""),
        links=dict(getattr(profile, "links", {}) or {}),
        known_facts=profile.known_facts() if hasattr(profile, "known_facts") else "",
    )


# Settings newer than what older JobPilot versions accept in [recruiting] live in their
# own file, so an older bot reading the same home never sees an unknown key (it rejected
# them before 2026-11-03). Today: company_wants, written by the chat's "learn about you".
EXTRA_FILE = "recruiting_extra.toml"
EXTRA_KEYS = ("company_wants",)


def load_extra(home) -> dict:
    """The extra file's keys (missing or unreadable: {})."""
    import tomllib
    from pathlib import Path

    path = Path(home) / EXTRA_FILE
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        log.warning("ignoring %s: %s", path, e)
        return {}
    return {k: raw[k] for k in EXTRA_KEYS if k in raw}


def load(cfg) -> RecruitingProfile:
    from dataclasses import replace

    from jobpilot.profile import load_profile

    rp = from_profile(load_profile(cfg.home), cfg)
    extra = load_extra(cfg.home)
    if "company_wants" in extra:
        try:
            rp = replace(rp, company_wants=_strings(extra, "company_wants"))
        except ConfigError as e:
            log.warning("%s: %s", EXTRA_FILE, e)
    return rp
