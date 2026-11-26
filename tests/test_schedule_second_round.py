"""schedule_meeting product fixes from the 2026-11-08 horizon work (interview_booked was 0).

Pinned here: an offered slot leaves the counterparty a working-day window to answer (not
just 12 clock hours), a slot that has passed is never invited, and "none of those work"
is a new offer behind the user's tap, not a closed job."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from test_jobs import JobWorld

from jobpilot.assistant import jobs

PT = ZoneInfo("America/Los_Angeles")


@pytest.fixture
def w(tmp_path):
    world = JobWorld(tmp_path)
    yield world
    world.asst.close()


# -- lead time ---------------------------------------------------------------------------


def test_after_hours_offer_is_not_for_tomorrow_morning():
    """The Relaypoint failure: offered Wed 4:31 PM for Thu 9:00 AM, read Thu 9:30."""
    now = datetime(2026, 11, 4, 16, 31, tzinfo=PT).astimezone(UTC)  # a Wednesday
    assert jobs.earliest_offer(now, PT).astimezone(PT) >= datetime(2026, 11, 5, 12, 0, tzinfo=PT)


def test_morning_offer_keeps_the_twelve_hour_floor():
    now = datetime(2026, 11, 4, 9, 0, tzinfo=PT).astimezone(UTC)
    assert jobs.earliest_offer(now, PT) == now + timedelta(hours=12)


def test_weekend_offer_counts_working_hours_from_monday():
    now = datetime(2026, 11, 7, 20, 0, tzinfo=PT).astimezone(UTC)  # a Saturday night
    assert jobs.earliest_offer(now, PT).astimezone(PT) == datetime(2026, 11, 9, 13, 0, tzinfo=PT)


def test_offered_slots_respect_the_rule(w):
    w.clock.now = datetime(2026, 11, 4, 16, 31, tzinfo=PT).astimezone(UTC)
    w.start_and_send_offer()
    soonest = jobs.earliest_offer(w.clock.now, w.cfg.tz)
    assert w.offered() and all(datetime.fromisoformat(s["start"]) >= soonest for s in w.offered())


# -- "none of those work" ----------------------------------------------------------------


@pytest.mark.parametrize("body", [
    "None of those work for me, my week is packed. Do you have any other times?",
    "Hi, none of these times work unfortunately.",
    "Sorry, I can't make any of those. Other options?",
    "Those times don't work on my end.",
    "Neither of those work for me.",
])  # fmt: skip
@pytest.mark.parametrize("read_as", ["unclear", "question", "declined"])
def test_none_of_those_work_is_its_own_reading(body, read_as):
    d = jobs.apply_none_work({"decision": read_as, "evidence": ""}, body)
    assert d["decision"] == "none_work"
    assert d["evidence"] in " ".join(body.split())


@pytest.mark.parametrize("body", [
    "None of those work, and we've decided to move forward with other candidates.",
    "None of those work. The role has been filled.",
    "None of those work. Please stop emailing me.",
    "Thanks, but I'm not interested. None of those work.",
])  # fmt: skip
def test_a_real_no_stays_a_no(body):
    d = jobs.apply_none_work({"decision": "declined", "evidence": "x y z"}, body)
    assert d["decision"] == "declined"


def test_a_concrete_counter_offer_stays_a_counter_offer():
    d = {"decision": "proposed_times", "evidence": "How about Tue at 2pm?", "times": []}
    assert jobs.apply_none_work(d, "None of those work. How about Tue at 2pm?") == d


def test_a_pick_is_left_alone():
    d = {"decision": "picked_slot", "evidence": "the first one works"}
    assert jobs.apply_none_work(d, "None of the others, the first one works.") == d


def test_none_work_is_not_a_decision_the_model_can_make():
    assert "none_work" not in jobs.DECISIONS
    from jobpilot.assistant.prompts import JOB_READER_SCHEMA

    assert "none_work" not in JOB_READER_SCHEMA["properties"]["decision"]["enum"]


# -- the job, end to end, with the scripted reader ----------------------------------------


def test_none_of_those_work_reoffers_behind_a_tap(w):
    w.start_and_send_offer()
    first = {s["start"] for s in w.offered()}
    sent = len(w.sent())
    w.reply("None of those work for me, my week is packed. Any other times?", mid="r2")
    w.read_as(decision="declined", slot_number=None, evidence="None of those work for me")
    out = w.tick()
    assert w.text(out).startswith("Priya can't do any of those times.")
    a = w.actions(status="pending")[-1]
    assert a.kind == "email" and a.job_role.startswith("reoffer:")
    assert len(w.sent()) == sent  # nothing went out: the new offer waits for Send
    assert w.job().status == "waiting_user" and w.job().outcome is None
    new = {s["start"] for s in w.job().state["offer_slots"]}
    assert new and new.isdisjoint(first)
    assert not [x for x in w.actions() if x.kind == "event"]


def test_an_unreadable_none_of_those_work_still_reoffers(w):
    w.start_and_send_offer()
    w.reply("None of those work for me.", mid="r2")
    w.read_as(decision="unclear", slot_number=None, evidence="")
    assert "can't do any of those" in w.text(w.tick())
    assert w.actions(status="pending")[-1].job_role.startswith("reoffer:")


def test_second_round_pick_gets_the_invite_behind_a_tap(w):
    w.start_and_send_offer()
    w.reply("None of those work for me.", mid="r2")
    w.read_as(decision="unclear", slot_number=None, evidence="")
    w.press(w.approve_button(w.tick()))  # the second offer: the user taps Send
    w.tick()  # the job sees the send
    assert w.job().step == "await_reply"
    slot = w.job().state["offer_slots"][0]
    w.clock.advance(hours=1)
    when = datetime.fromisoformat(slot["start"]).astimezone(w.cfg.tz)
    said = f"{when:%A} at {when:%-I:%M %p} works for me"
    w.reply(f"{said}.", mid="r3")
    w.read_as(slot_number=1, evidence=said)
    out = w.tick()
    assert "Send the invite?" in w.text(out)
    invite = w.actions(status="pending")[-1]
    assert invite.kind == "event"
    assert datetime.fromisoformat(invite.payload["start_iso"]) == datetime.fromisoformat(
        slot["start"]
    )
    assert w.calendar.events == []  # no calendar write before the tap
    w.press(w.approve_button(out))
    assert len(w.calendar.events) == 1
    assert w.calendar.events[0].start == datetime.fromisoformat(slot["start"])


def test_a_real_decline_still_closes_the_job(w):
    w.start_and_send_offer()
    w.reply("Thanks, but we've decided to move forward with other candidates.", mid="r2")
    w.read_as(decision="declined", slot_number=None,
              evidence="we've decided to move forward with other candidates")  # fmt: skip
    out = w.tick()
    assert "declined" in w.text(out) and w.job().status == "done"
    assert w.actions(status="pending") == []


def test_a_slot_that_passed_is_never_invited(w):
    w.start_and_send_offer()
    slot = w.offered()[0]
    w.clock.now = datetime.fromisoformat(slot["start"]) + timedelta(hours=1)
    w.reply("The first one works for me.", mid="r2")
    w.read_as(slot_number=1, evidence="The first one works for me")
    out = w.tick()
    assert "that time has passed" in w.text(out)
    pending = w.actions(status="pending")
    assert [a.kind for a in pending] == ["email"]  # new times, not an invite
    assert w.calendar.events == []


def test_a_pick_just_before_the_slot_is_also_not_invited(w):
    """Within the 10-minute edge (`soon` in act): too late to send an invite."""
    w.start_and_send_offer()
    slot = w.offered()[0]
    w.clock.now = datetime.fromisoformat(slot["start"]) - timedelta(minutes=3)
    w.reply("The first one works for me.", mid="r2")
    w.read_as(slot_number=1, evidence="The first one works for me")
    assert "that time has passed" in w.text(w.tick())
    assert w.calendar.events == [] and not [a for a in w.actions() if a.kind == "event"]


def test_an_invite_tapped_after_its_slot_passed_books_nothing(w):
    """The other way a passed slot could be booked: the invite was proposed in time and
    the user taps Send after the time has gone."""
    w.start_and_send_offer()
    slot = w.offered()[0]
    w.reply("The first one works for me.", mid="r2")
    w.read_as(slot_number=1, evidence="The first one works for me")
    out = w.tick()
    w.clock.now = datetime.fromisoformat(slot["start"]) + timedelta(hours=1)
    w.press(w.approve_button(out))
    assert w.calendar.events == []
    assert not [a for a in w.actions() if a.kind == "event" and a.status == "executed"]
