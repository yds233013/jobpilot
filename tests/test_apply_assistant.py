"""/apply in the assistant: the command, the reply (screenshot + lists + /answer offers),
the Telegram photo path, and the CLI --handoff guard rails. No LLM call anywhere."""

from __future__ import annotations

import pytest
from apply_helpers import need_chromium
from assistant_helpers import World
from telegram_fakes import OWNER, FakeAssistant, FakeTelegram, make_api

from jobpilot.apply import assistant_cmd
from jobpilot.apply.assistant_cmd import format_reply, is_apply_command, run_apply_command
from jobpilot.apply.report import FieldResult, FillReport, OpenQuestion
from jobpilot.assistant.api import OutMessage
from jobpilot.assistant.channels import telegram as tg
from jobpilot.assistant.channels.telegram import (
    TelegramBlockedError,
    TelegramChannel,
    TelegramError,
    check_url,
)
from jobpilot.assistant.chat import render

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def report(tmp_path, **kw) -> FillReport:
    shot = tmp_path / "apply-greenhouse-1.png"
    shot.write_bytes(PNG)
    base = dict(
        url="https://job-boards.greenhouse.io/gitlab/jobs/1", ats="greenhouse",
        adapter="greenhouse", title="Job Application for AI Owner at GitLab",
        filled=[FieldResult("email", "Email*", "#email", value="test@example.com")],
        unfilled=[FieldResult("", "Gender", "#g", reason="voluntary / sensitive: left for you"),
                  FieldResult("", "Sponsorship?", "#s", reason="work authorization",
                              required=True)],
        open_questions=[OpenQuestion("Why *GitLab*?", "#q1", required=True),
                        OpenQuestion("Anything else?", "#q2", kind="additional_info")],
        screenshot_path=str(shot),
    )  # fmt: skip
    base.update(kw)
    return FillReport(**base)


@pytest.mark.parametrize("text,ok", [
    ("/apply https://jobs.lever.co/x/y", True), ("/APPLY  https://a.b/c ", True),
    ("/apply@casey_jobpilot_bot https://a.b/c", True), ("/apply", True),
    ("/applyx https://a", False), ("please /apply https://a", False), ("apply https://a", False),
])  # fmt: skip
def test_is_apply_command(text, ok):
    assert is_apply_command(text) is ok


def test_usage_bad_link_and_hosted(tmp_path):
    from phase2_helpers import make_cfg

    cfg = make_cfg()
    assert "Use: /apply" in run_apply_command(cfg, "/apply")[0][0].text
    assert "https://" in run_apply_command(cfg, "/apply http://insecure.example/j")[0][0].text
    import dataclasses

    hosted = dataclasses.replace(cfg, hosted_mode=True)
    out, record = run_apply_command(hosted, "/apply https://jobs.lever.co/x/y",
                                    filler=lambda *a, **k: pytest.fail("ran in hosted mode"))
    assert "on your Mac" in out[0].text and record == ""


def test_reply_has_screenshot_lists_and_answer_offers(tmp_path):
    out = format_reply(report(tmp_path))
    first = out[0]
    assert first.image.endswith(".png")
    assert "*Filled* (1)" in first.text and "test@example.com" in first.text
    assert "Sponsorship? (required): work authorization" in first.text
    assert "Why \\*GitLab\\*? (required)" in first.text  # page text is literal, not markup
    assert "Nothing was submitted" in first.text and "greenhouse.io/gitlab/jobs/1" in first.text
    offers = out[1].text
    assert "/answer GitLab | Why *GitLab*?" in offers
    assert "Anything else" not in offers  # the free "additional info" box is not offered
    assert len(out) == 2


def test_no_open_questions_no_offer_and_company_from_url(tmp_path):
    out = format_reply(report(tmp_path, open_questions=[], title=""))
    assert len(out) == 1
    r = report(tmp_path, title="Careers")
    assert assistant_cmd.company_of(r) == "Gitlab"


