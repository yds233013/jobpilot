"""Deterministic readers of one message's own text: promises, "please don't follow up",
news worth a congratulation, referrals, a role from a signature line, and a short quote
of what was said. No model: every result is a verbatim quote of the message (its
whitespace collapsed), so nothing here can invent a fact.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_GREETING = re.compile(r"(?i)^(hi|hey|hello|dear|good (morning|afternoon|evening))\b[^.!?]{0,40}"
                       r"[,!.]?$")  # fmt: skip
_SIGNOFF = re.compile(r"(?i)^(best|thanks|thank you|cheers|regards|warmly|sincerely|talk soon)"
                      r"\b[,!.]?\s*\w*$")  # fmt: skip
QUOTE_MAX = 220


def squash(text: str) -> str:
    return " ".join((text or "").split())


def sentences(text: str) -> list[str]:
    out = []
    for raw in _SENT_SPLIT.split(text or ""):
        s = squash(raw)
        if s:
            out.append(s)
    return out


def clip(s: str, n: int = QUOTE_MAX) -> str:
    s = squash(s)
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def gist(text: str) -> str | None:
    """The first sentence that is not a greeting or sign-off, verbatim (clipped)."""
    for s in sentences(text):
        if _GREETING.match(s) or _SIGNOFF.match(s) or len(s) < 4:
            continue
        return clip(s)
    return None


def key_sentence(text: str, pattern: str) -> str | None:
    """The first sentence matching ``pattern`` (verbatim), else :func:`gist`."""
    for s in sentences(text):
        if re.search(pattern, s, re.I) and not _GREETING.match(s):
            return clip(s)
    return gist(text)


# -- do not contact -------------------------------------------------------------------------

_DNC = re.compile(
    r"(?i)\b(?:please\s+)?(?:do\s+not|don'?t|dont)\s+(?:follow[\s-]?up|reach\s+out|contact\s+me|"
    r"email\s+me|e-mail\s+me|message\s+me|ping\s+me)|"
    r"\bstop\s+(?:emailing|contacting|messaging)\b|"
    r"\b(?:remove|take)\s+me\s+(?:off|from)\b|"
    r"\bunsubscribe\s+me\b|"
    r"\bno\s+(?:further|more)\s+(?:follow[\s-]?ups?|contact|emails?)\b|"
    r"\bnot\s+interested\b|"
    r"\bstop\s+reaching\s+out\b|"
    r"\b(?:do\s+not|don'?t|dont)\s+(?:send|write)\s+(?:me\s+)?(?:any\s+)?(?:more|further)\b|"
    r"\b(?:prefer|rather)\s+not\s+(?:to\s+)?(?:be\s+)?(?:contacted|emailed|reached)\b|"
    r"\bplease\s+(?:leave|let)\s+me\s+(?:alone|be)\b"
)


def dnc_quote(text: str) -> str | None:
    """The sentence where they ask not to be contacted again, or None."""
    for s in sentences(text):
        if _DNC.search(s) and not re.search(r"(?i)\bif\s+you\s+(?:don'?t|do\s+not)\b", s):
            return clip(s)
    return None


# -- promises ---------------------------------------------------------------------------------

_PROMISE = re.compile(
    r"(?i)\b(?:i'?ll|i\s+will|i\s+can|i'?m\s+going\s+to|i\s+am\s+going\s+to|let\s+me)\s+"
    r"(?:also\s+|definitely\s+|be\s+sure\s+to\s+)?"
    r"(?:send|share|forward|get\s+back|follow\s+up|circle\s+back|introduce|connect\s+you|"
    r"intro|loop\s+in|pass\s+along|submit|finish|have\s+(?:it|that|this)|update\s+you|"
    r"check\s+(?:in|with)|put\s+in|refer)\b"
)
_WD = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WD_RE = re.compile(r"(?i)\b(?:by|on|before|this|next|until|till)?\s*"
                    r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                    r"mon|tue|tues|wed|thu|thur|thurs|fri)\b")  # fmt: skip
_REL_RE = re.compile(r"(?i)\b(tomorrow|tonight|today|end\s+of\s+(?:the\s+)?(?:day|week)|"
                     r"next\s+week|this\s+week|eod|eow)\b")  # fmt: skip
_MONTH_RE = re.compile(r"(?i)\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+"
                       r"(\d{1,2})(?:st|nd|rd|th)?\b")  # fmt: skip
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _wd_index(word: str) -> int:
    w = word.lower()[:3]
    return [d[:3] for d in _WD].index(w)


def due_date(sentence: str, written: datetime, tz) -> datetime | None:
    """When a promise is due, from its own words, at the end of that day (local).
    "Friday" means the next Friday on or after the day it was written."""
    today = written.astimezone(tz).date()
    day: date | None = None
    if m := _MONTH_RE.search(sentence):
        mon = _MONTHS.index(m.group(1).lower()[:3]) + 1
        try:
            day = date(today.year, mon, int(m.group(2)))
            if day < today - timedelta(days=60):
                day = date(today.year + 1, mon, int(m.group(2)))
        except ValueError:
            day = None
    elif m := _WD_RE.search(sentence):
        wd = _wd_index(m.group(1))
        ahead = (wd - today.weekday()) % 7
        if "next" in m.group(0).lower() and ahead == 0:
            ahead = 7
        day = today + timedelta(days=ahead)
    elif m := _REL_RE.search(sentence):
        w = m.group(1).lower()
        if w in ("today", "tonight", "eod") or "day" in w:
            day = today
        elif w == "tomorrow":
            day = today + timedelta(days=1)
        elif "next week" in w:
            day = today + timedelta(days=7 - today.weekday() + 4)
        else:  # this week / end of week / eow: Friday
            day = today + timedelta(days=max(0, 4 - today.weekday()))
    if day is None:
        return None
    return datetime.combine(day, time(17, 0), tzinfo=tz)


def promises(text: str, written: datetime, tz) -> list[tuple[str, datetime | None]]:
    """(sentence, due) for every promise the writer makes in ``text``."""
    out = []
    for s in sentences(text):
        if _PROMISE.search(s) and "?" not in s:
            out.append((clip(s), due_date(s, written, tz)))
    return out


# -- news, referrals, roles ------------------------------------------------------------------

_NEWS = re.compile(
    r"(?i)\b(?:i'?ve|i\s+have|i)\s+(?:just\s+|recently\s+|officially\s+)?"
    r"(?:joined|started\s+(?:a\s+new|my\s+new|at)|accepted\s+(?:an?\s+)?(?:offer|role|position)|"
    r"been\s+promoted|got\s+promoted|moved\s+to)\b|"
    r"\b(?:excited|thrilled|happy)\s+to\s+(?:share|announce)\b|"
    r"\bwe\s+(?:just\s+)?(?:raised|closed\s+our|launched|announced)\b|"
    r"\bmy\s+new\s+(?:role|job|position|team)\b"
)
_NEWS_NOT = re.compile(r"(?i)\b(?:congrat|if you|would you|have you|did you)")


def news_quote(text: str) -> str | None:
    for s in sentences(text):
        if _NEWS.search(s) and not _NEWS_NOT.search(s) and "?" not in s:
            return clip(s)
    return None


_REFERRAL_THEM = re.compile(r"(?i)\b(?:i'?ve|i\s+have|i|just)\s+(?:just\s+)?"
                            r"(?:referred\s+you|submitted\s+(?:a|your|the)\s+referral|"
                            r"put\s+in\s+a\s+referral|passed\s+your\s+(?:resume|name)\s+along)\b|"
                            r"\b(?:happy|glad)\s+to\s+refer\s+you\b")  # fmt: skip
_REFERRAL_ME = re.compile(r"(?i)\bthank(?:s|\s+you)\s+(?:so\s+much\s+)?for\s+"
                          r"(?:the\s+|your\s+)?(?:referral|referring\s+me)\b")  # fmt: skip


def referral_quote(text: str, *, mine: bool) -> str | None:
    pat = _REFERRAL_ME if mine else _REFERRAL_THEM
    for s in sentences(text):
        if pat.search(s):
            return clip(s)
    return None


_ROLE_LINES = (
    ("recruiter", re.compile(r"(?i)\b(?:technical\s+)?(?:recruiter|recruiting\s+(?:coordinator|"
                             r"partner|lead|manager)|talent\s+(?:acquisition|partner|"
                             r"team)|sourcer|university\s+recruiting)\b")),
    ("hiring_manager", re.compile(r"(?i)\b(?:hiring\s+manager|engineering\s+manager|"
                                  r"head\s+of\s+\w+|director\s+of\s+\w+|vp\s+(?:of\s+)?\w+|"
                                  r"cto|ceo|co-?founder|founder)\b")),
    ("alumni", re.compile(r"(?i)\b(?:fellow\s+(?:alum|alumn\w*|bear|grad)|alumni\s+(?:network|"
                          r"directory)|class\s+of\s+(?:19|20)\d\d|go\s+bears)\b")),
)  # fmt: skip


def role_quote(text: str) -> tuple[str, str] | None:
    """(role, the line that says so). Signature lines first (the end of the message)."""
    lines = [squash(x) for x in (text or "").splitlines() if squash(x)]
    # a signature: the last lines of a multi-line message, short, not a sentence
    tail = [x for x in lines[-6:] if len(x.split()) <= 8 and not x.endswith((".", "?", "!"))] \
        if len(lines) >= 3 else []  # fmt: skip
    for role, pat in _ROLE_LINES:
        for line in reversed(tail):
            if pat.search(line) and len(line) <= 120:
                return role, clip(line)
    for role, pat in _ROLE_LINES:
        if role == "hiring_manager":  # "the hiring manager" in a body is about someone else
            continue
        for s in sentences(text):
            if pat.search(s) and re.search(r"(?i)\b(?:i'?m|i\s+am|my|i\s+lead|i\s+run)\b", s):
                return role, clip(s)
    return None


_QUESTION = re.compile(r"\?\s*$")


def asks_question(text: str) -> str | None:
    """A question they asked (so the ball is in the user's court), verbatim."""
    for s in sentences(text):
        if _QUESTION.search(s) and len(s) > 12 and not re.search(
                r"(?i)\b(?:any questions|let me know if|does that sound)\b", s):  # fmt: skip
            return clip(s)
    return None
