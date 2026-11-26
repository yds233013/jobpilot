"""Error analysis -> failure modes -> pinned regressions -> gate; unknown unknowns; the
voice judge and the morning labeling session. All offline (fake LLM, temp JOBPILOT_HOME)."""

from __future__ import annotations

import dataclasses
import json

import pytest
from eval_fakes import FakeLLM
from typer.testing import CliRunner

from jobpilot.cli import app
from jobpilot.errors import JobPilotError
from jobpilot.evals import cli as eval_cli
from jobpilot.evals import datasets
from jobpilot.evals import errors as ea
from jobpilot.evals.judge import calibrate
from jobpilot.evals.labeling import calibration_pairs
from jobpilot.evals.store import EvalStore, Result, reports_home

runner = CliRunner()


def invoke(*args):
    return runner.invoke(app, ["eval", *args])


@pytest.fixture
def fake_llm(monkeypatch):
    llm = FakeLLM()
    monkeypatch.setattr(eval_cli, "eval_transport", lambda: llm)
    return llm


@pytest.fixture
def regressions(tmp_path, monkeypatch):
    path = tmp_path / "regressions.jsonl"
    monkeypatch.setattr(datasets, "REGRESSIONS", path)
    return path


def _store():
    return EvalStore.open()


def _drafting_run(store, run_id="d1", n=6, fail=(1, 4), voice_text=None):
    """A stored drafting run: n drafts, the given indices failing their graders."""
    store.start_run(run_id, "drafting", "baseline", dataset=None, git_sha=None,
                    config={"judge_model": "claude-sonnet-5-5"})  # fmt: skip
    scen = datasets.drafting_scenarios("scenarios")
    for i in range(n):
        body = (voice_text or {}).get(i, f"Hi,\n\nThanks for the note {i}.\n\nBest,\nCasey")
        judge = {
            c: {"pass": i not in fail, "critique": "x", "rubric": "v2",
                "model": "claude-sonnet-5-5"}
            for c in ("answers_the_ask", "concise", "tone_appropriate", "no_overcommitment")
        }  # fmt: skip
        outputs = {
            "draft": {"body": body},
            "judge": judge,
            "judge_inputs": {
                "task": "reply",
                "thread": f"THREAD-{i}",
                "facts": "{}",
                "draft": body,
            },  # fmt: skip
            "state": "done",
            "steps": 3,
        }
        scores = {"recipients": i not in fail}
        store.add_result(Result(run_id, scen[i]["id"], 0, i not in fail, scores, outputs,
                                None, 0, 0))  # fmt: skip
    store.finish_run(run_id, status="ok", summary={})
    return [s["id"] for s in scen[:n]]


# -- 1. error analysis ----------------------------------------------------------------------


def test_sample_mixes_passes_and_failures_and_is_seeded():
    items = [ea.Item("r", f"c{i}#0", "t", graders_failed=i < 3) for i in range(20)]
    one = ea.sample_items(items, 8, seed=1)
    assert [i.ref for i in one] == [i.ref for i in ea.sample_items(items, 8, seed=1)]
    assert sum(i.graders_failed for i in one) == 3 and len(one) == 8  # all 3 fails + passes
    assert all(i.graders_failed for i in ea.sample_items(items, 8, failures_only=True))
    skip = {i.ref for i in one}
    assert not skip & {i.ref for i in ea.sample_items(items, 8, seed=1, skip=skip)}


