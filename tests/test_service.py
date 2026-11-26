"""Phase 7 service: scheduler timing (fake clock), crash restarts, chat not blocked by a
long pipeline run, log redaction/rotation, single instance, launchd plist + CLI.
Never touches ~/.jobpilot (JOBPILOT_HOME is a tmp dir) or ~/Library (patched)."""

from __future__ import annotations

import logging
import plistlib
import stat
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from phase2_helpers import make_cfg
from telegram_fakes import OWNER, TOKEN, FakeAssistant, FakeTelegram, make_api
from typer.testing import CliRunner

from jobpilot.assistant import service as svc
from jobpilot.assistant.channels import telegram_setup as setup
from jobpilot.errors import AuthExpiredError

T0 = datetime(2026, 10, 29, 16, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, at: datetime = T0) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **kw) -> None:
        self.at += timedelta(**kw)


@pytest.fixture(autouse=True)
def no_library(tmp_path, monkeypatch):
    agents = tmp_path / "LaunchAgents"
    monkeypatch.setattr(svc, "launch_agents_dir", lambda: agents)
    yield agents
    logging.getLogger("jobpilot").handlers[:] = [
        h for h in logging.getLogger("jobpilot").handlers
        if not getattr(h, "_jobpilot_serve", False)
    ]  # fmt: skip


# -- scheduling -----------------------------------------------------------------------------


def test_scheduler_runs_at_start_then_every_interval():
    s = svc.Scheduler(timedelta(minutes=15))
    assert s.due(T0)
    s.ran(T0, T0 + timedelta(minutes=2))
    assert not s.due(T0 + timedelta(minutes=14, seconds=59))
    assert s.due(T0 + timedelta(minutes=15))
    assert s.seconds_until_due(T0 + timedelta(minutes=10)) == 300


def test_a_run_longer_than_the_interval_is_followed_at_once_never_by_a_burst():
    s = svc.Scheduler(timedelta(minutes=15))
    s.ran(T0, T0 + timedelta(minutes=40))
    assert s.next_at == T0 + timedelta(minutes=40)


def test_pipeline_loop_with_a_fake_clock():
    cfg = make_cfg(poll_interval_minutes=15)
    clock = FakeClock()
    runs, woke = [], []

    def runner(cfg_, now):
        runs.append(now)
        clock.advance(minutes=3)  # the run takes 3 minutes
        return "ok"

    health = svc.Health(started_at=clock())
    loop = svc.PipelineLoop(cfg, svc.Scheduler(timedelta(minutes=cfg.poll_interval_minutes)),
                            health, runner=runner, clock=clock,
                            after_run=lambda: woke.append(1))  # fmt: skip
    assert loop.step()
    for _ in range(11):  # the run ended at T0+3; nothing is due until T0+15
        clock.advance(minutes=1)
        assert not loop.step()
    clock.advance(minutes=1)  # T0 + 15 min
    assert loop.step()
    assert runs == [T0, T0 + timedelta(minutes=15)] and len(woke) == 2 and health.runs == 2


def test_pipeline_failures_are_logged_and_the_schedule_continues(caplog):
    cfg = make_cfg()
    clock = FakeClock()
    auth = []
    outcomes = [RuntimeError("boom"), AuthExpiredError("token expired"), "fine"]

    def runner(cfg_, now):
        item = outcomes.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    health = svc.Health(started_at=clock())
    loop = svc.PipelineLoop(cfg, svc.Scheduler(timedelta(minutes=15)), health, runner=runner,
                            clock=clock, on_auth_error=auth.append)  # fmt: skip
    caplog.set_level(logging.INFO, "jobpilot.serve")
    assert loop.step() and health.last_run == "failed"
    clock.advance(minutes=15)
    assert loop.step() and health.last_run == "auth_expired" and auth == [clock()]
    clock.advance(minutes=15)
    assert loop.step() and health.last_run == "ok"
    assert "pipeline run failed" in caplog.text and "boom" in caplog.text


# -- supervision ----------------------------------------------------------------------------


def test_a_crashing_loop_is_restarted_and_never_kills_the_process(caplog):
    stop = threading.Event()
    health = svc.Health(started_at=T0)
    sup = svc.Supervisor(stop, health, lambda: datetime.now(UTC), base_delay=0.01)
    calls = []

    def flaky(stop_):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError(f"crash {len(calls)}")
        stop_.wait(5)

    caplog.set_level(logging.ERROR, "jobpilot.serve")
    sup.spawn("flaky", flaky)
    deadline = time.monotonic() + 5
    while len(calls) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(calls) == 3 and health.restarts["flaky"] == 2
    assert "flaky loop crashed; restarting" in caplog.text
    stop.set()
    assert sup.join(2) == []


# -- the whole service: chat keeps working during a long pipeline run ------------------------


