from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, order=True)
class Interval:
    """A span of time. Endpoints are normalized to UTC.

    Python compares/subtracts datetimes that share a ZoneInfo by *wall clock*, which is
    wrong across DST changes; storing UTC makes ordering and durations always correct.
    Convert with ``.astimezone(tz)`` only for display.
    """

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("Interval endpoints must be timezone-aware")
        object.__setattr__(self, "start", self.start.astimezone(UTC))
        object.__setattr__(self, "end", self.end.astimezone(UTC))
        if self.end < self.start:
            raise ValueError("Interval end is before start")


@dataclass(frozen=True)
class Event:
    id: str
    summary: str
    start: datetime
    end: datetime
    all_day: bool = False
    status: str = "confirmed"  # confirmed | tentative | cancelled
    my_response: str | None = None  # accepted | declined | tentative | needsAction | None
    transparency: str = "opaque"  # opaque = busy, transparent = shows as free
    event_type: str = "default"
    attendees: tuple[str, ...] = ()  # lowercased emails (organizer included)

    @property
    def is_busy(self) -> bool:
        if self.status == "cancelled" or self.my_response == "declined":
            return False
        if self.event_type == "outOfOffice":
            return True
        if self.event_type == "workingLocation":
            return False
        return self.transparency != "transparent"


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    out: list[Interval] = []
    for iv in sorted(intervals):
        if out and iv.start <= out[-1].end:
            out[-1] = Interval(out[-1].start, max(out[-1].end, iv.end))
        else:
            out.append(iv)
    return out


def busy_from_events(events: Iterable[Event], start: datetime, end: datetime) -> list[Interval]:
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    clipped = []
    for e in events:
        es, ee = e.start.astimezone(UTC), e.end.astimezone(UTC)
        if e.is_busy and ee > start and es < end:
            clipped.append(Interval(max(es, start), min(ee, end)))
    return merge_intervals(clipped)


@runtime_checkable
class CalendarProvider(Protocol):
    def list_events(self, start: datetime, end: datetime) -> list[Event]: ...

    def busy_intervals(self, start: datetime, end: datetime) -> list[Interval]: ...