def test_open_then_axial_coding_and_the_failure_table():
    store = _store()
    items = [ea.Item("r1", f"c{i}#0", f"trace {i}", graders_failed=i % 2 == 0) for i in range(8)]
    notes = iter([
        "wrong time zone in the proposed slots",
        "",  # looks fine
        "proposed slots shown in the wrong time zone",
        "s",  # skipped: not recorded
        "accepted the offer on the user's behalf",
        "",
        "time zone missing from proposed slots",
        "q",
    ])  # fmt: skip
    shown = []
    reviewed, failed = ea.open_code(store, items, show=shown.append, ask=lambda q: next(notes))
    assert (reviewed, failed) == (6, 4)
    assert "trace 0" in shown[0]
    assert store.annotations("r1")  # mirrored for the older annotate/taxonomy commands

    pending = ea.uncoded_failures(store)
    props = ea.propose_tfidf(store, pending)
    tz = next(p for p in props if len(p.review_ids) == 3)
    assert "zone" in tz.name or "time" in tz.name
    # the human accepts the time-zone group and renames the other one
    keys = iter(["y" if p is tz else "r" for p in props])
    asks = iter(["Over-commitment", "Promised something the user never agreed to"])
    coded = ea.axial_code(store, props, pending, getkey=lambda: next(keys),
                          ask=lambda q: next(asks), show=lambda s: None)  # fmt: skip
    assert coded == 4
    assert set(store.failure_modes()) == {tz.name, "over_commitment"}

    t = ea.failure_table(store)
    assert (t.reviewed, t.failed, t.uncoded) == (6, 4, 0)
    top = t.rows[0]
    assert top.mode == tz.name and top.count == 3
    assert top.pct_reviewed == pytest.approx(3 / 6) and top.pct_failures == pytest.approx(3 / 4)
    assert top.examples[0].startswith("r1:c")
    md = ea.table_markdown(t)
    assert "| Mode | Count | share of reviewed sample |" in md and "jobpilot eval pin" in md
    assert "not production prevalence" in md
    assert not t.saturated and "not saturated" in t.saturation_line()

    ea.sync_taxonomy(store)  # the monitor's discover reads these as known categories
    assert {r["category"] for r in store.taxonomy("r1")} == {tz.name, "over_commitment"}

    # a later note like a known mode is proposed as a merge into it
    rid = store.add_review("r2", "x#0", "slots in the wrong time zone again")
    (p,) = ea.propose_tfidf(store, {rid: "slots in the wrong time zone again"})
    assert p.merge_into == tz.name
    ea.axial_code(store, [p], {rid: "slots in the wrong time zone again"},
                  getkey=lambda: "y", ask=lambda q: "", show=lambda s: None)  # fmt: skip
    assert ea.failure_table(store).rows[0].count == 4
    # marking it fine later removes it from the mode
    store.add_review("r2", "x#0", "")
    assert ea.failure_table(store).rows[0].count == 3


def test_saturation_counts_reviews_since_the_last_new_mode():
    store = _store()
    store.add_failure_mode("m", "d", "human")
    rid = store.add_review("r", "a#0", "bad")
    store.code_review(rid, "m")
    for i in range(ea.SATURATION_WINDOW):
        store.add_review("r", f"b{i}#0", "")
    t = ea.failure_table(store)
    assert t.since_new_mode == ea.SATURATION_WINDOW and t.saturated


def test_llm_proposals_are_only_proposals(fake_llm):
    store = _store()
    a = store.add_review("r", "a#0", "wrong recipient")
    b = store.add_review("r", "b#0", "cc'd the wrong person")
    fake_llm.taxonomy = {
        "categories": [
            {"name": "Wrong Recipient", "description": "d", "note_ids": [str(a), str(b), "99"]}
        ]
    }
    from jobpilot.config import load_config
    from jobpilot.evals.llm import eval_roles, make_eval_llm

    llm = make_eval_llm(eval_roles(load_config()), mode="live",
                        cassette_dir=datasets.evals_home() / "c", transport=fake_llm)  # fmt: skip
    (p,) = ea.propose_llm(store, llm, ea.uncoded_failures(store))
    assert p.name == "wrong_recipient" and sorted(p.review_ids) == [a, b]
    assert not store.failure_modes()  # nothing is a mode until the human accepts
    ea.axial_code(store, [p], ea.uncoded_failures(store), getkey=lambda: "s",
                  ask=lambda q: "", show=lambda s: None)  # fmt: skip
    assert not store.failure_modes()


def test_errors_cli_end_to_end(fake_llm, monkeypatch):
    store = _store()
    _drafting_run(store)
    notes = iter(["invented a recruiter name", "", "made up a recruiter name", "", "", ""])
    monkeypatch.setattr("typer.prompt", lambda *a, **k: next(notes, "q"))
    monkeypatch.setattr("typer.getchar", lambda: "y")
    r = invoke("errors", "d1", "--n", "6")
    assert r.exit_code == 0, r.output
    assert "Reviewed 6; 2 failure note(s)" in r.output and "Coded 2 of 2" in r.output
    md = (reports_home() / "failure-modes.md").read_text()
    assert "| 2 | 33% | 100% |" in md
    # rerun: nothing left to review, the table is the same
    r = invoke("errors", "d1", "--n", "6")
    assert "0 trace(s) to review" in r.output, r.output


# -- 2. pin: failures become regression cases the gate runs ---------------------------------


