import dataclasses
import json
import ssl
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import FIXTURES
from rich.console import Console
from typer.testing import CliRunner

from jobpilot import cli
from jobpilot.calendar.base import Event
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.config import load_config
from jobpilot.errors import NetworkError
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.tracker.repo import Tracker

runner = CliRunner()


def test_help():
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    for cmd in ("auth", "doctor", "mail", "cal", "tracker"):
        assert cmd in result.output


def test_doctor_reports_missing_credentials(jobpilot_home):
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 1
    assert "credentials.json" in result.output
    assert "Desktop app" in result.output
    checks = {c.name: c.status for c in cli.run_doctor_checks()}
    assert checks["Data dir permissions"] == "ok"
    assert checks["Tracker database"] == "ok"
    assert checks["OAuth client (credentials.json)"] == "fail"
    assert checks["Token"] == checks["Gmail read"] == checks["Calendar read"] == "skip"


def test_doctor_flags_web_client_type(jobpilot_home):
    cfg = load_config()
    cfg.credentials_path.write_text(json.dumps({"web": {}}))
    checks = {c.name: (c.status, c.detail) for c in cli.run_doctor_checks()}
    status, detail = checks["OAuth client (credentials.json)"]
    assert status == "fail" and "Desktop app" in detail


def test_doctor_all_green_with_fakes(jobpilot_home, monkeypatch):
    cfg = load_config()
    cfg.credentials_path.write_text(json.dumps({"installed": {}}))

    class Prof(FakeMailProvider):
        def profile(self):
            return {"emailAddress": "candidate@example.com"}

    monkeypatch.setattr(cli.google_auth, "load_credentials", lambda c: object())
    monkeypatch.setattr(cli.google_auth, "granted_scopes", lambda c: set(cli.google_auth.SCOPES))
    monkeypatch.setattr(cli, "make_mail_provider", lambda c: Prof())
    monkeypatch.setattr(cli, "make_calendar_provider", lambda c: FakeCalendarProvider())
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "All checks passed" in result.output


def test_mail_search_uses_provider(monkeypatch):
    fake = FakeMailProvider.from_fixture(FIXTURES / "mailbox.yaml")
    monkeypatch.setattr(cli, "make_mail_provider", lambda c: fake)
    result = runner.invoke(cli.app, ["mail", "search", "subject:steps", "--max", "1"])
    assert result.exit_code == 0, result.output
    assert "1 message(s)" in result.output


def test_mail_search_without_auth_fails_cleanly():
    result = runner.invoke(cli.app, ["mail", "search", "anything"])
    assert result.exit_code == 1
    assert "jobpilot auth" in result.output


LA = ZoneInfo("America/Los_Angeles")


def test_cal_free_with_frozen_clock(monkeypatch):
    now = datetime(2026, 10, 27, 8, 0, tzinfo=LA)  # Tuesday 08:00 PDT
    busy = Event(
        "e", "standup", datetime(2026, 10, 27, 9, tzinfo=LA), datetime(2026, 10, 27, 10, tzinfo=LA)
    )
    monkeypatch.setattr(cli, "_now", lambda: now.astimezone(UTC))
    monkeypatch.setattr(cli, "make_calendar_provider", lambda c: FakeCalendarProvider([busy]))
    result = runner.invoke(cli.app, ["cal", "free", "--days", "1", "--minutes", "30"])
    assert result.exit_code == 0, result.output
    lines = [ln.strip() for ln in result.output.splitlines() if ln.strip()]
    assert lines[0] == "Tuesday Oct 27"
    assert lines[1] == "10:15 AM - 10:45 AM PDT"  # 09:00-10:00 busy + 15 min buffer
    assert lines[-1] == "04:15 PM - 04:45 PM PDT"
    assert len(lines) == 1 + 13  # 10:15 .. 16:15 every 30 min; Wed 08:00 cutoff
    assert "Wednesday" not in result.output


def test_cal_free_across_dst_shows_pst(monkeypatch):
    now = datetime(2026, 10, 30, 16, 30, tzinfo=LA)  # Friday afternoon PDT
    monkeypatch.setattr(cli, "_now", lambda: now.astimezone(UTC))
    monkeypatch.setattr(cli, "make_calendar_provider", lambda c: FakeCalendarProvider())
    result = runner.invoke(cli.app, ["cal", "free", "--days", "4", "--minutes", "60", "--max", "2"])
    lines = [ln.strip() for ln in result.output.splitlines() if ln.strip()]
    assert lines == ["Monday Nov 02", "09:00 AM - 10:00 AM PST", "10:00 AM - 11:00 AM PST"]


