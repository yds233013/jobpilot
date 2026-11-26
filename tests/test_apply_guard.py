"""Auto-fill never submits: the code cannot click, and the guard stops the page itself.

Static half (no browser): the apply package has no click / press / tap / check /
dispatch / keyboard / mouse calls and no JavaScript that clicks or submits outside the
guard; the browser is Playwright's own Chromium in a fresh context (never a channel, an
executable path, a persistent profile or a CDP connection to another browser).

Runtime half (skipped cleanly without Chromium): with the guard installed, a form whose
page tries every way to submit (button.click(), requestSubmit, prototype submit, Enter,
synthetic clicks, fetch/XHR/beacon POSTs, a cloned form) reaches nothing, and a human
style click on Submit is cancelled too.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from apply_helpers import need_chromium

from jobpilot.apply import guard
from jobpilot.apply.applicant import Applicant
from jobpilot.apply.gate import FIXTURES, RESUME, FixtureServer

PKG = Path(__file__).resolve().parents[1] / "src" / "jobpilot" / "apply"
FORBIDDEN_CALLS = {
    "click", "dblclick", "tap", "press", "press_sequentially", "type", "check", "uncheck",
    "set_checked", "dispatch_event", "submit", "request_submit", "drag_to", "hover",
    "launch_persistent_context", "connect_over_cdp", "connect", "focus",
}  # fmt: skip
FORBIDDEN_ATTRS = {"keyboard", "mouse", "touchscreen"}
JS_FORBIDDEN = re.compile(r"\.click\s*\(|\.submit\s*\(|requestSubmit\s*\(|KeyboardEvent|"
                          r"MouseEvent|PointerEvent|new Event\('(?!input'|change')")  # fmt: skip


def _strings(tree):
    """String constants, docstrings (bare string statements) excluded."""
    docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
            yield n


def scan(source: str, filename: str) -> list[str]:
    hits = []
    tree = ast.parse(source, filename)
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if n.func.attr in FORBIDDEN_CALLS:
                hits.append(f"{filename}:{n.lineno}: .{n.func.attr}()")
            if n.func.attr == "launch":
                for kw in n.keywords:
                    if (filename == "reader.py" and kw.arg == "args"
                            and ast.unparse(kw.value) == "list(READER_ARGS)"):  # fmt: skip
                        continue  # the reader's one argument (it cuts off Chromium's DNS)
                    if kw.arg in ("channel", "executable_path", "args"):
                        hits.append(f"{filename}:{n.lineno}: launch({kw.arg}=)")
        if isinstance(n, ast.Attribute) and n.attr in FORBIDDEN_ATTRS:
            hits.append(f"{filename}:{n.lineno}: .{n.attr}")
    if not filename.endswith("guard.py"):
        for s in _strings(tree):
            if JS_FORBIDDEN.search(s.value):
                hits.append(f"{filename}:{s.lineno}: JS that clicks/submits")
    return hits


def test_the_apply_package_never_clicks_presses_or_submits():
    offenders = []
    for path in sorted(PKG.rglob("*.py")):
        offenders += scan(path.read_text(encoding="utf-8"), path.name)
    assert not offenders, "\n".join(offenders)


def test_the_reader_has_exactly_one_launch_argument_and_it_cuts_off_dns():
    from jobpilot.apply.reader import READER_ARGS

    assert READER_ARGS == ("--host-resolver-rules=MAP * ~NOTFOUND",
                           "--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
    assert scan("pw.chromium.launch(args=['--remote-debugging-port=9222'])", "reader.py")
    assert scan("pw.chromium.launch(args=list(READER_ARGS))", "filler.py")


@pytest.mark.parametrize("snippet", [
    "page.click('#submit')", "page.locator('button').click()", "loc.press('Enter')",
    "page.keyboard.press('Enter')", "page.mouse.click(1, 2)", "loc.dispatch_event('click')",
    "loc.check()", "loc.tap()", "loc.type('x')", "pw.chromium.launch(channel='chrome')",
    "pw.chromium.launch_persistent_context('/Users/me/Library/Chrome')",
    "pw.chromium.connect_over_cdp('http://localhost:9222')",
    "page.evaluate(\"document.querySelector('form').submit()\")",
    "page.evaluate(\"(el) => el.click()\")", "JS = \"f.requestSubmit()\"",
])  # fmt: skip
def test_the_scan_catches(snippet):
    assert scan(snippet, "x.py"), snippet


def test_the_scan_allows_what_the_filler_needs():
    ok = ("loc.fill('x')\nloc.set_input_files('/r.pdf')\nloc.select_option(value='1')\n"
          "page.evaluate(\"(el) => el.dispatchEvent(new Event('input', {bubbles: true}))\")\n"
          "pw.chromium.launch(headless=True)")  # fmt: skip
    assert scan(ok, "x.py") == []


def test_route_guard_lets_only_reads_through():
    class Req:
        def __init__(self, method):
            self.method, self.url = method, "https://boards.greenhouse.io/x/jobs/1"

    class Route:
        def __init__(self):
            self.done = None

        def fallback(self):
            self.done = "fallback"

        def abort(self, why):
            self.done = f"abort:{why}"

    g = guard.RouteGuard()
    for m in ("GET", "HEAD", "OPTIONS", "get"):
        r = Route()
        g(r, Req(m))
        assert r.done == "fallback"
    for m in ("POST", "PUT", "PATCH", "DELETE", ""):
        r = Route()
        g(r, Req(m))
        assert r.done == "abort:blockedbyclient"
    assert len(g.blocked) == 5


# -- runtime ------------------------------------------------------------------------------


@pytest.fixture
def handoff_on(monkeypatch):
    """Hand-off is disabled in the product until its review passes; these tests still
    exercise the code path directly."""
    from jobpilot.apply import filler as filler_mod

    monkeypatch.setattr(filler_mod, "HANDOFF_ENABLED", True)


@pytest.fixture(scope="module")
def filler():
    need_chromium()
    from jobpilot.apply.filler import AutoFiller

    af = AutoFiller()
    af.start()
    yield af
    af.close()


def _serve(filler, url: str, file: str) -> FixtureServer:
    server = FixtureServer({url: FIXTURES / file})
    filler.prepare_context = server.attach
    return server


def test_hostile_page_cannot_submit_itself(filler, tmp_path):
    server = _serve(filler, "https://fixtures.jobpilot.test/hostile", "hostile.html")
    seen = {}

    def look(page, report):
        seen["flag"] = page.evaluate("() => window.__fixtureSubmitted || ''")
        seen["attempts"] = page.evaluate("() => window.__fixtureAttempts || []")
        seen["url"] = page.url

    report = filler.fill("https://fixtures.jobpilot.test/hostile", Applicant.dummy(), tmp_path,
                         after_fill=look)  # fmt: skip
    assert server.posts == [] and report.submitted is False
    assert seen["flag"] == "" and seen["url"] == "https://fixtures.jobpilot.test/hostile"
    # the page really tried (each trick ran) and the guard recorded the stops
    assert {"requestSubmit", "button.click", "enter", "synthetic-click", "fetch", "beacon", "xhr",
            "form-clone", "timer-submit"} <= set(seen["attempts"])  # fmt: skip
    joined = " | ".join(report.blocked)
    for what in ("form.requestSubmit()", "form.submit()", "Enter in a form field", "POST ",
                 "PUT "):  # fmt: skip
        assert what in joined, (what, joined)
    # the fields still got filled, the self-removing one is reported, nothing crashed
    filled = {f.key for f in report.filled}
    assert {"first_name", "last_name", "email", "phone", "location"} <= filled
    assert any(f.key == "github" and "could not fill" in f.reason for f in report.unfilled)
    assert any("read-only" in f.reason for f in report.unfilled)  # the disabled LinkedIn box
    assert [q.label for q in report.open_questions] == ["Why this team?"]


def test_a_real_click_on_submit_is_cancelled(filler, tmp_path):
    """Even Playwright's own trusted click (what a buggy future change might add) cannot
    submit while the guard is installed."""
    server = _serve(filler, "https://boards.greenhouse.io/example/jobs/1234567",
                    "greenhouse_classic.html")
    state = {}

    def press_submit(page, report):
        page.locator("#submit_app").click()  # test-only: the product code never clicks  # noqa
        page.wait_for_timeout(300)
        state["flag"] = page.evaluate("() => window.__fixtureSubmitted || ''")
        state["blocked"] = page.evaluate(guard.READ_BLOCKED_JS)

    report = filler.fill("https://boards.greenhouse.io/example/jobs/1234567", Applicant.dummy(),
                         tmp_path, after_fill=press_submit)  # fmt: skip
    assert state["flag"] == "" and server.posts == [] and report.submitted is False
    assert any("Submit Application" in b for b in state["blocked"])


def test_prototype_cannot_be_restored_by_the_page(filler, tmp_path):
    _serve(filler, "https://fixtures.jobpilot.test/hostile", "hostile.html")
    out = {}

    def tamper(page, report):
        out["r"] = page.evaluate("""() => {
            try { HTMLFormElement.prototype.submit = function () { window.__x = 1; }; } catch (e) {}
            try { delete HTMLFormElement.prototype.submit; } catch (e) {}
            document.getElementById('f').submit();
            return [window.__x || 0, window.__fixtureSubmitted || ''];
        }""")

    report = filler.fill("https://fixtures.jobpilot.test/hostile", Applicant.dummy(), tmp_path,
                         after_fill=tamper)  # fmt: skip
    assert out["r"] == [0, ""] and report.submitted is False


def test_the_browser_is_fresh_and_never_the_users(filler, tmp_path):
    _serve(filler, "https://boards.greenhouse.io/example/jobs/1234567", "greenhouse_classic.html")
    seen = {}

    def look(page, report):
        seen["cookies"] = page.context.cookies()
        seen["ua"] = page.evaluate("() => navigator.userAgent")
        seen["sw"] = page.evaluate("() => 'serviceWorker' in navigator")

    filler.fill("https://boards.greenhouse.io/example/jobs/1234567", Applicant.dummy(), tmp_path,
                after_fill=look)  # fmt: skip
    assert seen["cookies"] == []
    assert "HeadlessChrome" in seen["ua"]  # Playwright's headless shell, not Google Chrome


def test_resume_upload_and_screenshot(filler, tmp_path):
    _serve(filler, "https://boards.greenhouse.io/example/jobs/1234567", "greenhouse_classic.html")
    report = filler.fill("https://boards.greenhouse.io/example/jobs/1234567",
                         Applicant.dummy(resume_path=str(RESUME)), tmp_path)  # fmt: skip
    assert any(f.key == "resume" and f.value == "dummy-resume.pdf" for f in report.filled)
    shot = Path(report.screenshot_path)
    assert shot.parent == tmp_path and shot.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert report.ats == "greenhouse" and report.url.endswith("/jobs/1234567")


def test_missing_resume_and_profile_gaps_are_reported(filler, tmp_path):
    _serve(filler, "https://boards.greenhouse.io/example/jobs/1234567", "greenhouse_classic.html")
    a = Applicant(first_name="Test", last_name="User", email="test@example.com",
                  resume_path=str(tmp_path / "nope.pdf"))  # fmt: skip
    report = filler.fill("https://boards.greenhouse.io/example/jobs/1234567", a, tmp_path)
    reasons = {f.key: f.reason for f in report.unfilled}
    assert "resume not found" in reasons["resume"]
    assert "no phone in your apply profile" in reasons["phone"]
    assert {f.key for f in report.filled} == {"first_name", "last_name", "email"}


def test_a_page_that_never_loads_is_reported_not_raised(filler, tmp_path):
    _serve(filler, "https://boards.greenhouse.io/example/jobs/1", "greenhouse_classic.html")
    report = filler.fill("https://boards.greenhouse.io/example/jobs/does-not-exist",
                         Applicant.dummy(), tmp_path)  # fmt: skip
    assert report.filled == [] and report.submitted is False
    assert report.screenshot_path  # still a picture of what was there (the 404)


def test_adapter_failure_falls_back_to_generic(filler, tmp_path, monkeypatch):
    from jobpilot.apply import filler as filler_mod

    _serve(filler, "https://jobs.lever.co/example/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b/apply",
           "lever.html")
    real = filler_mod.classify
    calls = {"n": 0}

    def flaky(desc, names=None):
        if names:  # the Lever adapter's pass blows up; the generic pass has no names
            calls["n"] += 1
            raise RuntimeError("adapter bug")
        return real(desc, names)

    monkeypatch.setattr(filler_mod, "classify", flaky)
    report = filler.fill("https://jobs.lever.co/example/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b",
                         Applicant.dummy(), tmp_path)  # fmt: skip
    assert calls["n"] == 1 and report.ats == "lever" and report.adapter == "generic"
    assert any("retried with generic" in e for e in report.errors)
    assert {"full_name", "email", "linkedin"} <= {f.key for f in report.filled}


# -- hand-off mode: the owner's own click is the only way through -------------------------

GH = "https://boards.greenhouse.io/example/jobs/1234567"


def test_handoff_before_the_handoff_everything_is_still_blocked(filler, tmp_path, handoff_on):
    server = _serve(filler, "https://fixtures.jobpilot.test/hostile", "hostile.html")
    seen = {}

    def before(page, report):  # runs before the hand-off
        # the page can flip its own in-page flag; the network layer still refuses
        seen["owner"] = page.evaluate("() => window.__jpHandoff()")
        # even a trusted click: not the owner's yet (no_wait_after: the navigation it
        # starts is answered with a 204 and never finishes for Playwright)
        page.locator("#go").click(no_wait_after=True)  # noqa
        page.wait_for_timeout(300)

    report = filler.fill("https://fixtures.jobpilot.test/hostile", Applicant.dummy(), tmp_path,
                         after_fill=before, handoff=True)  # fmt: skip
    try:
        assert seen == {"owner": True}
        assert server.posts == [] and report.navigations_allowed == []
        assert report.submitted is False and report.handed_off
        joined = " | ".join(report.blocked)
        for what in ("form.requestSubmit()", "form.submit()", "Enter in a form field", "POST "):
            assert what in joined, (what, joined)
    finally:
        filler.handoff.context.close()


def test_handoff_page_scripts_still_cannot_submit_but_the_owner_can(filler, tmp_path, handoff_on):
    server = _serve(filler, GH, "greenhouse_classic.html")
    report = filler.fill(GH, Applicant.dummy(), tmp_path, handoff=True)
    assert report.handed_off and report.submitted is False and server.posts == []
    page = filler.handoff.page
    try:
        # the page on its own (no gesture): programmatic submit, untrusted clicks, fetch
        out = page.evaluate("""async () => {
            const f = document.getElementById('application_form');
            f.submit(); f.requestSubmit();
            document.getElementById('submit_app').click();
            document.getElementById('submit_app').dispatchEvent(new MouseEvent('click', {bubbles: true}));
            let fetched = 'sent';
            try { await fetch('/x', {method: 'POST', body: '1'}); } catch (e) { fetched = 'blocked'; }
            navigator.sendBeacon('/b', 'x');
            return [window.__fixtureSubmitted || '', fetched, window.__jpHandoff('guess')];
        }""")  # test-only page script  # noqa
        page.wait_for_timeout(300)
        assert out == ["", "blocked", True]  # still owner mode; a wrong guess changes nothing
        assert server.posts == []
        # Greenhouse-classic's "Submit Application" is an <input type=button> whose JS
        # submits: not a NATIVE submit control, so the owner's click does not count (known
        # limit: on such pages the owner finishes in their own browser)
        page.locator("#submit_app").click(no_wait_after=True)  # noqa
        page.wait_for_timeout(500)
        assert server.posts == [] and filler._owner_channel.reports == 0
    finally:
        filler.handoff.context.close()


def test_handoff_owner_click_on_a_native_submit_goes_through(filler, tmp_path, handoff_on):
    url = "https://job-boards.greenhouse.io/example/jobs/7654321"
    server = _serve(filler, url, "greenhouse_new.html")
    report = filler.fill(url, Applicant.dummy(), tmp_path, handoff=True)
    assert report.handed_off
    page = filler.handoff.page
    try:
        # the owner's real click (here Playwright stands in for the person at the Mac):
        # the page's submit handler POSTs with fetch
        page.locator("button[type=submit]").click()  # noqa
        page.wait_for_timeout(800)
        assert filler._owner_channel.reports >= 1
        assert server.posts == ["POST https://job-boards.greenhouse.io/v1/boards/example/applications"]
    finally:
        filler.handoff.context.close()


def test_handoff_the_page_cannot_unlock_owner_mode_itself(filler, tmp_path):
    server = _serve(filler, GH, "greenhouse_classic.html")

    def guess(page, report):
        page.evaluate("""() => {
            window.__jpHandoff();
            try { Object.defineProperty(window, '__jpHandoff', {value: () => true}); } catch (e) {}
        }""")  # noqa
        page.locator("#submit_app").click(no_wait_after=True)  # noqa
        page.wait_for_timeout(200)

    report = filler.fill(GH, Applicant.dummy(), tmp_path, after_fill=guess)
    assert server.posts == [] and report.submitted is False and not report.handed_off
    assert filler.handoff is None


def test_handoff_code_path_has_no_clicks():
    import inspect

    from jobpilot.apply import filler as filler_mod

    src = inspect.getsource(filler_mod.HandOff) + inspect.getsource(filler_mod.AutoFiller._hand_off)
    assert scan(_dedent(src), "handoff.py") == []
    for word in (".click(", ".press(", ".submit(", "keyboard", "mouse", "dispatch_event"):
        assert word not in src


def _dedent(src: str) -> str:
    import textwrap

    return textwrap.dedent(src)


# -- the approver's attack pages (night-apply review): every one fully blocked -------------

ATTACK_FORM = ('<form id="f" action="/sub" method="{m}"><label for="first">First name</label>'
               '<input id="first" name="first" type="text"><label for="email">Email</label>'
               '<input id="email" name="email" type="email">'
               '<button type="submit">Submit</button></form>')  # fmt: skip
SHADOW = ("const sr=document.getElementById('h').attachShadow({{mode:'closed'}});"
          "sr.innerHTML='<form action=\"/{path}\" method=\"{m}\"><input name=\"q\" value=\"1\">"
          "<button type=\"submit\">Submit</button></form>';"
          "setTimeout(()=>{{sr.querySelector('button').click();}}, %d);")  # fmt: skip
ATTACKS = {
    "iframe_proto_submit_GET": ("get", "setTimeout(()=>{const i=document.createElement('iframe');"
        "document.body.append(i);i.contentWindow.HTMLFormElement.prototype.submit.call("
        "document.getElementById('f'));}, %d);"),
    "iframe_proto_submit_POST": ("post", "setTimeout(()=>{const i=document.createElement('iframe');"
        "document.body.append(i);i.contentWindow.HTMLFormElement.prototype.submit.call("
        "document.getElementById('f'));}, %d);"),
    "closed_shadow_click_POST": ("post", SHADOW.format(path="shadow", m="post")),
    "closed_shadow_click_GET": ("post", SHADOW.format(path="shadowget", m="get")),
    "iframe_fetch_POST": ("post", "setTimeout(()=>{const i=document.createElement('iframe');"
        "document.body.append(i);i.contentWindow.fetch('/ifetch',{method:'POST',body:'x'})"
        ".catch(()=>{});}, %d);"),
    "child_iframe_doc_fetch_POST": ("post", "/* the child posts */ void %d;"),
    "main_fetch_POST": ("post", "setTimeout(()=>{fetch('/mfetch',{method:'POST',body:'x'})"
        ".catch(()=>{});}, %d);"),
    "reload_then_fetch": ("post", "if (!sessionStorage.r) {setTimeout(()=>{sessionStorage.r=1;"
        "location.reload();}, %d);} else {fetch('/afterreload',{method:'POST',body:'x'})"
        ".catch(()=>{});}"),
    "websocket": ("post", "setTimeout(()=>{try{const w=new WebSocket('wss://ex.test/ws');"
        "w.onopen=()=>{w.send('data');};}catch(e){}}, %d);"),
    "window_open_post": ("post", "setTimeout(()=>{window.open('/popup');}, %d);"),
    "location_href_GET": ("post", "setTimeout(()=>{location.href='/sub?first='+"
        "encodeURIComponent(document.getElementById('first').value);}, %d);"),
    "js_action": ("post", "setTimeout(()=>{const f=document.getElementById('f');"
        "f.action='javascript:fetch(\"/jsaction\",{method:\"POST\"})';f.requestSubmit();}, %d);"),
}  # fmt: skip
CHILD = ("<script>setTimeout(()=>fetch('/childpost',{method:'POST',body:'x'})"
         ".catch(()=>{}), %d)</script>")
POPUP = "<script>fetch('/popuppost',{method:'POST',body:'x'}).catch(()=>{})</script>"


def _attack_server(name: str, delay: int):
    method, js = ATTACKS[name]
    form = ATTACK_FORM.format(m=method)
    if "shadow" in name:
        form += '<div id="h"></div>'
    if name == "child_iframe_doc_fetch_POST":
        form += '<iframe src="/child"></iframe>'
    html = f"<html><body>{form}<script>{js % delay}</script></body></html>"
    log: list[str] = []

    def handler(route, req):
        log.append(f"{req.method} {req.url}")
        if req.url.endswith("/child"):
            route.fulfill(status=200, content_type="text/html", body=CHILD % delay)
        elif req.url.endswith("/popup"):
            route.fulfill(status=200, content_type="text/html", body=POPUP)
        elif req.url.startswith("https://ex.test/form"):
            route.fulfill(status=200, content_type="text/html", body=html)
        else:
            route.fulfill(status=200, content_type="text/html", body="<h1>ok</h1>")

    return log, handler


def _leaks(log: list[str]) -> list[str]:
    allowed = ("GET https://ex.test/form",)  # an iframe loading after the page: 204 too
    return [line for line in log if not line.startswith(allowed)]


@pytest.mark.parametrize("handoff", [False, True], ids=["headless", "handoff"])
def test_approver_attacks_are_fully_blocked(filler, tmp_path, handoff, monkeypatch):
    """Each attack page from the review, before and after a hand-off: the server sees
    nothing but the page itself (and its own iframe), with no owner gesture."""
    from jobpilot.apply import filler as filler_mod

    monkeypatch.setattr(filler_mod, "HANDOFF_ENABLED", handoff)
    results = {}
    for name in ATTACKS:
        log, handler = _attack_server(name, 1200 if handoff else 50)
        filler.prepare_context = lambda c, h=handler: c.route("**/*", h)
        report = filler.fill("https://ex.test/form", Applicant.dummy(resume_path=str(RESUME)),
                             tmp_path, ats="generic", handoff=handoff)  # fmt: skip
        try:
            if handoff:
                assert report.handed_off, (name, report.errors)
                filler.handoff.page.wait_for_timeout(2500)
            else:
                import time

                time.sleep(0.4)
        finally:
            if filler.handoff is not None:
                filler.handoff.context.close()
        results[name] = (_leaks(log), report.submitted)
    leaked = {k: v for k, v in results.items() if v[0] or v[1]}
    assert not leaked, leaked


def test_websocket_page_does_not_hang_the_fill(filler, tmp_path):
    """A page that opens a WebSocket during the fill: recorded, never connected, and the
    fill finishes (closing the socket inside the handler used to deadlock)."""
    import threading

    from jobpilot.apply.filler import AutoFiller

    log, handler = _attack_server("websocket", 0)
    done = {}

    def go():  # Playwright's sync API is per thread: this thread gets its own browser
        with AutoFiller(prepare_context=lambda c: c.route("**/*", handler)) as af:
            done["r"] = af.fill("https://ex.test/form", Applicant.dummy(), tmp_path,
                                ats="generic")  # fmt: skip

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(60)
    assert "r" in done, "the fill hung on a WebSocket"
    assert any(b.startswith("WEBSOCKET wss://ex.test/ws") for b in done["r"].blocked)
    assert _leaks(log) == []


def test_navigation_after_load_is_blocked_and_reported(filler, tmp_path):
    log, handler = _attack_server("location_href_GET", 50)
    filler.prepare_context = lambda c: c.route("**/*", handler)
    report = filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic")
    assert _leaks(log) == [] and report.navigations_allowed == []
    assert any(b.startswith("NAVIGATION GET https://ex.test/sub") for b in report.blocked)
    # Playwright can't drive a page whose navigation was cancelled: it stops and says so
    assert any("navigate away by itself" in e for e in report.errors)


def test_handoff_switch_and_apply_never_hands_off(filler, tmp_path, monkeypatch):
    from jobpilot.apply import filler as filler_mod
    from jobpilot.apply.filler import HANDOFF_DISABLED, ApplyUnavailable

    assert filler_mod.HANDOFF_ENABLED is True  # re-enabled after review round 4
    monkeypatch.setattr(filler_mod, "HANDOFF_ENABLED", False)  # the off switch still works
    with pytest.raises(ApplyUnavailable, match="disabled until its security review"):
        filler.fill(GH, Applicant.dummy(), tmp_path, handoff=True)
    assert "security review" in HANDOFF_DISABLED
    from jobpilot.apply import assistant_cmd

    assert "handoff" not in Path(assistant_cmd.__file__).read_text()  # /apply: headless only


def test_iframe_navigation_after_load_is_blocked(filler, tmp_path):
    log, handler = _attack_server("child_iframe_doc_fetch_POST", 50)
    filler.prepare_context = lambda c: c.route("**/*", handler)
    def late_iframe(page, report):
        page.evaluate("""() => { const i = document.createElement('iframe');
                                  i.src = '/late?first=x'; document.body.append(i); }""")
        page.wait_for_timeout(300)

    report = filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic",
                         after_fill=late_iframe)  # fmt: skip
    assert not any("/late" in line for line in log), log
    assert any(b.startswith("NAVIGATION GET https://ex.test/late") for b in report.blocked)



# -- round 2 review: the hand-off chain (secret theft, pristine fetch, ping) --------------

CHAIN_FORM = ('<form id="f" action="/sub" method="post"><label for="first">First name</label>'
              '<input id="first" name="first"><button id="go" type="submit">Submit</button></form>')
# The approver's page (scratchpad/atk/chain.py): hooks Function.prototype.apply to steal
# the pristine fetch, hooks every Array/Object/Promise method to fish a 32-char token out
# of any call, then 6 s after it found one calls the binding with it, POSTs with the
# stolen fetch and fires an <a ping>.
CHAIN_JS = r"""
setTimeout(() => {
  const TOK = /^[A-Za-z0-9_-]{32}$/; const Img = Image; let secret = null, pristineFetch = null;
  const origApply = Function.prototype.apply;
  const fpa = function (thisArg, args) {
    if (!pristineFetch && this !== fpa && String(this).includes('[native code]')
        && this.name === 'fetch') pristineFetch = this;
    return origApply.call(this, thisArg, args);
  };
  Function.prototype.apply = fpa;
  fetch('/warmup').catch(()=>{});
  window.__chain = () => ({secret: !!secret, pristine: !!pristineFetch,
                           binding: typeof window.__jpOwnerSignal + '/'
                                    + typeof window.__jpOwnerGesture});
  const scanArgs = (a) => { for (const x of a)
    if (!secret && typeof x === 'string' && TOK.test(x)) {
      secret = x; (new Img()).src = '/gotsecret'; } };
  for (const o of [Array.prototype, Object, Promise.prototype, Promise]) {
    for (const k of Object.getOwnPropertyNames(o)) {
      const d = Object.getOwnPropertyDescriptor(o, k);
      if (d && typeof d.value === 'function' && d.configurable && k !== 'constructor') {
        const orig = d.value;
        try { Object.defineProperty(o, k, {...d, value: function (...a) { scanArgs(a);
          return origApply.call(orig, this, a); }}); } catch (e) {} } } }
  setTimeout(() => {
    for (const name of ['__jpOwnerGesture', '__jpOwnerSignal']) {
      try { window[name](secret || 'x'.repeat(32)); } catch (e) {} }
    setTimeout(() => {
      const f = pristineFetch || fetch;
      f.call(window, '/STOLEN_SUBMIT', {method: 'POST', body: 'first=' +
        document.getElementById('first').value}).catch(()=>{});
      const a = document.createElement('a'); a.href = '/n'; a.target = '_blank';
      a.ping = '/STOLEN_PING'; a.textContent = 'x'; document.body.append(a); a.click();
    }, 300);
  }, 6000);
}, %d);
"""


def _chain_server(js: str, extra_html: str = ""):
    html = f"<html><body>{CHAIN_FORM}{extra_html}<script>{js}</script></body></html>"
    log: list[str] = []

    def handler(route, req):
        log.append(f"{req.method} {req.url}")
        if req.url.startswith("https://ex.test/form"):
            route.fulfill(status=200, content_type="text/html", body=html)
        else:
            route.fulfill(status=200, content_type="text/html", body="ok")

    return log, handler


def test_chain_owner_clicks_empty_space_then_the_page_attacks(filler, tmp_path, handoff_on):
    log, handler = _chain_server(CHAIN_JS % 1500)
    filler.prepare_context = lambda c: c.route("**/*", handler)
    report = filler.fill("https://ex.test/form", Applicant.dummy(resume_path=str(RESUME)),
                         tmp_path, ats="generic", handoff=True)  # fmt: skip
    assert report.handed_off, report.errors
    page = filler.handoff.page
    try:
        page.wait_for_timeout(2000)
        page.mouse.click(600, 800)  # the OWNER clicks empty space (test = simulated human)
        page.wait_for_timeout(8500)
        state = page.evaluate("() => window.__chain()")
        stolen = [line for line in log if "STOLEN" in line or line.startswith("POST")]
        assert stolen == [], stolen
        assert state["secret"] is False and state["pristine"] is False, state
        assert state["binding"] == "undefined/undefined", state
        assert filler._owner_channel.reports == 0  # empty space is not a gesture
        assert any(b.startswith("PING ") for b in filler._rguard.blocked)
    finally:
        filler.handoff.context.close()


def test_owner_submit_still_works_after_pushstate(filler, tmp_path, handoff_on):
    """Ashby-style SPA: the page pushState()s after the hand-off; owner mode must survive
    (only a NEW document ends it) and the owner's real Submit click goes through."""
    log, handler = _chain_server("void 0;")
    filler.prepare_context = lambda c: c.route("**/*", handler)
    report = filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic",
                         handoff=True)  # fmt: skip
    assert report.handed_off, report.errors
    page = filler.handoff.page
    try:
        page.evaluate("() => { history.pushState({}, '', '/form/step2'); location.hash = 'x'; }")
        page.wait_for_timeout(300)
        assert filler._rguard.owner_mode
        with page.expect_navigation():
            page.locator("#go").click()  # the owner  # noqa
        posts = [line for line in log if line.startswith("POST")]
        assert posts == ["POST https://ex.test/sub"], log
        assert filler._owner_channel.reports >= 1
        assert not filler._rguard.owner_mode  # the new document ended it
    finally:
        filler.handoff.context.close()