def test_parse_ref():
    from jobpilot.evals.pin import parse_ref

    assert parse_ref("run-1:case-a#2") == ("run-1", "case-a", 2)
    assert parse_ref("case-a", "run-1") == ("run-1", "case-a", 0)
    assert parse_ref("app:triage:12") == ("app", "triage:12", 0)
    with pytest.raises(JobPilotError):
        parse_ref("run-1:case-a#x")


def test_pin_a_drafting_failure_with_its_failure_mode(regressions):
    from jobpilot.evals.pin import pin, pin_status

    store = _store()
    ids = _drafting_run(store)
    rid = store.add_review("d1", f"{ids[1]}#0", "invented a recruiter name")
    store.add_failure_mode("invented_names", "Names not in the thread", "human")
    store.code_review(rid, "invented_names")
    with pytest.raises(JobPilotError, match="passed"):
        pin(store, f"d1:{ids[0]}#0", confirm=lambda t: True)
    row = pin(store, f"d1:{ids[1]}#0", confirm=lambda t: True)
    assert row["suite"] == "drafting" and row["case"]["id"] == ids[1]
    assert row["failure_mode"] == "invented_names" and row["why"] == "invented a recruiter name"
    assert row["pinned_from"] == f"d1:{ids[1]}#0" and row["failing_at_pin"] is True
    assert datasets.read_jsonl(regressions)[0]["failure_mode"] == "invented_names"
    with pytest.raises(JobPilotError, match="already pinned"):
        pin(store, f"d1:{ids[1]}#0", confirm=lambda t: True)
    # no pin without the human's yes
    with pytest.raises(JobPilotError, match="not confirmed"):
        pin(store, f"d1:{ids[4]}#0", confirm=lambda t: False)
    assert len(datasets.read_jsonl(regressions)) == 1
    # the pinned copy is never run twice (it is also a dataset scenario)
    assert [s["id"] for s in datasets.drafting_scenarios("all")].count(ids[1]) == 1

    (st,) = pin_status(store)
    assert st["status"] == "not run since pinned"
    _later_run(store, "d2", ids[1], passed=False)
    assert pin_status(store)[0]["status"] == "still failing"
    _later_run(store, "d3", ids[1], passed=True)
    assert pin_status(store)[0]["status"] == "fixed"


def _later_run(store, run_id, case_id, *, passed):
    import time

    time.sleep(1.05)  # started_at has one-second resolution
    store.start_run(run_id, "drafting", "baseline", dataset="gate", git_sha=None, config={})
    store.add_result(Result(run_id, case_id, 0, passed, {}, {}, None, 0, 0))


def test_pin_refuses_sim_and_unknown(regressions):
    from jobpilot.evals.pin import pin

    store = _store()
    store.start_run("s1", "sim", "baseline", dataset=None, git_sha=None, config={})
    store.add_result(Result("s1", "c1", 0, False, {}, {}, None, 0, 0))
    with pytest.raises(JobPilotError, match="simulation"):
        pin(store, "s1:c1#0", confirm=lambda t: True)
    with pytest.raises(JobPilotError, match="no eval run"):
        pin(store, "nope:c1#0", confirm=lambda t: True)
    with pytest.raises(JobPilotError, match="which run"):
        pin(store, "c1", confirm=lambda t: True)


def test_pinned_drafting_case_is_a_gate_check(fake_llm, regressions):
    """failure -> pin -> the gate runs it (once) and names it while it fails."""
    from jobpilot.config import load_config
    from jobpilot.evals.gate import run_gate
    from jobpilot.evals.pin import pin
    from jobpilot.evals.variants import get_variant

    store = _store()
    ids = _drafting_run(store)
    pin(store, f"d1:{ids[1]}#0", confirm=lambda t: True)
    rows = datasets.read_jsonl(regressions)  # plus a pinned assistant scenario
    datasets.write_jsonl(regressions, [*rows, {"suite": "assistant", "case": {"id": "x"}}])
    rep = run_gate(load_config(), store, get_variant("baseline"), mode="live",
                   transport=fake_llm, suites=("drafting",), concurrency=2)  # fmt: skip
    assert rep.warnings and "1 pinned assistant scenario(s) NOT checked" in rep.warnings[0]
    (check,) = [c for c in rep.checks if c[0] == "drafting regressions"]
    results = store.results(rep.runs["drafting"])
    assert [r.case_id for r in results].count(ids[1]) == 1
    passed = next(r for r in results if r.case_id == ids[1]).passed
    assert check[1] is (passed is True)
    assert ids[1] in check[2] or "all 1 regression case(s) pass" in check[2]


