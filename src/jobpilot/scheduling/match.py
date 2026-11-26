"""Which of a link's open times work for the user: free on their calendar (with a buffer
around every busy event), inside their interview hours, far enough ahead.

All comparisons are in UTC; the user's zone is used only to build each local day's
interview window, so DST changes (and slots published in another zone) come out right.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from jobpilot.calendar.base import Interval, merge_intervals
from jobpilot.config import WorkingHours
from jobpilot.scheduling.providers import Slot

MIN_LEAD = timedelta(hours=12)  # same rule as the scheduling agent (agent.actions)
BUFFER_MINUTES = 15
MAX_OFFER = 3


def short_zone(dt: datetime) -> str:
    """``PT`` / ``ET`` for the US zones (the day's PST/PDT doesn't matter to a reader),
    else the zone's own abbreviation or name."""
    abbr = dt.tzname() or ""
    if len(abbr) == 3 and abbr[0] in "PMCEAH" and abbr[1:] in ("ST", "DT"):
        return abbr[0] + "T"
    return abbr or (getattr(dt.tzinfo, "key", None) or "UTC")


def _clock(d: datetime) -> str:
    return d.strftime("%I:%M %p").lstrip("0")


def button_label(slot: Slot, tz: ZoneInfo) -> str:
    """e.g. ``Thu Nov 5, 2:00 PM PT``."""
    s = slot.start.astimezone(tz)
    return f"{s:%a %b} {s.day}, {_clock(s)} {short_zone(s)}"


def slot_words(slot: Slot, tz: ZoneInfo) -> str:
    """e.g. ``Thu Nov 5, 2:00 - 2:30 PM PT``."""
    s, e = slot.start.astimezone(tz), slot.end.astimezone(tz)
    if s.strftime("%p") == e.strftime("%p") and s.date() == e.date():
        first = s.strftime("%I:%M").lstrip("0")
    else:
        first = _clock(s)
    return f"{s:%a %b} {s.day}, {first} - {_clock(e)} {short_zone(e)}"


def in_hours(slot: Slot, hours: WorkingHours, tz: ZoneInfo) -> bool:
    """The whole slot falls inside that local day's interview window."""
    local = slot.start.astimezone(tz)
    if local.weekday() not in hours.days:
        return False
    ws = datetime.combine(local.date(), hours.start, tzinfo=tz).astimezone(UTC)
    we = datetime.combine(local.date(), hours.end, tzinfo=tz).astimezone(UTC)
    return ws <= slot.start.astimezone(UTC) and slot.end.astimezone(UTC) <= we


def free_slots(slots: Iterable[Slot], busy: Iterable[Interval], *, now: datetime,
               hours: WorkingHours, tz: ZoneInfo, buffer_minutes: int = BUFFER_MINUTES,
               min_lead: timedelta = MIN_LEAD) -> list[Slot]:  # fmt: skip
    """Every slot that is free, in hours and at least ``min_lead`` ahead (sorted)."""
    buf = timedelta(minutes=buffer_minutes)
    blocked = merge_intervals(Interval(b.start - buf, b.end + buf) for b in busy)
    earliest = now.astimezone(UTC) + min_lead
    out = []
    for s in sorted(slots, key=lambda x: x.start):
        if s.start < earliest or not in_hours(s, hours, tz):
            continue
        if any(b.start < s.end and b.end > s.start for b in blocked):
            continue
        out.append(s)
    return out


def pick(slots: list[Slot], tz: ZoneInfo, n: int = MAX_OFFER) -> list[Slot]:
    """``n`` good choices, spread out: the earliest time on each of the first days, then
    more on those days at least 2 hours apart."""
    chosen: list[Slot] = []
    days: set = set()
    for s in slots:
        d = s.start.astimezone(tz).date()
        if d not in days:
            days.add(d)
            chosen.append(s)
        if len(chosen) >= n:
            return sorted(chosen, key=lambda x: x.start)
    for s in slots:
        if s in chosen:
            continue
        if all(abs(s.start - c.start) >= timedelta(hours=2) for c in chosen):
            chosen.append(s)
        if len(chosen) >= n:
            break
    return sorted(chosen, key=lambda x: x.start)


def free_windows(busy: Iterable[Interval], *, start: datetime, end: datetime, now: datetime,
                 hours: WorkingHours, tz: ZoneInfo, duration: timedelta,
                 n: int = MAX_OFFER) -> list[Interval]:  # fmt: skip
    """For a page JobPilot can't read: a few of the user's own free times to pick from."""
    from jobpilot.calendar.slots import find_free_slots

    found = find_free_slots(busy, max(start, now + MIN_LEAD), end, duration, hours, tz,
                            buffer_minutes=BUFFER_MINUTES, max_slots=40, now=now)  # fmt: skip
    as_slots = pick([Slot(i.start, i.end) for i in found], tz, n)
    return [Interval(s.start, s.end) for s in as_slots]
