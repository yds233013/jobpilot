"""Who the forms are filled for: the applicant's standard facts.

Read from ``~/.jobpilot/apply.toml`` ($JOBPILOT_HOME) when it exists; gaps fall back to
``config.toml`` (``user_name``, ``user_email``) and ``profile.toml`` (``[links]``). This
module never writes anything: ``jobpilot apply profile`` prints a template to copy.
"""

from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from jobpilot.errors import ConfigError

APPLY_FILE = "apply.toml"

TEMPLATE = """\
# JobPilot auto-fill: the facts typed into application forms. Save as ~/.jobpilot/apply.toml
# (chmod 600). Anything left empty is skipped and reported as "not filled".
first_name = ""
last_name = ""
email = ""            # empty: user_email from config.toml
phone = ""            # e.g. "+1 415 555 0100"
location = ""         # e.g. "Berkeley, CA"
school = ""           # e.g. "University of California, Berkeley"
current_company = ""
resume_path = ""      # absolute path to a PDF, e.g. "/Users/you/Documents/resume.pdf"

[links]               # empty: [links] from profile.toml
linkedin = ""
github = ""
portfolio = ""
website = ""
"""

_TOP = {"first_name", "last_name", "email", "phone", "location", "school", "current_company",
        "resume_path", "links"}  # fmt: skip
_LINKS = {"linkedin", "github", "portfolio", "website"}


@dataclass(frozen=True)
class Applicant:
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    school: str = ""
    current_company: str = ""
    resume_path: str = ""
    links: dict[str, str] = field(default_factory=dict)

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name, self.last_name) if p)

    def value_for(self, key: str) -> str:
        """The text for a canonical field key ("" = unknown)."""
        if key == "full_name":
            return self.full_name
        if key in _LINKS:
            if key == "website":  # "Website" with no website: the portfolio is the next best
                return self.links.get("website") or self.links.get("portfolio", "")
            return self.links.get(key, "")
        if key == "resume":
            return self.resume_path
        return str(getattr(self, key, "") or "")

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def dummy(cls, resume_path: str = "") -> Applicant:
        """Obvious test values: for fixtures and the live smoke test (no personal data)."""
        return cls(
            first_name="Test", last_name="User", email="test@example.com",
            phone="+1 555 010 0000", location="Springfield, USA",
            school="Example State University", current_company="Example Corp",
            resume_path=resume_path,
            links={"linkedin": "https://www.linkedin.com/in/test-user-example",
                   "github": "https://github.com/test-user-example",
                   "portfolio": "https://example.com/portfolio",
                   "website": "https://example.com"},
        )  # fmt: skip

    @classmethod
    def from_dict(cls, raw: dict, *, where: str = APPLY_FILE) -> Applicant:
        if unknown := set(raw) - _TOP:
            raise ConfigError(f"Unknown keys in {where}: {', '.join(sorted(unknown))}")
        links = raw.get("links") or {}
        if not isinstance(links, dict) or (bad := set(links) - _LINKS):
            raise ConfigError(f"{where}: [links] may only have {', '.join(sorted(_LINKS))}"
                              + (f" (not {', '.join(sorted(bad))})" if links else ""))  # fmt: skip
        vals = {}
        for k in _TOP - {"links"}:
            v = raw.get(k, "")
            if not isinstance(v, str):
                raise ConfigError(f"{where}: {k} must be a string")
            vals[k] = " ".join(v.split())[:300]
        for k, v in links.items():
            if not isinstance(v, str) or (v.strip() and not v.strip().startswith("https://")):
                raise ConfigError(f"{where}: links.{k} must be an https:// URL")
        return cls(**vals, links={k: v.strip() for k, v in sorted(links.items()) if v.strip()})


def permission_warning(home: Path | None = None) -> str:
    """A warning when apply.toml (your phone, email, address) is readable by others."""
    from jobpilot.config import jobpilot_home

    path = (home or jobpilot_home()).expanduser() / APPLY_FILE
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        return ""
    if mode & 0o077:
        return (f"Warning: {path} is readable by other users (mode {mode:o}); "
                f"run: chmod 600 {path}")  # fmt: skip
    return ""


def load_applicant(home: Path | None = None) -> Applicant:
    """apply.toml, with gaps filled from config.toml / profile.toml. Reads only."""
    from jobpilot.config import jobpilot_home

    home = (home or jobpilot_home()).expanduser()
    raw: dict = {}
    path = home / APPLY_FILE
    if path.exists():
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise ConfigError(f"Cannot read {path}: {e}") from e
    base = Applicant.from_dict(raw, where=str(path))
    first, last, email, links = base.first_name, base.last_name, base.email, dict(base.links)
    cfg_path = home / "config.toml"
    if cfg_path.exists():
        try:
            cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            cfg = {}
        name = str(cfg.get("user_name", "")).split()
        if not first and not last and name:
            first, last = name[0], " ".join(name[1:])
        email = email or str(cfg.get("user_email", "")).strip()
    prof_path = home / "profile.toml"
    if prof_path.exists():
        try:
            prof_links = tomllib.loads(prof_path.read_text(encoding="utf-8")).get("links", {})
        except (OSError, tomllib.TOMLDecodeError):
            prof_links = {}
        for k in ("linkedin", "github", "portfolio"):
            v = prof_links.get(k) if isinstance(prof_links, dict) else None
            if isinstance(v, str) and v.startswith("https://") and not links.get(k):
                links[k] = v
    return Applicant(first_name=first, last_name=last, email=email, phone=base.phone,
                     location=base.location, school=base.school,
                     current_company=base.current_company, resume_path=base.resume_path,
                     links=links)  # fmt: skip