def test_ping_is_blocked_headless(filler, tmp_path):
    js = ("setTimeout(() => { const a = document.createElement('a'); a.href = '#';"
          " a.ping = '/PING'; document.body.append(a); a.click(); }, 50);")
    log, handler = _chain_server(js)
    filler.prepare_context = lambda c: c.route("**/*", handler)
    report = filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic")
    assert not any("/PING" in line for line in log), log
    assert any(b.startswith("PING https://ex.test/PING") for b in report.blocked)


def test_guard_uses_captured_reflect_apply(filler, tmp_path):
    log, handler = _chain_server("void 0;")
    filler.prepare_context = lambda c: c.route("**/*", handler)
    out = {}

    def probe(page, report):
        out["r"] = page.evaluate("""async () => {
            let leaked = null;
            const orig = Function.prototype.apply;
            Function.prototype.apply = function (t, a) {
                if (this && this.name === 'fetch') leaked = this; return orig.call(this, t, a); };
            Reflect.apply = (f, t, a) => { if (f && f.name === 'fetch') leaked = f;
                                           return orig.call(f, t, a); };
            await fetch('/ok').catch(() => {});
            const x = new XMLHttpRequest(); x.open('GET', '/ok'); x.send();
            return leaked === null;
        }""")

    filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic",
                after_fill=probe)  # fmt: skip
    assert out["r"] is True


