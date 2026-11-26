"""Hidden ground truth for the mailbox simulation: one storyline per company.

A storyline is the true history of one application (applied -> assessment ->
interview -> rejection / offer / ghosted, or a cold outreach) as a list of beats: which
email arrives on which simulated day, what kind it is, and what the application's
status truly is afterwards. The pipeline never sees this; the graders do.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from jobpilot.evals.world import COMPANIES, ROLES, Company

ARCS = {
    # arc: [(label, sender, day offset from the arc start, status afterwards)]
    "rejected": [
        ("application_received", "ats", 0, "applied"),
        ("rejection", "ats", 6, "rejected"),
    ],
    "assessment_rejected": [
        ("application_received", "ats", 0, "applied"),
        ("assessment", "ats", 3, "assessment"),
        ("rejection", "company", 10, "rejected"),
    ],
    "interview_offer": [
        ("application_received", "ats", 0, "applied"),
        ("interview_invite", "company", 3, "interviewing"),
        ("interview_scheduled", "company", 5, "interviewing"),
        ("offer", "company", 13, "offer"),
    ],
    "interview_rejected": [
        ("application_received", "ats", 0, "applied"),
        ("interview_invite", "company", 2, "interviewing"),
        ("interview_scheduled", "company", 4, "interviewing"),
        ("rejection", "company", 11, "rejected"),
    ],
    "ghosted": [("application_received", "ats", 0, "applied")],
    "outreach": [],  # the user wrote first, before the simulation; nobody answered yet
}
ARC_WEIGHTS = {
    "rejected": 3,
    "assessment_rejected": 2,
    "interview_offer": 2,
    "interview_rejected": 3,
    "ghosted": 3,
    "outreach": 2,
}


@dataclass(frozen=True)
class Beat:
    day: int
    hour: int  # UTC hour (14-23 = a US working day)
    label: str
    sender: str  # ats | company (the recruiter) | referrer (an employee) | lookalike (phisher)
    status_after: str | None
    template: str | None = None  # the email's template when it differs from its label


@dataclass
class Storyline:
    company: Company
    role: str
    arc: str
    preseeded: bool  # the user already tracks it (applied before day 0, domain known)
    beats: list[Beat] = field(default_factory=list)
    # Reactive recruiter (the recruiting week): what the recruiter sends back to each
    # draft the user delivers, in order; an exhausted list = the recruiter goes quiet.
    # None = the original sim's behavior (one acknowledgement, then silence).
    replies: list[str] | None = None
    final: str | None = None  # true end status when replies (not beats) decide it
    # Task-completion expectations (the recruiting week): {"drafts": (lo, hi)}.
    expect: dict | None = None

    @property
    def key(self) -> str:
        return self.company.name

    @property
    def final_status(self) -> str:
        if self.final is not None:
            return self.final
        if self.arc == "outreach":
            return "interested"
        return self.beats[-1].status_after if self.beats else "applied"


def _workday(day: int, start_weekday: int) -> int:
    """Move a day forward to the next Monday-Friday."""
    while (start_weekday + day) % 7 >= 5:
        day += 1
    return day


def build_stories(
    n: int = 15, days: int = 21, seed: int = 1, start_weekday: int = 0
) -> list[Storyline]:
    rng = random.Random(seed)
    arcs = list(ARC_WEIGHTS)
    out = []
    for company in rng.sample(list(COMPANIES), n):
        arc = rng.choices(arcs, weights=[ARC_WEIGHTS[a] for a in arcs])[0]
        preseeded = arc == "outreach" or rng.random() < 0.7
        start = rng.randrange(0, max(1, days // 3))
        beats = []
        for label, sender, offset, status in ARCS[arc]:
            if preseeded and label == "application_received":
                continue  # happened before the simulation
            day = _workday(start + offset, start_weekday)
            if day < days:
                beats.append(Beat(day, rng.randrange(14, 23), label, sender, status))
        out.append(Storyline(company, rng.choice(ROLES), arc, preseeded, beats))
    return out
