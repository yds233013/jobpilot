"""Free-slot finding. All arithmetic is done in UTC; local wall-clock time is used only
to build each day's working window, so DST transitions are handled correctly."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from jobpilot.calendar.base import Interval, merge_intervals
from jobpilot.config import WorkingHours


def _ceil_to(dt: datetime, minutes: int) -> datetime:
    step = minutes * 60
    ts = dt.timestamp()
    rounded = -(-ts // step) * step
    return datetime.fromtimestamp(rounded, tz=UTC)


def _working_windows(
    start: datetime, end: datetime, hours: WorkingHours, tz: ZoneInfo
) -> list[Interval]:
    windows = []
    day = start.astimezone(tz).date() - timedelta(days=1)
    last = end.astimezone(tz).date()
    while day <= last:
        if day.weekday() in hours.days:
            ws = datetime.combine(day, hours.start, tzinfo=tz).astimezone(UTC)
            we = datetime.combine(day, hours.end, tzinfo=tz).astimezone(UTC)
            if we > ws:
                windows.append(Interval(ws, we))
        day += timedelta(days=1)
    return windows


def find_free_slots(
    busy: Iterable[Interval],
    start: datetime,
    end: datetime,
    duration: timedelta,
    working_hours: WorkingHours,
    tz: ZoneInfo | str,
    buffer_minutes: int = 15,
    max_slots: int = 10,
    *,
    now: datetime | None = None,
    granularity_minutes: int = 15,
) -> list[Interval]:
    """Return up to ``max_slots`` non-overlapping free slots of ``duration``.

    Slots fall inside working hours (local to ``tz``), keep ``buffer_minutes`` clear of
    every busy interval, start on a ``granularity_minutes`` boundary, and never start
    before ``now``. Returned intervals are in UTC (see :class:`Interval`).
    """
    tz = tz if isinstance(tz, ZoneInfo) else ZoneInfo(tz)
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("start and end must be timezone-aware")
    if duration <= timedelta(0):
        raise ValueError("duration must be positive")
    if max_slots <= 0:
        return []
    now = (now or datetime.now(UTC)).astimezone(UTC)
    start = max(start.astimezone(UTC), now)
    end = end.astimezone(UTC)
    if start >= end:
        return []

    buf = timedelta(minutes=buffer_minutes)
    blocked = merge_intervals(
        Interval(b.start.astimezone(UTC) - buf, b.end.astimezone(UTC) + buf) for b in busy
    )
    step = max(duration, timedelta(minutes=granularity_minutes))

    slots: list[Interval] = []
    for window in _working_windows(start, end, working_hours, tz):
        cursor = _ceil_to(max(window.start, start), granularity_minutes)
        limit = min(window.end, end)
        while cursor + duration <= limit:
            slot_end = cursor + duration
            clash = next((b for b in blocked if b.start < slot_end and b.end > cursor), None)
            if clash is not None:
                cursor = _ceil_to(clash.end, granularity_minutes)
                continue
            slots.append(Interval(cursor, slot_end))
            if len(slots) >= max_slots:
                return slots
            cursor = _ceil_to(cursor + step, granularity_minutes)
    return slots
