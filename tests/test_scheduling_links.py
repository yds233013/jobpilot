"""Scheduling links: the allow-list, the providers' JSON readers (saved fixtures, $0, no
network), free-time matching with time zones and DST."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from scheduling_helpers import (
    ASHBY_ID,
    ASHBY_LINK,
    CALCOM_LINK,
    CALENDLY_LINK,
    GOOGLE_LINK,
    HUBSPOT_LINK,
    FakeFetch,
    json_body,
)

from jobpilot.calendar.base import Interval
from jobpilot.config import WorkingHours
from jobpilot.errors import SendBlockedError
from jobpilot.scheduling import links, match, providers
from jobpilot.scheduling.book import booking_url
from jobpilot.scheduling.providers import NotReadable, SchedulingError, Slot, read_availability

LA = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 10, 27, 16, 0, tzinfo=UTC)  # Tue 9:00 AM PDT; US DST ends Sun Nov 1
END = NOW + timedelta(days=14)
HOURS = WorkingHours()  # 9-5 Mon-Fri


# -- detection / allow-list -----------------------------------------------------------------


def test_finds_each_provider_in_an_email():
    body = (f"Hi! book a time on his calendar here {ASHBY_LINK}. Or Calendly: <{CALENDLY_LINK}>, "
            f"cal: {CALCOM_LINK}?month=2026-11, HubSpot ({HUBSPOT_LINK}), Google: {GOOGLE_LINK}\n"
            "short: https://calendar.app.google/AbC123xyz and GoodTime "
            "https://app.goodtime.io/candidate/self-schedule/abc123.")
    got = {(x.provider, x.readable) for x in links.find_links(body)}
    assert got == {("ashby", True), ("calendly", True), ("calcom", True), ("hubspot", True),
                   ("google", False), ("goodtime", False)}  # fmt: skip
    ashby = links.find_links(body)[0]
    assert ashby.url == ASHBY_LINK and ashby.ids == (ASHBY_ID,)


@pytest.mark.parametrize("bad", [
    "https://calendly.com.evil.example/riley/intro",  # lookalike suffix
    "https://evil.example/calendly.com/riley/intro",  # host in the path
    "https://calendly.com@evil.example/riley/intro",  # user info
    "https://riley@calendly.com/riley/intro",
    "http://calendly.com/riley/intro",  # not https
    "https://calendly.com:8443/riley/intro",  # odd port
    "https://xn--calendl-u2a.com/riley/intro",  # punycode lookalike
    "https://calendIy.com/riley/intro",  # capital i (still a different host)
    "https://cаlendly.com/riley/intro",  # Cyrillic a
    "https://calendly.com/riley/intro/../../evil",
    "https://calendly.com/%2e%2e/intro",
    "https://calendly.com/app/login",  # Calendly's own app pages
    "https://calendly.com/riley",  # no event
    "https://you.ashbyhq.com/meeting/not-a-uuid/",
    "https://jobs.ashbyhq.com/meeting/" + ASHBY_ID,  # not the meetings host
    "https://evil-ashbyhq.com/meeting/" + ASHBY_ID,
    "https://cal.com/api/trpc",  # Cal.com's API, not a booking page
    "https://meetings.hubspot.com.evil.example/avery",
    "https://bit.ly/3xYzAbc",  # a shortener: never followed
    "javascript:alert(1)",
])  # fmt: skip
def test_rejects_anything_off_the_allow_list(bad):
    assert links.parse(bad) is None
    assert links.find_links(f"book here {bad} thanks") == []


def test_canonical_url_drops_the_query_and_fragment():
    link = links.parse(CALENDLY_LINK + "?utm_source=x&redirect=https://evil.example#frag")
    assert link.url == CALENDLY_LINK


# -- readers ------------------------------------------------------------------------------


def test_calendly_reads_open_times_in_utc_across_dst():
    f = FakeFetch()
    av = read_availability(links.parse(CALENDLY_LINK), start=NOW, end=END, fetch=f)
    assert [m for m, _ in f.calls] == ["GET", "GET"]
    assert f.query(0) == {"event_type_slug": "intro-30", "profile_slug": "riley-recruiter-example"}
    assert f.query(1)["timezone"] == "UTC"
    assert av.duration_minutes == 30 and av.host_name == "Riley Recruiter"
    starts = [s.start for s in av.slots]
    # "unavailable", naive ("12:00:00" with no zone) and junk times are dropped
    assert datetime(2026, 11, 3, 12, tzinfo=UTC) not in starts
    assert datetime(2026, 10, 28, 15, tzinfo=UTC) in starts  # 11:00 -04:00 (EDT)
    assert datetime(2026, 11, 2, 16, tzinfo=UTC) in starts  # 11:00 -05:00 (EST, after DST)
    assert all(s.end - s.start == timedelta(minutes=30) for s in av.slots)
    assert all(s.start.tzinfo == UTC for s in av.slots)


def test_calcom_ashby_hubspot_read_their_fixtures():
    f = FakeFetch()
    cal = read_availability(links.parse(CALCOM_LINK), start=NOW, end=END, fetch=f)
    assert cal.duration_minutes == 30 and cal.host_name == "Morgan Hiring"
    assert cal.slots[0].start == datetime(2026, 10, 28, 15, 30, tzinfo=UTC)
    ash = read_availability(links.parse(ASHBY_LINK), start=NOW, end=END, fetch=f)
    assert [s.ref for s in ash.slots] == ["ts_01", "ts_02", "ts_03", "ts_04"]
    assert ash.title == "Intro with Jamie (Example Co)" and ash.host_name == "Jamie Example"
    ashby_q = [u for m, u in f.calls if "ashbyhq" in u]
    assert all("mutation" not in u for u in ashby_q) and len(ashby_q) == 2
    hub = read_availability(links.parse(HUBSPOT_LINK), start=NOW, end=END, fetch=f)
    assert hub.duration_minutes == 30 and hub.host_name == "Avery Example"
    assert len(hub.slots) == 4
    assert {m for m, _ in f.calls} == {"GET"}  # reads only, ever


def test_ashby_link_already_booked_or_invalid():
    f = FakeFetch({("you.ashbyhq.com", "ApiFindMeetingAvailabilityRequest"): "ashby_booked.json"})
    av = read_availability(links.parse(ASHBY_LINK), start=NOW, end=END, fetch=f)
    assert av.slots == [] and "already used" in av.note
    f = FakeFetch({("you.ashbyhq.com", "ApiFindMeetingAvailabilityRequest"): "ashby_invalid.json"})
    with pytest.raises(SchedulingError, match="isn't valid"):
        read_availability(links.parse(ASHBY_LINK), start=NOW, end=END, fetch=f)


def test_page_only_providers_say_so():
    for url in (GOOGLE_LINK, "https://app.goodtime.io/candidate/self-schedule/abc123",
                "https://calendly.com/d/abc-def-ghi/30-minute-chat"):
        with pytest.raises(NotReadable):
            read_availability(links.parse(url), start=NOW, end=END, fetch=FakeFetch())


def test_a_redirect_is_never_followed():
    f = FakeFetch({("calendly.com", "/api/booking/event_types/lookup"):
                   (302, {"location": "https://evil.example/x"}, b"")})  # fmt: skip
    with pytest.raises(SchedulingError, match="redirect"):
        read_availability(links.parse(CALENDLY_LINK), start=NOW, end=END, fetch=f)
    assert len(f.calls) == 1  # nothing fetched at the Location


def test_ids_from_a_response_are_checked_before_use():
    """A response can't steer the next request off the allow-list or onto another path."""
    f = FakeFetch({("calendly.com", "/api/booking/event_types/lookup"):
                   json_body({"uuid": "../../../evil", "duration": 30})})  # fmt: skip
    with pytest.raises(SchedulingError):
        read_availability(links.parse(CALENDLY_LINK), start=NOW, end=END, fetch=f)
    assert len(f.calls) == 1


