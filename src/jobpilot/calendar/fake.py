from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from jobpilot.calendar.base import Event, Interval, busy_from_events


class FakeCalendarProvider:
    def __init__(self, events: Sequence[Event] = ()) -> None:
        self.events = list(events)

    def list_events(self, start: datetime, end: datetime) -> list[Event]:
        return sorted(
            (e for e in self.events if e.end > start and e.start < end),
            key=lambda e: e.start.timestamp(),
        )

    def busy_intervals(self, start: datetime, end: datetime) -> list[Interval]:
        return busy_from_events(self.list_events(start, end), start, end)
