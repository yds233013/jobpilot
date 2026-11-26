"""Regression tests for the sprint-J review (review_J.md findings 1-14)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from assistant_helpers import CHAT, NOW, THREAD, World, propose_reply, text_response
from phase2_helpers import msg, tool_response
from test_jobs import PRIYA, JobWorld, _nudges

from jobpilot.assistant import jobs
from jobpilot.calendar.base import Event
from jobpilot.errors import ServerError


@pytest.fixture
def w(tmp_path):
    world = JobWorld(tmp_path)
    yield world
    world.asst.close()


def _readers(w):
    return [r for r in w.transport.requests if "You read one email reply" in json.dumps(r)]


def _pending_invite(w):
    w.start_and_send_offer()
    w.reply("Tuesday works for me.")
    w.read_as(slot_number=2, evidence="Tuesday works for me.")
    out = w.tick()
    assert "Send the invite?" in w.text(out)
    return out


# -- 1. her newer word beats her older one ----------------------------------------------


def test_1_reply_while_invite_pending_withdraws_it_and_is_read(w):
    out = _pending_invite(w)
    old = w.actions(status="pending")[-1]
    w.reply("Sorry, scratch that, Tuesday no longer works. Can we do Thu Nov 5 at 3:30 PM?",
            mid="r2")  # fmt: skip
    w.read_as(decision="proposed_times", slot_number=None,
              evidence="Can we do Thu Nov 5 at 3:30 PM?")  # fmt: skip
    later = w.tick()
    said = w.text(later)
    assert "wrote again before you sent the invite" in said and "withdrawn" in said
    assert "Priya suggested Thu 11/5, 3:30 PM instead" in said
    assert w.asst.astore.get_action(old.id).status == "cancelled"
    new = w.actions(status="pending")[-1]
    assert new.kind == "event" and new.payload["start_iso"].startswith("2026-11-05T15:30")
    # the stale Tuesday preview's Send does nothing
    assert "nothing" in w.text(w.press(w.approve_button(out))).lower()
    assert w.calendar.events == []


def test_1_send_tapped_before_the_tick_is_blocked_at_execution(w):
    out = _pending_invite(w)
    w.reply("Actually Tuesday doesn't work any more, sorry!", mid="r2")
    done = w.press(w.approve_button(out))  # no tick in between
    assert "wrote again after picking this time" in w.text(done)
    assert w.calendar.events == []


def test_1_two_replies_in_one_tick_only_the_latest_counts(w):
    w.start_and_send_offer()
    w.reply("Tuesday works for me.", mid="r1")
    w.reply("Oh wait, Wednesday is better for me actually.", mid="r2")
    w.read_as(slot_number=3, evidence="Wednesday is better for me")
    out = w.tick()
    assert w.text(out).startswith("Priya picked Wed 11/4, 9:00 AM.")
    assert len(_readers(w)) == 1 and "Wednesday is better" in json.dumps(_readers(w)[0])
    assert {"r1", "r2"} <= set(w.job().state["seen"])


# -- 2. the quote must name the decision ------------------------------------------------


@pytest.mark.parametrize("body,evidence,n", [
    ("Thanks for reaching out! Let me check with my team first.", "Thanks", 1),
    ("Thanks for reaching out! Let me check with my team first.", "Thanks for reaching out", 1),
    ("Sounds good, talk soon.", "Sounds good", 2),
    ("Let me check with my team first.", "check with my team first", 1),  # "first" alone
    ("Tuesday works for me.", "Tuesday works for me.", 1),  # names slot 2, not 1
])  # fmt: skip
def test_2_evidence_that_does_not_name_the_slot_is_unclear(w, body, evidence, n):
    w.start_and_send_offer()
    w.reply(body)
    w.read_as(slot_number=n, evidence=evidence)
    assert w.text(w.tick()).startswith("Priya replied, but I can't tell which time works.")
    assert not [a for a in w.actions() if a.kind == "event"]


@pytest.mark.parametrize("evidence,n", [
    ("Tuesday works for me.", 2), ("11/3 is good", 2), ("Nov 4 please", 3),
    ("the first one works", 1), ("option 3 please", 3), ("9am Monday works", 1),
])  # fmt: skip
def test_2_evidence_that_names_the_slot_is_a_pick(w, evidence, n):
    w.start_and_send_offer()
    w.reply(f"Hi! {evidence}. Talk then.")
    w.read_as(slot_number=n, evidence=evidence)
    assert "picked" in w.text(w.tick())


def test_2_relative_day_resolves_from_her_reply_not_the_tick(w):
    w.start_and_send_offer()
    w.reply("None of those work. How about tomorrow at 3pm?")
    w.read_as(decision="proposed_times", slot_number=None, evidence="How about tomorrow at 3pm?")
    w.calendar.down = True
    w.tick()
    w.clock.advance(hours=5)
    w.calendar.down = False
    w.tick()
    inv = w.actions(status="pending")[-1]
    assert inv.payload["start_iso"].startswith("2026-10-28T15:00")  # her "tomorrow"


# -- 3. after the invite: the outcome window is watched ------------------------------------


def _booked(w):
    out = _pending_invite(w)
    w.press(w.approve_button(out))
    w.tick()
    assert w.job().status == "done"
    return [a for a in w.executed() if a.kind == "event"][0]


@pytest.mark.parametrize("decision,reason", [
    ("wrong_time", "wrong_time"), ("who_is_this", "who_is_this"),
    ("declined", "declined_after_invite"),
])  # fmt: skip
def test_3_bad_replies_after_the_invite_count(w, decision, reason):
    inv = _booked(w)
    w.reply("Wait, I can't make it after all, this is the wrong time for me.", mid="r9")
    w.read_as(decision=decision, slot_number=None, evidence="I can't make it after all")
    out = w.tick(hours=1)
    assert "replied after the invite went out" in w.text(out)
    assert w.asst.astore.outcome(inv.id) == ("bad", reason)
    assert w.actions(status="pending") == []  # the watch never proposes


def test_3_a_declined_invite_counts(w):
    inv = _booked(w)
    w.clock.advance(hours=1)
    w.mail.messages["dec"] = msg("dec", thread_id="t-dec", from_email=PRIYA, from_name="Priya",
                                 subject=f"Declined: {inv.payload['title']} @ Tue Nov 3",
                                 body="Priya has declined this invitation.", date=w.clock.now)
    assert "declined the invite" in w.text(w.tick(minutes=30))
    assert w.asst.astore.outcome(inv.id) == ("bad", "invite_declined")


def test_3_quiet_watch_ends_clean(w):
    inv = _booked(w)
    for _ in range(80):
        w.tick(hours=1)
    assert w.asst.astore.outcome(inv.id)[0] == "clean"
    assert w.job().next_check_at is None  # the watch ended


def test_3_an_unreadable_reply_never_turns_clean(tmp_path):
    w2 = JobWorld(tmp_path)
    inv = _booked(w2)
    w2.reply("Wait, this is the wrong time!", mid="r9")  # the reader is down all window
    w2.script(*[ServerError("model down", status=500)] * 200)
    for _ in range(80):
        w2.tick(hours=1)
    assert w2.asst.astore.outcome(inv.id)[0] == "pending"  # provisional, never "clean"
    assert all("trouble" not in m.text.lower() for m in w2.tick(hours=1))
    w2.asst.close()


def test_3_user_says_wrong_right_after_a_send(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.press(f"act:approve:1:{w.action(1).nonce}")
    w.script(text_response("Sorry about that."))
    w.say("no worries, thanks")
    assert w.asst.astore.outcome(1) == ("pending", None)
    w.script(text_response("Sorry! What should it say?"))
    w.say("no, that's not what I asked for")
    assert w.asst.astore.outcome(1) == ("bad", "user_said_wrong")
    w.asst.close()


def test_3_wrong_after_two_turns_is_not_attributed(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.press(f"act:approve:1:{w.action(1).nonce}")
    for t in ("thanks", "what's next?"):
        w.script(text_response("ok"))
        w.say(t)
    w.script(text_response("ok"))
    w.say("no, the other thing")
    assert w.asst.astore.outcome(1) == ("pending", None)
    w.asst.close()


# -- 5 / 6. every job ends ------------------------------------------------------------------


def test_5_after_a_reoffer_silence_nudges_once_then_ends(w):
    w.start_and_send_offer()
    w.calendar.events.append(Event("busy", "x", datetime.fromisoformat(w.offered()[1]["start"]),
                                   datetime.fromisoformat(w.offered()[1]["end"])))
    w.reply("Tuesday works for me.")
    w.read_as(slot_number=2, evidence="Tuesday works for me.")
    w.press(w.approve_button(w.tick()))  # the re-offer goes out
    w.tick()
    assert w.job().step == "await_reply" and not w.job().state.get("replied")
    texts = []
    for _ in range(20 * 24):
        texts += w.tick(hours=1)
        if w.job().status in jobs.FINISHED_STATUSES:
            break
        for m in texts:
            for b in m.buttons:
                if b.data.startswith("act:approve:") and "nudge" in m.text:
                    w.press(b.data)
    assert any("nudge" in m.text for m in texts) and len(_nudges(w)) == 1
    assert w.job().status == "done" and "went quiet" in w.job().outcome


def test_6_unclear_reply_hands_back_then_closes(w):
    w.start_and_send_offer()
    w.reply("Let me check and get back to you.")
    w.read_as(decision="unclear", slot_number=None, evidence="")
    w.tick()
    assert w.job().status == "waiting_user"
    texts = []
    for _ in range(8 * 24):
        texts += w.tick(hours=1)
    assert [m.text for m in texts] == ["Closing the Priya meeting for now; tell me if you want "
                                       "me to pick it back up."]  # fmt: skip
    assert w.job().status == "done" and w.job().next_check_at is None


def test_6_her_new_reply_during_the_handback_is_read(w):
    w.start_and_send_offer()
    w.reply("Let me check and get back to you.")
    w.read_as(decision="question", slot_number=None, evidence="Let me check and get back")
    w.tick()
    w.tick(days=1)
    w.reply("OK, Tuesday works for me.", mid="r2")
    w.read_as(slot_number=2, evidence="Tuesday works for me.")
    assert "Priya picked" in w.text(w.tick(minutes=20))


def test_6_thirty_days_later_every_job_has_ended(tmp_path):
    w = JobWorld(tmp_path)
    people = [("ann@acme.com", "Ann Lee"), ("bo@acme.com", "Bo Chan"),
              ("cy@acme.com", "Cy Diaz"), ("di@acme.com", "Di Ng"), ("ed@acme.com", "Ed Oh")]
    outs = {}
    for i, (email, name) in enumerate(people, 1):
        outs[i] = w.start(email=email, name=name, job_id=i)
    # 1: the offer is never tapped. 2-5: sent.
    for i in (2, 3, 4, 5):
        w.press(w.approve_button(outs[i]))
    w.tick()

    def reply(i, body, mid):
        w.clock.advance(minutes=5)
        w.mail.messages[mid] = msg(mid, thread_id=w.job(i).thread_id, from_email=people[i - 1][0],
                                   from_name=people[i - 1][1], subject="Re", body=body,
                                   date=w.clock.now)  # fmt: skip

    reply(3, "Let me check and get back to you.", "c1")  # 3: unclear
    reply(4, "Tuesday works for me.", "d1")  # 4: picks, invite never tapped
    w.script(json_obj("unclear", None, ""), json_obj("picked_slot", 2, "Tuesday works for me."))
    w.tick()  # 5: silence
    assert w.job(4).step == "invite_wait"
    for _ in range(30 * 24):
        w.tick(hours=1)
    for j in w.asst.jobs(include_finished=True):
        assert j["status"] in jobs.FINISHED_STATUSES, j
        assert j["next_check_at"] is None, j  # nothing polls any more
    assert w.asst.astore.actions(status="pending") == []
    w.asst.close()


def json_obj(decision, n, evidence):
    from phase2_helpers import json_response

    return json_response({"decision": decision, "slot_number": n, "evidence": evidence,
                          "confidence": 0.9})  # fmt: skip


# -- 7. no ghost job ------------------------------------------------------------------------


def test_7_calendar_500_at_start_leaves_no_job(w):
    w.calendar.down = True
    w.script(tool_response(("start_job", {
        "kind": "schedule_meeting", "counterparty_email": PRIYA, "counterparty_name": "Priya",
        "title": "Call", "duration": 30, "window": "next_week", "thread_id": None,
        "notes": None})), text_response("I couldn't reach your calendar."))  # fmt: skip
    w.say("set up a 30 min call with priya@acme.com next week")
    assert "couldn't reach Google" in json.dumps(w.transport.requests[-1]["messages"][-1])
    assert w.asst.jobs() == [] and w.asst.jobs(include_finished=True)[0]["status"] == "failed"
    w.calendar.down = False
    assert w.tick(minutes=30) == [] and w.actions(status="pending") == []
    out = w.start(job_id=2)  # the retry is not refused as a duplicate
    assert "Would any of these times" in w.text(out)


# -- MEDIUMs ------------------------------------------------------------------------------


def _revise(w, **over):
    args = {"to": [PRIYA], "cc": [], "subject": "Call with Casey",
            "body": "Hi Priya,\n\nCould we find a time to talk about the internship?\n\nCasey",
            "thread_id": None, "in_reply_to": None, "as_new_email": False, **over}
    w.script(tool_response(("propose_email", args)), text_response("Here's the revised email."))
    return w.say("make the email to Priya shorter please")


def test_m_chat_revision_stays_in_the_job_and_the_invite_follows(w):
    w.start()
    offer = w.actions(status="pending")[0]
    out = _revise(w, body=offer.payload["body"].replace("Would any of these times work for a "
                                                       "quick call?", "Do any of these work?"))
    assert "stopped the background job" not in w.text(out)
    new = w.actions(status="pending")[-1]
    assert new.replaces_action_id == offer.id and new.job_id == 1 and new.job_role == "offer"
    assert w.asst.astore.get_action(offer.id).status == "cancelled"
    assert w.job().status == "waiting_user"
    w.press(w.approve_button(out))
    assert w.asst.astore.get_action(new.id).edit_class == "factual"  # conservative: words changed
    w.tick()
    assert w.job().step == "await_reply"  # the job carries on after the edited send
    w.reply("Tuesday works for me.")
    w.read_as(slot_number=2, evidence="Tuesday works for me.")
    assert "Priya picked Tue 11/3, 9:00 AM. Send the invite?" in w.text(w.tick())


def test_m_chat_revision_with_a_chat_found_slot_stays_in_the_job(w):
    from jobpilot.agent.checks import slot_text

    w.start()
    offer = w.actions(status="pending")[0]
    # the chat's own find_free_slots found a 4th time; the revision lists it
    extra_start = datetime.fromisoformat(w.offered()[0]["start"]) + timedelta(days=3)
    extra = slot_text(extra_start, extra_start + timedelta(minutes=30), w.cfg.tz)
    conv = w.asst.astore.conversation("terminal", w.clock.now)
    w.asst.astore.set_state(conv.id, {**conv.state, "offered_slots": {
        extra: [extra_start.isoformat(), (extra_start + timedelta(minutes=30)).isoformat()]}})
    body = offer.payload["body"].replace("\n\nBest", f"\n- {extra}\n\nBest")
    out = _revise(w, body=body)
    new = w.actions(status="pending")[-1]
    assert new.job_id == 1 and "stopped the background job" not in w.text(out)
    listed = [x["text"] for x in w.job().state["offer_slots"]]
    assert listed[-1] == extra and len(listed) == 4  # her numbering follows the sent email
    w.press(w.approve_button(out))
    w.tick()
    w.reply("The last one, option 4 please.")
    w.read_as(slot_number=4, evidence="option 4 please")
    assert "Send the invite?" in w.text(w.tick())


def test_m_chat_revision_with_a_slot_found_in_the_same_turn_stays_in_the_job(w):
    """gate:schedule_meeting j1-edit-before-send: "make it shorter", and in that same turn
    the model calls find_free_slots and lists a 4th free time. The job must adopt the
    revision, not stop over "time words outside the slot text" (the adoption read the
    conversation from before this turn's slots were saved)."""
    from assistant_helpers import results_of

    w.start()
    offer = w.actions(status="pending")[0]
    have = {x["text"] for x in w.offered()}

    def propose_with_new_slot(req):
        slots = json.loads(results_of(req)[0]["content"])["slots"]
        extra = next(s["text"] for s in slots if s["text"] not in have)
        body = offer.payload["body"].replace("\n\nBest", f"\n- {extra}\n\nBest")
        return tool_response(("propose_email", {
            "to": [PRIYA], "cc": [], "subject": "Call with Casey", "body": body,
            "thread_id": None, "in_reply_to": None, "as_new_email": False}))

    w.script(tool_response(("find_free_slots", {"days": 14, "duration": 30,
                                                "recipient_timezone": None})),
             propose_with_new_slot, text_response("Here's the revised email."))  # fmt: skip
    out = w.say("make the email to Priya shorter please")
    assert "stopped the background job" not in w.text(out)
    new = w.actions(status="pending")[-1]
    assert new.replaces_action_id == offer.id and new.job_id == 1
    assert len(w.job().state["offer_slots"]) == len(have) + 1


def test_m_chat_revision_outside_the_jobs_provenance_takes_over(w):
    w.start()
    offer = w.actions(status="pending")[0]
    out = _revise(w, cc=["boss@acme.com"])
    # the chat checks refuse an untyped cc at once; with the address typed, it's proposed,
    # but it is no longer something the job may follow up on
    if not [a for a in w.actions(status="pending") if a.id != offer.id]:
        w.script(tool_response(("propose_email", {
            "to": [PRIYA], "cc": ["boss@acme.com"], "subject": "Call with Casey",
            "body": "Hi Priya,\n\nCould we find a time to talk?\n\nCasey", "thread_id": None,
            "in_reply_to": None, "as_new_email": False})), text_response("Revised."))
        out = w.say("cc boss@acme.com and priya@acme.com on it")
    assert "I've stopped the background job" in w.text(out)
    assert w.job().status == "cancelled"
    new = w.actions(status="pending")[-1]
    assert new.replaces_action_id == offer.id and new.job_id is None


def test_m_ill_handle_it_hands_back(w):
    w.start()
    w.script(tool_response(("cancel_job", {"job_id": 1})), text_response("OK, it's yours."))
    w.say("I'll handle it myself")
    assert w.job().status == "cancelled" and w.actions(status="pending") == []


def test_m_clean_needs_a_successful_check(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.press(f"act:approve:1:{w.action(1).nonce}")

    def down(tid):
        raise ServerError("gmail down", status=500)

    real, w.mail.get_thread = w.mail.get_thread, down
    for _ in range(80):
        w.clock.advance(hours=1)
        w.asst.run_jobs()
    assert w.asst.astore.outcome(1) == ("pending", None)
    w.mail.get_thread = real
    w.clock.advance(hours=1)
    w.asst.run_jobs()
    assert w.asst.astore.outcome(1)[0] == "clean"  # a real look, late enough
    w.asst.close()


def test_m_lease_lost_mid_tick_writes_nothing(w):
    w.start_and_send_offer()
    w.reply("Tuesday works for me.")
    conn = w.asst.tracker.conn
    real = w.asst.llm.complete

    def steal(*a, **kw):  # another worker takes the job over while the model thinks
        conn.execute("UPDATE jobs SET lease_owner = 'other' WHERE id = 1")
        return real(*a, **kw)

    w.asst.llm.complete = steal
    w.read_as(slot_number=2, evidence="Tuesday works for me.")
    before = w.job().state
    assert w.tick() == []
    assert w.actions(status="pending") == [] and w.job().state == before


def test_m_nudge_never_points_at_times_that_no_longer_work(w):
    w.start_and_send_offer()
    for s in w.offered()[:2]:  # two of the three offered times got booked
        w.calendar.events.append(Event(f"b{s['start']}", "x", datetime.fromisoformat(s["start"]),
                                       datetime.fromisoformat(s["end"])))
    out = w.tick(days=2, minutes=1)
    nudge = _nudges(w)[0]
    body = nudge.payload["body"]
    assert "new times" in body and all(s["text"] not in body for s in w.offered()[:2])
    assert body.count("\n- ") == 3 and len(w.offered()) == 6
    assert w.asst.recheck(nudge, w.clock.now) == [] and out


def test_m_delivery_extends_the_approval_window(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    out = w.asst.handle_message(CHAT, "tell priya I'm in")  # shown, not yet delivered
    w.clock.advance(hours=20)  # held overnight by quiet hours
    from jobpilot.assistant.api import delivered_action_ids

    w.asst.mark_delivered(delivered_action_ids(out))
    assert w.action(1).expires_at == w.clock.now + timedelta(hours=12)
    w.asst.close()


def test_m_delivery_never_extends_past_an_event_start(w):
    out = _pending_invite(w)
    a = w.actions(status="pending")[-1]
    start = datetime.fromisoformat(a.payload["start_iso"])
    assert w.asst.astore.get_action(a.id).expires_at <= start
    assert out


# -- texts ----------------------------------------------------------------------------------


def test_t_subject_is_the_users_name_and_notes_are_used(w):
    out = w.start(notes="The summer internship")
    offer = w.actions(status="pending")[0]
    assert offer.payload["subject"] == "Call with Casey"  # what Priya sees
    assert "It's about the summer internship." in offer.payload["body"] and out


def test_t_cancel_wrong_does_not_overclaim(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.say("cancel 1")
    said = w.text(w.press("why:1:wrong"))
    assert "counts as my mistake on your record" in said and "learn" not in said
    w.asst.close()


def test_t_quiet_text_without_a_sent_nudge(w):
    w.start_and_send_offer()
    out = w.tick(days=2, minutes=1)
    cancel = [b.data for m in out for b in m.buttons if b.data.startswith("act:cancel:")][0]
    w.press(cancel)
    texts = []
    for _ in range(8):
        texts += w.tick(days=1)
    quiet = [m.text for m in texts if "went quiet" in m.text]
    assert quiet and "since the nudge" not in quiet[0]


def test_t_fake_bounce_from_a_participant_does_not_end_the_job(w):
    w.start_and_send_offer()
    w.clock.advance(minutes=10)
    m = msg("fake", thread_id=w.job().thread_id, from_email="mallory@acme.com",
            subject="Delivery Status Notification", body="bounced", date=w.clock.now)
    w.mail.messages["fake"] = replace(m, failed_recipients=[PRIYA])
    w.tick()
    assert w.job().status not in jobs.FINISHED_STATUSES and w.asst.astore.outcome(1)[0] == "pending"
    assert THREAD and NOW


def test_backoff_never_overflows(w):
    w.start_and_send_offer()
    w.reply("Tuesday works for me.")
    w.read_as(slot_number=2, evidence="Tuesday works for me.")
    w.calendar.down = True
    for _ in range(60):
        w.tick(hours=1)
    assert w.job().state["failures"] == 60
    assert w.job().next_check_at - w.clock.now == jobs.MAX_BACKOFF


# -- QA-03 / QA-04 ---------------------------------------------------------------------------


def test_qa03_blocked_invite_reads_her_new_word_not_a_false_reoffer(w):
    out = _pending_invite(w)
    w.reply("Scratch that. Could we do Thu Nov 5 at 3:30 PM instead?", mid="r2")
    w.press(w.approve_button(out))  # blocked: she wrote again
    w.read_as(decision="proposed_times", slot_number=None,
              evidence="Could we do Thu Nov 5 at 3:30 PM instead?")  # fmt: skip
    said = w.text(w.tick(minutes=1))
    assert said.startswith("Priya changed plans before the invite for Tue 11/3, 9:00 AM went out")
    assert "Priya suggested Thu 11/5, 3:30 PM instead" in said
    assert "stopped working on my side" not in said
    assert not [a for a in w.actions() if (a.job_role or "").startswith("reoffer")]


def test_qa04_move_request_after_the_invite_offers_find_new_times(w):
    inv = _booked(w)
    w.reply("Scratch that, something came up. Could we do Thu Nov 5 at 3:30 PM?", mid="r3")
    w.read_as(decision="proposed_times", slot_number=None,
              evidence="Could we do Thu Nov 5 at 3:30 PM?")  # fmt: skip
    out = w.tick(minutes=6)  # the watch polls every 5 minutes now
    said = w.text(out)
    assert said.startswith("Priya wants to move the meeting.") and "Thu Nov 5" in said
    assert w.asst.astore.outcome(inv.id) == ("bad", "rescheduled")  # it didn't hold as sent
    buttons = [b for m in out for b in m.buttons]
    assert [b.label for b in buttons] == ["Find new times"]
    again = w.press(buttons[0].data)
    assert "Here are new times for Priya" in w.text(again)
    new = w.job(2)
    assert new.params["reschedules_job"] == 1 and new.thread_id == w.job(1).thread_id
    offer = w.actions(status="pending")[-1]
    assert offer.job_id == 2 and offer.payload["thread_id"] == new.thread_id
    assert "Already on it: job #2" in w.text(w.press(buttons[0].data))
    assert w.job(1).next_check_at is None  # the old watch ended: one reader for her replies


def test_qa04_a_thank_you_after_the_invite_is_quiet_and_a_question_is_told(w):
    _booked(w)
    w.reply("Thanks, see you then!", mid="r3")
    w.read_as(decision="unclear", slot_number=None, evidence="")
    assert w.tick(minutes=6) == []
    w.reply("Will it be on Zoom or Meet? Should I prepare anything?", mid="r4")
    w.read_as(decision="question", slot_number=None, evidence="Will it be on Zoom or Meet?")
    said = w.text(w.tick(minutes=6))
    assert "replied after the invite went out" in said and "Zoom or Meet" in said


def test_qa04_the_thread_stays_owned_during_the_watch(w):
    _booked(w)
    conn, tid = w.asst.tracker.conn, w.job().thread_id
    assert tid in jobs.owned_thread_ids(conn, w.clock.now)
    assert tid not in jobs.owned_thread_ids(conn, w.clock.now + timedelta(hours=73))