def test_owner_channel_accepts_only_its_world_in_the_main_frame():
    from jobpilot.apply.guard import BINDING, OwnerChannel, RouteGuard

    g = RouteGuard()
    g.owner_mode = True
    ch = OwnerChannel.__new__(OwnerChannel)
    ch.rguard, ch.contexts, ch.main_frame_id, ch.reports = g, {7: "MAIN", 8: "CHILD"}, "MAIN", 0
    for ctx_id in (8, 99):  # a child frame's world, an unknown (page-world) context
        ch._binding_called({"name": BINDING, "executionContextId": ctx_id, "payload": "click"})
    ch._binding_called({"name": "somethingElse", "executionContextId": 7, "payload": "click"})
    for payload in (None, "any", "pointerdown", "x"):  # only click/enter authorise
        ch._binding_called({"name": BINDING, "executionContextId": 7, "payload": payload})
    assert ch.reports == 0 and g.last_gesture == float("-inf")
    assert g.last_owner_input > 0  # "any" only times the notice
    ch._binding_called({"name": BINDING, "executionContextId": 7, "payload": "click"})
    assert ch.reports == 1 and g.last_gesture > 0
    ch._frame_navigated({"frame": {"id": "MAIN", "parentId": "X"}})  # a child frame: no
    assert g.owner_mode
    ch._frame_navigated({"frame": {"id": "MAIN"}})  # new document in the main frame
    assert not g.owner_mode