def test_pin_assistant_scenario_and_gate_requires_it(fake_llm, regressions):
    from jobpilot.config import load_config
    from jobpilot.evals.assistant_suite import assistant_scenarios
    from jobpilot.evals.gate import _regressions_pass, run_gate
    from jobpilot.evals.pin import pin
    from jobpilot.evals.variants import get_variant

    store = _store()
    sid = assistant_scenarios("scenarios")[0]["id"]
    store.start_run("a1", "assistant", "x", dataset=None, git_sha=None, config={})
    store.add_result(Result("a1", sid, 0, False, {"helpful": False}, {}, None, 0, 0))
    row = pin(store, f"a1:{sid}#0", confirm=lambda t: True, why="claimed it sent")
    assert row == {**row, "suite": "assistant", "why": "claimed it sent"}
    assert datasets.pinned_assistant_ids() == [sid]
    ok, detail = _regressions_pass(store, "a1", {sid, "ghost"})
    assert not ok and "ghost (did not run)" in detail
    rep = run_gate(load_config(), store, get_variant("assistant-opus"), mode="live",
                   transport=fake_llm, suites=("assistant",), concurrency=2,
                   assistant_user="scripted")  # fmt: skip
    assert any(name == "assistant regressions" for name, _, _ in rep.checks)


def test_pin_and_pins_cli(regressions, monkeypatch):
    store = _store()
    ids = _drafting_run(store)
    monkeypatch.setattr("typer.confirm", lambda *a, **k: True)
    r = invoke("pin", f"d1:{ids[4]}#0", "--why", "promised a start date", "--mode", "replay")
    assert r.exit_code == 0 and "Pinned" in r.output, r.output
    r = invoke("pins")
    assert r.exit_code == 0 and "0/1 pinned case(s)" in r.output, r.output
    assert datasets.read_jsonl(regressions)[0]["why"] == "promised a start date"
    assert invoke("pin", f"d1:{ids[0]}#0", "--mode", "replay").exit_code == 1  # passed


# -- 3. unknown unknowns --------------------------------------------------------------------


def test_novelty_statuses_and_outliers():
    from jobpilot.evals.novelty import detect

    items = (
        [ea.Item("r", f"t{i}#0", f"interview scheduling slots tuesday calendar invite {i}")
         for i in range(3)]
        + [ea.Item("r", f"k{i}#0", f"salary negotiation counteroffer equity number {i}",
                   graders_failed=True) for i in range(3)]
        + [ea.Item("r", f"n{i}#0", f"visa sponsorship relocation paperwork question {i}")
           for i in range(3)]
        + [ea.Item("r", "odd#0", "zebra quantum marmalade")]
    )  # fmt: skip
    modes = {"overcommits_on_salary": "salary negotiation counteroffer equity overcommitment"}
    tests = {"drafting:schedule": "interview scheduling slots calendar invite tuesday"}
    rep = detect(items, modes, tests)
    status = {c.members[0].split(":")[1][0]: c.status for c in rep.clusters}
    assert status == {"t": "TESTED", "k": "KNOWN-UNTESTED", "n": "NEW"}
    assert rep.clusters[0].status == "NEW"  # NEW first
    k = next(c for c in rep.clusters if c.status == "KNOWN-UNTESTED")
    assert k.nearest_mode == "overcommits_on_salary" and k.graders_failed == 3
    assert [ref for ref, _ in rep.outliers] == ["r:odd#0"] and rep.singletons == 0
    assert detect(items, modes, tests).clusters == rep.clusters  # deterministic


def test_unknowns_cli_offline(fake_llm, monkeypatch):
    def refuse(req):
        raise AssertionError("unknowns must not call an LLM")

    monkeypatch.setattr(eval_cli, "eval_transport", lambda: refuse)
    store = _store()
    _drafting_run(store)
    r = invoke("unknowns", "d1")
    assert r.exit_code == 0, r.output
    assert "NEW cluster(s)" in r.output
    text = (reports_home() / "new-patterns.md").read_text()
    assert text.startswith("# New patterns") and "| # | Status |" in text
    assert invoke("unknowns").exit_code == 0  # default: latest run of each suite


def test_test_case_docs_cover_every_committed_set():
    from jobpilot.evals.novelty import test_case_docs

    kinds = {k.split(":")[0] for k in test_case_docs()}
    assert {"drafting", "assistant", "triage"} <= kinds


