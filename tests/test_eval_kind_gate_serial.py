"""Job-kind gates run one trial at a time.

The frozen executor numbers fake sent mail with one process-wide counter, and that id is
echoed into the next model request, so parallel trials made replay miss cassettes at random
(2026-11-26, schedule_meeting j1-h-cancel). The gate must ignore --concurrency.
"""

import pytest

from jobpilot.evals import cli, runner


class _Stop(Exception):
    pass


def test_kind_gate_forces_one_trial_at_a_time(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path))
    seen = {}

    def fake_run_suite(cfg, opts, store):
        seen["concurrency"] = opts.concurrency
        raise _Stop

    monkeypatch.setattr(runner, "run_suite", fake_run_suite)
    with pytest.raises(_Stop):
        cli._kind_gate("schedule_meeting", variant="baseline", mode=cli.Mode("replay"), k=1,
                       concurrency=8)
    assert seen["concurrency"] == 1
