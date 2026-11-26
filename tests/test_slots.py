from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from jobpilot.calendar.base import Interval
from jobpilot.calendar.slots import find_free_slots
from jobpilot.config import WorkingHours

LA = ZoneInfo("America/Los_Angeles")
HOURS = WorkingHours()  # 09:00-17:00 Mon-Fri
EARLY = datetime(2020, 1, 1, tzinfo=UTC)  # a "now" safely in the past


def la(*args):
    return datetime(*args, tzinfo=LA)


def loc(dt):
    return dt.astimezone(LA)


def slots(busy=(), start=None, end=None, minutes=30, **kw):
    kw.setdefault("now", EARLY)
    return find_free_slots(
        list(busy), start, end, timedelta(minutes=minutes), kw.pop("hours", HOURS), LA, **kw
    )


def test_basic_day_with_buffer():
    busy = [Interval(la(2026, 10, 27, 10), la(2026, 10, 27, 11))]
    out = slots(busy, la(2026, 10, 27, 0), la(2026, 10, 27, 23, 59), max_slots=50)
    starts = [loc(s.start).strftime("%H:%M") for s in out]
    # 15-min buffer blocks 09:45-11:15
    assert starts[:3] == ["09:00", "11:15", "11:45"]
    assert "09:30" not in starts and "10:00" not in starts and "11:00" not in starts
    assert out[-1].end == la(2026, 10, 27, 16, 45)  # 16:45-17:15 would overrun 17:00
    assert all(s.end - s.start == timedelta(minutes=30) for s in out)
    for s in out:
        for b in busy:
            buf = timedelta(minutes=15)
            assert s.end + buf <= b.start or s.start - buf >= b.end


def test_zero_buffer_allows_back_to_back():
    busy = [Interval(la(2026, 10, 27, 10), la(2026, 10, 27, 11))]
    out = slots(busy, la(2026, 10, 27, 9), la(2026, 10, 27, 12), buffer_minutes=0)
    assert [loc(s.start).strftime("%H:%M") for s in out] == ["09:00", "09:30", "11:00", "11:30"]


def test_dst_week_keeps_local_working_hours():
    # Fri Oct 30 (PDT, UTC-7) .. Tue Nov 3 (PST, UTC-8); DST ends Sun Nov 1 2026.
    out = slots(start=la(2026, 10, 30), end=la(2026, 11, 4), minutes=60, max_slots=100)
    days = sorted({loc(s.start).date().isoformat() for s in out})
    assert days == ["2026-10-30", "2026-11-02", "2026-11-03"]  # weekend skipped
    by_day = {d: [s for s in out if loc(s.start).date().isoformat() == d] for d in days}
    for d, day_slots in by_day.items():
        assert len(day_slots) == 8, d
        assert loc(day_slots[0].start).time() == time(9)
        assert loc(day_slots[-1].end).time() == time(17)
    fri, mon = by_day["2026-10-30"][0].start, by_day["2026-11-02"][0].start
    assert fri.astimezone(UTC).hour == 16  # 09:00 PDT
    assert mon.astimezone(UTC).hour == 17  # 09:00 PST
    assert all(s.end - s.start == timedelta(hours=1) for s in out)


def test_fall_back_night_has_an_extra_real_hour():
    hours = WorkingHours(start=time(0), end=time(6), days=frozenset(range(7)))
    out = slots(
        start=la(2026, 11, 1),
        end=la(2026, 11, 1, 12),
        minutes=60,
        hours=hours,
        buffer_minutes=0,
        max_slots=100,
    )
    # 00:00-06:00 local on Nov 1 spans 7 real hours (01:00-02:00 happens twice)
    assert len(out) == 7
    assert all(s.end - s.start == timedelta(hours=1) for s in out)
    starts = [s.start for s in out]
    assert starts == sorted(set(starts))
    # the repeated 01:00 hour shows up once as PDT and once as PST
    assert [loc(s).strftime("%H:%M %Z") for s in starts][1:3] == ["01:00 PDT", "01:00 PST"]


def test_spring_forward_night_loses_an_hour():
    hours = WorkingHours(start=time(0), end=time(6), days=frozenset(range(7)))
    out = slots(
        start=la(2027, 3, 14),
        end=la(2027, 3, 14, 12),
        minutes=60,
        hours=hours,
        buffer_minutes=0,
        max_slots=100,
    )
    assert len(out) == 5


def test_never_returns_past_slots_and_aligns_to_quarter_hour():
    now = la(2026, 10, 27, 10, 7).astimezone(UTC)
    out = slots(start=la(2026, 10, 27), end=la(2026, 10, 27, 23), now=now)
    assert out[0].start == la(2026, 10, 27, 10, 15)
    assert all(s.start >= now for s in out)


def test_window_entirely_in_past_returns_nothing():
    now = datetime(2026, 10, 28, tzinfo=UTC)
    assert slots(start=la(2026, 10, 20), end=la(2026, 10, 21), now=now) == []


def test_max_slots_and_results_are_utc():
    out = slots(start=la(2026, 10, 27), end=la(2026, 10, 31), max_slots=3)
    assert len(out) == 3
    assert all(s.start.tzinfo is UTC and s.end.tzinfo is UTC for s in out)


def test_busy_spanning_multiple_days_and_in_other_tz():
    busy = [Interval(datetime(2026, 10, 27, 0, tzinfo=UTC), datetime(2026, 10, 28, 23, tzinfo=UTC))]
    out = slots(busy, la(2026, 10, 27), la(2026, 10, 29, 23), max_slots=1)
    # busy until Oct 28 16:00 PDT, +15 min buffer
    assert out[0].start == la(2026, 10, 28, 16, 15)


def test_validation():
    with pytest.raises(ValueError):
        find_free_slots(
            [], datetime(2026, 1, 1), datetime(2026, 1, 2), timedelta(minutes=30), HOURS, LA
        )
    with pytest.raises(ValueError):
        slots(start=la(2026, 1, 1), end=la(2026, 1, 2), minutes=0)
    assert slots(start=la(2026, 1, 5), end=la(2026, 1, 6), max_slots=0) == []