def test_chat_is_answered_while_a_pipeline_run_is_still_going():
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    setup.write_secrets(cfg, {"bot_token": TOKEN})
    fake = FakeTelegram()
    started, release = threading.Event(), threading.Event()

    def slow_runner(cfg_, now):
        started.set()
        release.wait(10)
        return "slow run"

    service = svc.Service(cfg, api_factory=lambda token: make_api(fake),
                          assistant_factory=lambda c: FakeAssistant(),
                          pipeline_runner=slow_runner, notify_every=0.05)  # fmt: skip
    service.supervisor.base_delay = 0.01
    service.start()
    try:
        assert started.wait(5)
        fake.text("are you there?")
        assert fake.new_message.wait(5), fake.methods()
        assert fake.sent(OWNER)[0]["text"].startswith("You said: are you there?")
        assert not release.is_set()  # the pipeline run was still in progress
    finally:
        release.set()
        assert service.shutdown(timeout=40) == []


def test_service_needs_a_bot_token():
    cfg = make_cfg()
    with pytest.raises(Exception, match="telegram setup"):
        svc.Service(cfg, api_factory=lambda t: None)


# -- logging, single instance -----------------------------------------------------------------


def test_log_file_is_private_rotated_and_never_contains_the_token():
    cfg = make_cfg()
    handler = svc.setup_logging(cfg, stderr=False)
    assert isinstance(handler, logging.handlers.RotatingFileHandler)
    assert handler.maxBytes == svc.LOG_MAX_BYTES and handler.backupCount == svc.LOG_BACKUPS
    log = logging.getLogger("jobpilot.serve.test")
    log.info("calling https://api.telegram.org/bot%s/getMe", TOKEN)
    try:
        raise ValueError(f"bad url bot{TOKEN}")
    except ValueError:
        log.exception("oops")
    health = svc.Health(started_at=T0)
    log.info(health.line(T0 + timedelta(minutes=5)))
    handler.flush()
    path = svc.log_path(cfg)
    text = path.read_text()
    assert TOKEN not in text and text.count("<bot-token>") >= 2
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert svc.last_health_line(cfg).endswith("restarts=0")
    assert "health up=300s" in svc.last_health_line(cfg)


def test_only_one_serve_per_home():
    cfg = make_cfg()
    fd = svc.acquire_lock(cfg)
    try:
        assert svc.is_running(cfg)
        with pytest.raises(svc.AlreadyRunning):
            svc.acquire_lock(cfg)
    finally:
        import os

        os.close(fd)
    assert not svc.is_running(cfg)


# -- launchd ----------------------------------------------------------------------------------


def test_plist_rendering():
    cfg = make_cfg()
    xml = svc.render_plist(cfg, program=["/venv/bin/jobpilot", "serve"])
    d = plistlib.loads(xml)
    assert d["Label"] == "com.jobpilot.serve"
    assert d["ProgramArguments"] == ["/venv/bin/jobpilot", "serve"]
    assert d["RunAtLoad"] is True and d["KeepAlive"] == {"SuccessfulExit": False}
    assert d["EnvironmentVariables"]["JOBPILOT_HOME"] == str(cfg.home)
    assert "ANTHROPIC_API_KEY" not in d["EnvironmentVariables"]
    assert d["StandardErrorPath"].startswith(str(cfg.home / "logs"))
    assert d["ExitTimeOut"] > svc.SHUTDOWN_GRACE
    keyed = svc.render_plist(cfg, program=["x"], api_key="sk-ant-secret-value-123")
    assert plistlib.loads(keyed)["EnvironmentVariables"]["ANTHROPIC_API_KEY"] == (
        "sk-ant-secret-value-123"
    )
    shown = svc.redact_plist(keyed, "sk-ant-secret-value-123")
    assert "secret-value" not in shown and "hidden, 23 characters" in shown


def test_install_shows_the_file_and_writes_only_with_yes(no_library, monkeypatch):
    from jobpilot.cli import app

    cfg = make_cfg()
    monkeypatch.setattr(svc, "program_arguments", lambda: ["/venv/bin/jobpilot", "serve"])
    path = no_library / "com.jobpilot.serve.plist"
    out = CliRunner().invoke(app, ["service", "install"])
    assert out.exit_code == 0, out.output
    assert "<string>com.jobpilot.serve</string>" in out.output
    assert "Re-run with --yes" in out.output and not path.exists()
    out = CliRunner().invoke(app, ["service", "install", "--yes"])
    assert out.exit_code == 0, out.output
    assert path.exists() and plistlib.loads(path.read_bytes())["ProgramArguments"][-1] == "serve"
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert "launchctl bootstrap gui/$(id -u)" in out.output
    out = CliRunner().invoke(app, ["service", "status"])
    assert "installed at" in out.output and "not running" in out.output
    out = CliRunner().invoke(app, ["service", "uninstall"])
    assert out.exit_code == 0 and not path.exists() and "launchctl bootout" in out.output
    assert cfg.home.exists()


