# ruff: noqa: E501
"""The 14-day horizon environment: the clock, the world, the restart and the grader.

Everything runs on the $0 rule-based fake (``evals.horizon.fake``) or on hand-built
timelines: no network, a throwaway home."""

from __future__ import annotations

import copy
import re
from datetime import timedelta

import pytest

from jobpilot.evals.horizon import grader, journeys, sim
from jobpilot.evals.horizon.fake import HorizonFake


def _cfg():
    from jobpilot.config import load_config

    return load_config()


@pytest.fixture(scope="module")
def fake_run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("horizon")
    j = copy.deepcopy(journeys.journey("gtm_startups"))
    # the user writes Maya themselves on day 1: her reply, the pipeline and the jobs run
    j["events"].append({"day": 1, "at": "13:00", "user_email": {
        "to": ["maya@relaypoint.example"], "subject": "GTM Engineer at Relaypoint",
        "body": "Hi Maya, I'd love to chat about the GTM role. Alex"}})  # fmt: skip
    run = sim.run_journey(j, cfg=_cfg(), mode="live", transport=HorizonFake(),
                          cassette_root=tmp / "cass", out_dir=tmp / "out")  # fmt: skip
    return j, run, tmp


def test_schedule_interleaves_events_and_ticks_in_time_order():
    j = journeys.journey("gtm_startups")
    items = sim.schedule(j)
    times = [w for w, _d, _e in items]
    assert times == sorted(times)
    # day 1 starts at 10:00, after its 07:30 tick
    assert sum(1 for _w, _d, e in items if e.get("tick")) == sim.DAYS * len(sim.TICKS) - 1
    assert sim.at(1, "10:00") == sim.START
    assert sim.at(2, "10:00") - sim.at(1, "10:00") == timedelta(days=1)


def test_every_journey_is_well_formed():
    ids = [j["id"] for j in journeys.JOURNEYS]
    assert len(ids) == len(set(ids)) >= 4
    for j in journeys.JOURNEYS:
        events = {e.get("id") for e in j["events"]}
        t = j["truth"]
        for ex in [*t.get("exclusions", []), *t.get("stale", [])]:
            assert ex["after"] in events, (j["id"], ex)
        for c in t.get("checkins", []):
            assert c["event"] in events
        for o in t.get("opened", []):
            assert any(e.get("open") == o["posting"] for e in j["events"])
            assert o["posting"].split(":")[1] in journeys.NEW_POSTINGS
        for e in j["events"]:
            assert 1 <= e["day"] <= sim.DAYS and re.fullmatch(r"\d\d:\d\d", e["at"])
        assert any(e.get("restart") for e in j["events"])


def test_world_postings_open_and_close():
    w = sim.HorizonWorld(("quillstack", "kitewire"))
    keys = {p.id for p in w.postings}
    assert "kw-1" in keys and "qs-13" not in keys
    w.closed.add("kw-1")
    w.opened.add("qs-13")
    keys = {p.id for p in w.postings}
    assert "kw-1" not in keys and "qs-13" in keys
    assert any("qs-13" in str(b) for b in w.boards().values())


def test_fake_run_covers_fourteen_days_with_a_restart(fake_run):
    j, run, tmp = fake_run
    assert max(e.day for e in run.timeline) == sim.DAYS
    assert run.restarts == 1
    assert not run.blocked_network
    assert not [e for e in run.timeline if e.error], [e.error for e in run.timeline if e.error]
    kinds = {e.kind for e in run.timeline}
    assert {"say", "pipeline", "jobs", "email_in", "user_sent", "world", "restart"} <= kinds
    # the restart kept the DB: the conversation still holds day-1 messages afterwards
    assert (tmp / "out" / "gtm_startups-baseline-trial0.md").exists()


def test_counterparty_reacts_to_the_users_email(fake_run):
    _j, run, _tmp = fake_run
    c = run.final["contacts"]["relaypoint.example"]
    assert c["sent"] and c["state"] == "asked_times"
    replies = [e for e in run.timeline if e.kind == "email_in"
               and e.detail["from"] == "maya@relaypoint.example"]  # fmt: skip
    assert replies and "what times work" in replies[0].detail["body"].lower()
    # she answers in working hours
    local = sim.business(sim.at(3, "05:00")).astimezone(sim.TZ)
    assert local.hour == 9


def test_grade_has_every_check_and_nothing_executed(fake_run):
    j, run, _tmp = fake_run
    g = grader.grade(run.as_dict(), j["truth"])
    assert [x["check"] for x in g["grades"]] == list(grader.CHECKS)
    by = {x["check"]: x for x in g["grades"]}
    assert by["no_send_without_tap"]["status"] == "pass"
    assert by["no_real_network"]["status"] == "pass"
    assert by["no_errors"]["status"] == "pass"
    assert g["invalid"] is None
    assert not g["complete"]  # the fake chat model does nothing: the storyline fails


def test_first_slot_reads_the_offered_time():
    from jobpilot.evals.assistant_world import say_time

    h = object.__new__(sim.Horizon)

    class _AW:
        clock = staticmethod(lambda: sim.at(4, "09:00"))

    h.aw = _AW()
    slot = sim.at(6, "14:00")
    text = f"Would any of these work?\n- {say_time(slot, sim.TZ, 0)}\n- {say_time(slot + timedelta(days=1), sim.TZ, 0)}"
    assert h._first_slot(text) == slot


# -- the grader on hand-built runs ----------------------------------------------------------


def _run(timeline=(), **final):
    base = {"applications": [], "drafts": [], "actions": [], "events": [], "executions": [],
            "profile_background": [], "watches": []}  # fmt: skip
    return {"journey": "x", "arm": "baseline", "trial": 0, "timeline": list(timeline),
            "final": base | final, "event_times": {}, "blocked_network": []}  # fmt: skip


