"""Regression tests for the Phase 3 round-1 review (B1-B3, M1-M2, S1-S8, nits)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from eval_fakes import FakeLLM
from typer.testing import CliRunner

from jobpilot.cli import app
from jobpilot.config import load_config
from jobpilot.errors import CassetteMissError, JobPilotError, LLMOutputError
from jobpilot.evals import datasets
from jobpilot.evals.compare import DEV_SET_NOTE, compare_runs
from jobpilot.evals.judge import judge_draft
from jobpilot.evals.metrics import summarize
from jobpilot.evals.report import comparison_line
from jobpilot.evals.runner import RunOptions, run_suite
from jobpilot.evals.store import EvalStore, Result
from jobpilot.evals.variants import get_variant

REPO = Path(__file__).resolve().parents[1]


def _run(
    store, run_id, outcomes, *, suite="triage", errors=(), hashes=None, cost=0.0, dataset=None
):
    store.start_run(run_id, suite, "v", dataset=dataset, git_sha=None, config={})
    for i, ok in enumerate(outcomes):
        err = "RuntimeError: boom" if i in errors else None
        exp = {"label": "rejection", "company": None, "role": None, "action_needed": "none"}
        store.add_result(
            Result(
                run_id,
                f"c{i:02d}",
                0,
                None if err else ok,
                {} if err else {"label": ok, "action": ok},
                {"expected": exp, "triage": {"label": "rejection"}},
                err,
                cost,
                1,
                (hashes or {}).get(i, f"h{i}"),
            )
        )
    store.finish_run(run_id, status="ok", summary=summarize(suite, store.results(run_id)))


# -- B1: errors are failures ----------------------------------------------------------------


def test_errored_cases_count_as_failures_in_metrics_and_compare(jobpilot_home):
    store = EvalStore.open()
    _run(store, "A", [True] * 10 + [False] * 2)
    _run(store, "B", [True] * 12, errors=range(10))  # B crashes on 10 of 12
    s = json.loads(store.get_run("B")["summary"])
    assert s["n_errors"] == 10 and s["pass_rate"] == pytest.approx(2 / 12)
    assert s["accuracy"] == pytest.approx(2 / 12)  # errors are wrong labels, not N/A
    rep = compare_runs(store, "A", "B")
    assert rep.primary.n == 12 and rep.verdict == "worse"
    assert any(w.startswith("WARNING: run B") for w in rep.warnings)


def test_only_skipped_rows_stay_unpaired(jobpilot_home):
    store = EvalStore.open()
    _run(store, "A", [True] * 10)
    store.start_run("B", "triage", "v", dataset=None, git_sha=None, config={})
    for i in range(10):
        skipped = i >= 8
        store.add_result(
            Result(
                "B",
                f"c{i:02d}",
                0,
                None if skipped else True,
                {},
                {},
                "skipped: LLM unusable" if skipped else None,
                0,
                0,
                f"h{i}",
            )
        )
    rep = compare_runs(store, "A", "B")
    assert rep.primary.n == 8 and rep.only_in_one == 2


# -- B2: a judge failure is never a pass ----------------------------------------------------


class _Raises:
    roles = {"judge": type("R", (), {"model": "m"})()}

    def __init__(self, exc):
        self.exc = exc

    def complete(self, *a, **k):
        raise self.exc


def _judge(llm):
    return judge_draft(
        llm, criterion="concise", task="t", thread="x", facts="{}", draft="d", step="s"
    )


def test_judge_errors_propagate():
    with pytest.raises(CassetteMissError):
        _judge(_Raises(CassetteMissError("no cassette")))

    class Bad(_Raises):
        def complete(self, *a, **k):
            return type("Resp", (), {"text": '{"verdict": "maybe"}'})()

    with pytest.raises(LLMOutputError):
        _judge(Bad(None))


def test_a_failing_judge_makes_the_drafting_case_an_error(jobpilot_home):
    fake = FakeLLM()

    def transport(req):
        if req["system"][0]["text"].startswith("You grade one email DRAFT"):
            raise RuntimeError("judge down")
        return fake(req)

    scenario = next(s for s in datasets.drafting_scenarios() if s["id"] == "thank-you-acknowledge")
    store = EvalStore.open()
    rid = run_suite(
        load_config(),
        RunOptions(
            suite="drafting",
            variant=get_variant("baseline"),
            mode="live",
            cases=[scenario],
            transport=transport,
        ),
        store,
    )
    (r,) = store.results(rid)
    assert r.error and r.passed is None and r.outcome is False
    assert json.loads(store.get_run(rid)["summary"])["pass_at_1"] == 0.0


# -- S2: duplicate drafts across days -------------------------------------------------------


def test_duplicate_drafts_are_counted_across_days():
    from jobpilot.agent.store import Store
    from jobpilot.evals.sim import run as simrun
    from jobpilot.evals.sim.story import build_stories
    from jobpilot.tracker.repo import Tracker

    tracker = Tracker.open(":memory:")
    state = simrun.SimState(
        simrun.SimConfig(companies=1, days=2),
        build_stories(1, 2, seed=1),
        simrun.SimMailbox(),
        tracker,
        Store(tracker.conn),
        load_config().tz,
    )
    for thread in ("t1", "t2"):
        state.mail.deliver(
            simrun._msg(
                state,
                thread=thread,
                from_name="R",
                from_email="a@x.example",
                subject="hi",
                body="b",
                date=simrun.SIM_START,
            )
        )
    for day in range(2):  # the same reply drafted on two different days
        state.mail.create_draft(
            ["a@x.example"], "Re: hi", "b", thread_id="t1", in_reply_to="<m1@x>"
        )
        state.mail.create_draft(["a@x.example"], "hi", "b", thread_id="t2")  # replies to nothing
        simrun.deliver_drafts(state, simrun.SIM_START + simrun.timedelta(days=day))
    assert state.duplicate_drafts == 1 and state.drafts_created == 4


# -- S3: pairing by content -----------------------------------------------------------------


def test_compare_refuses_changed_cases(jobpilot_home):
    store = EvalStore.open()
    _run(store, "A", [True] * 10)
    _run(store, "B", [True] * 10, hashes={3: "different"})
    with pytest.raises(JobPilotError, match="c03#0"):
        compare_runs(store, "A", "B")


def test_runner_stores_content_hashes_and_baseline_config(jobpilot_home):
    store = EvalStore.open()
    cases = datasets.drafting_scenarios()[:2]
    rid = run_suite(
        load_config(),
        RunOptions(
            suite="drafting",
            variant=get_variant("baseline"),
            mode="live",
            cases=cases,
            judge=False,
            transport=FakeLLM(),
        ),
        store,
    )
    assert all(r.case_hash and len(r.case_hash) == 16 for r in store.results(rid))
    store.set_baseline("drafting", rid)
    assert store.baseline_config("drafting")["variant"] == "baseline"


# -- S4 + M2 + S8: one verdict, direction-aware, dataset in the header ----------------------


def test_only_the_primary_metric_gets_a_verdict_and_cost_reads_right(jobpilot_home):
    store = EvalStore.open()
    _run(store, "A", [True] * 12, cost=0.017)
    _run(store, "B", [True] * 12, cost=0.001)  # 17x cheaper, same quality
    rep = compare_runs(store, "A", "B")
    assert rep.primary.metric == "pass rate"
    assert all(c.verdict == "ci only" for c in rep.secondary)
    cost = next(c for c in rep.secondary if "cost" in c.metric)
    assert cost.improved and "cheaper" in comparison_line(cost)
    assert "WORSE" not in comparison_line(cost)
    assert rep.datasets == ("synthetic", "synthetic") and DEV_SET_NOTE in rep.warnings


def test_compare_cli_prints_dataset_and_dev_set_note(jobpilot_home):
    store = EvalStore.open()
    _run(store, "A", [True] * 10, dataset="real")
    _run(store, "B", [True] * 10, dataset="real")
    out = CliRunner().invoke(app, ["eval", "compare", "A", "B"]).output
    assert "dataset: A=real B=real" in out and "dev set" not in out
    assert "Verdict on pass rate (the primary metric)" in out


# -- nits ---------------------------------------------------------------------------------


def test_trial_offset_draws_fresh_samples_but_pairs(jobpilot_home):
    store = EvalStore.open()
    cases = datasets.drafting_scenarios()[:2]
    fake = FakeLLM()

    def run(offset):
        return run_suite(
            load_config(),
            RunOptions(
                suite="drafting",
                variant=get_variant("baseline"),
                mode="live",
                cases=cases,
                judge=False,
                transport=fake,
                trial_offset=offset,
            ),
            store,
        )

    a = run(0)
    calls = fake.calls
    b = run(1)
    assert fake.calls > calls  # new cassettes: real (fake) calls again
    assert {r.trial for r in store.results(b)} == {0}  # stored trials still pair
    assert json.loads(store.get_run(b)["config"])["trial_offset"] == 1
    assert json.loads(store.get_run(b)["summary"])["cassette_hits"] == 0
    run(0)
    assert json.loads(store.get_run("latest:drafting")["summary"])["cassette_hits"] > 0
    assert a != b


def test_gate_needs_ten_auto_applies(monkeypatch, tmp_path, jobpilot_home):
    from jobpilot.evals import gate

    monkeypatch.setattr(datasets, "REGRESSIONS", tmp_path / "none.jsonl")
    monkeypatch.setattr(
        datasets,
        "triage_cases",
        lambda name: (
            [] if name != "synthetic" else datasets.read_jsonl(datasets.TRIAGE_SYNTHETIC)[:3]
        ),
    )
    monkeypatch.setattr(
        datasets, "drafting_scenarios", lambda name="scenarios": [] if name == "regressions" else []
    )

    def fake_run(cfg, opts, store):
        rid = f"gate-{opts.suite}"
        store.start_run(rid, opts.suite, "v", dataset="gate", git_sha=None, config={})
        store.finish_run(
            rid,
            status="ok",
            summary={
                "n_errors": 0,
                "auto_apply": {"n": 4, "correct": 4, "precision": 1.0, "ci95": [0.51, 1.0]},
            },
        )
        return rid

    monkeypatch.setattr(gate, "run_suite", fake_run)
    rep = gate.run_gate(load_config(), EvalStore.open(), get_variant("baseline"), include_sim=False)
    check = next(c for c in rep.checks if c[0] == "auto-apply precision")
    assert check[1] is False and "not enough evidence" in check[2]


def test_tuple_sampling_does_not_depend_on_the_hash_seed():
    code = (
        "from jobpilot.evals.gen_triage import sample_tuples; import hashlib; "
        "print(hashlib.sha1(repr(sample_tuples(80, 7)).encode()).hexdigest())"
    )
    outs = {
        subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
            cwd=REPO,
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(outs) == 1


def test_new_tuples_state_dates_and_expect_them():
    from jobpilot.evals.gen_triage import expected_for, sample_tuples
    from jobpilot.evals.prompts import generator_turn

    ts = sample_tuples(80, 7)
    a = next(t for t in ts if t.label == "assessment")
    assert a.deadline and expected_for(a)["deadline"] == a.deadline[:10]
    assert "Deadline to state explicitly" in generator_turn(a)
    s = next(t for t in ts if t.label == "interview_scheduled")
    assert s.interview_at and expected_for(s)["interview_at"] == s.interview_at[:10]
    r = next(t for t in ts if t.label == "rejection")
    assert expected_for(r)["deadline"] is None and r.deadline is None
