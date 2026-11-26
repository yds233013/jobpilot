"""What one auto-fill run returns (also the contract for the answer co-writer)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class FieldResult:
    key: str  # canonical key ("email", "resume", ...) or "" when unknown
    label: str  # the question as the page shows it
    selector: str  # a CSS selector for the control (stable for this page load)
    value: str = ""  # what was typed (filled) / "" (unfilled)
    reason: str = ""  # unfilled: why ("no value in your profile", "consent: yours to tick")
    required: bool = False
    control: str = ""  # "text", "email", "select", "file", "textarea", "radio", ...


@dataclass(frozen=True)
class OpenQuestion:
    """An open-ended question, deliberately left EMPTY for the answer co-writer."""

    label: str  # the question text
    selector: str
    required: bool = False
    control: str = "textarea"  # or "text"
    max_length: int | None = None
    kind: str = "question"  # "question" | "cover_letter" | "additional_info"


@dataclass
class FillReport:
    url: str  # the page the user should open to finish (the application form)
    ats: str = "generic"  # "greenhouse" | "lever" | "ashby" | "generic"
    adapter: str = "generic"  # the adapter that ran ("generic" after a fallback)
    filled: list[FieldResult] = field(default_factory=list)
    unfilled: list[FieldResult] = field(default_factory=list)
    open_questions: list[OpenQuestion] = field(default_factory=list)
    screenshot_path: str = ""
    errors: list[str] = field(default_factory=list)  # what went wrong and was recovered
    blocked: list[str] = field(default_factory=list)  # submit attempts the guard stopped
    submitted: bool = False  # always False: the guard makes True impossible; checked anyway
    handed_off: bool = False  # --handoff: the window is the owner's now (they submit)
    navigations_allowed: list[str] = field(default_factory=list)  # after the lock: owner's only
    # non-GETs let through as reads (ReadPosts: a booking page's GraphQL queries); never
    # counted as a submission, always listed here and logged
    reads_allowed: list[str] = field(default_factory=list)
    title: str = ""

    def as_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> str:
        lines = [f"{self.title or self.url}", f"ATS: {self.ats} (adapter: {self.adapter})",
                 f"Filled {len(self.filled)}, not filled {len(self.unfilled)}, "
                 f"open questions {len(self.open_questions)} (left empty)."]  # fmt: skip
        for f in self.filled:
            lines.append(f"  + {f.label or f.key}: {f.value}")
        for f in self.unfilled:
            req = " (required)" if f.required else ""
            lines.append(f"  - {f.label or f.key}{req}: {f.reason}")
        for q in self.open_questions:
            req = " (required)" if q.required else ""
            lines.append(f"  ? {q.label}{req}")
        for e in self.errors:
            lines.append(f"  ! {e}")
        if self.blocked:
            lines.append(f"  Blocked {len(self.blocked)} submit attempt(s) by the page.")
        if self.screenshot_path:
            lines.append(f"Screenshot: {self.screenshot_path}")
        lines.append(f"Finish (and submit) yourself at: {self.url}")
        return "\n".join(lines)