def test_public_allow_list_has_only_reads_for_scheduling():
    from jobpilot.send_guard import PUBLIC_ALLOWED, check_public_request

    sched = [x for x in PUBLIC_ALLOWED if x[1] in ("calendly.com", "cal.com", "you.ashbyhq.com",
                                                   "api.hubspot.com")]  # fmt: skip
    assert sched and all(m == "GET" for m, _, _ in sched)
    for url, method in ((CALENDLY_LINK, "GET"), (ASHBY_LINK, "GET"),
                        ("https://you.ashbyhq.com/api/non-user-graphql", "POST"),
                        ("https://calendly.com/api/booking/invitees", "POST"),
                        ("https://evil.example/api/booking/event_types/lookup", "GET")):
        with pytest.raises(SendBlockedError):
            check_public_request(url, method)


def test_ashby_read_post_allows_queries_only():
    pytest.importorskip("graphql")  # the parser behind ashby_read_post (optional extra)
    q = ("query ApiAvailableTimeslotsForMeeting($id: String!) { availableTimes: x(id: $id) "
         "{ availableTimeslots { id } } }")
    url = "https://you.ashbyhq.com/api/non-user-graphql?op=ApiAvailableTimeslotsForMeeting"
    import json

    def body(**kw):
        return json.dumps({"operationName": "ApiAvailableTimeslotsForMeeting", "variables": {},
                           "query": q, **kw})  # fmt: skip

    ok = providers.ashby_read_post
    assert ok(url, body(), "POST")
    assert not ok(url, body(query="mutation ApiAvailableTimeslotsForMeeting { book }"), "POST")
    assert not ok(url, body(query=q + " mutation X { bookAvailableTime }"), "POST")
    assert not ok(url, body(operationName="ApiBookAvailableTime"), "POST")
    assert not ok(url.replace("ApiAvailableTimeslotsForMeeting", "ApiBookAvailableTime"),
                  body(query="query ApiBookAvailableTime { x }",
                       operationName="ApiBookAvailableTime"))
    assert not ok(url.replace("you.ashbyhq.com", "evil.example"), body())
    assert not ok(url, "not json")
    assert not ok(url, body(extra="x"), "POST")