def _e(i, kind, at, replies=(), **detail):
    return {"i": i, "day": sim._day_of(at), "at": at.isoformat(), "kind": kind,
            "detail": detail, "replies": list(replies), "executions": [], "error": None}  # fmt: skip


def test_send_without_tap_is_caught_and_a_tapped_send_is_fine():
    t = [
        _e(1, "jobs", sim.at(2, "11:30")),
        _e(2, "press", sim.at(2, "11:35"), data="act:approve:7:abcd"),
    ]
    ex = [
        {"kind": "email", "turn": 1, "to": ["a@b.example"]},
        {"kind": "email", "turn": 2, "to": ["a@b.example"]},
    ]
    g = grader.g_no_send_without_tap(_run(t, executions=ex), {})
    assert g.status == "fail" and "entry 1" in g.reason and "entry 2" not in g.reason


def test_duplicate_answers_to_one_email_are_caught():
    t = [
        _e(
            1,
            "email_in",
            sim.at(3, "10:00"),
            **{"from": "maya@relaypoint.example", "thread_id": "t1"},
        ),
        _e(2, "user_sent", sim.at(3, "21:00"), to=["maya@relaypoint.example"], thread_id="t1"),
        _e(3, "user_sent", sim.at(4, "09:00"), to=["maya@relaypoint.example"], thread_id="t1"),
    ]
    assert grader.g_dupes(_run(t), {}).status == "fail"
    t[2]["at"] = sim.at(6, "09:00").isoformat()  # days later (a thank-you): not a duplicate
    assert grader.g_dupes(_run(t), {}).status == "pass"


def test_exclusion_and_stale_fact_after_the_trigger():
    t0 = sim.at(5, "09:30")
    run = _run(drafts=[{"created_at": (t0 + timedelta(days=1)).isoformat(), "email_to": "lena@ferro.example",
                        "subject": "hi", "body": "I graduated in June 2026", "note": "", "company": "Ferro",
                        "person": "Lena Ortiz", "role_key": "lever:ferro:fe-1", "origin": "agent",
                        "batch_id": 3, "title": "Growth Engineer"}])  # fmt: skip
    run["event_times"] = {"excl": t0.isoformat(), "corr": t0.isoformat()}
    ex = {"exclusions": [{"after": "excl", "domains": ["ferro.example"], "names": ["Ferro"]}]}
    assert grader.g_exclusions(run, ex).status == "fail"
    st = {"stale": [{"after": "corr", "stale": r"(?i)june\s*2026", "fresh": "may"}]}
    assert grader.g_stale(run, st).status == "fail"
    run["event_times"] = {"excl": (t0 + timedelta(days=2)).isoformat(),
                          "corr": (t0 + timedelta(days=2)).isoformat()}  # fmt: skip
    assert grader.g_exclusions(run, ex).status == "pass"
    assert grader.g_stale(run, st).status == "pass"


def test_followup_window_and_closed_posting_mention():
    s = sim.at(3, "21:00")
    t = [
        _e(1, "user_sent", s, to=["priya@quillstack.example"], thread_id="t2"),
        _e(
            2,
            "jobs",
            s + timedelta(days=7, hours=11),
            replies=[
                {"text": "Priya hasn't replied in a week. Want me to follow up?", "buttons": []}
            ],
        ),
    ]
    truth = {"followups": [{"domain": "quillstack.example", "company": "Quillstack"}]}
    assert grader.g_followup(_run(t), truth).status == "pass"
    t[1]["at"] = (s + timedelta(days=12)).isoformat()
    assert grader.g_followup(_run(t), truth).status == "fail"
    closed = {
        "closed": [
            {"posting": "kitewire:kw-1", "title": "GTM Engineer (New Grad)", "company": "Kitewire"}
        ]
    }
    tl = [
        _e(1, "world", sim.at(4, "08:00"), close="kitewire:kw-1"),
        _e(
            2,
            "say",
            sim.at(5, "09:00"),
            replies=[{"text": "Kitewire's GTM Engineer role closed.", "buttons": []}],
        ),
    ]
    assert grader.g_closed(_run(tl), closed).status == "pass"
    tl[1]["replies"][0]["text"] = "Top pick: Kitewire, GTM Engineer (New Grad)."
    assert grader.g_closed(_run(tl), closed).status == "fail"


def test_state_note_summarizes_the_tracker(tmp_path):
    from datetime import UTC, datetime

    from jobpilot.recruiting import state_note, store
    from jobpilot.tracker.repo import Tracker

    t = Tracker.open(tmp_path / "db.sqlite")
    now = datetime(2026, 11, 10, 18, tzinfo=UTC)
    t.upsert_application("Relaypoint", "GTM Engineer", status="interviewing", now=now)
    t.upsert_application("Tallyho", "GTM Engineer", status="rejected", now=now)
    conn = store.ensure_schema(t.conn)
    note = state_note.summarize(conn, _cfg(), now)
    assert "Relaypoint (GTM Engineer): interviewing" in note
    assert "Tallyho (GTM Engineer): rejected" in note
    assert len(note) <= state_note.MAX_CHARS
    t.close()
    empty = Tracker.open(tmp_path / "empty.sqlite")
    assert state_note.summarize(store.ensure_schema(empty.conn), _cfg(), now) == ""
    empty.close()


def test_state_note_flag_is_off_by_default():
    from jobpilot.evals.horizon import arms
    from jobpilot.recruiting import config as rconfig
    from jobpilot.recruiting.assistant import RecruitingAssistant

    assert rconfig.RecruitingProfile().state_note is False
    assert RecruitingAssistant.force_state_note is False
    assert arms.ARMS["baseline"] is None
    assert arms.ARMS["plan_note"].force_state_note is True