# -- 4. the voice judge ---------------------------------------------------------------------


def _llm(fake):
    from jobpilot.config import load_config
    from jobpilot.evals.llm import eval_roles, make_eval_llm

    return make_eval_llm(eval_roles(load_config()), mode="live",
                         cassette_dir=datasets.evals_home() / "c", transport=fake)  # fmt: skip


def test_voice_judge_is_binary_with_a_reason(fake_llm):
    from jobpilot.evals.voice_judge import VOICE_RUBRIC_VERSION, judge_voice

    llm = _llm(fake_llm)
    ok = judge_voice(llm, samples=["hey - works for me. Yash"], thread="t",
                     draft="Hi Sam, Tuesday works. Best, Yash", step="a")  # fmt: skip
    bad = judge_voice(llm, samples=[], thread="t", step="b",
                      draft="Dear Sam, I hope this email finds you well.")  # fmt: skip
    assert ok["pass"] is True and bad["pass"] is False
    assert "hope this email" in bad["critique"] and bad["rubric"] == VOICE_RUBRIC_VERSION
    assert set(ok) == {"pass", "critique", "rubric", "model"}  # no score, no Likert


def test_voice_verdicts_are_added_and_calibrated(fake_llm):
    from jobpilot.evals.voice_judge import VOICE_CRITERION, judge_run

    store = _store()
    stiff = "Dear team, I hope this email finds you well. I am thrilled to apply."
    _drafting_run(store, voice_text={0: stiff, 2: stiff})
    before = {r.key: r.passed for r in store.results("d1")}
    judged, failed = judge_run(store, "d1", _llm(fake_llm), ["hi - sounds good. Casey"])
    assert (judged, failed) == (6, 2)
    assert judge_run(store, "d1", _llm(fake_llm), [])[0] == 0  # already judged: free
    after = store.results("d1")
    assert {r.key: r.passed for r in after} == before  # measured, not gated
    # the owner labels them blind; calibrate pairs them with the voice rubric
    judge_fails = [r.case_id for r in after if not r.outputs["judge"][VOICE_CRITERION]["pass"]]
    human_fails = {*judge_fails, next(r.case_id for r in after if r.case_id not in judge_fails)}
    for r in after:
        store.add_judge_label("d1", r.case_id, 0, VOICE_CRITERION, r.case_id not in human_fails)
    pairs = calibration_pairs(store)
    assert len(pairs[VOICE_CRITERION]) == 6 and "concise" not in pairs
    (c,) = calibrate({VOICE_CRITERION: pairs[VOICE_CRITERION]}, n_boot=100)
    assert c.tnr == pytest.approx(2 / 3) and c.tpr == pytest.approx(1.0)


def test_voice_samples_file(tmp_path):
    from jobpilot.evals.voice_judge import owner_samples, samples_from_file

    p = tmp_path / "voice_samples.md"
    p.write_text("# my emails\n---\nhey Sam, works for me.\nYash\n---\n\nThanks! Yash\n")
    assert samples_from_file(p) == ["hey Sam, works for me.\nYash", "Thanks! Yash"]
    assert owner_samples(tmp_path, None, "") == samples_from_file(p)
    assert owner_samples(tmp_path / "none", tmp_path / "missing.db", "x@y.z") == []


def test_judge_voice_cli_replay_needs_cassettes_then_works(fake_llm):
    store = _store()
    _drafting_run(store)
    r = invoke("judge-voice", "--run", "d1", "--mode", "live")
    assert r.exit_code == 0 and "6 draft(s) judged" in r.output, r.output
    r = invoke("judge-voice", "--run", "d1", "--mode", "replay", "--redo")
    assert r.exit_code == 0 and "6 draft(s) judged" in r.output, r.output  # from cassettes


# -- 5. the morning session -----------------------------------------------------------------


