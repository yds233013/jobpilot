from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from conftest import guarded_service

from jobpilot.calendar.base import CalendarProvider, Event, Interval, merge_intervals
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.calendar.gcal import GoogleCalendarProvider, parse_event

LA = ZoneInfo("America/Los_Angeles")


def la(*args):
    return datetime(*args, tzinfo=LA)


ITEMS = [
    {
        "id": "e1",
        "summary": "Standup",
        "start": {"dateTime": "2026-11-02T09:00:00-08:00"},
        "end": {"dateTime": "2026-11-02T09:30:00-08:00"},
    },
    {
        "id": "e2",
        "summary": "Declined sync",
        "start": {"dateTime": "2026-11-02T10:00:00-08:00"},
        "end": {"dateTime": "2026-11-02T11:00:00-08:00"},
        "attendees": [{"email": "me@x", "self": True, "responseStatus": "declined"}],
    },
    {
        "id": "e3",
        "summary": "OOO",
        "start": {"date": "2026-11-03"},
        "end": {"date": "2026-11-04"},
        "transparency": "opaque",
    },
    {
        "id": "e4",
        "summary": "Birthday",
        "start": {"date": "2026-11-02"},
        "end": {"date": "2026-11-03"},
        "transparency": "transparent",
    },
    {
        "id": "e5",
        "summary": "Cancelled",
        "status": "cancelled",
        "start": {"dateTime": "2026-11-02T13:00:00Z"},
        "end": {"dateTime": "2026-11-02T14:00:00Z"},
    },
    {
        "id": "e6",
        "summary": "Home",
        "eventType": "workingLocation",
        "start": {"date": "2026-11-02"},
        "end": {"date": "2026-11-03"},
    },
    {
        "id": "e7",
        "summary": "Lunch",
        "start": {"dateTime": "2026-11-02T12:00:00", "timeZone": "America/Los_Angeles"},
        "end": {"dateTime": "2026-11-02T12:45:00", "timeZone": "America/Los_Angeles"},
        "organizer": {"self": True},
    },
]


def test_parse_all_day_event_in_user_tz():
    e = parse_event(ITEMS[2], LA)
    assert e.all_day and e.start == la(2026, 11, 3) and e.end == la(2026, 11, 4)
    assert e.is_busy


def test_busy_rules():
    events = {i["id"]: parse_event(i, LA) for i in ITEMS}
    assert events["e1"].is_busy
    assert not events["e2"].is_busy  # declined
    assert not events["e4"].is_busy  # transparent all-day
    assert not events["e5"].is_busy  # cancelled
    assert not events["e6"].is_busy  # working location
    assert events["e7"].is_busy and events["e7"].my_response == "accepted"
    assert events["e7"].start == la(2026, 11, 2, 12)


def test_gcal_provider_pages_and_computes_busy():
    svc = guarded_service()
    ex = svc.events.return_value.list.return_value.execute
    ex.side_effect = [{"items": ITEMS[:3], "nextPageToken": "n"}, {"items": ITEMS[3:]}]
    cal = GoogleCalendarProvider(svc, tz=LA, sleep=lambda s: None)
    assert isinstance(cal, CalendarProvider)
    start, end = la(2026, 11, 2), la(2026, 11, 3, 12)
    busy = cal.busy_intervals(start, end)
    kw = svc.events.return_value.list.call_args_list[0].kwargs
    assert kw["calendarId"] == "primary" and kw["singleEvents"] is True
    assert svc.events.return_value.list.call_args_list[1].kwargs["pageToken"] == "n"
    assert busy == [
        Interval(la(2026, 11, 2, 9), la(2026, 11, 2, 9, 30)),
        Interval(la(2026, 11, 2, 12), la(2026, 11, 2, 12, 45)),
        Interval(la(2026, 11, 3), la(2026, 11, 3, 12)),  # OOO clipped to the window
    ]


def test_merge_and_fake():
    a = Interval(la(2026, 1, 5, 9), la(2026, 1, 5, 10))
    b = Interval(la(2026, 1, 5, 9, 30), la(2026, 1, 5, 11))
    c = Interval(la(2026, 1, 5, 11), la(2026, 1, 5, 12))
    assert merge_intervals([c, b, a]) == [Interval(a.start, c.end)]
    fake = FakeCalendarProvider([Event("x", "x", a.start, a.end)])
    assert fake.busy_intervals(a.start - timedelta(hours=1), a.end) == [a]