def test_run_with_a_fake_filler_records_counts_not_page_text(tmp_path):
    from phase2_helpers import make_cfg

    cfg = make_cfg()
    seen = {}

    def fake(url, applicant, out_dir):
        seen.update(url=url, out=out_dir)
        return report(tmp_path)

    out, record = run_apply_command(cfg, "/apply https://job-boards.greenhouse.io/gitlab/jobs/1",
                                    filler=fake)  # fmt: skip
    assert seen["url"].endswith("/jobs/1") and seen["out"] == cfg.home / "apply" / "screenshots"
    assert out[0].image and "1 filled, 2 left for the user, 2 open questions" in record
    assert "GitLab" not in record and "Why" not in record


def test_assistant_handles_apply_without_the_model(tmp_path, monkeypatch):
    w = World(tmp_path)  # no scripted LLM responses: any model call would fail the turn
    monkeypatch.setattr(assistant_cmd, "run_apply_command",
                        lambda cfg, text: (format_reply(report(tmp_path)), "record: 1 filled"))
    out = w.say("/apply https://job-boards.greenhouse.io/gitlab/jobs/1")
    assert out[0].image and "Open questions" in out[0].text
    assert w.transport.requests == []
    notes = [m for m in w.asst.astore.messages(1) if m.kind == "note"]
    assert notes and "record: 1 filled" in notes[-1].content[0]["text"]
    shown, _ = render(out)
    assert "[screenshot: " in shown