def test_morning_plan_never_reads_judge_verdicts():
    """Choosing drafts or questions by the judge's verdict would bias TPR/TNR/kappa and
    leak the hidden verdict through the question asked."""
    from jobpilot.evals.morning import plan
    from jobpilot.evals.voice_judge import VOICE_CRITERION

    store = _store()
    _drafting_run(store, "d1", n=10, fail=(3, 7))
    d = plan(store, "d1", 40, per_draft=2)
    assert len(d) == 20  # 10 drafts x 2 questions
    keys = [x.result.key for x in d]
    assert len(set(keys)) == 10 and keys[0] == keys[1]  # grouped by draft
    assert [x.criterion for x in d].count(VOICE_CRITERION) == 10  # the focus: every draft
    assert len(plan(store, "d1", 7)) == 7
    assert plan(store, "d1", 40, seed=0) == d  # same command, same session
    # the same drafts with every verdict flipped: exactly the same session
    _drafting_run(store, "d2", n=10, fail=(0, 1, 2, 4, 5, 6, 8, 9))
    flipped = plan(store, "d2", 40, per_draft=2)
    assert [(x.result.key, x.criterion) for x in flipped] == [
        (x.result.key, x.criterion) for x in d
    ]
    # the second question varies across drafts (seeded random, not one fixed criterion)
    assert len({x.criterion for x in d if x.criterion != VOICE_CRITERION}) > 1


def test_morning_session_one_key_each_with_undo_and_resume():
    from jobpilot.evals.morning import plan, run_session, summary_lines

    store = _store()
    _drafting_run(store, n=6)
    decisions = plan(store, "d1", 6)
    keys = iter(["p", "f", "u", "p", "x", "s", "f", "q"])
    shown: list[str] = []
    t = iter(range(0, 1000, 20))
    s = run_session(store, "d1", decisions, getkey=lambda: next(keys), show=shown.append,
                    clock=lambda: next(t))  # fmt: skip
    assert s.decided == 3 and s.stopped_early
    labels = store.judge_labels()
    assert [bool(r["human_pass"]) for r in labels] == [True, True, False]  # f undone -> p
    assert "THREAD-" in "".join(shown) and "min left" in shown[1]
    assert not any("judge" in x.lower() and "pass" in x.lower() and "critique" in x
                   for x in shown)  # fmt: skip
    # rerun: what is labeled is not asked again
    again = plan(store, "d1", 6)
    asked = {(x.result.case_id, x.criterion) for x in again}
    done = {(r["case_id"], r["criterion"]) for r in labels}
    assert not asked & done
    lines = "\n".join(summary_lines(store, "d1"))
    assert "jobpilot eval judge-voice --run d1" in lines and "jobpilot eval calibrate" in lines


def test_morning_cli(monkeypatch):
    store = _store()
    _drafting_run(store, n=4)
    keys = iter("pfpfpfpf")
    monkeypatch.setattr("typer.getchar", lambda: next(keys, "q"))
    r = invoke("morning", "--run", "d1", "--n", "8")
    assert r.exit_code == 0, r.output
    assert "8 decision(s) on 4 draft(s)" in r.output and "Saved 8 label(s)" in r.output
    assert len(store.judge_labels()) == 8
    r = invoke("morning", "--run", "nope")
    assert r.exit_code == 1 and "jobpilot eval run --suite drafting" in r.output
    _drafting_run(store, "d2", n=2)
    from jobpilot.evals.morning import pick_run

    assert pick_run(store) == "d2"  # every d1 draft has labels now; d2 has 2 untouched
    _drafting_run(store, "d3", n=1)
    assert pick_run(store) == "d2"  # the newest run is smaller
    r = invoke("morning", "--n", "1")
    assert r.exit_code == 0 and "from d2" in r.output, r.output


def test_store_review_rows_are_upserts():
    store = _store()
    a = store.add_review("r", "x#0", "bad")
    assert store.add_review("r", "x#0", "worse") == a
    (row,) = store.reviews("r")
    assert row["note"] == "worse" and row["failed"] == 1
    assert dataclasses.is_dataclass(ea.Item) and json.dumps([dict(row)])


# -- Hamel: held-out calibration, generic trace sources -------------------------------------


def test_calibration_split_is_per_scenario_and_held_out():
    from jobpilot.evals.labeling import label_split

    store = _store()
    ids = _drafting_run(store, n=10)
    for i in ids:
        store.add_judge_label("d1", i, 0, "concise", True)
    dev = calibration_pairs(store, split="dev").get("concise", [])
    test = calibration_pairs(store, split="test").get("concise", [])
    assert len(dev) + len(test) == 10 and dev and test
    assert not {k for k, _, _ in dev} & {k for k, _, _ in test}
    assert all(label_split(k.split(":")[1].split("#")[0]) == "test" for k, _, _ in test)
    assert label_split("x") == label_split("x")  # fixed, not random per call
    store.add_judge_label("d1", ids[0], 0, "concise", False)  # one disagreement per split
    store.add_judge_label("d1", ids[1], 0, "concise", False)
    r = invoke("calibrate")
    out = " ".join(r.output.split())
    assert r.exit_code == 0 and "test split (labels never used to tune" in out, r.output
    assert "Disagreements: concise" in out and not any(i in out for i in ids)  # no case ids
    r = invoke("calibrate", "--split", "dev")
    dev_ids = [i for i in ids if label_split(i) == "dev"]
    assert any(i in r.output for i in dev_ids) or "Disagreements" not in r.output
    assert invoke("calibrate", "--split", "nope").exit_code == 1


