"""User configuration, stored outside the repo in ``~/.jobpilot/config.toml``."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jobpilot.errors import ConfigError

DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

DEFAULT_CONFIG = """\
# JobPilot configuration. This file lives outside the repo on purpose.
user_name = ""
user_email = ""
timezone = "America/Los_Angeles"
follow_up_after_days = 7
# Other addresses that are you (send-as aliases); used to recognise your own mail.
user_aliases = []
# Client-side Gmail quota budget (Gmail "quota units" per minute, per user). This is
# the maximum; it is halved on rate-limit errors and recovers slowly.
gmail_quota_units_per_minute = 3000
# Cached Gmail messages older than this are pruned.
max_cache_age_days = 90
# Upper bound for a full (non-incremental) sync.
full_sync_max_messages = 2000
# Where the SQLite DB, token.json and credentials.json live. Empty = this directory.
data_dir = ""

# LLM (Phase 2). The API key comes from the ANTHROPIC_API_KEY environment variable.
triage_model = "claude-sonnet-5-5"
agent_model = "claude-opus-5-5"
judge_model = "claude-opus-5-5"  # reserved for Phase 3
triage_effort = "low"
# "api" (default) or "local": the RL-trained 0.5B model on this Mac (RL_TRIAGE_RESULTS.md;
# never auto-applies tracker changes; refused in hosted mode).
triage_backend = "api"
agent_effort = "medium"
# Tracker changes are applied automatically only from a verified sender, with every
# evidence quote found in the email, and at least this confidence; else a suggestion.
auto_apply_confidence = 0.8
# Mail older than this still updates the tracker, but never gets a drafted reply.
action_max_age_days = 10
# Never draft a follow-up when you already have this many unanswered messages to a
# company (your original note + 1 follow-up).
max_unanswered_messages = 2
# Gmail quota units the follow-up check may spend per run; the rest waits for next run.
followup_gmail_budget_units = 1500
# Your last message to a company is older than this with no reply: no follow-up; the
# application is marked "ghosted" instead (a reply revives it).
follow_up_max_age_days = 21
# Phase 7 assistant (the chief of staff you text): model and effort for its chat loop.
assistant_model = "claude-opus-5-5"
assistant_effort = "medium"
# Local mode only: the most the chat's model may spend in one UTC day (dollars). Past it the
# chat says so and stops calling the model until midnight UTC; buttons still work.
chat_daily_usd_cap = 10.0

# Assistant over Telegram (Phase 7). The bot token lives in telegram.toml, never here.
# telegram_owner_chat_id is set by `jobpilot telegram setup` (pairing); leave it alone.
telegram_owner_chat_id = ""
quiet_hours = "22:00-08:00"  # no alerts in this window (local time); "" = never quiet
brief_time = "08:00"  # morning brief, local time
poll_interval_minutes = 15  # how often `jobpilot serve` checks mail
max_alerts_per_hour = 4

# Phase 8 background jobs ("finish the job"). Kinds the assistant may start, e.g.
# ["schedule_meeting"]; empty = none. Threads a waiting job watches are re-checked this often.
job_kinds_enabled = []
watched_poll_seconds = 60
# Phase 2 drafting agent (tracked applications only). Hosted friends run with it off.
agent_drafting_enabled = true

