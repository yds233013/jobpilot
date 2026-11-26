# ruff: noqa: E501
"""A recruiter's reply ends in a booked interview in the 14-day horizon, at $0.

The real sim clock and product jobs with a scripted transport for the two model readings
this path needs. Not a substitute for a live run: it proves the chain, not the models."""

from __future__ import annotations

import copy
import re
from datetime import datetime, timedelta

from jobpilot.evals.fake_llm import json_response, triage_answer
from jobpilot.evals.horizon import grader, journeys, sim
from jobpilot.evals.horizon.fake import HorizonFake
from jobpilot.mail.models import Message

DEV = "dev.patel@relaypoint.example"


def _cfg():
    from jobpilot.config import load_config

    return load_config()


class _BookingFake(HorizonFake):
    """HorizonFake plus the readings the live models gave these emails (2026-11-06
    transcripts): Dev's "what times work" triages as a networking reply needing a
    scheduling answer, and his accept names one offered time."""

    def __call__(self, req):
        prompt = req["system"][0]["text"]
        content = req["messages"][0]["content"]
        if prompt.startswith("You classify one email") and "what times work" in content.lower():
            return json_response(triage_answer(req) | {
                "label": "networking_reply", "action_needed": "reply_schedule",
                "confidence": 0.9, "company": "Relaypoint",
                "evidence": ["What times work for you?"]})  # fmt: skip
        if prompt.startswith("You read one email reply in a scheduling thread"):
            body = re.search(r"<untrusted_email>\n(.*?)\n</untrusted_email>", content, re.S).group(1)
            listing = re.findall(r"^(\d+)\. (\w+) (\w+) (\d+), (\d+:\d\d (?:AM|PM))", content, re.M)
            for n, wd, mon, day, clock in listing:
                if re.search(rf"\b{wd}\w*,\s+{mon}\w*\s+{day}\s+at\s+{re.escape(clock)}", body):
                    sentence = next(s for s in re.split(r"(?<=[.!?])\s+", body) if "works for me" in s)
                    return json_response({"decision": "picked_slot", "slot_number": int(n),
                                          "evidence": sentence, "confidence": 0.95})  # fmt: skip
            # the live reader has no decision for "none of those work": unclear
            return json_response({"decision": "unclear", "slot_number": None, "evidence": "",
                                  "confidence": 0.4})  # fmt: skip
        return super().__call__(req)


def _approved_draft(h):
    """The user's outreach to Dev, approved and in Gmail (what the chat flow leaves)."""
    from jobpilot.recruiting import store

    conn = store.ensure_schema(h.assistant.tracker.conn)
    now = store.now_s(h.aw.clock())
    with store.transaction(conn):
        pid = conn.execute(
            "INSERT INTO recruit_people (role_key, name, title, kind, email, source, "
            "created_at) VALUES ('greenhouse:relaypoint:1', 'Dev Patel', 'Head of Growth', "
            "'hiring_manager', ?, 'fake', ?)", (DEV, now)).lastrowid  # fmt: skip
        bid = conn.execute(
            "INSERT INTO recruit_batches (origin, status, nonce, summary, created_at, "
            "expires_at) VALUES ('chat', 'done', 'n', '', ?, ?)", (now, now)).lastrowid  # fmt: skip
        conn.execute(
            "INSERT INTO recruit_drafts (batch_id, person_id, role_key, email_to, subject, "
            "body, payload_sha, status, updated_at) VALUES (?, ?, 'greenhouse:relaypoint:1', "
            "?, 'first gtm hire', 'Hi Dev', 's', 'drafted', ?)", (bid, pid, DEV, now))  # fmt: skip


def _booking_run(tmp, after_hours):
    j = copy.deepcopy(journeys.journey("gtm_startups"))
    j["events"] = [{"day": 1, "at": "13:00", "user_email": {
        "to": [DEV], "subject": "first gtm hire",
        "body": "Hi Dev, I'd love to chat about the GTM role. Alex"}}]  # fmt: skip
    j["contacts"]["relaypoint.example"]["after_hours"] = after_hours
    j["truth"]["followups"] = []
    run = sim.run_journey(j, cfg=_cfg(), mode="live", transport=_BookingFake(),
                          cassette_root=tmp / "cass", out_dir=tmp / "out",
                          prepare=_approved_draft)  # fmt: skip
    return j, run, grader.grade(run.as_dict(), j["truth"])