def test_mail_output_is_escaped(monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200))
    nasty = FakeMailProvider.from_fixture(FIXTURES / "mailbox.yaml")
    m = nasty.get_message("m1")
    nasty.messages["m1"] = dataclasses.replace(
        m, subject="[/] [bold red]boom[/bold red] [link=x]", from_name="[/x]", body_text="[/]"
    )
    monkeypatch.setattr(cli, "make_mail_provider", lambda c: nasty)
    result = runner.invoke(cli.app, ["mail", "search", "from:heynoah.io"])
    assert result.exit_code == 0, result.output
    assert "[/]" in result.output and "[bold red]boom" in result.output


def test_tracker_output_is_escaped(monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200))
    t = Tracker.open(load_config().db_path)
    t.upsert_application("[/]Evil[bold]", "SWE [/]", notes="x")
    t.close()
    result = runner.invoke(cli.app, ["tracker", "ls"])
    assert result.exit_code == 0, result.output
    assert "[/]Evil[bold]" in result.output


@pytest.mark.parametrize(
    "exc,expected",
    [
        (
            PermissionError(13, "Permission denied", "/x/jobpilot.db"),
            "Can't read/write /x/jobpilot.db: permission denied",
        ),
        (
            FileNotFoundError(2, "No such file or directory", "/x/token.json"),
            "Can't read/write /x/token.json: no such file or directory",
        ),
    ],
)
def test_local_file_errors_are_reported_as_local(monkeypatch, exc, expected):
    def boom(path):
        raise exc

    monkeypatch.setattr(cli.Tracker, "open", boom)
    monkeypatch.setattr(cli, "console", Console(width=200))
    result = runner.invoke(cli.app, ["tracker", "ls"])
    assert result.exit_code == 1
    assert expected in result.output
    assert "Network" not in result.output and "Traceback" not in result.output


@pytest.mark.parametrize(
    "exc",
    [
        ssl.SSLError("handshake failed"),
        OSError("Network is unreachable"),
        NetworkError("[/] could not reach Google"),
    ],
)
def test_network_errors_are_reported_cleanly(monkeypatch, exc):
    def boom(cfg):
        raise exc

    monkeypatch.setattr(cli, "make_mail_provider", boom)
    result = runner.invoke(cli.app, ["mail", "search", "x"])
    assert result.exit_code == 1
    assert "Error:" in result.output and "Traceback" not in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_tracker_ls():
    result = runner.invoke(cli.app, ["tracker", "ls"])
    assert result.exit_code == 0 and "No applications" in result.output
    t = Tracker.open(load_config().db_path)
    t.upsert_application("Noah", "SWE", status="applied")
    t.close()
    result = runner.invoke(cli.app, ["tracker", "ls", "--status", "applied"])
    assert "Noah" in result.output and "applied" in result.output
    result = runner.invoke(cli.app, ["tracker", "ls", "--status", "offer"])
    assert "No applications" in result.output


def test_mail_search_closes_the_provider(monkeypatch):
    closed = []

    class Closing(FakeMailProvider):
        def close(self):
            closed.append(True)

    fake = Closing.from_fixture(FIXTURES / "mailbox.yaml")
    monkeypatch.setattr(cli, "make_mail_provider", lambda c: fake)
    assert runner.invoke(cli.app, ["mail", "search", "x"]).exit_code == 0
    assert closed == [True]


def _tracker():
    return Tracker.open(load_config().db_path)


def test_tracker_pending_dead_and_retry(monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200))
    t = _tracker()
    t.commit_sync("gmail.history_id", "1", ["m1", "m2"])
    t.record_failure("m2", "ValueError: boom", dead=True)
    t.close()
    out = runner.invoke(cli.app, ["tracker", "pending"]).output
    assert "1 message(s) queued, 1 dead" in out
    out = runner.invoke(cli.app, ["tracker", "pending", "--dead"]).output
    assert "m2" in out and "ValueError: boom" in out
    assert runner.invoke(cli.app, ["tracker", "pending", "--retry", "m2"]).exit_code == 0
    assert "No dead letters" in runner.invoke(cli.app, ["tracker", "pending", "--dead"]).output
    assert runner.invoke(cli.app, ["tracker", "pending", "--retry", "nope"]).exit_code == 1


def test_tracker_drafts_needs_review_and_reset(monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200))
    t = _tracker()
    app = t.upsert_application("Acme", "SWE", status="applied").id
    rid = t.reserve_draft(app, "follow_up", "t1", run_id="x")
    t.fail_draft(rid)
    t.close()
    out = runner.invoke(cli.app, ["tracker", "drafts", "--needs-review"]).output
    assert "needs_review" in out and "follow_up" in out
    res = runner.invoke(cli.app, ["tracker", "drafts", "--reset", str(rid)])
    assert res.exit_code == 0 and "cleared" in res.output
    assert (
        "Nothing needs review"
        in runner.invoke(cli.app, ["tracker", "drafts", "--needs-review"]).output
    )
    assert runner.invoke(cli.app, ["tracker", "drafts", "--reset", "999"]).exit_code == 1
