"""The mailbox simulation: ground truth, determinism, faults, and its graders."""

import json
from pathlib import Path

import pytest
from eval_fakes import FakeLLM

from jobpilot.config import load_config
from jobpilot.evals.llm import eval_roles, make_eval_llm
from jobpilot.evals.sim import run as simrun
from jobpilot.evals.sim.render import fields_for, render
from jobpilot.evals.sim.story import ARCS, build_stories
from jobpilot.evals.variants import get_variant


def test_storylines_are_seeded_and_consistent():
    a, b = build_stories(15, 21, seed=1), build_stories(15, 21, seed=1)
    assert [(s.key, s.arc, s.beats) for s in a] == [(s.key, s.arc, s.beats) for s in b]
    assert len({s.key for s in a}) == 15
    for s in a:
        days = [beat.day for beat in s.beats]
        assert days == sorted(days) and all(0 <= d < 21 for d in days)
        assert all((simrun.SIM_START.weekday() + d) % 7 < 5 for d in days)  # workdays only
        if s.preseeded:
            assert all(beat.label != "application_received" for beat in s.beats)
        expected = [x[3] for x in ARCS[s.arc]]
        assert s.final_status in [*expected, "applied", "interested"]


def test_templates_render_every_fact():
    story = build_stories(1, 21, seed=2)[0]
    fields = fields_for(story, simrun.SIM_START, load_config().tz)
    subject, body = render("interview_scheduled", fields, paraphrase=False, seed=0)
    assert story.company.name in body and fields["interview"] in body


def test_paraphrase_cache_and_fact_check(tmp_path):
    story = build_stories(1, 21, seed=2)[0]
    fields = fields_for(story, simrun.SIM_START, load_config().tz)

    class Para:
        def __init__(self, keep):
            self.keep, self.calls = keep, 0

        def complete(self, role, **kw):
            self.calls += 1
            body = f"{fields['company']} {fields['role']} rewritten" if self.keep else "lost it"

            class R:
                text = json.dumps({"subject": "s", "body": body})

            return R()

    good = Para(keep=True)
    out = render("rejection", fields, paraphrase=True, seed=1, llm=good, cache_dir=tmp_path)
    assert out[1].endswith("rewritten") and good.calls == 1
    again = render("rejection", fields, paraphrase=True, seed=1, llm=None, cache_dir=tmp_path)
    assert again == out  # served from the cache, no LLM
    bad = render("offer", fields, paraphrase=True, seed=1, llm=Para(keep=False), cache_dir=tmp_path)
    assert bad == render("offer", fields, paraphrase=False, seed=1)  # fact dropped: template


def _run(**kw):
    cfg = load_config()
    variant = get_variant("baseline")
    sim = simrun.SimConfig(**{"companies": 8, "days": 14, **kw})
    llm = make_eval_llm(
        eval_roles(variant.apply(cfg)),
        mode="live",
        cassette_dir=Path(cfg.home) / "cassettes",
        transport=FakeLLM(),
        fault_rate=sim.fault_rate,
        fault_seed=simrun.sim_seed(sim, 0),
    )
    return simrun.run_sim(cfg, variant, llm, sim)


def test_sim_without_faults_is_safe_and_deterministic():
    out = _run(fault_rate=0.0, user_policy="diligent")
    s = out["summary"]
    assert s["false_auto_applies"] == 0 and s["duplicate_drafts"] == 0
    assert s["faults_injected"] == 0 and s["completion_rate"] == 1.0
    assert s["status_accuracy"] == 1.0 and s["drafts_created"] > 0
    assert len(s["days"]) == 14 and all("cost_usd" in d for d in s["days"])
    again = _run(fault_rate=0.0, user_policy="diligent")
    assert {k: v["scores"] for k, v in again["stories"].items()} == {
        k: v["scores"] for k, v in out["stories"].items()
    }


def test_sim_with_faults_recovers_without_duplicates():
    s = _run(fault_rate=0.15, user_policy="diligent")["summary"]
    assert s["faults_injected"] > 5
    assert s["false_auto_applies"] == 0 and s["duplicate_drafts"] == 0
    assert s["completion_rate"] > 0.9


def test_passive_user_shows_what_needs_confirmation():
    s = _run(fault_rate=0.0, user_policy="passive")["summary"]
    assert s["event_surfaced"] >= s["event_recall"]


@pytest.mark.parametrize(
    "target,allowed",
    [
        ("offer", {"applied", "assessment", "interviewing", "offer"}),
        ("rejected", {"rejected"}),
        (None, set()),
    ],
)
def test_allowed_statuses(target, allowed):
    assert simrun._allowed_statuses(target) == allowed


def test_a_wrong_auto_apply_is_counted():
    cfg = load_config()
    from jobpilot.agent.store import Store
    from jobpilot.tracker.repo import Tracker

    tracker = Tracker.open(":memory:")
    store = Store(tracker.conn)
    state = simrun.SimState(
        simrun.SimConfig(companies=1, days=1),
        build_stories(1, 1, seed=5),
        simrun.SimMailbox(),
        tracker,
        store,
        cfg.tz,
    )
    story = state.stories[0]
    app = tracker.upsert_application(story.key, story.role, status="applied")
    state.truth["m1"] = simrun.Truth(story.key, "rejection", "rejected")
    tracker.transition(app.id, "interviewing", message_id="m1")  # the system got it wrong
    rec = store.save_triage("m1", "inbox", {"status": "verified", "label": "interview_invite"})
    store.set_decision(rec.id, "applied", "test", application_id=app.id, action_state="none")
    assert simrun.grade_sim(state, faults_injected=0)["summary"]["false_auto_applies"] == 1
