"""`jobpilot dashboard` wires the CLI to the server (without starting it)."""

from __future__ import annotations

from typer.testing import CliRunner

from jobpilot.cli import app


def test_dashboard_command_defaults_to_localhost_read_only(monkeypatch):
    import jobpilot_dashboard.serve as serve

    calls = []
    monkeypatch.setattr(serve, "run", lambda **kw: calls.append(kw))
    r = CliRunner().invoke(app, ["dashboard"])
    assert r.exit_code == 0, r.output
    assert calls[0]["port"] == 8765 and calls[0]["allow_actions"] is False
    r = CliRunner().invoke(app, ["dashboard", "--allow-actions", "--port", "9000"])
    assert calls[1]["port"] == 9000 and calls[1]["allow_actions"] is True
    assert serve.HOST == "127.0.0.1"


def test_dashboard_refuses_privileged_ports():
    r = CliRunner().invoke(app, ["dashboard", "--port", "80"])
    assert r.exit_code != 0
