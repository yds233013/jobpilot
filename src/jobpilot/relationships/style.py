"""Where the words of a relationship message come from (pluggable).

A :class:`StyleSource` turns a :class:`Brief` (who, why, and ONLY the facts we have
evidence for) into a short email body. The default, :class:`TemplateStyle`, is
deterministic and uses the user's own greeting and sign-off when their sent mail shows
them. A learned voice model (another area builds one) plugs in with
:func:`set_style_source` and must honour the same contract: use only ``brief.facts``.

Whatever a style source writes still goes through the assistant's proposal checks
(no invented dates, times, links, amounts or phone numbers; recipients from the thread)
before anyone sees it, and nothing goes out without the user's tap.
"""

from __future__ import annotations

import re
import weakref
from collections import Counter
from dataclasses import dataclass, field
from typing import Protocol

INTENTS = ("thank_you", "referrer_update", "check_in", "congrats")


@dataclass(frozen=True)
class Brief:
    intent: str
    first_name: str  # "" when we don't know it: then no name in the greeting
    user_first: str
    company: str | None = None
    role: str | None = None  # the job, e.g. "Backend Engineer"
    facts: dict = field(default_factory=dict)  # stage, news quote, topic ... (evidence only)


class StyleSource(Protocol):
    name: str

    def write(self, brief: Brief) -> str: ...


@dataclass
class UserHabits:
    greeting: str = "Hi"
    signoff: str = "Best"


def habits_from_sent(bodies: list[str]) -> UserHabits:
    """The greeting and sign-off the user writes most (needs at least 3 examples)."""
    greet, sign = Counter(), Counter()
    for b in bodies:
        lines = [x.strip() for x in b.splitlines() if x.strip()]
        if not lines:
            continue
        if m := re.match(r"^(Hi|Hey|Hello|Dear)\b", lines[0]):
            greet[m.group(1)] += 1
        for line in lines[-3:]:
            if m := re.match(r"^(Best|Thanks|Thank you|Cheers|Regards|Best regards|Warmly)"
                             r"[,!]?$", line):  # fmt: skip
                sign[m.group(1)] += 1
    h = UserHabits()
    if sum(greet.values()) >= 3:
        h.greeting = greet.most_common(1)[0][0]
    if sum(sign.values()) >= 3:
        h.signoff = sign.most_common(1)[0][0]
    return h


class TemplateStyle:
    name = "template-v1"

    def __init__(self, habits: UserHabits | None = None) -> None:
        self.habits = habits or UserHabits()

    def write(self, b: Brief) -> str:
        hi = (
            f"{self.habits.greeting} {b.first_name},"
            if b.first_name
            else f"{self.habits.greeting},"
        )
        at = f" at {b.company}" if b.company else ""
        job = f" for the {b.role} role" if b.role else ""
        if b.intent == "thank_you":
            core = (
                f"Thank you for taking the time to talk with me{job}. I really enjoyed "
                f"the conversation and learning more about the team{at}. I'm excited "
                "about the opportunity and happy to share anything else that would help."
            )
        elif b.intent == "referrer_update":
            stage = b.facts.get("stage_words") or "moved forward in the process"
            core = (
                f"Quick update since you were kind enough to refer me{at}: I've {stage}"
                f"{job}. Thank you again for putting in a good word, it made a real "
                "difference."
            )
        elif b.intent == "congrats":
            # their words are shown to the USER (the preview header), never echoed back:
            # an email quote is untrusted text
            core = (
                "I just saw your news. Congratulations, that's really exciting! I hope "
                "the new chapter is off to a great start."
            )
        elif b.intent == "check_in":
            topic = b.facts.get("topic")
            about = f" since we last talked about {topic}" if topic else ""
            core = (
                f"I hope you've been well! It's been a little while{about}, so I wanted "
                "to say hello and see how things are going on your end. I'd love to "
                "catch up whenever it's convenient."
            )
        else:
            raise ValueError(f"unknown intent {b.intent!r}")
        sign = f"{self.habits.signoff},\n{b.user_first}" if b.user_first else self.habits.signoff
        return f"{hi}\n\n{core}\n\n{sign}"


_SOURCES: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def set_style_source(source: StyleSource | None, assistant) -> None:
    """Install a voice model for ONE assistant (one user's tenant); None restores the
    template. Never process-wide: in hosted mode one process serves many users."""
    if source is None:
        _SOURCES.pop(assistant, None)
    else:
        _SOURCES[assistant] = source


def habits(conn) -> UserHabits:
    """The user's most common greeting / sign-off, counted by the contacts refresh from
    the sent mail it already read (at least 3 examples each, else the defaults)."""
    import json

    from jobpilot.relationships.store import meta_get

    d = json.loads(meta_get(conn, "habits") or "{}")
    h = UserHabits()
    for key in ("greeting", "signoff"):
        counts = Counter(d.get(key) or {})
        if sum(counts.values()) >= 3:
            setattr(h, key, counts.most_common(1)[0][0])
    return h


def style_source(assistant=None, habits: UserHabits | None = None) -> StyleSource:
    src = _SOURCES.get(assistant) if assistant is not None else None
    return src if src is not None else TemplateStyle(habits)
