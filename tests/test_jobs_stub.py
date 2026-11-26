"""Phase 8 Step 0: the jobs interface and config keys exist with local-safe defaults."""

import pytest

from jobpilot.assistant import jobs
from jobpilot.config import load_config
from jobpilot.errors import ConfigError
from jobpilot.tracker import db


def test_job_constants():
    assert jobs.JOB_KINDS[0] == "schedule_meeting" and "chase" in jobs.JOB_KINDS
    assert set(jobs.FINISHED_STATUSES) <= set(jobs.JOB_STATUSES)
    conn = db.connect(":memory:")
    assert jobs.due_jobs(conn, None) == [] and jobs.watched_thread_ids(conn) == []


def test_assistant_has_no_jobs_yet(jobpilot_home):
    from jobpilot.assistant.api import Assistant

    asst = Assistant(load_config(), llm=object(), tracker_path=":memory:")
    try:
        assert asst.run_jobs() == [] and asst.jobs() == []
        assert asst.jobs("123", include_finished=True) == []
    finally:
        asst.close()


def test_defaults_keep_local_behavior(jobpilot_home, monkeypatch):
    monkeypatch.delenv("JOBPILOT_HOSTED", raising=False)
    cfg = load_config()
    assert cfg.hosted_mode is False and cfg.agent_drafting_enabled is True
    assert cfg.job_kinds_enabled == () and cfg.watched_poll_seconds == 60
    assert cfg.daily_usd_cap == 5.0


def _write(home, text):
    home.mkdir(mode=0o700, exist_ok=True)
    (home / "config.toml").write_text(text)


def test_keys_parse(jobpilot_home, monkeypatch):
    monkeypatch.delenv("JOBPILOT_HOSTED", raising=False)
    _write(jobpilot_home, 'hosted_mode = true\nagent_drafting_enabled = false\n'
                          'daily_usd_cap = 25\njob_kinds_enabled = ["schedule_meeting", '
                          '"schedule_meeting"]\nwatched_poll_seconds = 30\n')  # fmt: skip
    cfg = load_config()
    assert cfg.hosted_mode and not cfg.agent_drafting_enabled and cfg.daily_usd_cap == 25.0
    assert cfg.job_kinds_enabled == ("schedule_meeting",) and cfg.watched_poll_seconds == 30


def test_hosted_env_forces_hosted_mode(jobpilot_home, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    assert load_config().hosted_mode is True


@pytest.mark.parametrize("line", [
    'hosted_mode = "yes"', "agent_drafting_enabled = 1", "daily_usd_cap = 0",
    "daily_usd_cap = true", "daily_usd_cap = 5000", 'job_kinds_enabled = ["auto"]',
    'job_kinds_enabled = "chase"', "watched_poll_seconds = 1",
])  # fmt: skip
def test_bad_values_are_refused(jobpilot_home, line):
    _write(jobpilot_home, line + "\n")
    with pytest.raises(ConfigError):
        load_config()