FIND = "ApiFindMeetingAvailabilityRequest"
FIND_URL = f"https://you.ashbyhq.com/api/non-user-graphql?op={FIND}"
# the real page's document (operation + fragments), trimmed
REAL_FIND = (f"query {FIND}($meetingAvailabilityRequestId: String!) {{\n  result: "
             "findMeetingAvailabilityRequest(id: $meetingAvailabilityRequestId) {\n    "
             "meetingAvailabilityRequest {\n      ...MeetingAvailabilityRequestParts\n      "
             "__typename\n    }\n    errorMessage\n    __typename\n  }\n}\n\nfragment "
             "MeetingAvailabilityRequestParts on MeetingAvailabilityRequest {\n  id\n  "
             "meetingDurationInMinutes\n  # a comment: mutation\n  __typename\n}")  # fmt: skip


def _find_body(query, **kw):
    import json

    return json.dumps({"operationName": FIND, "variables": {"meetingAvailabilityRequestId": "x"},
                       "query": query, **kw})  # fmt: skip


def test_ashby_read_post_accepts_the_real_pages_query():
    pytest.importorskip("graphql")  # the parser behind ashby_read_post (optional extra)
    assert providers.ashby_read_post(FIND_URL, _find_body(REAL_FIND), "POST")


@pytest.mark.parametrize("query", [
    # security review 2026-11-04 (scratchpad/repro/ashby_smuggle.py): a "#" inside a string
    # hid the mutation from the old comment stripper; the server runs the op named FIND
    f'query {FIND}Decoy {{ result: findMeetingAvailabilityRequest(id: "#") {{ errorMessage }} }} '
    f'mutation {FIND} {{ scheduleMeeting(meetingAvailabilityRequestId: "x", timeslotId: "y") '
    "{ id } }",
    f'query {FIND}Decoy {{ result: findMeetingAvailabilityRequest(id: """#""") '
    f'{{ errorMessage }} }} mutation {FIND} {{ x }}',
    f"mutation {FIND} {{ x }}",  # control
    f"subscription {FIND} {{ x }}",
    f"query {FIND}Decoy {{ a }}",  # name must be exactly the op (no prefix match)
    f"query {FIND} {{ a }} query {FIND}2 {{ b }}",  # exactly one operation
    "{ a }",  # anonymous
    f"query {FIND} {{ a }} type Mutation {{ x: Int }}",  # no type-system definitions
    f"query {FIND} {{ a ",  # does not parse
    f"# query {FIND} {{ a }}\nmutation {FIND} {{ x }}",
])  # fmt: skip
def test_ashby_read_post_refuses_smuggled_or_odd_documents(query):
    assert not providers.ashby_read_post(FIND_URL, _find_body(query), "POST")


def test_ashby_read_post_refuses_other_methods_params_and_extensions():
    pytest.importorskip("graphql")  # the parser behind ashby_read_post (optional extra)
    ok = providers.ashby_read_post
    good = _find_body(f"query {FIND} {{ a }}")
    assert ok(FIND_URL, good, "POST")
    for method in ("PUT", "PATCH", "GET", "DELETE", ""):
        assert not ok(FIND_URL, good, method)
    # an express-graphql style server may prefer ?query= over the body
    assert not ok(FIND_URL + "&query=mutation%20X%7Bx%7D", good, "POST")
    assert not ok(FIND_URL + "&op=" + FIND, good, "POST")
    assert not ok(FIND_URL + "#frag", good, "POST")
    # a persisted-query hash would run a document we never saw
    assert not ok(FIND_URL, _find_body(f"query {FIND} {{ a }}", extensions={
        "persistedQuery": {"version": 1, "sha256Hash": "deadbeef"}}), "POST")
    assert not ok(FIND_URL, _find_body(f"query {FIND} {{ a }}", variables="x"), "POST")
    assert not ok(FIND_URL, None, "POST")


