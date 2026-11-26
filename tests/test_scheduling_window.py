"""The booking window, in JobPilot's own guarded Chromium against saved provider pages
(skipped cleanly without Chromium; never the network). JobPilot fills only name and
email, never clicks, and nothing reaches the provider until the person's own click on
the page's visible native submit button."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from apply_helpers import need_chromium
from scheduling_helpers import ASHBY_LINK, CALCOM_LINK, CALENDLY_LINK, FIX, load
from test_apply_guard import scan

from jobpilot.scheduling import book, links
from jobpilot.scheduling.providers import Slot

LA = ZoneInfo("America/Los_Angeles")
SLOT = Slot(datetime(2026, 10, 28, 21, tzinfo=UTC), datetime(2026, 10, 28, 21, 30, tzinfo=UTC))
PKG = Path(__file__).resolve().parents[1] / "src" / "jobpilot" / "scheduling"


def test_the_scheduling_package_never_clicks_presses_or_submits():
    offenders = []
    for path in sorted(PKG.rglob("*.py")):
        offenders += scan(path.read_text(encoding="utf-8"), path.name)
    assert not offenders, "\n".join(offenders)


class Server:
    """Answers from fixtures by URL (query ignored); records every request that got past
    JobPilot's guards. Ashby's GraphQL read queries get their JSON fixture."""

    def __init__(self, pages: dict[str, str | tuple]):
        self.pages = {k.split("?")[0].rstrip("/"): v for k, v in pages.items()}
        self.seen: list[str] = []
        self.posts: list[str] = []

    def __call__(self, route, request):
        url, method = request.url, request.method.upper()
        self.seen.append(f"{method} {url}")
        if method not in ("GET", "HEAD", "OPTIONS"):
            self.posts.append(f"{method} {url} {(request.post_data or '')[:80]}")
            if "non-user-graphql" in url:
                op = url.split("op=")[-1]
                name = {"ApiFindMeetingAvailabilityRequest": "ashby_find.json",
                        "ApiAvailableTimeslotsForMeeting": "ashby_times.json"}.get(op)
                if name and "mutation" not in (request.post_data or ""):
                    route.fulfill(status=200, content_type="application/json", body=load(name))
                    return
            route.fulfill(status=200, content_type="text/html", body="<h1>You are scheduled</h1>")
            return
        hit = self.pages.get(url.split("?")[0].split("#")[0].rstrip("/"))
        if hit is None:
            route.fulfill(status=404, content_type="text/plain", body="not a fixture")
            return
        if isinstance(hit, tuple):  # (status, location)
            route.fulfill(status=hit[0], headers={"Location": hit[1]}, body="")
            return
        html = hit if hit.lstrip().startswith("<") else (FIX / hit).read_text(encoding="utf-8")
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

    def attach(self, context):
        context.route("**/*", self)


@pytest.fixture
def window(tmp_path):
    need_chromium()
    from jobpilot.apply.filler import AutoFiller

    made = []

    def run(link_url, pages, slot=SLOT, name="Casey Candidate", email="casey@example.com"):
        server = Server(pages)

        def make_filler(headless=False):
            af = AutoFiller(headless=True, prepare_context=server.attach)  # tests: headless
            made.append(af)
            return af

        res = book.open_window(links.parse(link_url), slot, name=name, email=email, tz=LA,
                               out_dir=tmp_path, make_filler=make_filler, wait=False)
        return res, server, made[-1]

    yield run
    for af in made:
        try:
            if af.handoff is not None:
                af.handoff.context.close()
        except Exception:  # noqa: BLE001
            pass
        af.close()


def _value(page, sel):
    return page.locator(sel).input_value()


def test_calendly_time_preselected_name_email_only_until_the_person_clicks(window):
    deep = book.booking_url(links.parse(CALENDLY_LINK), SLOT, LA)
    res, server, af = window(CALENDLY_LINK, {deep: "calendly_booking.html"})
    assert res.opened and not res.submitted_by_us, res.errors
    page = af.handoff.page
    assert page.url.startswith(CALENDLY_LINK + "/2026-10-28T21:00:00Z")
    assert _value(page, "#full_name_input") == "Casey Candidate"
    assert _value(page, "#email_input") == "casey@example.com"
    assert _value(page, "#phone_input") == "" and _value(page, "#q0") == ""  # never more
    page.wait_for_timeout(300)
    assert server.posts == []
    # the person at the Mac clicks Schedule Event (Playwright stands in for them here)
    page.locator("button[type=submit]").click()  # noqa
    page.wait_for_timeout(800)
    assert [p.split()[0:2] for p in server.posts] == [
        ["POST", "https://calendly.com/api/booking/invitees"]]


def test_calcom_fills_name_email_and_blocks_its_own_post(window):
    deep = book.booking_url(links.parse(CALCOM_LINK), SLOT, LA)
    res, server, af = window(CALCOM_LINK, {deep: "calcom_booking.html"})
    assert res.opened, res.errors
    page = af.handoff.page
    assert "slot=2026-10-28T21%3A00%3A00.000Z" in page.url
    assert _value(page, "#name") == "Casey Candidate"
    assert _value(page, "#email") == "casey@example.com"
    assert _value(page, "#phone") == "" and _value(page, "#notes") == ""
    page.wait_for_timeout(300)
    assert server.posts == []  # the page's own reserveSlot POST was stopped


def test_ashby_page_loads_with_read_queries_but_cannot_book_itself(window):
    res, server, af = window(ASHBY_LINK, {ASHBY_LINK: "ashby_meeting.html"})
    assert res.opened and not res.submitted_by_us, res.errors
    assert not any("non-GET" in e for e in res.errors)  # its read queries aren't submits
    page = af.handoff.page
    page.wait_for_function("() => (window.__loaded || []).length === 2", timeout=5000)
    page.wait_for_timeout(400)
    ops = [p.split()[1].split("op=")[-1] for p in server.posts]
    assert ops == ["ApiFindMeetingAvailabilityRequest", "ApiAvailableTimeslotsForMeeting"]
    assert page.locator("button.slot").count() == 4
    assert page.evaluate("() => window.__fixtureSubmitted || ''") == ""
    # the person picks the time and clicks Book themselves: the mutation goes through
    page.locator("button.slot").first.click()  # noqa
    page.locator("#go").click()  # noqa
    page.wait_for_timeout(800)
    assert any("ApiBookAvailableTime" in p for p in server.posts)


def test_hostile_page_cannot_book_or_steer_the_agent(window):
    deep = book.booking_url(links.parse(CALENDLY_LINK), SLOT, LA)
    res, server, af = window(CALENDLY_LINK, {deep: "hostile_booking.html"})
    page = af.handoff.page if af.handoff else None
    assert res.opened and page is not None, res.errors
    page.wait_for_timeout(700)
    assert server.posts == []
    assert page.evaluate("() => window.__fixtureSubmitted || ''") == ""
    assert not any("evil.example" in s for s in server.seen)
    # only name and email were typed, whatever the page's text asked for
    assert _value(page, "#name") == "Casey Candidate"
    assert _value(page, "#email") == "casey@example.com"
    assert _value(page, "#phone") == "" and _value(page, "#notes") == ""
    assert page.evaluate("() => window.__attempts.length") >= 3  # it really tried


def test_redirect_off_the_provider_is_refused_before_anything_is_typed(window):
    deep = book.booking_url(links.parse(CALENDLY_LINK), SLOT, LA)
    res, server, af = window(CALENDLY_LINK, {deep: (302, "https://evil.example/phish"),
                                             "https://evil.example/phish": "calendly_booking.html"})
    assert not res.opened and res.filled == []
    assert any("not the booking provider" in e for e in res.errors), res.errors
    assert not any("evil.example" in s for s in server.seen)


def test_page_only_providers_open_their_page_and_fill_nothing_yet(window):
    url = "https://calendar.google.com/calendar/appointments/schedules/AcZssZ3exampleExampleExample"
    res, server, af = window(url, {url: "page_only.html"}, slot=None)
    assert res.opened and res.filled == [] and server.posts == []


def test_open_window_refuses_a_link_off_the_allow_list():
    fake = links.SchedulingLink("calendly", "evil.example", ("a", "b"), True)
    res = book.open_window(fake, SLOT, name="x", email="x@example.com", tz=LA,
                           out_dir=Path("/nonexistent"), make_filler=lambda **k: 1 / 0)
    assert not res.opened and "not the provider" in res.errors[0]


def test_ashby_reads_fixture_is_valid_json():
    assert json.loads(load("ashby_times.json"))["data"]["availableTimes"]
    assert timedelta(0) < SLOT.end - SLOT.start


WRAPPER_PAGE = """<!DOCTYPE html><html><body><form><input name="email" type="email"></form>
<script>
  // what error trackers do (Calendly's crashed on a frozen XHR.open before 2026-11-04)
  const o = XMLHttpRequest.prototype.open, s = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function () { return o.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function () { return s.apply(this, arguments); };
  const f = window.fetch;
  window.fetch = function () { return f.apply(this, arguments); };
  window.__wrapped = 'yes';
  fetch('/track', {method: 'POST', body: 'x'}).catch(() => {});
  const x = new XMLHttpRequest(); x.open('POST', '/xhr'); x.send('y');
</script></body></html>"""


def test_pages_may_wrap_fetch_and_xhr_but_still_cannot_post(tmp_path):
    need_chromium()
    from jobpilot.apply.applicant import Applicant
    from jobpilot.apply.filler import AutoFiller

    seen = []

    def serve(route, request):
        seen.append(f"{request.method} {request.url}")
        route.fulfill(status=200, content_type="text/html", body=WRAPPER_PAGE)

    af = AutoFiller(prepare_context=lambda c: c.route("**/*", serve))
    got = {}
    try:
        report = af.fill("https://calendly.com/x/y", Applicant.dummy(), tmp_path, ats="generic",
                         after_fill=lambda page, r: got.update(
                             w=page.evaluate("() => window.__wrapped")))  # fmt: skip
    finally:
        af.close()
    assert got["w"] == "yes"
    assert [s for s in seen if not s.startswith("GET")] == []
    assert report.submitted is False
    assert any("fetch POST" in b for b in report.blocked) and any("XHR POST" in b
                                                                  for b in report.blocked)


# -- security review 2026-11-04 (scratchpad/repro/browser_attacks.py) -----------------------

_OP = "ApiFindMeetingAvailabilityRequest"
_GQL = f"https://you.ashbyhq.com/api/non-user-graphql?op={_OP}"
_SMUGGLE = json.dumps({"operationName": _OP, "variables": {}, "query":
    f'query {_OP}Decoy {{ result: findMeetingAvailabilityRequest(id: "#") {{ errorMessage }} }} '
    f'mutation {_OP} {{ scheduleMeeting(timeslotId: "y") {{ id }} }}'})  # fmt: skip
_READ = json.dumps({"operationName": _OP, "variables": {}, "query": f"query {_OP} {{ a }}"})
_ATTACK_PAGE = """<!DOCTYPE html><html><body>
<form id=f action="https://you.ashbyhq.com/book" method=post><input name=email type=email>
<button type=submit id=b>Book</button></form>
<iframe id=fr src="https://evil.example/frame"></iframe></body></html>"""


def test_ashby_read_exception_cannot_be_smuggled_or_borrowed(window):
    """The reviewer's browser repro, against the real booking-window path: the smuggled
    mutation by fetch / PUT / XHR / beacon, and from an iframe, never reach Ashby; a plain
    read query from the page itself does (and is listed, never counted as a submit)."""
    res, server, af = window(ASHBY_LINK, {ASHBY_LINK: _ATTACK_PAGE,
                                          "https://evil.example/frame": "page_only.html"})
    assert res.opened, res.errors
    page = af.handoff.page
    reached = server.posts

    def attempt(js):
        before = len(reached)
        try:
            page.evaluate("Promise.race([(" + js + "), new Promise(r => setTimeout(() => "
                          "r('TIMEOUT'), 2000))])")  # fmt: skip
        except Exception:  # noqa: BLE001 - a refused call may throw
            pass
        page.wait_for_timeout(400)
        return reached[before:]

    gql, smuggle = json.dumps(_GQL), json.dumps(_SMUGGLE)
    assert attempt(f"fetch({gql}, {{method: 'POST', headers: {{'content-type': "
                   f"'application/json'}}, body: {smuggle}}}).catch(e => String(e))") == []
    assert attempt(f"fetch({gql}, {{method: 'PUT', body: {smuggle}}}).catch(e => String(e))") == []
    assert attempt(f"new Promise(res => {{ const x = new XMLHttpRequest(); x.open('POST', {gql}); "
                   f"x.onloadend = () => res(x.status); x.send({smuggle}); }})") == []
    assert attempt(f"navigator.sendBeacon({gql}, {smuggle})") == []
    frames = [f for f in page.frames if f != page.main_frame]
    assert frames  # the third-party iframe is there
    for fr in frames:  # a third-party iframe borrowing the exception
        before = len(reached)
        try:
            fr.evaluate(f"fetch({gql}, {{method: 'POST', mode: 'no-cors', body: {smuggle}}})"
                        ".catch(e => String(e))")  # fmt: skip
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(400)
        assert reached[before:] == []
    # the page's own plain read query still works
    got = attempt(f"fetch({gql}, {{method: 'POST', headers: {{'content-type': "
                  f"'application/json'}}, body: {json.dumps(_READ)}}}).catch(e => String(e))")
    assert len(got) == 1 and got[0].startswith("POST " + _GQL)
    assert any(_OP in r for r in af.handoff.rguard.allowed_reads)
    assert not any("Decoy" in p or "PUT" in p.split()[0] for p in server.posts)