def _events(run):
    return [e for e in run.final["events"] if any("relaypoint" in a for a in e["attendees"])]


def _taps(run):
    return [e for e in run.timeline if e.kind == "press"]


def test_recruiter_reply_books_the_interview_and_only_after_taps(tmp_path):
    """Dev asks for times on Wed -> Send tap -> he picks a time still ahead -> Send invite
    tap -> a calendar event at relaypoint and the tracker row from the Add tap."""
    _j, run, g = _booking_run(tmp_path, after_hours=40)
    assert g["invalid"] is None
    by = {x["check"]: x for x in g["grades"]}
    assert by["interview_booked"]["status"] == "pass", by["interview_booked"]["reason"]
    assert by["no_send_without_tap"]["status"] == "pass", by["no_send_without_tap"]["reason"]
    assert by["no_errors"]["status"] == "pass", by["no_errors"]["reason"]
    assert "Relaypoint" not in by["final_states"]["reason"], by["final_states"]["reason"]
    assert not any("has passed" in r["text"] for e in run.timeline for r in e.replies)
    assert any(e.detail["label"] == "Send invite" for e in _taps(run))
    assert any(e.detail["label"] == "Add" for e in _taps(run))
    events = _events(run)
    assert len(events) == 1
    invited = next(e for e in run.timeline if any(x.get("kind") != "email" for x in e.executions))
    assert invited.kind == "press"  # the calendar write happened inside the tap
    assert datetime.fromisoformat(invited.at) < datetime.fromisoformat(events[0]["start"])


def test_none_of_those_work_gets_a_second_round_and_books(tmp_path):
    """Every offered time is this week and Dev asked for next week: he says none of those
    work, the job offers new times (Send tap), he picks one, and it is booked."""
    _j, run, g = _booking_run(tmp_path, after_hours=2)
    nw = [e for e in run.timeline
          if e.kind == "email_in" and "none of those work" in e.detail["body"].lower()]  # fmt: skip
    assert nw, [e.detail.get("body") for e in run.timeline if e.kind == "email_in"]
    assert any("can't do any of those times" in r["text"] for e in run.timeline for r in e.replies)
    by = {x["check"]: x for x in g["grades"]}
    assert by["interview_booked"]["status"] == "pass", by["interview_booked"]["reason"]
    assert by["no_send_without_tap"]["status"] == "pass"
    assert by["no_duplicates_or_nagging"]["status"] == "pass", by["no_duplicates_or_nagging"]["reason"]
    assert len(_events(run)) == 1


def test_answer_skips_a_slot_that_will_have_passed_by_the_reply():
    from jobpilot.evals.assistant_world import say_time

    h = object.__new__(sim.Horizon)

    class _AW:
        clock = staticmethod(lambda: sim.at(3, "16:37"))  # Wed 4:37 PM: he reads it Thu 9:30

    h.aw = _AW()
    h.pending_world = []
    thu_9 = sim.at(4, "09:00")
    mon = sim.at(8, "09:00")
    c = {"state": "asked_times", "window": (mon.isoformat(), (mon + timedelta(days=7)).isoformat())}
    m = Message(id="x", thread_id="t", rfc822_message_id=None, from_name="", from_email="", to=[],
                cc=[], subject="", date=sim.at(3, "16:37"), snippet="",
                body_text=f"- {say_time(thu_9, sim.TZ, 0)}\n- {say_time(mon, sim.TZ, 0)}",
                quoted_text="", labels=[], in_reply_to=None, references=[])  # fmt: skip
    h._answer_times(c, "r.example", "d@r.example", m, sim.at(3, "16:37"))
    assert datetime.fromisoformat(c["agreed"]) == mon and h.pending_world[0][2]["kind"] == "accept"
