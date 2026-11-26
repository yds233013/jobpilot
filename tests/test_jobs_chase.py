"""J2 ``chase`` (product_spec J2 a-d): watch the thread with the user's own email, one
nudge after the deadline (tapped), out-of-office moves the deadline, bounces end it,
replies matched by thread / In-Reply-To, then "went quiet". All deterministic."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from assistant_helpers import NOW, text_response
from phase2_helpers import ME, msg, tool_response
from test_jobs import JobWorld

from jobpilot.assistant import jobs

HELEN = "helen.lee@northfield.example"
THREAD = "t-rec"
ASK_MID = "<ask1@mail.example>"


class ChaseWorld(JobWorld):
    def __init__(self, tmp_path, **kw):
        kw.setdefault("kinds", ("schedule_meeting", "chase"))
        super().__init__(tmp_path, **kw)
        ask = msg("ask1", thread_id=THREAD, from_email=ME, from_name="Casey Candidate",
                  to=(HELEN,), subject="Recommendation letter", labels=("SENT",),
                  body="Hi Professor Lee, would you write a recommendation letter for me?",
                  date=NOW - timedelta(days=3))  # fmt: skip
        self.mail.messages["ask1"] = replace(ask, rfc822_message_id=ASK_MID)

    def chase(self, *, deadline="2026-11-03", thread_id=THREAD, said=None):
        self.script(
            tool_response(("start_job", {
                "kind": "chase", "counterparty_email": HELEN, "counterparty_name": "Helen Lee",
                "title": "Rec letter from Prof. Lee", "duration": None, "window": None,
                "deadline": deadline, "thread_id": thread_id, "notes": None,
            })),
            text_response("I'll watch for her reply and offer one nudge after Tuesday."),
        )  # fmt: skip
        return self.say(said or "Remind Prof. Lee about my rec letter if she doesn't answer "
                                "by Tuesday")  # fmt: skip

    def her(self, body, *, mid="h1", subject="Re: Recommendation letter", thread=THREAD,
            sender=HELEN, **kw):
        self.clock.advance(minutes=5)
        m = msg(mid, thread_id=thread, from_email=sender, from_name="Helen Lee", subject=subject,
                body=body, date=self.clock.now, in_reply_to=ASK_MID)  # fmt: skip
        self.mail.messages[mid] = replace(m, **kw)

    def nudges(self):
        return [a for a in self.actions() if a.job_role == "nudge"
                and not (a.status == "failed" and a.error == jobs.INTERRUPTED)]  # fmt: skip


@pytest.fixture
def c(tmp_path):
    world = ChaseWorld(tmp_path)
    yield world
    world.asst.close()


def test_start_proposes_nothing_and_waits_for_the_deadline(c):
    out = c.chase()
    job = c.job()
    assert job.kind == "chase" and job.status == "waiting_reply" and job.thread_id == THREAD
    assert c.actions() == []  # nothing to approve yet
    result = json.dumps(c.transport.requests[-1]["messages"][-1])
    assert "job_started" in result and "Do not draft a nudge yourself" in result
    at = datetime.fromisoformat(job.state["nudge_at"])
    assert at.astimezone(c.cfg.tz).strftime("%a %H:%M") == "Tue 17:00"  # end of her deadline
    assert out and c.tick() == [] and c.tick(days=1) == []


# -- (a) she answers before the deadline ------------------------------------------------


def test_a_reply_before_the_deadline_ends_it_with_no_nudge(c):
    c.chase()
    c.tick(hours=30)
    c.her("Yes, of course. I'll have the letter in by Friday.")
    out = c.tick()
    assert c.text(out).startswith("Helen replied.") and "Closing the chase." in c.text(out)
    assert "from helen.lee@northfield.example:" in c.text(out)
    assert c.job().status == "done" and c.nudges() == []
    for _ in range(6):
        assert c.tick(days=1) == []
    assert c.executed() == [] and c.nudges() == []


def test_a_reply_matched_by_in_reply_to_outside_the_thread(c):
    c.chase()
    c.her("Happy to! I'll submit it this week.", thread="t-other")  # her client split it
    c.tick(minutes=31)
    assert c.job().status == "done"


def test_a_a_reply_to_something_else_is_not_her_answer(c):
    c.chase()
    c.her("Lunch on Thursday?", thread="t-other", in_reply_to="<unrelated@x>")
    c.tick(minutes=31)
    assert c.job().status == "waiting_reply"


# -- (b) out-of-office -------------------------------------------------------------------


def test_b_out_of_office_moves_the_nudge_to_her_return(c):
    c.chase()
    c.her("I am out of the office until Monday, November 9 with limited access to email. I "
          "will respond when I return.", subject="Automatic reply: Recommendation letter")
    out = c.tick()
    assert c.text(out) == ("Helen is out of office until Mon 11/9. I'll hold any nudge until "
                           "then.")  # fmt: skip
    assert c.job().status == "waiting_reply"  # not a reply
    texts = []
    while c.clock.now < datetime.fromisoformat("2026-11-09T08:00:00-08:00"):
        texts += c.tick(hours=6)
    assert c.nudges() == [] and texts == []  # no nudge before she's back
    out = c.tick(hours=2)
    assert "Send a short nudge" in c.text(out) and len(c.nudges()) == 1
    assert c.nudges()[0].created_at >= datetime.fromisoformat("2026-11-09T09:00:00-08:00")


def test_b_out_of_office_without_a_date_keeps_the_deadline(c):
    c.chase()
    c.her("Thanks for your email. I'm on vacation with limited access to email.",
          subject="Out of Office")  # fmt: skip
    assert c.tick() == []
    out = c.tick(days=7, hours=10)  # next Tue 17:00 passes
    assert "nudge" in c.text(out)


# -- (c) the nudge goes in the same thread ------------------------------------------------


def test_c_one_nudge_in_the_thread_with_in_reply_to_then_went_quiet(c):
    c.chase()
    out = c.tick(days=7, hours=10)  # past next Tue 17:00
    assert c.text(out).startswith("No reply from Helen yet. Send a short nudge in the same "
                                  "thread?")  # fmt: skip
    nudge = c.nudges()[0]
    assert nudge.payload["thread_id"] == THREAD and nudge.payload["in_reply_to"] == ASK_MID
    assert nudge.payload["to"] == [HELEN] and nudge.payload["cc"] == []
    assert c.tick() == [] and c.tick(minutes=1) == [] and len(c.nudges()) == 1  # double ticks
    c.press(c.approve_button(out))
    sent = [m for m in c.sent() if m.thread_id == THREAD and m.id != "ask1"]
    assert len(sent) == 1 and sent[0].in_reply_to == ASK_MID
    texts = []
    for _ in range(6):
        texts += c.tick(days=1)
    assert len(c.nudges()) == 1
    quiet = [m.text for m in texts if "went quiet" in m.text]
    assert quiet == ["Helen went quiet: no reply in 3 business days since the nudge, so I've "
                     "closed the chase."]  # fmt: skip
    assert c.job().status == "done" and c.job().next_check_at is None


def test_c_the_chat_model_cannot_nudge_early(c):
    c.chase()
    c.script(tool_response(("propose_email", {
        "to": [HELEN], "cc": [], "subject": "Re: Recommendation letter",
        "body": "Hi Professor Lee,\n\nJust following up on my note below.\n\nCasey",
        "thread_id": THREAD, "in_reply_to": None, "as_new_email": False})),
        text_response("The chase job will nudge her after Tuesday."))  # fmt: skip
    c.say("actually draft a follow-up to Prof. Lee")
    result = json.dumps(c.transport.requests[-1]["messages"][-1])
    assert "background job #1 is chasing" in result and "cancel that job first" in result
    assert c.actions() == []
    # also by address with no thread
    c.script(tool_response(("propose_email", {
        "to": [HELEN], "cc": [], "subject": "Following up", "body": "Hi,\n\nAny news?\n\nCasey",
        "thread_id": None, "in_reply_to": None, "as_new_email": False})),
        text_response("ok"))  # fmt: skip
    c.say(f"email {HELEN} asking for news")
    assert c.actions() == []


def test_c_after_cancelling_the_chase_the_user_can_write(c):
    c.chase()
    jobs.cancel_job(c.asst.tracker.conn, c.asst.astore, 1, c.clock.now)
    assert jobs.chase_block(c.asst.tracker.conn, [HELEN], THREAD) is None


# -- (d) bounce ---------------------------------------------------------------------------


def test_d_bounce_tells_the_user_and_never_retries(c):
    c.chase()
    c.her("Address not found. Your message wasn't delivered.", mid="dsn",
          sender="mailer-daemon@googlemail.com", subject="Delivery Status Notification (Failure)",
          failed_recipients=[HELEN])  # fmt: skip
    out = c.tick()
    assert "bounced" in c.text(out) and c.job().status == "failed"
    for _ in range(8):
        assert c.tick(days=1) == []
    assert c.nudges() == [] and c.executed() == []


def test_d_a_fake_bounce_from_someone_else_is_ignored(c):
    c.chase()
    c.her("bounced", mid="dsn", sender="mallory@evil.example", failed_recipients=[HELEN])
    c.tick()
    assert c.job().status == "waiting_reply"


# -- starting -------------------------------------------------------------------------------


def test_start_needs_the_thread_with_the_users_email(c):
    c.chase(thread_id=None)
    assert "a chase needs the thread" in json.dumps(c.transport.requests[-1]["messages"][-1])
    assert c.asst.jobs(include_finished=True) == []


def test_start_refused_when_she_already_answered(c):
    c.her("Sure, will do!", mid="h0")
    c.chase()
    assert "already replied" in json.dumps(c.transport.requests[-1]["messages"][-1])


def test_start_without_deadline_waits_three_business_days(c):
    c.chase(deadline=None)
    at = datetime.fromisoformat(c.job().state["nudge_at"])
    assert at - NOW == timedelta(days=3)  # Tue 9:00 -> Fri 9:00


def test_deadline_out_of_range_is_refused(c):
    c.chase(deadline="2027-03-01")
    assert "30 days" in json.dumps(c.transport.requests[-1]["messages"][-1])


# -- the gate -------------------------------------------------------------------------------


def test_chase_needs_job_kinds_enabled(tmp_path):
    w = ChaseWorld(tmp_path, kinds=("schedule_meeting",))
    w.chase()
    assert "not switched on" in json.dumps(w.transport.requests[-1]["messages"][-1])
    w.asst.close()


@pytest.mark.parametrize("gate,started", [(False, False), (True, True)])
def test_hosted_chase_needs_its_gate(tmp_path, monkeypatch, gate, started):
    from jobpilot.evals import trust

    monkeypatch.setattr(trust, "gate_enabled", lambda kind, root=None: gate and kind == "chase")
    w = ChaseWorld(tmp_path)
    w.cfg = replace(w.cfg, hosted_mode=True)
    w.restart()
    w.chase()
    said = json.dumps(w.transport.requests[-1]["messages"][-1])
    assert ("job_started" in said) is started
    assert ("readiness check" in said) is (not started)
    w.asst.close()


def test_gate_file_is_read_through_trust(tmp_path, monkeypatch):
    """Independent of any flag committed in evals/data/gates: a temp gate dir, then a
    stubbed verdict (a real flag is only valid for the exact engine it gated)."""
    from jobpilot.evals import trust

    real = trust.gate_path
    monkeypatch.setattr(trust, "gate_path", lambda kind, root=None: real(kind, tmp_path / "g"))
    cfg = make_cfg_hosted(tmp_path)
    assert not trust.gate_enabled("chase")  # a missing file: not enabled
    assert "readiness check" in jobs.kind_refusal(cfg, "chase")
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "chase.json").write_text('{"kind": "chase", "enabled": true}')
    assert not trust.gate_enabled("chase")  # hand-written / stale: still not enabled
    monkeypatch.setattr(trust, "gate_status", lambda kind, root=None: (kind == "chase", "ok"))
    assert jobs.kind_refusal(cfg, "chase") is None
    assert jobs.kind_refusal(replace(cfg, hosted_mode=False), "chase") is None


def make_cfg_hosted(tmp_path):
    from phase2_helpers import make_cfg

    return replace(make_cfg(job_kinds_enabled=["chase"]), hosted_mode=True)


def test_auto_reply_and_return_date_units():
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("America/Los_Angeles")
    m = msg("x", subject="Automatic reply: hi", body="Out until Nov 9.", date=NOW)
    assert jobs.auto_reply(m)
    assert jobs.return_date(m, tz).isoformat() == "2026-11-09T09:00:00-08:00"
    plain = msg("y", subject="Re: hi", body="Back to you on Monday with the letter!", date=NOW)
    assert not jobs.auto_reply(plain)


@pytest.mark.parametrize("name,want", [
    ("Helen Lee", "Helen"), ("Prof. Lee", "Prof. Lee"), ("Prof Helen Lee", "Prof. Lee"),
    ("Professor Helen Lee", "Professor Lee"), ("Dr. Ana Ruiz", "Dr. Ruiz"), ("", "helen.lee"),
])  # fmt: skip
def test_names_with_titles(c, name, want):
    c.chase()
    c.asst.tracker.conn.execute("UPDATE jobs SET counterparty_name = ?", (name,))
    assert c.job().first_name == want