[interview_hours]
start = "09:00"
end = "17:00"
days = ["mon", "tue", "wed", "thu", "fri"]
"""

_KNOWN_KEYS = {
    "user_name",
    "user_email",
    "timezone",
    "follow_up_after_days",
    "data_dir",
    "interview_hours",
    "user_aliases",
    "gmail_quota_units_per_minute",
    "max_cache_age_days",
    "full_sync_max_messages",
    "triage_model",
    "agent_model",
    "judge_model",
    "triage_effort",
    "agent_effort",
    "auto_apply_confidence",
    "action_max_age_days",
    "max_unanswered_messages",
    "followup_gmail_budget_units",
    "follow_up_max_age_days",
    # Phase 7, assistant core (Engineer A)
    "assistant_model",
    "assistant_effort",
    "chat_daily_usd_cap",
    # Phase 7, channel + service (Engineer B)
    "telegram_owner_chat_id",
    "quiet_hours",
    "brief_time",
    "poll_interval_minutes",
    "max_alerts_per_hour",
    # Phase 8, jobs engine + hosted (Engineer J; hosted_mode / daily_usd_cap read by A)
    "hosted_mode",
    "agent_drafting_enabled",
    "daily_usd_cap",
    "job_kinds_enabled",
    "triage_concurrency",
    "triage_backend",
    "watched_poll_seconds",
}
EFFORTS = ("low", "medium", "high", "xhigh", "max")


def jobpilot_home() -> Path:
    """``$JOBPILOT_HOME`` if set (tests use a tmp dir), else ``~/.jobpilot``."""
    return Path(os.environ.get("JOBPILOT_HOME") or "~/.jobpilot").expanduser()


def ensure_private_dir(path: Path, *, dedicated: bool = False) -> Path:
    """Create ``path`` as a 700 directory.

    An existing directory is only chmod-ed when it is ``dedicated`` to JobPilot; a
    user-supplied ``data_dir`` that already exists is left alone. Home and ``/`` are refused.
    """
    path = path.expanduser()
    resolved = path.resolve()
    if resolved in (Path.home().resolve(), Path("/")):
        raise ConfigError(f"Refusing to use {path} as a JobPilot directory; pick a dedicated one")
    if not path.exists():
        path.mkdir(mode=0o700, parents=True)
        path.chmod(0o700)  # mkdir's mode is filtered by umask; enforce it.
    elif not path.is_dir():
        raise ConfigError(f"{path} exists and is not a directory")
    elif dedicated:
        path.chmod(0o700)
    return path


def write_private_file(path: Path, data: str) -> None:
    """Atomically write ``data`` to ``path`` with mode 600 (never briefly world-readable)."""
    # a unique temp name: two writers never share (and clobber) one temp file
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    _sweep_stale_temps(path)


def _sweep_stale_temps(path: Path, max_age_s: float = 86400) -> None:
    """Temp files a killed writer left behind (``.<name>.<pid>.<hex>.tmp``), over a day old."""
    import time

    cutoff = time.time() - max_age_s
    for old in path.parent.glob(f".{path.name}.*.tmp"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass


@dataclass(frozen=True)
class WorkingHours:
    start: time = time(9, 0)
    end: time = time(17, 0)
    days: frozenset[int] = field(default_factory=lambda: frozenset(range(5)))  # 0 = Monday

    def __post_init__(self) -> None:
        if self.start >= self.end:
            raise ConfigError("interview_hours.start must be before interview_hours.end")
        if not self.days or not self.days <= set(range(7)):
            raise ConfigError("interview_hours.days must be a non-empty list of weekdays")


@dataclass(frozen=True)
class Config:
    home: Path
    user_name: str = ""
    user_email: str = ""
    timezone: str = "America/Los_Angeles"
    interview_hours: WorkingHours = field(default_factory=WorkingHours)
    follow_up_after_days: int = 7
    data_dir: Path | None = None
    user_aliases: tuple[str, ...] = ()
    gmail_quota_units_per_minute: int = 3000
    max_cache_age_days: int = 90
    full_sync_max_messages: int = 2000
    triage_model: str = "claude-sonnet-5-5"
    agent_model: str = "claude-opus-5-5"
    judge_model: str = "claude-opus-5-5"
    triage_effort: str = "low"
    agent_effort: str = "medium"
    auto_apply_confidence: float = 0.8
    action_max_age_days: int = 10
    max_unanswered_messages: int = 2
    followup_gmail_budget_units: int = 1500
    follow_up_max_age_days: int = 21
    # Phase 7, assistant core (Engineer A)
    assistant_model: str = "claude-opus-5-5"
    assistant_effort: str = "medium"
    chat_daily_usd_cap: float = 10.0  # local chat model spend per UTC day (hosted: budget.py)
    # Phase 7, channel + service (Engineer B)
    telegram_owner_chat_id: str = ""
    quiet_hours: tuple[time, time] | None = (time(22, 0), time(8, 0))
    brief_time: time = time(8, 0)
    poll_interval_minutes: int = 15
    max_alerts_per_hour: int = 4
    # Phase 8, jobs engine + hosted (Engineer J). Defaults keep local mode as it was:
    # no job kinds, drafting on, and the cap is only enforced by the hosted budget gate.
    hosted_mode: bool = False  # also forced on by JOBPILOT_HOSTED=1
    agent_drafting_enabled: bool = True
    daily_usd_cap: float = 5.0
    job_kinds_enabled: tuple[str, ...] = ()
    watched_poll_seconds: int = 60
    # triage model calls in flight per run (review change 7); writes stay in date order
    triage_concurrency: int = 1
    # "api" (default) | "local" (RL_TRIAGE_RESULTS.md; suggestions only, never hosted)
    triage_backend: str = "api"

    @property
    def digests_path(self) -> Path:
        return self.home / "digests"

    @property
    def cassettes_path(self) -> Path:
        return self.home / "cassettes"

    @property
    def self_addresses(self) -> tuple[str, ...]:
        return tuple(a for a in (self.user_email, *self.user_aliases) if a)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def data_path(self) -> Path:
        return self.data_dir or self.home

    @property
    def config_path(self) -> Path:
        return self.home / "config.toml"

    @property
    def credentials_path(self) -> Path:
        return self.data_path / "credentials.json"

    @property
    def token_path(self) -> Path:
        return self.data_path / "token.json"

    @property
    def db_path(self) -> Path:
        return self.data_path / "jobpilot.db"


def _parse_time(value: object, key: str) -> time:
    try:
        return time.fromisoformat(str(value))
    except ValueError as e:
        raise ConfigError(f"{key} must look like 09:00, got {value!r}") from e


def _parse_hours(raw: object) -> WorkingHours:
    if raw is None:
        return WorkingHours()
    if not isinstance(raw, dict):
        raise ConfigError("[interview_hours] must be a table")
    days_raw = raw.get("days", list(DAY_NAMES[:5]))
    try:
        days = frozenset(DAY_NAMES.index(str(d).lower()[:3]) for d in days_raw)
    except ValueError as e:
        raise ConfigError(f"interview_hours.days has an unknown day: {days_raw!r}") from e
    return WorkingHours(
        start=_parse_time(raw.get("start", "09:00"), "interview_hours.start"),
        end=_parse_time(raw.get("end", "17:00"), "interview_hours.end"),
        days=days,
    )


def _parse_quiet_hours(value: object) -> tuple[time, time] | None:
    """``"22:00-08:00"`` (may wrap past midnight); ``""`` or ``"off"`` = never quiet."""
    text = str(value or "").strip().lower()
    if text in ("", "off", "none"):
        return None
    start, sep, end = text.partition("-")
    if not sep:
        raise ConfigError(f'quiet_hours must look like "22:00-08:00", got {value!r}')
    lo, hi = _parse_time(start.strip(), "quiet_hours"), _parse_time(end.strip(), "quiet_hours")
    if lo == hi:
        raise ConfigError("quiet_hours start and end must differ")
    return lo, hi


def _parse_chat_id(value: object) -> str:
    text = str(value if value is not None else "").strip()
    if text and not re.fullmatch(r"-?\d{1,20}", text):
        raise ConfigError("telegram_owner_chat_id must be a number (set it with: "
                          "jobpilot telegram setup)")  # fmt: skip
    return text


def load_config(home: Path | None = None) -> Config:
    """Load config, creating the private home dir and a default file on first run."""
    home = ensure_private_dir(home or jobpilot_home(), dedicated=True)
    path = home / "config.toml"
    if not path.exists():
        write_private_file(path, DEFAULT_CONFIG)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"Cannot read {path}: {e}") from e

    unknown = set(raw) - _KNOWN_KEYS
    if unknown:
        raise ConfigError(f"Unknown keys in {path}: {', '.join(sorted(unknown))}")

    tz_name = str(raw.get("timezone", "America/Los_Angeles"))
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ConfigError(f"Unknown timezone {tz_name!r} in {path}") from e

    days = raw.get("follow_up_after_days", 7)
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        raise ConfigError("follow_up_after_days must be a positive integer")

    aliases = raw.get("user_aliases", [])
    if not isinstance(aliases, list) or not all(isinstance(a, str) and "@" in a for a in aliases):
        raise ConfigError("user_aliases must be a list of email addresses")
    quota = raw.get("gmail_quota_units_per_minute", 3000)
    if not isinstance(quota, int) or isinstance(quota, bool) or not 10 <= quota <= 15000:
        raise ConfigError("gmail_quota_units_per_minute must be an integer from 10 to 15000")

    def _int(key: str, default: int, lo: int, hi: int) -> int:
        v = raw.get(key, default)
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            raise ConfigError(f"{key} must be an integer from {lo} to {hi}")
        return v

    cache_days = _int("max_cache_age_days", 90, 1, 3650)
    full_max = _int("full_sync_max_messages", 2000, 10, 100_000)

    def _model(key: str, default: str) -> str:
        v = raw.get(key, default)
        if not isinstance(v, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.\-]{2,63}", v):
            raise ConfigError(f"{key} must be a model id like {default!r}")
        return v

    def _effort(key: str, default: str) -> str:
        v = raw.get(key, default)
        if v not in EFFORTS:
            raise ConfigError(f"{key} must be one of {', '.join(EFFORTS)}")
        return v

    threshold = raw.get("auto_apply_confidence", 0.8)
    if isinstance(threshold, bool) or not isinstance(threshold, int | float):
        raise ConfigError("auto_apply_confidence must be a number from 0.5 to 1.0")
    if not 0.5 <= float(threshold) <= 1.0:
        raise ConfigError("auto_apply_confidence must be a number from 0.5 to 1.0")

    def _bool(key: str, default: bool) -> bool:
        v = raw.get(key, default)
        if not isinstance(v, bool):
            raise ConfigError(f"{key} must be true or false")
        return v

    hosted = _bool("hosted_mode", False) or os.environ.get("JOBPILOT_HOSTED") == "1"
    triage_backend = raw.get("triage_backend", "api")
    if triage_backend not in ("api", "local"):
        raise ConfigError('triage_backend must be "api" or "local"')
    if triage_backend == "local" and hosted:
        raise ConfigError('triage_backend = "local" runs on your own Mac only, not hosted')
    cap = raw.get("daily_usd_cap", 5.0)
    if isinstance(cap, bool) or not isinstance(cap, int | float) or not 0 < cap <= 1000:
        raise ConfigError("daily_usd_cap must be a number of dollars from 0 to 1000")
    chat_cap = raw.get("chat_daily_usd_cap", 10.0)
    if isinstance(chat_cap, bool) or not isinstance(chat_cap, int | float) \
            or not 0 < chat_cap <= 1000:  # fmt: skip
        raise ConfigError("chat_daily_usd_cap must be a number of dollars from 0 to 1000")

    kinds = raw.get("job_kinds_enabled", [])
    if not isinstance(kinds, list):
        raise ConfigError("job_kinds_enabled must be a list of job kinds")
    if kinds:  # lazy and only when used: the assistant package is slow to import
        from jobpilot.assistant.jobs import JOB_KINDS
        from jobpilot.relationships.engine import REL_KINDS

        # recruit: the role-finder sweep (jobpilot.recruiting); REL_KINDS: jobpilot.relationships
        allowed = (*JOB_KINDS, *REL_KINDS, "recruit")
        if not all(k in allowed for k in kinds):
            raise ConfigError(f"job_kinds_enabled must be drawn from {', '.join(allowed)}")

    data_dir_raw = str(raw.get("data_dir", "") or "")
    data_dir = ensure_private_dir(Path(data_dir_raw).expanduser()) if data_dir_raw else None

    return Config(
        home=home,
        user_name=str(raw.get("user_name", "")),
        user_email=str(raw.get("user_email", "")).strip().lower(),
        timezone=tz_name,
        interview_hours=_parse_hours(raw.get("interview_hours")),
        follow_up_after_days=days,
        data_dir=data_dir,
        user_aliases=tuple(a.strip().lower() for a in aliases),
        gmail_quota_units_per_minute=quota,
        max_cache_age_days=cache_days,
        full_sync_max_messages=full_max,
        triage_model=_model("triage_model", "claude-sonnet-5-5"),
        agent_model=_model("agent_model", "claude-opus-5-5"),
        judge_model=_model("judge_model", "claude-opus-5-5"),
        triage_effort=_effort("triage_effort", "low"),
        agent_effort=_effort("agent_effort", "medium"),
        auto_apply_confidence=float(threshold),
        action_max_age_days=_int("action_max_age_days", 10, 1, 365),
        max_unanswered_messages=_int("max_unanswered_messages", 2, 1, 10),
        followup_gmail_budget_units=_int("followup_gmail_budget_units", 1500, 0, 1_000_000),
        follow_up_max_age_days=_int("follow_up_max_age_days", 21, 2, 3650),
        assistant_model=_model("assistant_model", "claude-opus-5-5"),
        assistant_effort=_effort("assistant_effort", "medium"),
        telegram_owner_chat_id=_parse_chat_id(raw.get("telegram_owner_chat_id", "")),
        quiet_hours=_parse_quiet_hours(raw.get("quiet_hours", "22:00-08:00")),
        brief_time=_parse_time(raw.get("brief_time", "08:00"), "brief_time"),
        poll_interval_minutes=_int("poll_interval_minutes", 15, 1, 1440),
        max_alerts_per_hour=_int("max_alerts_per_hour", 4, 1, 60),
        hosted_mode=hosted,
        # hosted friends run without the Phase 2 drafting agent unless their config says so
        agent_drafting_enabled=_bool("agent_drafting_enabled", not hosted),
        daily_usd_cap=float(cap),
        chat_daily_usd_cap=float(chat_cap),
        job_kinds_enabled=tuple(dict.fromkeys(kinds)),
        watched_poll_seconds=_int("watched_poll_seconds", 60, 15, 3600),
        # hosted: 4 (the first brief's 40 messages in time); local: one at a time
        triage_concurrency=_int("triage_concurrency", 4 if hosted else 1, 1, 8),
        triage_backend=triage_backend,
    )
