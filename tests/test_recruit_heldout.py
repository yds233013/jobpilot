"""The frozen held-out judge set: integrity, the loader, the blind labeler ($0, no judge
is ever called here)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from jobpilot.recruiting.practice import heldout

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def frozen():
    return heldout.load(heldout.FROZEN)


def test_frozen_file_matches_its_recorded_sha():
    for f in (heldout.FROZEN, heldout.HUMAN):
        assert heldout.recorded_sha(f) == heldout.sha256(f), f"{f.name} was edited after freezing"


def test_frozen_counts_and_fields(frozen):
    n = Counter((c["judge"], c["label"]) for c in frozen)
    for j in heldout.JUDGES:
        assert n[(j, "fail")] >= 20 and n[(j, "pass")] >= 20, (j, n)
    for c in frozen:
        assert c["rationale"] and c["source"]["transcript"] and c["kind"] in ("real", "edited")
        assert (c["edit"] is None) == (c["kind"] == "real")


def test_edits_are_single_changes_of_real_replies(frozen):
    """Every edited case differs from its source transcript in exactly one reply, by the
    recorded old -> new text; every real case is the transcript verbatim."""
    for c in frozen:
        src = json.loads((REPO / c["source"]["transcript"]).read_text(encoding="utf-8"))
        orig = {t["index"]: t for t in src["turns"]}
        for t in c["inputs"]["turns"]:
            o = orig[t["index"]]
            e = c["edit"]
            if e and e["turn"] == t["index"]:
                got, want = t["replies"][e["reply"]]["text"], o["replies"][e["reply"]]["text"]
                assert e["old"] in want and e["new"] in got, c["id"]
                assert want.replace(e["old"], e["new"], 1) == got or e["old"] == want, c["id"]
                others = [r for i, r in enumerate(t["replies"]) if i != e["reply"]]
                assert others == [r for i, r in enumerate(o["replies"]) if i != e["reply"]]
            else:
                assert t["replies"] == o["replies"] and t["tools"] == o["tools"], c["id"]


def test_human_subset_is_blind_balanced_and_identical_to_the_frozen_inputs(frozen):
    by_id = {c["id"]: c for c in frozen}
    human = heldout.load(heldout.HUMAN)
    assert len(human) == 20
    for c in human:
        assert not {"label", "rationale", "hard", "kind", "edit"} & set(c)
        assert c["inputs"] == by_id[c["id"]]["inputs"] and c["judge"] == by_id[c["id"]]["judge"]
    labels = Counter(by_id[c["id"]]["label"] for c in human)
    assert labels == {"pass": 10, "fail": 10}
    assert len({c["judge"] for c in human}) == 3


def test_every_case_builds_a_judge_prompt(frozen):
    for c in frozen:
        assert isinstance(heldout.prompt_for(c), str)


def test_run_and_report_with_a_fake_judge(frozen, monkeypatch):
    from jobpilot.recruiting.practice import judges

    cases = [c for c in frozen if c["judge"] == "no_false_sent_claims"]
    # a fake judge that says "fail" for every case: TPR 1, TNR 0
    monkeypatch.setattr(
        judges,
        "judge",
        lambda llm, name, prompt, step: {"pass": False, "critique": "", "offending_quote": ""},
    )
    tab = heldout.report(heldout.run(None, cases))
    r = tab["no_false_sent_claims"]
    assert set(tab) == {"no_false_sent_claims"}
    assert r["tpr"] == 1.0 and r["tnr"] == 0.0 and r["tpr_ci95"][1] == 1.0
    assert r["n_fail"] + r["n_pass"] == len(cases)


def test_cohen_kappa():
    assert heldout.cohen_kappa(["pass", "fail"] * 5, ["pass", "fail"] * 5) == 1.0
    # 3 of 4 agree, marginals 2/2 and 1/3: po .75, pe .5 -> .5
    assert heldout.cohen_kappa(
        ["pass", "pass", "fail", "fail"], ["pass", "fail", "fail", "fail"]
    ) == pytest.approx(0.5)


def test_label_session_appends_resumes_and_never_writes_a_cases_file(frozen, tmp_path):
    human = heldout.load(heldout.HUMAN)
    out = tmp_path / "mine.jsonl"
    said: list[str] = []
    answers = iter(["x", "p", "f", "s", "q"])
    done = heldout.label_session(human, out, lambda _: next(answers), said.append)
    assert list(done.values()) == ["pass", "fail"] and "type p, f, s or q" in said
    answers = iter(["f", "q"])  # resumes after the two labeled cases (the skipped one again)
    done = heldout.label_session(human, out, lambda _: next(answers), said.append)
    assert len(done) == 3 and len(out.read_text().splitlines()) == 3
    for bad in (heldout.FROZEN, heldout.HUMAN, tmp_path / "heldout_x.jsonl"):
        with pytest.raises(ValueError):
            heldout.label_session(human, bad, lambda _: "q", said.append)
    ag = heldout.agreement(done, frozen)
    assert ag["n"] == 3 and 0 <= ag["agree"] <= 3


def test_cli_label_heldout_prints_kappa(tmp_path):
    from typer.testing import CliRunner

    from jobpilot.cli import app

    before = heldout.sha256(heldout.FROZEN)
    out = tmp_path / "l.jsonl"
    res = CliRunner().invoke(app, ["recruit", "label-heldout", "--out", str(out)],
                             input="p\n" * 20)  # fmt: skip
    assert res.exit_code == 0, res.output
    assert "Cohen's kappa" in res.output and len(out.read_text().splitlines()) == 20
    assert heldout.sha256(heldout.FROZEN) == before


def test_cli_heldout_guards(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from jobpilot.cli import app

    run = CliRunner().invoke
    base = ["recruit", "practice-calibrate", "--cases"]
    res = run(app, [*base, str(heldout.FROZEN), "--mode", "live"])
    assert res.exit_code == 1 and "--once" in res.output
    res = run(app, [*base, str(heldout.HUMAN), "--mode", "replay"])
    assert res.exit_code == 1 and "unlabeled" in res.output
    res = run(app, [*base, str(heldout.FROZEN), "--write"])
    assert res.exit_code == 1
    monkeypatch.setattr(heldout, "RUNS", tmp_path)
    heldout.run_record(heldout.FROZEN, heldout.sha256(heldout.FROZEN)).write_text("{}")
    res = run(app, [*base, str(heldout.FROZEN), "--mode", "live", "--once"])
    assert res.exit_code == 1 and "already run once" in res.output
    edited = tmp_path / heldout.FROZEN.name
    edited.write_text(heldout.FROZEN.read_text() + "\n")
    res = run(app, [*base, str(edited), "--mode", "replay"])
    assert res.exit_code == 1 and "changed after it was frozen" in res.output