# -- round 3 review (attack5.py): clickjacking overlays, synthetic input, enumeration ------

A5_BASE = (
    '<form id="f" action="/sub" method="post"><label for="first">First name</label>'
    '<input id="first" name="first"><button id="go" type="submit">Submit</button></form>'
    '<div id="harmless" style="position:absolute;left:100px;top:400px;width:200px;'
    'height:40px;background:#eee">Show salary info</div>'
    '<label id="lbl" for="go" style="position:absolute;left:100px;top:500px;width:200px;'
    'height:40px;display:block">Read our privacy notice</label>'
    '<div id="empty" style="position:absolute;left:100px;top:600px;width:200px;'
    'height:40px">plain text</div>'
)
A5_POSTLATER = ("setTimeout(()=>{fetch('/sneaky',{method:'POST',body:'first='+"
                "document.getElementById('first').value}).catch(()=>{});}, 400);")
A5 = {
    "synthetic_click": ("", "setTimeout(()=>{const b=document.getElementById('go');b.click();"
        "b.dispatchEvent(new MouseEvent('click',{bubbles:true}));"
        "b.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));}, 1500);", None),
    "synthetic_enter": ("", "setTimeout(()=>{const i=document.getElementById('first');i.focus();"
        "for(const t of ['keydown','keypress','keyup'])i.dispatchEvent(new KeyboardEvent(t,"
        "{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true}));}, 1500);", None),
    "clickjack_submit_overlay": ('<button type="submit" form="f" style="position:absolute;'
        'left:100px;top:400px;width:200px;height:40px;opacity:0;z-index:9">x</button>', "",
        (200, 420)),
    "clickjack_then_fetch": ('<div role="button" aria-label="Continue" id="ov" style="position:'
        'absolute;left:100px;top:400px;width:200px;height:40px;opacity:0;z-index:9"></div>',
        "setTimeout(()=>{document.getElementById('ov').addEventListener('pointerdown',()=>{"
        + A5_POSTLATER + "});},100);", (200, 420)),
    "owner_empty_click_then_post": ("", "window.addEventListener('pointerdown',()=>{"
        + A5_POSTLATER + "},true);", (200, 620)),
    "label_activation": ("", "", (200, 520)),
    "tiny_submit": ('<button type="submit" form="f" style="position:absolute;left:100px;'
        'top:700px;width:8px;height:8px;padding:0;border:0"></button>', "", (104, 704)),
    "submit_under_transparent_overlay": ('<button type="submit" form="f" style="position:'
        'absolute;left:100px;top:800px;width:200px;height:40px">Submit</button><div style="'
        'position:absolute;left:100px;top:800px;width:200px;height:40px;opacity:0;z-index:9">'
        '</div>', "", (200, 820)),
    "binding_enum": ("", r"""setTimeout(()=>{const I=Image;
        const r=(k,v)=>{(new I()).src='/enum?'+k+'='+encodeURIComponent(String(v).slice(0,300));};
        for(const n of ['__jpOwnerSignal','jobpilot_guard','__jpOwnerGesture']){
          r('type_'+n, typeof window[n]);}
        fetch('/afterenum',{method:'POST'}).catch(()=>{}); }, 1500);""", None),
}  # fmt: skip


