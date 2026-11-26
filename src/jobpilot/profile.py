"""The user's profile: facts and standing decisions the drafting agent may use.

Lives in ``~/.jobpilot/profile.toml`` (``$JOBPILOT_HOME``), outside the repo, mode 600.
On first use a file with commented-out defaults is written; the user edits it. Anything
left commented out is UNKNOWN, and the agent must ask (``ask_user``) instead of guessing.

Profile values count as known facts for the deterministic draft checks (links, amounts)
and for the eval's invented-facts grader, exactly like text that appears in the thread.
"""

from __future__ import annotations

import json
import re
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from jobpilot.config import ensure_private_dir, jobpilot_home, write_private_file
from jobpilot.errors import ConfigError

DEFAULT_SALARY_APPROACH = "prefer to discuss later / defer politely"
PROFILE_FILE = "profile.toml"

DEFAULT_PROFILE = """\
# JobPilot profile: facts and standing decisions the drafting assistant may use in
# drafts. Anything left commented out is unknown: the assistant asks you
# (`jobpilot questions`) instead of guessing. This file stays on your machine.

# Your work authorization, in your own words, e.g. "US citizen" or "F-1 OPT, STEM extension".
# work_authorization = ""

# Do you need visa sponsorship now or in the future? true / false
# needs_sponsorship = false

# Earliest start date: "2026-01-05" or words like "two weeks after an offer".
# earliest_start_date = ""

# Where you'd work, e.g. ["San Francisco Bay Area", "New York"].
# location_preferences = []

# "remote", "hybrid", "onsite" or your own words.
# remote_preference = ""

# How to answer salary questions. The default defers politely; write a range only if
# you want it in drafts.
salary_approach = "prefer to discuss later / defer politely"

# Things you have decided once and for all, one sentence each, e.g.
# ["OK with pair programming instead of a whiteboard interview"].
# `jobpilot answer <id> "..." --remember` appends here.
standing_preferences = []

[links]
# portfolio = "https://..."
# github = "https://github.com/..."
# linkedin = "https://www.linkedin.com/in/..."
"""

_TOP_KEYS = {
    "work_authorization",
    "needs_sponsorship",
    "earliest_start_date",
    "location_preferences",
    "remote_preference",
    "salary_approach",
    "standing_preferences",
    "links",
    "recruiting",  # validated by jobpilot.recruiting.config (role finder, outreach)
}
_LINK_KEYS = {"portfolio", "github", "linkedin"}


@dataclass(frozen=True)
class Profile:
    work_authorization: str = ""
    needs_sponsorship: bool | None = None
    earliest_start_date: str = ""
    location_preferences: tuple[str, ...] = ()
    remote_preference: str = ""
    salary_approach: str = DEFAULT_SALARY_APPROACH
    links: dict[str, str] = field(default_factory=dict)
    standing_preferences: tuple[str, ...] = ()
    # [recruiting]: target roles, companies, seniority... (jobpilot.recruiting.config)
    recruiting: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict | None, *, where: str = "profile") -> Profile:
        """Validate and build (also used for eval scenarios' ``profile:`` blocks)."""
        raw = dict(raw or {})
        if unknown := set(raw) - _TOP_KEYS:
            raise ConfigError(f"Unknown keys in {where}: {', '.join(sorted(unknown))}")

        def text(key: str, default: str = "") -> str:
            v = raw.get(key, default)
            if isinstance(v, date):  # TOML dates are fine for earliest_start_date
                v = v.isoformat()
            if not isinstance(v, str):
                raise ConfigError(f"{where}: {key} must be a string")
            return " ".join(v.split())[:300]

        def strings(key: str) -> tuple[str, ...]:
            v = raw.get(key, [])
            if not isinstance(v, list) or not all(isinstance(s, str) for s in v):
                raise ConfigError(f"{where}: {key} must be a list of strings")
            return tuple(" ".join(s.split())[:300] for s in v if s.strip())

        sponsorship = raw.get("needs_sponsorship")
        if sponsorship is not None and not isinstance(sponsorship, bool):
            raise ConfigError(f"{where}: needs_sponsorship must be true or false")
        links = raw.get("links", {})
        if not isinstance(links, dict):
            raise ConfigError(f"{where}: [links] must be a table")
        if unknown := set(links) - _LINK_KEYS:
            raise ConfigError(f"{where}: unknown links {', '.join(sorted(unknown))}")
        for k, v in links.items():
            if not isinstance(v, str) or (v.strip() and not v.strip().startswith("https://")):
                raise ConfigError(f"{where}: links.{k} must be an https:// URL")
        recruiting = raw.get("recruiting", {})
        if not isinstance(recruiting, dict):
            raise ConfigError(f"{where}: [recruiting] must be a table")
        return cls(
            recruiting=recruiting,
            work_authorization=text("work_authorization"),
            needs_sponsorship=sponsorship,
            earliest_start_date=text("earliest_start_date"),
            location_preferences=strings("location_preferences"),
            remote_preference=text("remote_preference"),
            salary_approach=text("salary_approach", DEFAULT_SALARY_APPROACH)
            or DEFAULT_SALARY_APPROACH,
            links={k: v.strip() for k, v in sorted(links.items()) if v.strip()},
            standing_preferences=strings("standing_preferences"),
        )

    def as_tool_output(self) -> dict:
        """What ``get_profile`` returns: every field, unknown ones marked as such."""
        unknown = "(unknown: ask the user)"
        return {
            "work_authorization": self.work_authorization or unknown,
            "needs_sponsorship": unknown
            if self.needs_sponsorship is None
            else self.needs_sponsorship,
            "earliest_start_date": self.earliest_start_date or unknown,
            "location_preferences": list(self.location_preferences) or unknown,
            "remote_preference": self.remote_preference or unknown,
            "salary_approach": self.salary_approach,
            "links": {k: self.links.get(k) or unknown for k in sorted(_LINK_KEYS)},
            "standing_preferences": list(self.standing_preferences),
        }

    def known_facts(self) -> str:
        """Profile values as plain text: a draft may contain them verbatim (links,
        amounts, names), like text from the thread."""
        parts = [
            self.work_authorization,
            self.earliest_start_date,
            *self.location_preferences,
            self.remote_preference,
            self.salary_approach,
            *self.links.values(),
            *self.standing_preferences,
        ]
        if self.needs_sponsorship is not None:
            parts.append(
                "needs visa sponsorship" if self.needs_sponsorship else "no visa sponsorship"
            )
        return "\n".join(p for p in parts if p)