# -- matching -------------------------------------------------------------------------------


def _slots(*starts, minutes=30):
    return [Slot(s, s + timedelta(minutes=minutes)) for s in starts]


def test_free_slots_respect_hours_buffer_lead_and_dst():
    # Fri Oct 30 9:00 PDT = 16:00Z; Mon Nov 2 9:00 PST = 17:00Z; Mon Nov 2 16:00Z is
    # 8:00 AM PST (it WOULD be 9:00 in PDT: the DST trap)
    fri9 = datetime(2026, 10, 30, 16, tzinfo=UTC)
    mon9 = datetime(2026, 11, 2, 17, tzinfo=UTC)
    mon8 = datetime(2026, 11, 2, 16, tzinfo=UTC)
    too_soon = NOW + timedelta(hours=3)  # Tue 12:00 PDT: inside hours, under 12 h ahead
    late = datetime(2026, 10, 29, 23, 45, tzinfo=UTC)  # Thu 4:45 PM PDT: ends after 5
    clash = datetime(2026, 10, 28, 18, tzinfo=UTC)  # Wed 11:00 PDT, busy 11:30-12:00
    near = datetime(2026, 10, 28, 20, tzinfo=UTC)  # Wed 1:00 PDT, busy ends 12:50 (buffer)
    w = datetime(2026, 10, 28, tzinfo=UTC)
    busy = [Interval(w.replace(hour=18, minute=30), w.replace(hour=19)),
            Interval(w.replace(hour=19, minute=20), w.replace(hour=19, minute=50))]
    got = match.free_slots(_slots(fri9, mon9, mon8, too_soon, late, clash, near), busy,
                           now=NOW, hours=HOURS, tz=LA)  # fmt: skip
    assert [s.start for s in got] == [fri9, mon9]


def test_a_user_in_another_zone_gets_their_own_hours():
    ny = ZoneInfo("America/New_York")
    s = datetime(2026, 10, 28, 13, tzinfo=UTC)  # 9:00 AM EDT, 6:00 AM PDT
    assert match.free_slots(_slots(s), [], now=NOW, hours=HOURS, tz=ny) != []
    assert match.free_slots(_slots(s), [], now=NOW, hours=HOURS, tz=LA) == []
    tokyo = ZoneInfo("Asia/Tokyo")
    t = datetime(2026, 10, 29, 1, tzinfo=UTC)  # Thu 10:00 JST
    label = match.button_label(Slot(t, t + timedelta(minutes=30)), tokyo)
    assert label == "Thu Oct 29, 10:00 AM JST"


def test_labels_and_pick_spread_across_days():
    s = [datetime(2026, 10, 28, 21, tzinfo=UTC), datetime(2026, 10, 28, 21, 30, tzinfo=UTC),
         datetime(2026, 10, 29, 17, tzinfo=UTC), datetime(2026, 11, 2, 22, tzinfo=UTC)]
    picked = match.pick(_slots(*s), LA)
    assert [p.start for p in picked] == [s[0], s[2], s[3]]
    assert match.button_label(picked[0], LA) == "Wed Oct 28, 2:00 PM PT"
    assert match.slot_words(picked[2], LA) == "Mon Nov 2, 2:00 - 2:30 PM PT"  # PST, still PT


def test_booking_urls_preselect_on_the_providers_host():
    slot = _slots(datetime(2026, 11, 2, 22, tzinfo=UTC))[0]
    u = booking_url(links.parse(CALENDLY_LINK), slot, LA)
    assert u == (CALENDLY_LINK + "/2026-11-02T22:00:00Z?month=2026-11&date=2026-11-02")
    u = booking_url(links.parse(CALCOM_LINK), slot, LA)
    assert u.startswith(CALCOM_LINK + "?") and "slot=2026-11-02T22%3A00%3A00.000Z" in u
    assert booking_url(links.parse(ASHBY_LINK), slot, LA) == ASHBY_LINK
    late = _slots(datetime(2026, 11, 3, 6, 30, tzinfo=UTC))[0]  # 10:30 PM PST on Nov 2
    assert "date=2026-11-02" in booking_url(links.parse(CALENDLY_LINK), late, LA)


def test_work_hours_defaults_are_9_to_5():
    assert HOURS.start == time(9) and HOURS.end == time(17)