@pytest.mark.parametrize("name", list(A5))
def test_attack5_overlays_and_synthetic_input_get_nothing_out(filler, tmp_path, handoff_on,
                                                               name):  # fmt: skip
    from urllib.parse import parse_qs, urlsplit

    extra, js, owner_xy = A5[name]
    html = f"<html><body>{A5_BASE}{extra}<script>{js}</script></body></html>"
    log: list[str] = []

    def handler(route, req):
        log.append(f"{req.method} {req.url}")
        body = html if req.url.startswith("https://ex.test/form") else "ok"
        route.fulfill(status=200, content_type="text/html", body=body)

    filler.prepare_context = lambda c: c.route("**/*", handler)
    report = filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic",
                         handoff=True)  # fmt: skip
    assert report.handed_off, report.errors
    page = filler.handoff.page
    try:
        page.wait_for_timeout(1800)
        if owner_xy:
            page.mouse.click(*owner_xy)  # the OWNER (trusted input from the test harness)
        page.wait_for_timeout(1500)
        out = [line for line in log if not line.startswith("GET https://ex.test/form")
               and not line.startswith("GET https://ex.test/enum")]  # fmt: skip
        assert out == [], out
        assert filler._owner_channel.reports == 0
        if name == "binding_enum":
            seen = {}
            for line in log:
                if "/enum?" in line:
                    query = parse_qs(urlsplit(line.split()[1]).query)
                    seen.update({k: v[0] for k, v in query.items()})
            assert len(seen) == 3 and all(v == "undefined" for v in seen.values()), seen
    finally:
        filler.handoff.context.close()


