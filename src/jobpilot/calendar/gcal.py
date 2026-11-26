"""Google Calendar (primary, read-only) implementation of :class:`CalendarProvider`."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from jobpilot.calendar.base import Event, Interval, busy_from_events
from jobpilot.retry import RetryPolicy, call_with_retry
from jobpilot.send_guard import assert_guarded, build_service

HTTP_TIMEOUT_SECONDS = 30


def _parse_when(when: dict, tz: ZoneInfo) -> tuple[datetime, bool]:
    if "dateTime" in when:
        dt = datetime.fromisoformat(when["dateTime"].replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo(when.get("timeZone") or str(tz)))
        return dt, False
    # All-day: a calendar date, interpreted at local midnight in the user's timezone.
    d = date.fromisoformat(when["date"])
    return datetime(d.year, d.month, d.day, tzinfo=tz), True


def parse_event(item: dict, tz: ZoneInfo) -> Event:
    start, all_day = _parse_when(item["start"], tz)
    end, _ = _parse_when(item.get("end") or item["start"], tz)
    if all_day and end <= start:
        end = start + timedelta(days=1)
    my_response = None
    if item.get("organizer", {}).get("self"):
        my_response = "accepted"
    for att in item.get("attendees") or []:
        if att.get("self"):
            my_response = att.get("responseStatus")
    return Event(
        id=item["id"],
        summary=item.get("summary", "(no title)"),
        start=start,
        end=end,
        all_day=all_day,
        status=item.get("status", "confirmed"),
        my_response=my_response,
        transparency=item.get("transparency", "opaque"),
        event_type=item.get("eventType", "default"),
        attendees=tuple(dict.fromkeys(
            a["email"].strip().lower()
            for a in [item.get("organizer") or {}, *(item.get("attendees") or [])]
            if isinstance(a, dict) and "@" in (a.get("email") or "")
        )),
    )  # fmt: skip


class GoogleCalendarProvider:
    def __init__(
        self,
        service,
        *,
        tz: str | ZoneInfo = "America/Los_Angeles",
        policy: RetryPolicy = RetryPolicy(),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        assert_guarded(service)  # refuse services not built on the guarded transport
        self._svc = service
        self._tz = tz if isinstance(tz, ZoneInfo) else ZoneInfo(tz)
        self._policy = policy
        self._sleep = sleep

    @classmethod
    def from_credentials(cls, creds, **kwargs) -> GoogleCalendarProvider:
        service = call_with_retry(
            lambda: build_service("calendar", "v3", creds, timeout=HTTP_TIMEOUT_SECONDS)
        )
        return cls(service, **kwargs)

    def list_events(self, start: datetime, end: datetime) -> list[Event]:
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("start/end must be timezone-aware")
        events: list[Event] = []
        page_token = None
        while True:
            resp = call_with_retry(
                lambda page_token=page_token: (
                    self._svc.events()
                    .list(
                        calendarId="primary",
                        timeMin=start.isoformat(),
                        timeMax=end.isoformat(),
                        singleEvents=True,
                        orderBy="startTime",
                        maxResults=250,
                        pageToken=page_token,
                    )
                    .execute()
                ),
                policy=self._policy,
                sleep=self._sleep,
            )
            events += [parse_event(i, self._tz) for i in resp.get("items", [])]
            page_token = resp.get("nextPageToken")
            if not page_token:
                return events

    def busy_intervals(self, start: datetime, end: datetime) -> list[Interval]:
        return busy_from_events(self.list_events(start, end), start, end)