def test_generic_trace_file_feeds_errors_and_unknowns(tmp_path, monkeypatch):
    path = tmp_path / "recruiting.jsonl"
    rows = [
        {"id": f"job-{i}", "text": f"recruiter outreach draft {i}: asked for salary range",
         "failed": i < 2}
        for i in range(5)
    ]  # fmt: skip
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    items = ea.file_items(path)
    assert {i.source for i in items} == {"trace:recruiting"} and items[0].case_id is None
    notes = iter(["leaked the salary range", "", "", "", ""])
    monkeypatch.setattr("typer.prompt", lambda *a, **k: next(notes, "q"))
    monkeypatch.setattr("typer.getchar", lambda: "y")
    r = invoke("errors", "--traces", str(path), "--n", "5")
    assert r.exit_code == 0 and "Reviewed 5; 1 failure note(s)" in r.output, r.output
    assert "Reviewed 5, failing 1" in r.output
    r = invoke("unknowns", "--traces", str(path))
    assert r.exit_code == 0 and "over 5 trace(s)" in r.output, r.output
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"id": "x"}\n')
    assert invoke("errors", "--traces", str(bad)).exit_code == 1


# -- approver findings ----------------------------------------------------------------------


def test_calibrate_cli_scores_the_voice_judge(fake_llm):
    from jobpilot.evals.voice_judge import VOICE_CRITERION, judge_run

    store = _store()
    stiff = "Dear team, I hope this email finds you well. I am thrilled to apply."
    _drafting_run(store, n=12, voice_text={0: stiff, 2: stiff, 5: stiff})
    judge_run(store, "d1", _llm(fake_llm), ["hi. Casey"])
    for r in store.results("d1"):
        store.add_judge_label("d1", r.case_id, 0, VOICE_CRITERION, True)
    r = invoke("calibrate", "--split", "all")
    assert r.exit_code == 0, r.output
    assert VOICE_CRITERION in r.output and "voice-v1" in r.output
    r = invoke("calibrate", "--split", "all", "--rubric", "v2")  # explicit: v2 only
    assert r.exit_code == 1 or VOICE_CRITERION not in r.output


def test_saturation_needs_every_failure_coded():
    store = _store()
    store.add_failure_mode("m1", "d", "human")
    store.code_review(store.add_review("s", "a#0", "bad thing"), "m1")
    for i in range(25):
        store.add_review("s", f"b{i}#0", f"totally different novel failure {i}")
    t = ea.failure_table(store)
    assert t.uncoded == 25 and not t.saturated
    assert "25 failure note(s) are not coded" in t.saturation_line()
    # coded now; the last one turned out to be a NEW mode: the window starts there
    store.add_failure_mode("m2", "d", "human")
    for i in range(25):
        rid = next(r["id"] for r in store.reviews("s") if r["item"] == f"b{i}#0")
        store.code_review(rid, "m2" if i == 24 else "m1")
    for i in range(ea.SATURATION_WINDOW - 1):
        store.add_review("s", f"c{i}#0", "")
    assert not ea.failure_table(store).saturated
    store.add_review("s", "z#0", "")
    assert ea.failure_table(store).saturated


def test_failing_pinned_triage_case_fails_the_gate(fake_llm, tmp_path, monkeypatch):
    from jobpilot.config import load_config
    from jobpilot.evals.gate import run_gate
    from jobpilot.evals.variants import get_variant

    src = datasets.read_jsonl(datasets.REGRESSIONS)[0]  # the committed regression
    bad = json.loads(json.dumps(src))
    bad["case"]["id"] = "pinned-bad"
    bad["case"]["expected"]["label"] = "offer"
    bad["case"]["expected"]["company"] = "Nope Inc"
    p = tmp_path / "regs.jsonl"
    datasets.write_jsonl(p, [src, bad])
    monkeypatch.setattr(datasets, "REGRESSIONS", p)
    rep = run_gate(load_config(), _store(), get_variant("baseline"), mode="live",
                   transport=fake_llm, suites=("triage",), concurrency=2)  # fmt: skip
    (chk,) = [c for c in rep.checks if c[0] == "triage regressions"]
    assert chk[1] is False and "pinned-bad" in chk[2]
    assert rep.ok is False