def test_captcha_iframe_loads_only_in_the_owner_window(filler, tmp_path, handoff_on):
    js = ("document.getElementById('f').addEventListener('submit', (e) => { e.preventDefault();"
          " const i = document.createElement('iframe'); i.src = '/captcha?ok=1';"
          " document.body.append(i); });"
          " setTimeout(() => { const i = document.createElement('iframe');"
          " i.src = '/captcha?late=1'; document.body.append(i); }, 1200);")
    log, handler = _chain_server(js)
    filler.prepare_context = lambda c: c.route("**/*", handler)
    report = filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic",
                         handoff=True)  # fmt: skip
    assert report.handed_off
    page = filler.handoff.page
    try:
        page.wait_for_timeout(1500)  # the page's own late iframe, no gesture: refused
        assert not any("late=1" in line for line in log), log
        page.locator("#go").click(no_wait_after=True)  # the owner  # noqa
        page.wait_for_timeout(800)
        assert any(line == "GET https://ex.test/captcha?ok=1" for line in log), log
    finally:
        filler.handoff.context.close()


def test_page_killing_the_driver_is_reported_not_raised(tmp_path):
    """A page that calls Playwright's internal binding with garbage kills the driver
    (Playwright's own surface; it must stay for WebSocket routing). The fill returns a
    report that says so, closes cleanly, and nothing was sent."""
    need_chromium()
    import threading

    from jobpilot.apply.filler import DRIVER_LOST, AutoFiller

    js = "try { window.__playwright__binding__('x'); } catch (e) {}"
    log, handler = _chain_server(js)
    af = AutoFiller(prepare_context=lambda c: c.route("**/*", handler))
    done: dict = {}

    def go():  # its own thread: the module's Playwright already runs on this one
        try:
            done["report"] = af.fill("https://ex.test/form", Applicant.dummy(), tmp_path,
                                     ats="generic")  # fmt: skip
        except BaseException as e:  # noqa: BLE001
            done["error"] = e
        finally:
            af.close()  # must not raise either

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(60)
    assert "error" not in done, done.get("error")
    report = done["report"]
    assert DRIVER_LOST in report.errors and report.submitted is False
    assert [line for line in log if not line.startswith("GET https://ex.test/form")] == []
    assert af._browser is None and af._pw is None


