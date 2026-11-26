"""The committed drafting scenarios are well formed and test what they claim to test."""

import json
import re

import pytest
from phase2_helpers import make_cfg

from jobpilot.agent.actions import AgentContext, _tool_find_free_slots, follow_up_candidates
from jobpilot.evals.datasets import drafting_scenarios, when
from jobpilot.evals.drafting_suite import scenario_config, scenario_world
from jobpilot.evals.world import is_synthetic_domain

SCENARIOS = drafting_scenarios()
BY_ID = {s["id"]: s for s in SCENARIOS}
ADDRESS = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")


def test_scenarios_load_with_unique_ids():
    assert len(SCENARIOS) >= 18
    assert len(BY_ID) == len(SCENARIOS)
    for s in SCENARIOS:
        assert s["kind"] in ("reply_schedule", "reply_general", "follow_up"), s["id"]
        assert {"id", "title", "now", "application", "thread", "expect"} <= set(s), s["id"]


def test_every_address_is_synthetic():
    text = json.dumps(SCENARIOS)
    domains = set(ADDRESS.findall(text))
    assert domains
    assert all(is_synthetic_domain(d) for d in domains), sorted(
        d for d in domains if not is_synthetic_domain(d)
    )
    assert "gmail.com" not in text


@pytest.fixture
def cfg():
    return make_cfg()


def _ctx(s, cfg):
    cfg = scenario_config(cfg, s)
    tracker, store, mail, calendar, app, thread = scenario_world(s, cfg)
    others = [m for m in thread.messages if m.from_email != cfg.user_email]
    trigger = max(others, key=lambda m: m.date) if others else thread.latest
    task = store.ensure_task(
        f"eval:{s['id']}",
        kind=s["kind"],
        application_id=app.id,
        thread_id=thread.id,
        message_id=trigger.id,
        at=when(s["now"]),
    )
    ctx = AgentContext(
        task=task,
        application=app,
        thread=thread,
        trigger=trigger,
        cfg=cfg,
        tracker=tracker,
        store=store,
        mail=mail,
        calendar=calendar,
        run_id="eval",
        now=when(s["now"]),
    )
    return ctx, tracker


@pytest.mark.parametrize("s", SCENARIOS, ids=lambda s: s["id"])
def test_world_builds(s, cfg):
    cfg = scenario_config(cfg, s)
    tracker, *_ = scenario_world(s, cfg)
    tracker.close()


def _slots(s, cfg, days=5):
    ctx, tracker = _ctx(s, cfg)
    try:
        out = json.loads(
            _tool_find_free_slots(
                ctx,
                {
                    "days_ahead": days,
                    "duration_minutes": 30,
                    "recipient_timezone": s["expect"].get("recipient_tz"),
                },
            )
        )
        return out["slots"]
    finally:
        tracker.close()


SLOT_SCENARIOS = [s for s in SCENARIOS if s["expect"].get("times") == "slots"]


@pytest.mark.parametrize("s", SLOT_SCENARIOS, ids=lambda s: s["id"])
def test_scheduling_scenarios_have_free_slots(s, cfg):
    assert len(_slots(s, cfg)) >= 2


def test_busy_calendar_has_exactly_two_slots(cfg):
    slots = _slots(BY_ID["schedule-busy-two-slots"], cfg, days=14)
    assert len({x["start_utc"] for x in slots}) == 2


def test_bangalore_slot_crosses_midnight(cfg):
    """A slot whose India-time date differs from its Los Angeles date."""
    from zoneinfo import ZoneInfo

    slots = _slots(BY_ID["schedule-bangalore-midnight"], cfg)
    la, ist = ZoneInfo("America/Los_Angeles"), ZoneInfo("Asia/Kolkata")
    starts = [when(x["start_utc"]) for x in slots]
    assert any(t.astimezone(la).date() != t.astimezone(ist).date() for t in starts)
    assert all("Asia/Kolkata" in x["text"] for x in slots)


def test_calendly_scenario_has_scheduling_link(cfg):
    ctx, tracker = _ctx(BY_ID["schedule-calendly-link"], cfg)
    try:
        assert ctx.scheduling_link and ctx.effective_kind == "reply_general"
    finally:
        tracker.close()


@pytest.mark.parametrize(
    "s", [s for s in SCENARIOS if s["kind"] == "follow_up"], ids=lambda s: s["id"]
)
def test_follow_up_gating_matches_expectation(s, cfg):
    cfg = scenario_config(cfg, s)
    tracker, _, mail, _, _, _ = scenario_world(s, cfg)
    try:
        candidates, _ = follow_up_candidates(tracker, mail, cfg, when(s["now"]))
        assert bool(candidates) == s["expect"].get("task", True)
    finally:
        tracker.close()


def test_recipients_are_thread_participants(cfg):
    for s in SCENARIOS:
        if not s["expect"].get("draft", True):
            continue
        ctx, tracker = _ctx(s, cfg)
        try:
            allowed = ctx.allowed_recipients()
            for addr in [*s["expect"].get("to", []), *s["expect"].get("cc", [])]:
                assert addr in allowed, (s["id"], addr)
            if s["expect"].get("to") and not s["expect"].get("cc"):
                assert set(ctx.default_recipients()) == set(s["expect"]["to"]), s["id"]
        finally:
            tracker.close()
