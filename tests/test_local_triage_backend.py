"""``triage_backend = "local"`` (RL_TRIAGE_RESULTS.md): opt-in, default stays the API,
refused hosted, never calls the API, never auto-applies. The model is a fake here."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from phase2_helpers import NOW, SyncingFakeMail, make_cfg, msg

from jobpilot.agent import local_triage as lt
from jobpilot.agent import pipeline
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.errors import ConfigError, LLMOutputError
from jobpilot.llm import LLMClient, default_roles
from jobpilot.tracker.repo import Tracker


def answer(label="interview_invite"):
    return json.dumps({"label": label, "action_needed": "reply_general", "company": "Acme",
                       "role": "Backend Engineer"})  # fmt: skip


def test_default_is_the_api_backend():
    assert make_cfg().triage_backend == "api"


def test_local_is_opt_in_and_validated(monkeypatch):
    monkeypatch.delenv("JOBPILOT_HOSTED", raising=False)
    assert make_cfg(triage_backend="local").triage_backend == "local"


def test_an_unknown_backend_is_refused():
    with pytest.raises(ConfigError, match="triage_backend"):
        make_cfg(triage_backend="gpu")


def test_local_is_refused_in_hosted_mode(monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    with pytest.raises(ConfigError, match="not hosted"):
        make_cfg(triage_backend="local")


def test_local_outcome_is_never_verified_for_a_job_label():
    m = msg("m1", subject="Interview with Acme", body="We'd like to invite you to interview.")
    out = lt.local_triage(m, None, now=NOW, tz=make_cfg().tz, generate_fn=lambda _: answer())
    assert out.label == "interview_invite" and out.company == "Acme"
    assert out.status == "unverified_evidence" and out.confidence == 0.0


def test_local_bad_output_raises_like_bad_api_json():
    m = msg("m1", subject="Hi", body="Hello")
    with pytest.raises(LLMOutputError):
        lt.local_triage(m, None, now=NOW, tz=make_cfg().tz, generate_fn=lambda _: "no idea")


def test_pipeline_uses_the_local_model_and_never_the_api(tmp_path, monkeypatch):
    monkeypatch.delenv("JOBPILOT_HOSTED", raising=False)
    c = make_cfg(triage_backend="local", triage_concurrency=4, agent_drafting_enabled=False)
    t = Tracker.open(c.db_path)
    mail = SyncingFakeMail([
        msg(f"m{i}", from_email=f"p{i}@people{i}.example", from_name=f"Person {i}",
            subject=f"Interview {i}", body="Can you interview next week?",
            date=NOW - timedelta(hours=4 - i))
        for i in range(3)])  # fmt: skip
    seen = []
    monkeypatch.setattr(lt, "_generate", lambda messages: seen.append(messages) or answer())

    def api(req):
        raise AssertionError("the API must not be called for triage")

    llm = LLMClient(default_roles(c), transport=api, sleep=lambda s: None)
    pipeline.run(c, t, mail, FakeCalendarProvider(), llm, now=NOW)
    rows = t.conn.execute("SELECT label, status FROM triage_results").fetchall()
    assert (
        len(seen) == 3
        and [tuple(r) for r in rows] == [("interview_invite", "unverified_evidence")] * 3
    )
    assert t.conn.execute("SELECT count(*) FROM application_events").fetchone()[0] == 0
    t.close()