def profile_path(home: Path | None = None) -> Path:
    return (home or jobpilot_home()) / PROFILE_FILE


def load_profile(home: Path | None = None) -> Profile:
    """Load the profile, writing the commented default file on first use."""
    home = ensure_private_dir(home or jobpilot_home(), dedicated=True)
    path = home / PROFILE_FILE
    if not path.exists():
        write_private_file(path, DEFAULT_PROFILE)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"Cannot read {path}: {e}") from e
    return Profile.from_dict(raw, where=str(path))


def _toml_string(s: str) -> str:
    # A JSON string without \u surrogate escapes is a valid TOML basic string.
    return json.dumps(" ".join(s.split()), ensure_ascii=False)


def _array_span(text: str, start: int) -> int:
    """Index just past the ``]`` that closes the array opening at ``text[start]``."""
    depth, i, quote = 0, start, None
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "#":
            i = text.find("\n", i)
            if i < 0:
                break
            continue
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ConfigError("profile.toml: standing_preferences is not a closed array")


@contextmanager
def profile_lock(home: Path | None = None):
    """An exclusive lock around a read-edit-write of profile.toml (the chat's saves and
    ``--remember`` can run at once; without it one of two writes would be lost)."""
    import fcntl
    import os

    home = ensure_private_dir(home or jobpilot_home(), dedicated=True)
    fd = os.open(home / ".profile.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def append_standing_preference(text: str, home: Path | None = None) -> Profile:
    """Add one sentence to ``standing_preferences`` (comments elsewhere are kept).
    Returns the reloaded profile. A preference already present is not added twice."""
    pref = " ".join(text.split())[:300]
    if not pref:
        raise ConfigError("the preference is empty")
    with profile_lock(home):
        return _append_standing_preference(pref, home)


def _append_standing_preference(pref: str, home: Path | None) -> Profile:
    current = load_profile(home)
    path = profile_path(home)
    if pref in current.standing_preferences:
        return current
    prefs = [*current.standing_preferences, pref]
    rendered = (
        "standing_preferences = [\n" + "".join(f"    {_toml_string(p)},\n" for p in prefs) + "]"
    )
    src = path.read_text(encoding="utf-8")
    m = re.search(r"(?m)^standing_preferences\s*=\s*", src)
    if m:
        end = _array_span(src, m.end())
        src = src[: m.start()] + rendered + src[end:]
    else:  # top-level keys must come before the first [table]
        table = re.search(r"(?m)^\[", src)
        at = table.start() if table else len(src)
        src = src[:at] + rendered + "\n\n" + src[at:]
    tomllib.loads(src)  # never write a file we could not read back
    write_private_file(path, src)
    return load_profile(home)
