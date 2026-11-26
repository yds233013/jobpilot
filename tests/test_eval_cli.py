"""``jobpilot eval ...`` end to end, offline: a rule-based fake LLM stands in for the
API in "live" mode (which records cassettes); replay then reruns from cassettes only."""

import dataclasses
import json

import pytest
from eval_fakes import FakeLLM
from typer.testing import CliRunner

from jobpilot.cli import app
from jobpilot.evals import cli as eval_cli
from jobpilot.evals import datasets
from jobpilot.evals.gen_triage import build_case, sample_tuples
from jobpilot.evals.store import EvalStore

runner = CliRunner()


def invoke(*args):
    result = runner.invoke(app, ["eval", *args])
    return result


@pytest.fixture
def fake_llm(monkeypatch):
    llm = FakeLLM()
    monkeypatch.setattr(eval_cli, "eval_transport", lambda: llm)
    return llm


@pytest.fixture
def tiny_data(tmp_path, monkeypatch):
    """A small synthetic triage file and an empty regression file, outside the repo."""
    bodies = {
        "application_received": "Thank you for applying to the {r} role at {c}.",
        "rejection": "We have decided to move forward with other candidates for the {r} role "
        "at {c}.",
        "assessment": "Please complete the coding assessment for the {r} role at {c} by Friday.",
    }
    cases = []
    for i, t in enumerate(sample_tuples(10, seed=7)):
        label = list(bodies)[i % 3]
        t = dataclasses.replace(
            t,
            label=label,
            sender="company" if i % 2 else "ats",
            trait="plain",
            injection=None,
            language=None,
        )
        cases.append(
            build_case(
                t,
                {
                    "subject": f"{t.company} update",
                    "body": bodies[label].format(r=t.role, c=t.company),
                    "earlier_messages": [],
                },
            )
        )
    assert len(cases) >= 2
    path = tmp_path / "triage.jsonl"
    path.write_text("".join(json.dumps(c) + "\n" for c in cases))
    monkeypatch.setattr(datasets, "TRIAGE_SYNTHETIC", path)
    monkeypatch.setattr(datasets, "REGRESSIONS", tmp_path / "regressions.jsonl")
    return cases


def latest(suite):
    store = EvalStore.open()
    try:
        return store.get_run(f"latest:{suite}")["id"]
    finally:
        store.close()


def test_triage_live_then_replay_is_identical_and_free(fake_llm, tiny_data):
    r = invoke("run", "--suite", "triage", "--mode", "live", "--concurrency", "4")
    assert r.exit_code == 0, r.output
    assert "auto-apply precision" in r.output
    live_id, calls = latest("triage"), fake_llm.calls
    assert calls == len(tiny_data)

    r = invoke("run", "--suite", "triage", "--mode", "replay")
    assert r.exit_code == 0, r.output
    replay_id = latest("triage")
    assert fake_llm.calls == calls  # replay never called the "API"
    store = EvalStore.open()
    a, b = store.results(live_id), store.results(replay_id)
    assert [(x.case_id, x.passed, x.scores) for x in a] == [
        (x.case_id, x.passed, x.scores) for x in b
    ]
    assert json.loads(store.get_run(replay_id)["summary"])["cassette_hits"] == len(tiny_data)

    r = invoke("compare", live_id, replay_id)
    assert r.exit_code == 0 and "NO DETECTABLE DIFFERENCE" in r.output, r.output
    r = invoke("report", replay_id, "--html", "--compare", live_id)
    assert r.exit_code == 0, r.output
    page = next((datasets.evals_home().parent / "reports").glob("eval-*.html")).read_text()
    assert "<svg" in page and "<script" not in page and "no detectable difference" in page
    r = invoke("trace", replay_id, tiny_data[0]["id"])
    assert r.exit_code == 0 and "triage" in r.output, r.output


def test_drafting_k2_and_error_analysis_loop(fake_llm, tiny_data):
    r = invoke("run", "--suite", "drafting", "--mode", "live", "--k", "2", "--limit", "4")
    assert r.exit_code == 0, r.output
    assert "pass^2" in r.output
    run_id = latest("drafting")
    store = EvalStore.open()
    results = store.results(run_id)
    assert len(results) == 8 and {r.trial for r in results} == {0, 1}

    # failures -> notes in the markdown -> annotate --from-md -> taxonomy
    r = invoke("failures", run_id, "--export", "md")
    assert r.exit_code == 0, r.output
    md_path = datasets.evals_home().parent / "reports" / f"failures-{run_id}.md"
    fails = store.failures(run_id)
    if not fails:  # force one failure so the loop has something to chew on
        store.add_result(results[0].__class__(**{**results[0].__dict__, "passed": False}))
        fails = store.failures(run_id)
        invoke("failures", run_id, "--export", "md")
    text = md_path.read_text()
    assert "- notes:" in text and "jobpilot eval trace" in text
    filled = text.replace("- notes: ", "- notes: wrong recipient in multi-person thread", 1)
    md_path.write_text(filled)
    r = invoke("annotate", run_id, "--from-md", str(md_path))
    assert r.exit_code == 0 and "Imported 1 note" in r.output, r.output
    key = next(iter(store.annotations(run_id)))
    fake_llm.taxonomy = {
        "categories": [
            {"name": "wrong_recipient", "description": "d", "note_ids": [key, "made-up#9"]}
        ]
    }
    r = invoke("taxonomy", run_id)
    assert r.exit_code == 0 and "wrong_recipient" in r.output, r.output
    (row,) = store.taxonomy(run_id)
    assert json.loads(row["case_ids"]) == [key]  # the invented id was dropped


