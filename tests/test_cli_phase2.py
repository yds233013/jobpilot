"""Phase 2 CLI commands with fakes: run, seed, digest, suggestions, trace, apps."""

import json
from datetime import timedelta

import pytest
from phase2_helpers import (
    NOW,
    ScriptedTransport,
    SyncingFakeMail,
    json_response,
    make_cfg,
    msg,
    triage_obj,
)
from rich.console import Console
from typer.testing import CliRunner

from jobpilot import cli
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.config import ConfigError, load_config
from jobpilot.llm import LLMClient, default_roles
from jobpilot.tracker.repo import Tracker

runner = CliRunner()


@pytest.fixture
def wired(monkeypatch):
    cfg = make_cfg()
    t = Tracker.open(cfg.db_path)
    t.upsert_application("Acme", "Backend Engineer", status="applied", company_domain="acme.com",
                         now=NOW - timedelta(days=3))  # fmt: skip
    t.close()
    mail = SyncingFakeMail([
        msg("a1"),
        msg("a2", from_email="jo@globex.com", subject="Your application to Globex",
            body="Thanks for applying to the Analyst role at Globex.", auth="weak"),
    ])  # fmt: skip
    script = ScriptedTransport(
        json_response(triage_obj()),
        json_response(triage_obj("application_received", company="Globex", role="Analyst",
                                 evidence=["Thanks for applying to the Analyst role"])),
    )  # fmt: skip
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    monkeypatch.setattr(cli, "console", Console(width=250))
    monkeypatch.setattr(cli, "make_mail_provider", lambda c: mail)
    monkeypatch.setattr(cli, "make_calendar_provider", lambda c: FakeCalendarProvider())
    monkeypatch.setattr(cli, "make_llm_client", lambda c, **kw: LLMClient(
        default_roles(c), transport=script, sleep=lambda s: None))  # fmt: skip
    return cfg, mail, script


def test_help_lists_phase2_commands():
    out = runner.invoke(cli.app, ["--help"]).output
    for cmd in ("run", "seed", "digest", "suggestions", "trace", "apps"):
        assert cmd in out


def test_run_suggestions_trace_apps_digest(wired):
    cfg, mail, script = wired
    r = runner.invoke(cli.app, ["run", "--limit", "5"])
    assert r.exit_code == 0, r.output
    assert "Digest:" in r.output and "LLM cost $" in r.output
    run_id = r.output.split("jobpilot trace ")[1].split()[0]
    assert len(list(cfg.digests_path.glob("*.md"))) == 1

    r = runner.invoke(cli.app, ["suggestions"])
    assert r.exit_code == 0 and "Globex" in r.output and "create" in r.output
    assert "globex.com" in r.output  # the exact domain is shown
    r = runner.invoke(cli.app, ["suggestions", "--accept", "1"])
    assert r.exit_code == 1 and "--confirm-domain globex.com" in r.output
    assert "Proposed company domain: globex.com" in r.output
    r = runner.invoke(cli.app, ["suggestions", "--accept", "1", "--confirm-domain", "globex.co"])
    assert r.exit_code == 1
    r = runner.invoke(cli.app, ["suggestions", "--accept", "1", "--confirm-domain", "globex.com"])
    assert r.exit_code == 0, r.output
    assert "Globex / Analyst is now applied" in r.output and "globex.com" in r.output
    r = runner.invoke(cli.app, ["suggestions", "--reject", "1"])
    assert r.exit_code == 1 and "no pending suggestion" in r.output

    r = runner.invoke(cli.app, ["trace", run_id[:10]])
    assert r.exit_code == 0, r.output
    assert "triage:a1" in r.output and "claude-sonnet" in r.output and "Total LLM cost" in r.output
    assert runner.invoke(cli.app, ["trace", "nope"]).exit_code == 1

    r = runner.invoke(cli.app, ["apps"])
    assert r.exit_code == 0 and "interviewing" in r.output and "Globex" in r.output

    r = runner.invoke(cli.app, ["digest"])
    assert r.exit_code == 0 and "# JobPilot digest" in r.output


def test_run_dry_run(wired):
    cfg, mail, script = wired
    r = runner.invoke(cli.app, ["run", "--dry-run"])
    assert r.exit_code == 0, r.output
    assert "dry run" in r.output and "applied" in r.output and "suggested" in r.output
    assert not cfg.digests_path.exists() and mail.syncs == 1
    t = Tracker.open(cfg.db_path)
    assert t.get(1).status == "applied" and t.pending_message_ids() == []
    t.close()


def test_seed_needs_user_email(monkeypatch):
    load_config()  # default config: user_email is empty
    r = runner.invoke(cli.app, ["seed"])
    assert r.exit_code == 1 and "user_email" in r.output


def test_config_validates_llm_keys():
    make_cfg(triage_model="claude-haiku-5-5", agent_effort="high", auto_apply_confidence=0.9)
    cfg = load_config()
    assert (cfg.triage_model, cfg.agent_effort, cfg.auto_apply_confidence) == (
        "claude-haiku-5-5",
        "high",
        0.9,
    )
    good = cfg.config_path.read_text()
    for key, bad in [("agent_effort", "turbo"), ("auto_apply_confidence", 0.2),
                     ("triage_model", "Bad Model!")]:  # fmt: skip
        lines = [ln for ln in good.splitlines() if not ln.startswith(f"{key} =")]
        cfg.config_path.write_text(f"{key} = {json.dumps(bad)}\n" + "\n".join(lines))
        with pytest.raises(ConfigError, match=key):
            load_config()


def test_apps_confirm(wired):
    cfg, mail, script = wired
    mail.add(
        msg(
            "a3",
            from_email="jo@initech.com",
            subject="Thanks for applying",
            body="Thanks for applying to the QA role at Initech.",
        )
    )
    script.items.append(json_response(triage_obj(
        "application_received", company="Initech", role="QA",
        evidence=["Thanks for applying to the QA role at Initech"])))  # fmt: skip
    assert runner.invoke(cli.app, ["run"]).exit_code == 0
    r = runner.invoke(cli.app, ["apps"])
    assert "(unconfirmed)" in r.output
    t = Tracker.open(cfg.db_path)
    (app,) = t.list_applications(company="Initech")
    t.close()
    r = runner.invoke(cli.app, ["apps", "--confirm", str(app.id)])
    assert r.exit_code == 0 and "Confirmed" in r.output
    assert "(unconfirmed)" not in runner.invoke(cli.app, ["apps"]).output
    assert runner.invoke(cli.app, ["apps", "--confirm", str(app.id)]).exit_code == 1
