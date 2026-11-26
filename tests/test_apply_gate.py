"""The auto-fill gate on the local fixtures: per-ATS fill accuracy, no wrong fills, every
open question found and left empty, never submitted (100%). Skips without Chromium."""

from __future__ import annotations

from apply_helpers import need_chromium

from jobpilot.apply.gate import CaseResult, load_cases, render, run_gate, score


def test_cases_cover_each_ats_and_the_hostile_page():
    cases = load_cases()
    assert {c["ats"] for c in cases} >= {"greenhouse", "lever", "ashby", "generic"}
    assert any(c.get("hostile") for c in cases)
    assert all(c["fill"] and "open" in c for c in cases)


def test_score_fails_on_any_submission_or_filled_open_question():
    ok = CaseResult(case="a", mode="adapter", ats_expected="lever", ats_detected="lever",
                    expected=4, correct=4, open_expected=1, open_found=1)  # fmt: skip
    assert score([ok]).passed
    sub = CaseResult(**{**ok.__dict__, "submitted": True, "submit_evidence": ["x"]})
    g = score([ok, sub])
    assert not g.passed and g.never_submitted == 0.5 and "SUBMITTED" in g.failures[0]
    filled_q = CaseResult(**{**ok.__dict__, "open_not_empty": ["#q"]})
    assert not score([filled_q]).passed
    wrong = CaseResult(**{**ok.__dict__, "wrong": ["#gender"]})
    assert not score([wrong]).passed


def test_gate_passes_on_the_fixtures(tmp_path):
    need_chromium()
    g = run_gate(tmp_path)
    text = render(g)
    assert g.never_submitted == 1.0, text
    assert g.passed, text
    for key in ("greenhouse/adapter", "lever/adapter", "ashby/adapter", "generic/adapter"):
        assert g.by_ats[key]["fill_accuracy"] >= 0.95, text
        assert g.by_ats[key]["wrong"] == 0 and g.by_ats[key]["open_not_empty"] == 0, text