def test_voice_never_runs_apply(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(assistant_cmd, "run_apply_command", lambda *a: called.append(a))
    w = World(tmp_path)
    w.asst._handle_message(w.asst._owner, "/apply https://a.example/j", approvals=False)
    assert called == []


# -- Telegram: the screenshot goes out through the one narrow photo path ------------------


def test_telegram_posts_the_screenshot_then_the_text(tmp_path):
    fake = FakeTelegram()
    ch = TelegramChannel(make_api(fake), FakeAssistant(), _Owner())
    shot = tmp_path / "s.png"
    shot.write_bytes(PNG)
    assert ch.deliver(OWNER, [OutMessage("Filled", image=str(shot))]) == 2
    methods = [m for m, _ in fake.calls]
    assert methods == ["sendPhoto", "sendMessage"]
    assert fake.calls[0][1]["chat_id"] == OWNER and fake.calls[0][1]["filename"] == "s.png"


def test_telegram_photo_failures_keep_the_text(tmp_path):
    fake = FakeTelegram()
    fake.failures["sendPhoto"] = [(400, {"ok": False, "description": "PHOTO_INVALID_DIMENSIONS"})]
    ch = TelegramChannel(make_api(fake), FakeAssistant(), _Owner())
    shot = tmp_path / "s.png"
    shot.write_bytes(PNG)
    assert ch.deliver(OWNER, [OutMessage("Filled", image=str(shot))]) == 1
    assert [m for m, _ in fake.calls] == ["sendPhoto", "sendMessage"]


def test_photo_path_is_narrow(tmp_path):
    api = make_api(FakeTelegram())
    with pytest.raises(TelegramBlockedError):
        api.call("sendPhoto")  # still outside the JSON allow-list
    token = "123456789:AAH-fake_token_for_tests_only_abcdefghij"
    check_url(f"https://api.telegram.org/bot{token}/sendPhoto", photo=True)
    for method in ("sendDocument", "sendMessage", "getMe"):
        with pytest.raises(TelegramBlockedError):
            check_url(f"https://api.telegram.org/bot{token}/{method}", photo=True)
    with pytest.raises(TelegramBlockedError):
        check_url(f"https://evil.example/bot{token}/sendPhoto", photo=True)
    (tmp_path / "x.pdf").write_bytes(b"%PDF")
    (tmp_path / "fake.png").write_bytes(b"not a png")
    for bad in (tmp_path / "x.pdf", tmp_path / "fake.png", tmp_path / "missing.png"):
        with pytest.raises(TelegramError):
            api.post_photo(OWNER, str(bad))
    assert tg.PHOTO_METHOD not in tg.ALLOWED_METHODS


class _Owner:
    def owner(self):
        return OWNER

    def try_pair(self, *a):
        return "none"


# -- CLI --handoff only on the local Mac ---------------------------------------------------


@pytest.mark.parametrize("env,platform,hosted", [
    ({"RAILWAY_ENVIRONMENT": "production"}, "darwin", False),
    ({"JOBPILOT_HOSTED": "1"}, "darwin", False),
    ({}, "linux", False),
    ({}, "darwin", True),
])  # fmt: skip
def test_handoff_refused_off_the_mac_or_hosted(monkeypatch, env, platform, hosted):
    from typer.testing import CliRunner

    from jobpilot.apply import cli as apply_cli
    from jobpilot.apply import filler as filler_mod

    def never(*a, **k):
        raise AssertionError("--handoff must not start a browser here")

    monkeypatch.setattr(filler_mod.AutoFiller, "start", never)
    for k in ("RAILWAY_ENVIRONMENT", "RAILWAY_PROJECT_ID", "JOBPILOT_HOSTED"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.platform", platform)
    monkeypatch.setattr(apply_cli, "hosted_mode", lambda: hosted)
    res = CliRunner().invoke(apply_cli.apply_app, ["fill", "https://jobs.lever.co/x/y",
                                                   "--dummy", "--handoff"])  # fmt: skip
    assert res.exit_code == 1
    assert "only runs in the local Mac app" in " ".join(res.output.split())


def test_handoff_cli_flow_on_the_mac(monkeypatch, tmp_path):
    """Local Mac, not hosted: a VISIBLE browser, the hand-off text, the blocked-submit
    notice when the guard refuses the owner's submit, and it waits for the window."""
    from typer.testing import CliRunner

    from jobpilot.apply import cli as apply_cli
    from jobpilot.apply import filler as filler_mod

    events = []

    class FakeHandOff:
        def on_blocked_submit(self, cb):
            events.append("hooked")
            self.cb = cb

        def wait_closed(self):
            self.cb("https://ex.test/sub")  # the guard refuses a script submit
            events.append("waited")

    class FakeFiller:
        def __init__(self, headless=True, **kw):
            events.append(("headless", headless))
            self.handoff = None

        def fill(self, url, applicant, out_dir, ats=None, handoff=False):
            assert handoff is True
            self.handoff = FakeHandOff()
            return FillReport(url="https://ex.test/form", handed_off=True)

        def close(self):
            events.append("closed")

    monkeypatch.setattr(filler_mod, "AutoFiller", FakeFiller)
    monkeypatch.setattr(apply_cli, "local_mac", lambda: True)
    monkeypatch.setattr(apply_cli, "hosted_mode", lambda: False)
    res = CliRunner().invoke(apply_cli.apply_app, ["fill", "https://ex.test/form", "--dummy",
                                                   "--handoff", "--out", str(tmp_path)])
    out = " ".join(res.output.split())
    assert res.exit_code == 0, res.output
    assert "Your form is filled. Review it and click Submit yourself." in out
    assert ("Your submit was blocked on this form; finish it in your own browser: "
            "https://ex.test/form") in out
    assert events == [("headless", False), "hooked", "waited", "closed"]


def test_apply_command_end_to_end_on_a_fixture(tmp_path):
    need_chromium()
    from phase2_helpers import make_cfg

    from jobpilot.apply.filler import AutoFiller
    from jobpilot.apply.gate import FIXTURES, FixtureServer

    url = "https://jobs.lever.co/example/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"
    server = FixtureServer({url + "/apply": FIXTURES / "lever.html"})
    cfg = make_cfg()
    def fill(u, a, o):  # runs on /apply's worker thread: its own Playwright there
        with AutoFiller(prepare_context=server.attach) as af:
            return af.fill(u, a, o)

    out, record = run_apply_command(cfg, f"/apply {url}", filler=fill)
    assert server.posts == []
    assert out[0].image and (cfg.home / "apply" / "screenshots") in __import__("pathlib").Path(
        out[0].image).parents
    assert "Open questions" in out[0].text and "/answer" in out[1].text
    assert "not submitted" in record


def test_apply_times_out_instead_of_freezing_the_chat(tmp_path):
    import threading
    import time

    from phase2_helpers import make_cfg

    release = threading.Event()

    def stuck(url, applicant, out_dir):
        release.wait(30)
        raise RuntimeError("never mind")

    t0 = time.monotonic()
    out, record = run_apply_command(make_cfg(), "/apply https://jobs.lever.co/x/y",
                                    filler=stuck, timeout=0.5)  # fmt: skip
    release.set()
    assert time.monotonic() - t0 < 5
    assert out[0].text == assistant_cmd.TOO_SLOW and record == ""


def test_apply_runs_off_the_callers_thread(tmp_path):
    import threading

    from phase2_helpers import make_cfg

    seen = {}

    def fill(url, applicant, out_dir):
        seen["thread"] = threading.current_thread().name
        return report(tmp_path)

    run_apply_command(make_cfg(), "/apply https://jobs.lever.co/x/y", filler=fill)
    assert seen["thread"] == "apply-fill"


def test_apply_on_a_websocket_page_finishes(tmp_path):
    """The review's hang: a page that opens a WebSocket. /apply now finishes (and would
    time out rather than freeze if anything else hung the browser)."""
    need_chromium()
    from phase2_helpers import make_cfg

    from jobpilot.apply.filler import AutoFiller

    html = ("<form><label for=e>Email</label><input id=e type=email></form><script>"
            "new WebSocket('wss://ex.test/ws');</script>")  # fmt: skip

    def handler(route, req):
        route.fulfill(status=200, content_type="text/html", body=html)

    def fill(u, a, o):
        with AutoFiller(prepare_context=lambda c: c.route("**/*", handler)) as af:
            return af.fill(u, a, o)

    out, record = run_apply_command(make_cfg(), "/apply https://ex.test/job", filler=fill,
                                    timeout=120)  # fmt: skip
    assert "took too long" not in out[0].text and "1 filled" in record


def test_apply_timeout_closes_the_browser(tmp_path):
    """A page that freezes its renderer: /apply gives up AND the browser is closed from
    the watchdog, so the worker thread ends instead of leaving Chromium behind."""
    need_chromium()
    import threading
    import time

    from phase2_helpers import make_cfg

    from jobpilot.apply.filler import AutoFiller

    html = ("<form><label for=e>Email</label><input id=e type=email></form>"
            "<script>setTimeout(() => { while (true) {} }, 0);</script>")  # fmt: skip

    def handler(route, req):
        route.fulfill(status=200, content_type="text/html", body=html)

    made = []

    def make():
        af = AutoFiller(prepare_context=lambda c: c.route("**/*", handler))
        made.append(af)
        return af

    t0 = time.monotonic()
    out, record = run_apply_command(make_cfg(), "/apply https://ex.test/job", timeout=8,
                                    make_filler=make)  # fmt: skip
    assert out[0].text == assistant_cmd.TOO_SLOW and record == ""
    deadline = time.monotonic() + 20
    while any(t.name == "apply-fill" for t in threading.enumerate()):
        assert time.monotonic() < deadline, "the worker thread is still stuck"
        time.sleep(0.2)
    assert made and made[0]._browser is None and made[0]._pw is None
    assert time.monotonic() - t0 < 40


def test_handoff_refused_when_config_is_unreadable(monkeypatch):
    """hosted_mode() fails CLOSED: an unreadable config.toml counts as hosted."""
    from typer.testing import CliRunner

    import jobpilot.config as config_mod
    from jobpilot.apply import cli as apply_cli
    from jobpilot.apply import filler as filler_mod
    from jobpilot.errors import ConfigError

    def broken(*a, **k):
        raise ConfigError("Cannot read config.toml: bad TOML")

    def never(*a, **k):
        raise AssertionError("--handoff must not start a browser here")

    monkeypatch.setattr(config_mod, "load_config", broken)
    monkeypatch.setattr(filler_mod.AutoFiller, "start", never)
    monkeypatch.setattr(apply_cli, "local_mac", lambda: True)
    assert apply_cli.hosted_mode() is True
    monkeypatch.setattr(config_mod, "load_config", lambda *a, **k: 1 / 0)  # anything else too
    assert apply_cli.hosted_mode() is True
    res = CliRunner().invoke(apply_cli.apply_app, ["fill", "https://jobs.lever.co/x/y",
                                                   "--dummy", "--handoff"])  # fmt: skip
    assert res.exit_code == 1 and "readable config.toml" in " ".join(res.output.split())