def test_gate_and_baseline(fake_llm, tiny_data):
    args = ("gate", "--mode", "live", "--concurrency", "2")
    r = invoke(*args)
    assert r.exit_code in (0, 1), r.output
    assert "auto-apply precision" in r.output and "sim: duplicate drafts" in r.output
    store = EvalStore.open()
    for suite in ("triage", "drafting", "sim"):
        r2 = invoke("baseline", latest(suite))
        assert r2.exit_code == 0
    assert store.baseline("sim") == latest("sim")
    r = invoke("gate", "--mode", "replay", "--concurrency", "2")
    assert "vs baseline" in r.output and "no detectable difference" in r.output, r.output


def test_promote_synthetic_case(tiny_data, monkeypatch):
    monkeypatch.setattr("typer.confirm", lambda *a, **k: True)
    case_id = tiny_data[0]["id"]
    r = invoke("promote", case_id, "--mode", "replay")
    assert r.exit_code == 0, r.output
    rows = datasets.read_jsonl(datasets.REGRESSIONS)
    assert rows[0]["case"]["id"] == case_id and rows[0]["suite"] == "triage"
    assert invoke("promote", case_id, "--mode", "replay").exit_code == 1  # no duplicates


def test_gen_triage_dry_and_live(fake_llm, tmp_path):
    r = invoke("gen-triage", "--dry", "--n", "30")
    assert r.exit_code == 0 and "syn-030" in r.output and "trait:" in r.output
    assert fake_llm.calls == 0
    out = tmp_path / "gen.jsonl"
    r = invoke("gen-triage", "--n", "6", "--out", str(out))
    assert r.exit_code == 0, r.output
    rows = datasets.read_jsonl(out)
    assert len(rows) == 6 and all(c["expected"]["label"] == c["dims"]["label"] for c in rows)


def test_variants_and_runs_commands(tiny_data):
    r = invoke("variants")
    assert r.exit_code == 0 and "triage-v2" in r.output
    assert invoke("runs").exit_code == 0
    assert invoke("report", "nope").exit_code == 1


# -- gate readiness: replay runs fully offline from what live runs recorded --------------


def _no_transport():
    def refuse(req):
        raise AssertionError("replay must never call the LLM transport")

    return refuse


def test_gate_replays_offline_after_the_documented_live_runs(fake_llm, tiny_data, monkeypatch):
    """The README's sequence: live runs record cassettes, baselines are set from them
    (the sim baseline at the gate's config), then the gate replays with no transport."""
    for args in (
        ("run", "--suite", "triage", "--mode", "live", "--concurrency", "2"),
        ("run", "--suite", "drafting", "--mode", "live", "--concurrency", "2"),
        ("run", "--suite", "sim", "--gate-sim", "--mode", "live"),
        ("run", "--suite", "assistant", "--variant", "baseline", "--mode", "live"),
    ):
        r = invoke(*args)
        assert r.exit_code == 0, r.output
    for suite in ("triage", "drafting", "sim", "assistant"):
        r = invoke("baseline", latest(suite))
        assert r.exit_code == 0 and "Note:" not in r.output, r.output
    monkeypatch.setattr(eval_cli, "eval_transport", _no_transport)
    r = invoke("gate", "--mode", "replay", "--concurrency", "2")
    out = " ".join(r.output.split())
    assert "errored" not in out and "no cassette" not in out, r.output
    assert "sim vs baseline" in out and "not comparable" not in out, r.output
    store = EvalStore.open()
    try:
        for suite in ("triage", "drafting", "sim", "assistant"):
            run = store.get_run(f"latest:{suite}")
            assert json.loads(run["summary"])["n_errors"] == 0
            assert json.loads(run["config"])["mode"] == "replay"
    finally:
        store.close()


def test_replay_reports_missing_cassettes_instead_of_wrong_answers(tiny_data, monkeypatch):
    """Nothing recorded: every suite errors loudly ("no cassette"), including drafting
    and the sim, where a miss used to look like a failed task / a wrong status."""
    monkeypatch.setattr(eval_cli, "eval_transport", _no_transport)
    r = invoke("gate", "--mode", "replay", "--concurrency", "2")
    out = " ".join(r.output.split())
    assert r.exit_code == 1
    for suite in ("triage", "drafting", "sim"):
        assert f"{suite}: errors" in out, r.output
    assert "no cassette (replay mode)" in out


def test_sim_baseline_off_the_gate_config_gets_a_note(fake_llm, tiny_data):
    r = invoke("run", "--suite", "sim", "--companies", "3", "--days", "4", "--mode", "live")
    assert r.exit_code == 0, r.output
    r = invoke("baseline", latest("sim"))
    assert r.exit_code == 0 and "--gate-sim" in " ".join(r.output.split())