def test_install_with_api_key_is_private_and_never_prints_the_key(no_library, monkeypatch):
    from jobpilot.cli import app

    make_cfg()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-very-secret-key")
    monkeypatch.setattr(svc, "program_arguments", lambda: ["/venv/bin/jobpilot", "serve"])
    out = CliRunner().invoke(app, ["service", "install", "--yes", "--with-api-key"])
    assert out.exit_code == 0, out.output
    assert "very-secret" not in out.output
    path = no_library / "com.jobpilot.serve.plist"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_assistant_is_rebuilt_for_the_new_owner_after_pairing():
    cfg = make_cfg()
    built, closed = [], []

    class Recording(FakeAssistant):
        def __init__(self, cfg_):
            super().__init__()
            built.append(cfg_.telegram_owner_chat_id)

        def close(self):
            closed.append(1)

    owner = [""]
    proxy = svc.OwnerBoundAssistant(cfg, Recording, lambda: owner[0])
    proxy.handle_message("1", "hi")
    owner[0] = "777"
    proxy.handle_message("777", "hi again")
    proxy.handle_button("777", "act:cancel:1:x")
    proxy.close()
    assert built == ["", "777"] and len(closed) == 2


def test_real_assistant_can_be_built_by_the_service_factory():
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    assistant = svc.make_assistant(cfg)
    try:
        assert assistant.pending_actions() == []
    finally:
        getattr(assistant, "close", lambda: None)()


# -- background jobs (Assistant.run_jobs) from the notify loop ---------------------------------


def _jobs_service(cfg, asst):
    service = object.__new__(svc.Service)
    service.cfg = cfg
    service.assistant_factory = lambda c: asst
    service.pairing = SimpleNamespace(owner=lambda: OWNER)
    service._jobs_at = None
    return service


class JobsAssistant:
    def __init__(self):
        self.ticks, self.closed = [], 0

    def run_jobs(self, now):
        from jobpilot.assistant.api import Button, OutMessage

        self.ticks.append(now)
        return [OutMessage("Priya picked Tue 2pm. Send the invite?",
                           (Button("Send", "act:approve:3:nonce3"),))]  # fmt: skip

    def close(self):
        self.closed += 1


def test_jobs_tick_every_watched_poll_seconds_and_reach_the_owner():
    cfg = make_cfg(telegram_owner_chat_id=OWNER, job_kinds_enabled=("schedule_meeting",),
                   watched_poll_seconds=60, quiet_hours="")  # fmt: skip
    asst, delivered = JobsAssistant(), []
    service = _jobs_service(cfg, asst)
    notifier = SimpleNamespace(deliver=delivered.append)
    t0 = datetime(2026, 10, 30, 18, 0, tzinfo=UTC)
    for seconds in (0, 30, 60, 61, 125):
        service._run_jobs(t0 + timedelta(seconds=seconds), notifier)
    assert asst.ticks == [t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=125)]
    assert len(delivered) == 3 and delivered[0][0].buttons[0].label == "Send"
    assert asst.closed == 3


def test_jobs_are_off_by_default_and_held_in_quiet_hours():
    import dataclasses

    asst = JobsAssistant()
    notifier = SimpleNamespace(deliver=lambda m: None)
    t0 = datetime(2026, 10, 30, 18, 0, tzinfo=UTC)
    cfg = make_cfg(telegram_owner_chat_id=OWNER, quiet_hours="22:00-08:00")
    _jobs_service(cfg, asst)._run_jobs(t0, notifier)
    assert asst.ticks == []  # job_kinds_enabled = () locally by default
    on = dataclasses.replace(cfg, job_kinds_enabled=("schedule_meeting",))
    night = datetime(2026, 10, 31, 6, 30, tzinfo=UTC)  # 23:30 in Los Angeles
    _jobs_service(on, asst)._run_jobs(night, notifier)
    assert asst.ticks == []
    _jobs_service(on, asst)._run_jobs(t0, notifier)
    assert asst.ticks == [t0]


def test_a_failing_jobs_tick_never_breaks_the_loop(caplog):
    class Broken(JobsAssistant):
        def run_jobs(self, now):
            raise RuntimeError("calendar down")

    cfg = make_cfg(telegram_owner_chat_id=OWNER, job_kinds_enabled=("schedule_meeting",),
                   quiet_hours="")  # fmt: skip
    asst = Broken()
    _jobs_service(cfg, asst)._run_jobs(datetime(2026, 10, 30, 18, tzinfo=UTC),
                                      SimpleNamespace(deliver=None))
    assert asst.closed == 1 and "running background jobs failed" in caplog.text


def test_job_previews_are_marked_delivered_only_after_they_were_really_sent():
    cfg = make_cfg(telegram_owner_chat_id=OWNER, job_kinds_enabled=("schedule_meeting",),
                   quiet_hours="")  # fmt: skip

    class Marking(JobsAssistant):
        def __init__(self):
            super().__init__()
            self.marked = []

        def mark_delivered(self, ids):
            self.marked.append(list(ids))
            return [i for i, _ in ids]

    asst, sent = Marking(), []
    t0 = datetime(2026, 10, 30, 18, 0, tzinfo=UTC)
    _jobs_service(cfg, asst)._run_jobs(t0, SimpleNamespace(deliver=sent.append))
    assert len(sent) == 1 and asst.marked == [[(3, "nonce3")]]

    def down(msgs):
        raise ConnectionError("telegram down")

    asst2 = Marking()
    _jobs_service(cfg, asst2)._run_jobs(t0, SimpleNamespace(deliver=down))
    assert asst2.marked == []  # never confirmed: the preview can't be approved