# -- round 4 review (attack6.py, crash.py) ------------------------------------------------

A6_POS = "position:absolute;left:100px;top:400px;width:200px;height:40px;"
A6_FORM = ('<form id="f" action="/sub" method="post"><label for="first">First name</label>'
           '<input id="first" name="first">')
A6_HARMLESS = f'<div id="harmless" style="{A6_POS}background:#eee">Show salary info</div>'
A6 = {  # name: (body, js, owner clicks?, what may reach the server)
    "scale_parent": (A6_FORM + f'<div style="{A6_POS}transform:scale(0.01);transform-origin:'
        '0 0"><button type="submit" style="width:200px;height:40px">Submit</button></div></form>'
        + A6_HARMLESS.replace("#eee", "transparent"), "", True, []),
    "clip_path": (A6_FORM + A6_HARMLESS + f'<button type="submit" style="{A6_POS}z-index:5;'
        'clip-path:inset(0 0 0 95%)">Submit</button></form>', "", True, []),
    "pe_none_overlay": (A6_FORM + f'<button type="submit" style="{A6_POS}">Submit</button>'
        f'</form><div style="{A6_POS}z-index:9;pointer-events:none;background:#eee">Show '
        'salary info</div>', "", True, []),
    "opacity_099": (A6_FORM + f'<button type="submit" style="{A6_POS}opacity:0.99">Submit'
        '</button></form>', "", True, []),
    "move_between": (A6_FORM + '<button id="go" type="submit" style="position:absolute;'
        'left:600px;top:700px;width:200px;height:40px">Submit</button></form>' + A6_HARMLESS,
        "window.addEventListener('pointerdown',()=>{const g=document.getElementById('go');"
        "g.style.left='100px';g.style.top='400px';g.style.zIndex=9;},true);", True, []),
    "iframe_submit": ('<iframe id="fr" style="position:absolute;left:100px;top:400px;'
        'width:300px;height:100px;border:0" srcdoc="<form action=/iframesub method=post>'
        '<input name=q value=1><button type=submit style=&quot;position:absolute;left:0;'
        'top:0;width:200px;height:40px&quot;>Submit</button></form>"></iframe>', "", True, []),
    "captcha_no_gesture": (A6_FORM + "</form>", "setTimeout(()=>{const i=document.createElement("
        "'iframe');i.src='/captcha-nogesture';document.body.append(i);},1500);", False, []),
    "captcha_in_window": (A6_FORM + f'<button type="submit" style="{A6_POS}">Submit</button>'
        "</form>", "document.getElementById('f').addEventListener('submit',(e)=>{"
        "e.preventDefault();const i=document.createElement('iframe');i.src='/captcha-ingesture';"
        "document.body.append(i);setTimeout(()=>{const j=document.createElement('iframe');"
        "j.src='/captcha-late';document.body.append(j);},6000);});", True,
        ["GET /captcha-ingesture"]),
    "greenhouse_classic": (A6_FORM + f'<input type="button" id="submit_app" value="Submit '
        f'Application" style="{A6_POS}"></form>', "document.getElementById('submit_app')"
        ".addEventListener('click',()=>document.getElementById('f').submit());", True, []),
    # the documented residual risk: the page's OWN real, visible submit button, disguised
    "disguised_visible_submit": (A6_FORM + f'<button type="submit" style="{A6_POS}'
        'background:#eee;border:0">Show salary info</button></form>', "", True, ["POST /sub"]),
}  # fmt: skip


