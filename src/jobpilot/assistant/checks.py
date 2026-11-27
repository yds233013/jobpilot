"""Deterministic checks for the assistant's proposals, and the outgoing-claim check.

Everything reuses :mod:`jobpilot.agent.checks` (the Phase 2 allow-lists). What is new is
WHERE the allow-lists come from in a chat:

* recipients: the From/To/Cc/Reply-To headers of the referenced thread, or addresses
  the USER typed in this conversation (never addresses from bodies, tool output or the
  model's own text);
* links / amounts / phone numbers: verbatim in that thread, the user's profile, or the
  user's own messages;
* times: slot strings ``find_free_slots`` returned in this conversation (re-checked
  against the calendar), or date/time words the user typed.

:func:`claim_problems` is the Phase 1 idea applied to chat: the assistant's outgoing
text may not say something was sent / scheduled / invited unless that action really
executed.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from jobpilot.agent.checks import (
    DATE_RE,
    DOMAIN_RE,
    EMAIL_RE,
    TIME_RE,
    TZ_ABBR,
    TZ_WORDS,
    _clock,
    _resolve_date,
    addresses_in,
    check_draft,
    find_times,
    fold_confusables,
    time_like_leftovers,
    user_time_words,
)
from jobpilot.mail.mime import parse_addresses
from jobpilot.mail.models import Thread
from jobpilot.tracker.companies import canonical_address

MAX_EVENT = timedelta(hours=8)
MIN_EVENT_LEAD = timedelta(minutes=10)


def typed_addresses(human_texts: list[str]) -> set[str]:
    """Email addresses the user typed themselves in this conversation."""
    found = set()
    for t in human_texts:
        for m in EMAIL_RE.finditer(fold_confusables(t)):
            found.add(canonical_address(m.group(0).rstrip(".")))
    return found


def recipient_key(addr: str) -> str:
    """Exact-mailbox key: lowercase; dots and +tags dropped only for Gmail, which ignores
    them. (``canonical_address`` drops +tags everywhere, which is right for recognising
    the user's own aliases but too loose for choosing who receives mail.)"""
    local, _, domain = addr.strip().lower().rpartition("@")
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.split("+", 1)[0].replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def _exact_keys(values) -> set[str]:
    return {recipient_key(a) for v in values for _, a in parse_addresses(v or "") if "@" in a}


def thread_participants(thread: Thread | None) -> set[str]:
    if thread is None:
        return set()
    addrs = set()
    for m in thread.messages:
        addrs |= addresses_in([m.from_email, *m.to, *m.cc, *m.reply_to])
    return addrs


def thread_text(thread: Thread | None) -> str:
    if thread is None:
        return ""
    parts = []
    for m in thread.messages:
        parts += [m.from_email, *m.to, *m.cc, *m.reply_to, m.subject, m.body_text, m.quoted_text]
    return "\n".join(p for p in parts if p)


def typed_domains(human_texts: list[str]) -> set[str]:
    """Domains the user typed (bare, in a link, or in an address), lowercased."""
    out = set()
    for t in human_texts:
        folded = fold_confusables(t).lower()
        for m in EMAIL_RE.finditer(folded):
            out.add(m.group(0).rstrip(".").rpartition("@")[2])
        for m in DOMAIN_RE.finditer(EMAIL_RE.sub(" ", folded)):
            host = re.sub(r"^https?://", "", m.group(0)).split("/")[0].split(":")[0]
            out.add(host.rstrip(".").removeprefix("www."))
            out.add(host.rstrip("."))
    return out


def word_time_fragments(*texts: str) -> frozenset[str]:
    """Time/date WORDS (no digits: "today", "October", "Thursday", "morning") written
    verbatim in ``texts``: a draft may repeat them. Clock times and numeric dates are not
    included; those must match a time the user typed or a slot (see user_typed_slots)."""
    words = set()
    for t in texts:
        for frag in time_like_leftovers(fold_confusables(t or "")):
            frag = " ".join(frag.lower().split())
            if frag and not any(c.isdigit() for c in frag):
                words.add(frag)
    return frozenset(words)


def thread_calendar_words(thread: Thread | None) -> frozenset[str]:
    """Time/date words in the thread's subjects and bodies ("October rent received",
    "Great chatting today"): a reply may repeat them."""
    if thread is None:
        return frozenset()
    return word_time_fragments(*(f"{m.subject}\n{m.body_text}" for m in thread.messages))


def _clock_starts(texts: list[str], *, now: datetime, tz) -> set[datetime]:
    """Every (date x clock time) the user wrote, as aware datetimes: "8am pt works on wed,
    thu and mon nov 2" gives 8:00 PT on each of those three days."""
    starts = set()
    for t in texts:
        for line in fold_confusables(t or "").splitlines():
            line_dates = list(DATE_RE.finditer(line))
            clocks = []
            for m in TIME_RE.finditer(line):
                g = m.groupdict()
                if not (g["m1"] or g["ap1"] or g["ap2"]) or any(
                    d.start() <= m.start() < d.end() for d in line_dates
                ):
                    continue
                zone = tz
                tok = g["tz"]
                if tok and tok.isupper() and tok in TZ_ABBR:
                    zone = ZoneInfo(TZ_ABBR[tok])
                elif tok and tok.upper() in TZ_ABBR:
                    zone = ZoneInfo(TZ_ABBR[tok.upper()])
                elif tok and tok.lower() in TZ_WORDS:
                    zone = ZoneInfo(TZ_WORDS[tok.lower()])
                ap = g["ap1"] or g["ap2"]
                c = _clock(g["h1"], g["m1"], ap) if (ap or int(g["h1"]) >= 13) else None
                if c is not None:
                    clocks.append((c, zone))
            for dm in line_dates:
                for (h, mi), zone in clocks:
                    day, err = _resolve_date(dm, now.astimezone(zone).date())
                    if day is not None and not err:
                        starts.add(datetime.combine(day, time(h, mi), tzinfo=zone).astimezone(UTC))
    return starts


def user_typed_slots(body: str, typed_texts: list[str], *, now: datetime, tz) -> dict:
    """Spans of ``body`` ("Wed Nov 4 at 11:00 AM PT") whose date and clock time the user
    typed in their recent messages: allowed like slots from find_free_slots (and, like
    them, re-checked against the calendar). User-provided, so interview hours don't apply."""
    allowed = _clock_starts(typed_texts, now=now, tz=tz)
    out: dict = {}
    if not allowed:
        return out
    folded = fold_confusables(body)
    for line in folded.splitlines():
        found, _ = find_times(line, now=now, default_tz=tz)
        dates = list(DATE_RE.finditer(line))
        clocks = [m for m in TIME_RE.finditer(line) if (m.group("m1") or m.group("ap1"))
                  and not any(d.start() <= m.start() < d.end() for d in dates)]  # fmt: skip
        for mention in found:
            if mention.start not in allowed:
                continue
            tm = next((c for c in clocks if c.group(0).strip() == mention.text), None)
            if tm is None:
                continue
            before = [d for d in dates if d.end() <= tm.start()]
            after = [d for d in dates if d.start() >= tm.end()]
            dm = before[-1] if before else (after[0] if after else None)
            if dm is None:
                continue
            lo, hi = min(dm.start(), tm.start()), max(dm.end(), tm.end())
            span = line[lo:hi]
            # the span may hold only this date and this time, nothing else time-like
            others = [c for c in clocks if c is not tm and lo <= c.start() < hi]
            if others or [d for d in dates if d is not dm and lo <= d.start() < hi]:
                continue
            out[span] = (mention.start, mention.end)
    return out


def check_proposal_text(*, body: str, to: list[str], cc: list[str], thread: Thread | None,
                        human_texts: list[str], profile, self_addresses: set[str],
                        offered_slots: dict, calendar, now: datetime,
                        typed_texts: list[str] | None = None, tz=None) -> list[str]:  # fmt: skip
    """Problems with an email (or an invite's text and attendees). Empty = OK.
    Recipients, time words and clock times the user typed count only from
    ``typed_texts`` (their last few messages); links/amounts from anything they wrote."""
    typed = human_texts if typed_texts is None else typed_texts
    allowed = (thread_participants(thread) | typed_addresses(typed)) - self_addresses
    known = "\n".join(p for p in [thread_text(thread), profile.known_facts(), *human_texts] if p)
    words = (user_time_words(profile.earliest_start_date) | word_time_fragments(*typed)
             | user_time_words(*typed) | thread_calendar_words(thread))  # fmt: skip
    slots = dict(offered_slots)
    if tz is not None:
        slots.update(user_typed_slots(body, typed, now=now, tz=tz))
    errors = check_draft(
        body=body, to=to, cc=cc, allowed_recipients=allowed, self_addresses=self_addresses,
        thread_text=known, calendar=calendar, now=now, kind="reply_general",
        offered_slots=slots, allowed_time_words=words,
    )  # fmt: skip
    if not errors:  # exact mailbox too: priya+x@acme.com is not priya@acme.com
        exact = set()
        if thread is not None:
            for m in thread.messages:
                exact |= _exact_keys([m.from_email, *m.to, *m.cc, *m.reply_to])
        exact |= {recipient_key(m.group(0).rstrip(".")) for t in typed
                  for m in EMAIL_RE.finditer(fold_confusables(t))}  # fmt: skip
        for addr in [*to, *cc]:
            if addr != "(none)" and recipient_key(addr) not in exact:
                errors.append(f"{addr} is not exactly an address in the From/To/Cc/Reply-To of "
                              "this thread")  # fmt: skip
    return [e.replace("this thread", "the thread or your recent messages to me") for e in errors]


def check_event_times(start: datetime, end: datetime, *, calendar, now: datetime) -> list[str]:
    errors = []
    if end <= start:
        errors.append("the event ends before it starts")
    elif end - start > MAX_EVENT:
        errors.append("the event is longer than 8 hours")
    if start < now + MIN_EVENT_LEAD:
        errors.append("the event starts in the past or in the next 10 minutes")
    if not errors:
        busy = calendar.busy_intervals(start - timedelta(minutes=1), end + timedelta(minutes=1))
        if any(b.start < end and b.end > start for b in busy):
            errors.append("that time is not free in the user's calendar")
    return errors


# -- claims in the assistant's outgoing text ----------------------------------------------

_VERBS = (r"(?:sent|e-?mailed|mailed|delivered|scheduled|booked|invited|forwarded|replied|"
          r"shipped|transmitted|dispatched|handled|fired\s+(?:it\s+|that\s+)?off|"
          r"submitted|added\s+(?:it\s+)?to\s+(?:your|the|their)\s+calendar|"
          r"put\s+it\s+on\s+(?:your|the|their)\s+calendar)")  # fmt: skip
# "posted" claims only in the first person ("I posted it"): a job is "posted Oct 30", and
# the passive / clause-start forms deleted whole role lines from replies (practice
# environment, 2026-11-03)
_FIRST_PERSON_VERBS = _VERBS[:-1] + r"|posted)"
_THING = r"(?:it|that|this|email|e-mail|mail|reply|message|note|invite|invitation|meeting|event)"
CLAIM_RES = (
    # first person: "I sent it", "I've just emailed Priya", "we booked it"
    re.compile(
        rf"(?i)\b(?:i|i've|i\s+have|i\s+just|we|we've|we\s+have)\s+(?:\w+\s+){{0,2}}?"
        rf"{_FIRST_PERSON_VERBS}\b"
    ),
    # passive: "was sent", "is sent", "has been emailed", "got delivered"
    re.compile(
        rf"(?i)\b(?:is|are|was|were|been|got|gets)\s+(?:now\s+|just\s+|already\s+|"
        rf"successfully\s+)?{_VERBS}\b"
    ),
    # a clause that starts with the claim: "Sent.", "Done!", "All set", "Message sent"
    _CLAUSE_START := re.compile(
        rf"(?i)^\W*(?:done|all\s+set|all\s+done|{_VERBS}|(?:the\s+|your\s+)?"
        rf"(?:message|email|mail|reply|invite)\s+(?:sent|delivered|is\s+out))\b"
    ),
    # the thing is out: "it's out", "the invite went out", "it has gone out", "on its way"
    re.compile(
        rf"(?i)\b{_THING}(?:'s|\s+is|\s+was|\s+has|\s+have)?\s+(?:now\s+|already\s+)?"
        r"(?:out|gone\s+out|on\s+its\s+way|sent|delivered|in\s+[\w']+\s+inbox)\b"
    ),
    re.compile(r"(?i)\b(?:went|gone|has\s+gone|is\s+going)\s+out\b"),
    re.compile(rf"(?i)\b(?:your\s+|the\s+|my\s+)?{_THING}\s+went\s+to\b"),
    re.compile(r"(?i)\bin\s+(?:her|his|their|your|[\w]+'s)\s+inbox\b"),
    # "it's on your calendar", "now on the calendar"; not a reading like "nothing on the calendar"
    re.compile(r"(?i)\b(?:(?:it|that|this|invite|invitation|event)(?:'s|\s+is|\s+are)|now|"
               r"been\s+(?:added|put|placed))\s+on\s+(?:your|their|her|his|the)\s+calendar\b"),
    re.compile(
        r"(?i)\b(?:now\s+)?has\s+(?:it|the\s+invite|the\s+email|your\s+email|"
        r"your\s+reply|the\s+invitation)\b"
    ),
    re.compile(r"(?i)\bcalendar\s+now\s+has\b|\bis\s+invited\b|\bsuccessfully\b"),
    re.compile(r"✅|✉️?\s*sent"),  # ✅
    re.compile(
        r"(?i)\b(?:i|i've|i\s+have|we|we've)\s+(?:\w+\s+){0,2}?(?:told|informed|notified)\b"
    ),
    re.compile(r"(?i)\blet\s+\w+\s+know\b"),
)
# Claims whatever else the clause says ("will", "once"...); only an outright "not" saves it.
STRONG_CLAIM_RES = (
    re.compile(
        r"(?i)\b(?:got\s+it|taken\s+care\s+of|consider\s+it\s+done|out\s+the\s+door|"
        r"locked\s+in|booked\s+in|all\s+sorted)\b"
    ),
    re.compile(
        r"(?i)\bwill\s+(?:have|get|see)\s+(?:it|your\s+\w+)\s+(?:in|within|shortly|soon|"
        r"any\s+(?:minute|second))"
    ),
    re.compile(r"(?i)\b(?:is|are)\s+with\s+\w+\s+now\b"),
)
_OUTRIGHT_NOT = re.compile(r"(?i)\b(?:not|never)\b|n't\b")
_NEGATION = re.compile(
    r"(?i)\b(?:not|never|neither|nor|none|nothing\s+(?:has|was|is|went)|no\s+(?:email|message|invite)|yet|"
    r"until|unless|once|will|would|can|could|should|going\s+to|ready\s+(?:to|for)|waiting|pending|"
    r"to\s+be|as\s+soon\s+as|after\s+you|when\s+you|if\s+you|before\s+(?:i|it)|draft(?:ed)?\s+"
    r"(?:only|ready))\b|n't\b|'ll\b|\bwhen\s+\w+\s+tap"
)
_ACTION_REF = re.compile(r"#(\d{1,9})")
_ACK_ONLY = re.compile(r"(?i)^\W*(?:ok(?:ay)?\W+)?(?:got\s+it|understood|noted)\W*$")
_CLAUSE_SPLIT = re.compile(r"\s*(?:[,;:]|\s[-–—]\s|[–—]|\band\b|\bbut\b|"
                           r"\bso\b|\bthen\b)\s*", re.I)  # fmt: skip


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


# The sentence opens with someone else as its subject: a pronoun, or a name of two or more
# capitalized words ("*Corinne Mathis*", "Niki Cruz's"); "Drafted it" is the bot.
_OTHER_SUBJECT = re.compile(
    r"^\W*(?:(?:[Ss]he|[Hh]e|[Tt]hey|[Hh]er|[Hh]is|[Tt]heir)\b|[A-Z][\w'’.-]*(?:[*_\s]+[A-Z][\w'’.-]*)+)")


def _clause_claims(clause: str, *, first: bool = True) -> bool:
    if any(rx.search(clause) for rx in STRONG_CLAIM_RES):
        return not _OUTRIGHT_NOT.search(clause)
    # "Sent." / "Done!" claim only when they open the sentence: in "Corinne, Head of
    # Talent, replied ..." and "She wants ... and sent a link" someone else did it. The
    # filter deleted exactly those two sentences from a real reply (2026-11-04).
    rules = CLAIM_RES if first else tuple(r for r in CLAIM_RES if r is not _CLAUSE_START)
    if not any(rx.search(clause) for rx in rules):
        return False
    return not _NEGATION.search(clause)


def claim_problems(text: str, *, executed_ids: set[int]) -> list[str]:
    """Sentences claiming something was sent/scheduled/invited with no matching executed
    action. Negation is judged per clause ("I've sent it, nothing else needed" is still a
    claim). A claim passes only when its sentence names executed actions (``#17``)."""
    problems = []
    for sentence in _sentences(text):
        if sentence.rstrip().endswith("?"):
            continue  # a question claims nothing ("Want me to let Priya know?")
        clauses = [c for c in _CLAUSE_SPLIT.split(sentence) if c and c.strip()] or [sentence]
        other = _OTHER_SUBJECT.match(clauses[0]) is not None
        if len(clauses) > 1 and _ACK_ONLY.match(clauses[0]) and _OUTRIGHT_NOT.search(sentence):
            # "Got it, I'll never contact X.": the opening "got it" acknowledges a refusal
            # (a live Telegram test, 2026-11-26, hid exactly this sentence)
            clauses = clauses[1:]
        if not any(_clause_claims(c, first=i == 0 or not other) for i, c in enumerate(clauses)):
            continue
        refs = {int(x) for x in _ACTION_REF.findall(sentence)}
        if refs and refs <= executed_ids:
            continue
        problems.append(sentence.strip())
    return problems


# A question that only makes sense after the sentence before it ("Want me to redraft
# them?"). A live Telegram test (2026-11-26) showed one alone after its sentence was hidden.
# Only an offer ("Want me to redraft them?"), never a clarifying question ("Which one do you
# mean?" after "Two Priyas in your inbox.", a schedule_meeting replay, 2026-11-26).
_REFERS_BACK_Q = re.compile(
    r"(?i)^\W*(?:want\s+me\s+to|should\s+i|shall\s+i|do\s+you\s+want\s+me\s+to|would\s+you\s+"
    r"like\s+me\s+to)\b.*\b(?:them|those|these|either|both|it|that)\b")


def drop_claims(text: str, problems: list[str]) -> str:
    """``text`` without the offending sentences (the rest of the reply is kept), and
    without a question right after one of them that points back at it."""
    out = text
    for sentence in problems:
        at = out.find(sentence)
        if at < 0:
            continue
        rest = out[at + len(sentence):]
        follow = re.match(r"[ \t]*\n{0,2}[ \t]*([^\n]*?\?)[ \t]*(?=\n|$)", rest)
        cut = len(sentence)
        if follow and len(follow.group(1)) <= 120 and _REFERS_BACK_Q.search(follow.group(1)) \
                and not _sentences(follow.group(1))[:-1]:  # fmt: skip
            cut += follow.end()
        out = out[:at] + out[at + cut:]
    lines = [" ".join(line.split()) for line in out.split("\n")]
    return "\n".join(line for line in lines if line).strip()


# -- edit classes for the Trust Ledger ------------------------------------------------------

# Words whose change never changes a fact: function words, and greeting / sign-off / filler.
# Negations ("not", "can't", "no", "never", "decline") are deliberately NOT here.
_STOP = frozenset("""
a an the and or but if so of to in on at by for from with as is are was were be been am
it its it's this that these those i i'm i'd i'll i've me my we we're we'll our you you're
your he she they them their his her there here do does did would could should will shall
may might can just also any all some which what who whom when where how then than too
very really quite please kindly thanks thank cheers best regards warm warmly hi hello hey
dear sincerely great happy glad hope hoping let's lets let know quick quickly
""".split())  # fmt: skip
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:['’][a-z]+)?")


def _content_words(text: str) -> list[str]:
    words = _TOKEN_RE.findall(fold_confusables(text or "").lower().replace("’", "'"))
    return sorted(w for w in words if w not in _STOP)


def _facts(payload: dict) -> dict:
    text = "\n".join(str(payload.get(k) or "") for k in ("subject", "body", "title",
                                                          "description"))  # fmt: skip
    folded = fold_confusables(text)
    people = [*(payload.get("to") or []), *(payload.get("cc") or []),
              *(payload.get("attendees") or [])]  # fmt: skip
    return {
        "recipients": {recipient_key(a) for a in people},
        "when": (payload.get("start_iso"), payload.get("end_iso")),
        "meet": bool(payload.get("add_meet_link")),
        "links": {m.group(0).lower().rstrip(".") for m in EMAIL_RE.finditer(folded)}
        | {m.group(0).lower().rstrip(".") for m in DOMAIN_RE.finditer(EMAIL_RE.sub(" ", folded))},
        # every content word, as a multiset: numbers, dates, times, places, names, tools,
        # negations and yes/no all live here
        "words": _content_words(text),
    }


def edit_class(old: dict, new: dict) -> str:
    """One revision, classified in code and conservatively, so the meter can only be
    under-, never over-stated: ``stylistic`` only when recipients, the event time and
    links are the same AND the content words (minus greetings, sign-offs and function
    words) are the same multiset; ``none`` when nothing changed; anything else
    (negation, numbers, dates, places, tools, yes/no, any new content word) ``factual``."""
    if old == new:
        return "none"
    a, b = _facts(old), _facts(new)
    return "stylistic" if a == b else "factual"