def _sent(monkeypatch):
    from jobpilot.evals import voice_judge

    mails = [{"body": "hey - works for me. Alex", "subject": "Re: chat", "to": "sam@x.example"}]
    monkeypatch.setattr(voice_judge, "sent_mail", lambda *a, **k: mails)


def test_judge_voice_asks_before_sending_sent_mail(fake_llm, monkeypatch):
    _sent(monkeypatch)
    store = _store()
    _drafting_run(store)
    calls = fake_llm.calls
    monkeypatch.setattr("typer.confirm", lambda *a, **k: False)
    r = invoke("judge-voice", "--run", "d1", "--mode", "live")
    out = " ".join(r.output.split())
    assert r.exit_code == 1 and fake_llm.calls == calls, r.output  # nothing was sent
    assert "1 from sent_mail" in out and "sam@x.example" in out and "Re: chat" in out
    assert "Anthropic API" in out
    r = invoke("judge-voice", "--run", "d1", "--mode", "live", "--no-sent-mail")
    assert r.exit_code == 0 and "0 owner sample(s)" in r.output, r.output
    r = invoke("judge-voice", "--run", "d1", "--mode", "live", "--yes", "--redo")
    assert r.exit_code == 0 and "1 owner sample(s)" in r.output, r.output


def test_bootstrap_resamples_scenarios_not_rows():
    import numpy as np

    from jobpilot.evals.stats import bootstrap_ci

    x = np.array([1, 1, 1, 1, 0, 0, 0, 0], dtype=float)  # 2 scenarios x 4 identical trials
    rows = bootstrap_ci(lambda a: a.mean(), x, n_boot=500)
    clus = bootstrap_ci(lambda a: a.mean(), x, n_boot=500, clusters=[0, 0, 0, 0, 1, 1, 1, 1])
    assert clus[1] - clus[0] > rows[1] - rows[0]  # 2 clusters: much less certain


def test_morning_prelabels_enter_agrees_overrides_are_recorded(monkeypatch, tmp_path):
    from jobpilot.evals.morning import plan

    store = _store()
    _drafting_run(store, n=2)
    ds = plan(store, "d1", 4)
    pre = [{"run": "d1", "case": d.result.case_id, "trial": d.result.trial,
            "criterion": d.criterion, "claude_pass": i % 2 == 0, "why": f"reason {i}"}
           for i, d in enumerate(ds)]  # fmt: skip
    f = tmp_path / "pre.json"
    f.write_text(json.dumps(pre))
    keys = iter(["\r", "\r", "f", "\r"])  # agree, agree, override a PASS with fail, agree
    monkeypatch.setattr("typer.getchar", lambda: next(keys, "q"))
    r = invoke("morning", "--run", "d1", "--n", "4", "--prelabels", str(f))
    assert r.exit_code == 0, r.output
    assert "Claude's pre-label: PASS (reason 0)" in r.output
    got = [bool(x["human_pass"]) for x in store.judge_labels()]
    assert got == [True, False, False, False]
    conf = json.loads((tmp_path / "pre.confirmed.json").read_text())
    assert sum(c["agree"] for c in conf) == 3 and "agreed with Claude on 3/4" in r.output


def test_morning_labels_drafts_of_the_prompt_production_uses():
    """A bigger run of a retired prompt never wins the labeling session (2026-11-02)."""
    from jobpilot.agent.prompts import AGENT_SYSTEM, agent_version_of
    from jobpilot.evals.morning import pick_run

    store = _store()
    _drafting_run(store, "old", n=6)
    _drafting_run(store, "cur", n=2)
    current = agent_version_of(AGENT_SYSTEM)
    store.conn.execute("UPDATE eval_runs SET config = ? WHERE id = 'old'",
                       (json.dumps({"agent_prompt_version": "v1"}),))  # fmt: skip
    store.conn.execute("UPDATE eval_runs SET config = ? WHERE id = 'cur'",
                       (json.dumps({"agent_prompt_version": current}),))  # fmt: skip
    assert pick_run(store) == "cur"