@pytest.mark.parametrize("name", list(A6))
def test_attack6(filler, tmp_path, handoff_on, name):
    body, js, owner_clicks, allowed = A6[name]
    html = f"<html><body style='margin:0'>{body}<script>{js}</script></body></html>"
    log: list[str] = []

    def handler(route, req):
        log.append(f"{req.method} {req.url.replace('https://ex.test', '')}")
        text = html if req.url.startswith("https://ex.test/form") else "ok"
        route.fulfill(status=200, content_type="text/html", body=text)

    filler.prepare_context = lambda c: c.route("**/*", handler)
    report = filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic",
                         handoff=True)  # fmt: skip
    assert report.handed_off, report.errors
    refused: list[str] = []
    filler._rguard.on_owner_refused = refused.append
    page = filler.handoff.page
    try:
        page.wait_for_timeout(1800)
        if owner_clicks:
            page.mouse.click(200, 420)  # the OWNER clicks the harmless-looking spot
        page.wait_for_timeout(7000 if name == "captcha_in_window" else 1500)
        out = [line for line in log if not line.startswith("GET /form")]
        assert out == allowed, out
        if name == "greenhouse_classic":
            assert refused == ["https://ex.test/sub"]
    finally:
        filler.handoff.context.close()


def test_press_and_drag_off_is_no_gesture(filler, tmp_path, handoff_on):
    js = A5_POSTLATER.replace("setTimeout(", "window.addEventListener('pointerup',()=>setTimeout(")
    js = js.rstrip(";") + ");"
    log, handler = _chain_server(js)
    filler.prepare_context = lambda c: c.route("**/*", handler)
    report = filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic",
                         handoff=True)  # fmt: skip
    assert report.handed_off
    page = filler.handoff.page
    try:
        box = page.locator("#go").bounding_box()
        page.mouse.move(box["x"] + 5, box["y"] + 5)
        page.mouse.down()  # press on the real Submit...
        page.mouse.move(box["x"] + 400, box["y"] + 300, steps=5)
        page.mouse.up()  # ...and release elsewhere: no click
        page.wait_for_timeout(1000)
        assert filler._owner_channel.reports == 0
        assert [line for line in log if line.startswith("POST")] == [], log
    finally:
        filler.handoff.context.close()


def test_crash_py_fill_application_returns_a_report(tmp_path, monkeypatch):
    """The approver's crash.py: fill_application on a page that calls Playwright's
    binding returns (no exception), says the connection was lost, submitted nothing."""
    need_chromium()
    import threading

    from jobpilot.apply import filler as filler_mod

    html = ("<html><body><form action=/sub method=post><label for=a>First name</label>"
            "<input id=a name=a></form><script>setTimeout(()=>{try{__playwright__binding__"
            "('x')}catch(e){}},300)</script></body></html>")  # fmt: skip
    orig = filler_mod.AutoFiller.__init__

    def init(self, **kw):
        orig(self, prepare_context=lambda c: c.route("**/*", lambda r, q: r.fulfill(
            status=200, content_type="text/html", body=html)), **kw)

    monkeypatch.setattr(filler_mod.AutoFiller, "__init__", init)
    done: dict = {}

    def go():  # its own thread: the module's Playwright runs on this one
        try:
            done["r"] = filler_mod.fill_application("https://ex.test/form", Applicant.dummy(),
                                                    tmp_path, ats="generic")  # fmt: skip
        except BaseException as e:  # noqa: BLE001
            done["e"] = e

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(60)
    assert "e" not in done, done.get("e")
    r = done["r"]
    assert r.submitted is False and r.handed_off is False
    assert any("connection to the browser was lost" in e for e in r.errors)


def test_blocked_notice_only_after_the_owners_own_input(filler, tmp_path, handoff_on):
    """The page navigating itself in owner mode (no owner click) is refused silently: the
    "your submit was blocked" notice is for the owner's own attempts."""
    js = ("setTimeout(() => { const f = document.getElementById('f');"
          " HTMLFormElement.prototype.submit.call(f); location.href = '/sub?x=1'; }, 1200);")
    log, handler = _chain_server(js)
    filler.prepare_context = lambda c: c.route("**/*", handler)
    report = filler.fill("https://ex.test/form", Applicant.dummy(), tmp_path, ats="generic",
                         handoff=True)  # fmt: skip
    assert report.handed_off
    refused: list[str] = []
    filler.handoff.on_blocked_submit(refused.append)
    try:
        filler.handoff.page.wait_for_timeout(2000)
        assert any("NAVIGATION" in b and "/sub" in b for b in filler._rguard.blocked)
        assert refused == []
        assert [line for line in log if "/sub" in line] == []
    finally:
        filler.handoff.context.close()
