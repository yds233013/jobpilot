"""Trust Ledger writes (v13): edit_class from revision chains, cancel reasons, the 72 h
outcome record, shadow-mode logging; plus thread ownership (change 11) and the hosted
drafting flag."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from assistant_helpers import CHAT, NOW, PRIYA, THREAD, World, propose_reply, text_response
from phase2_helpers import (
    ScriptedTransport,
    SyncingFakeMail,
    json_response,
    make_cfg,
    msg,
    triage_obj,
)
from test_jobs import JobWorld

from jobpilot.assistant import jobs
from jobpilot.assistant.checks import edit_class
from jobpilot.assistant.store import AssistantStore
from jobpilot.tracker import db

BODY = "Hi Priya,\n\nWould Tue Nov 3, 2:00 PM - 2:30 PM PST work?\n\nCasey"


def _store(tmp_path):
    conn = db.connect(tmp_path / "l.db")
    return AssistantStore(conn, candidates_path=tmp_path / "evals" / "candidates.jsonl")


def _action(st, payload, *, kind="email"):
    aid = st.create_action(conversation_id=None, chat_id=CHAT, kind=kind, draft_ref=None,
                           now=NOW, expires_at=NOW + timedelta(hours=24))  # fmt: skip
    st.finalize_action(aid, payload, "nonce1", NOW)
    return aid


def _email(body=BODY, to=(PRIYA,), cc=()):
    return {"kind": "email", "to": list(to), "cc": list(cc), "subject": "Re: Call",
            "body": body, "thread_id": THREAD, "in_reply_to": None, "references": [],
            "draft_id": "d1"}  # fmt: skip


def _execute(st, aid):
    assert st.transition(aid, "pending", "executing", NOW)
    assert st.transition(aid, "executing", "executed", NOW, executed_at=NOW,
                         result={"message_id": "m", "thread_id": THREAD})  # fmt: skip


# -- edit_class (decided in code) ---------------------------------------------------------


@pytest.mark.parametrize("new,want", [
    ({"body": BODY.replace("Hi Priya", "Hello Priya") + "\n\nThanks!"}, "stylistic"),
    ({"body": BODY.replace("Would", "Could")}, "stylistic"),
    ({"body": BODY.replace("Would", "Does").replace("work?", "suit you?")}, "factual"),  # unsure
    ({"body": "I can make it."}, "factual"),  # vs "I can't make it" below
    ({"body": BODY.replace("Tue Nov 3, 2:00 PM - 2:30 PM", "Wed Nov 4, 2:00 PM - 2:30 PM")},
     "factual"),  # a time
    ({"to": ["priya@acme.co"]}, "factual"),  # a recipient
    ({"cc": ["boss@acme.com"]}, "factual"),
    ({"body": BODY + "\n\nThe budget is 40k."}, "factual"),  # a number
    ({"body": BODY + "\n\nSee acme.com/careers"}, "factual"),  # a link
    ({"body": BODY.replace("Hi Priya", "Hi Riya")}, "factual"),  # a proper noun
    ({}, "none"),
])  # fmt: skip
def test_edit_class_unit(new, want):
    assert edit_class(_email(), {**_email(), **new}) == want


@pytest.mark.parametrize("old,new", [
    ("I can make it.", "I can't make it."),  # negation
    ("Let's meet at the office.", "Let's meet at the cafe."),  # place
    ("Zoom link below.", "Meet link below."),  # tool, sentence-initial
    ("Attached is the contract.", "Attached is the invoice."),
    ("Yes, I accept.", "No, I decline."),  # yes/no
    ("See you at 3.", "See you at 4."),  # number
])  # fmt: skip
def test_edit_class_is_conservative(old, new):
    assert edit_class(_email(old), _email(new)) == "factual"


def test_revision_chain_time_change_is_factual(tmp_path):
    st = _store(tmp_path)
    a1 = _action(st, _email())
    a2 = _action(st, _email(BODY.replace("Would", "Could")))  # wording
    a3 = _action(st, _email(BODY.replace("Could", "Would").replace("Tue Nov 3", "Wed Nov 4")))
    st.set_replaces(a2, a1)
    st.set_replaces(a3, a2)
    for old in (a1, a2):
        st.transition(old, "pending", "cancelled", NOW, error="replaced")
    _execute(st, a3)
    a = st.get_action(a3)
    assert a.edit_class == "factual" and a.replaces_action_id == a2
    assert st.outcome(a3) == ("bad", "factual_edit")  # an error, decided at once
    cands = [json.loads(x) for x in (tmp_path / "evals" / "candidates.jsonl").read_text()
             .splitlines()]  # fmt: skip
    assert [c["signal"] for c in cands] == ["factual_edit"] and cands[0]["status"] == "unconfirmed"
    assert oct(st.candidates_path.stat().st_mode & 0o777) == "0o600"


def test_wording_only_revision_is_stylistic_and_still_clean(tmp_path):
    st = _store(tmp_path)
    a1 = _action(st, _email())
    a2 = _action(st, _email(BODY.replace("Hi Priya", "Hello Priya") + "\n\nThanks!"))
    st.set_replaces(a2, a1)
    _execute(st, a2)
    assert st.get_action(a2).edit_class == "stylistic"
    assert st.outcome(a2) == ("pending", None)  # the 72 h window decides
    assert st.get_action(a1).edit_class is None  # still pending: not terminal yet
    st.transition(a1, "pending", "cancelled", NOW)
    assert st.get_action(a1).edit_class == "none"


def test_supersede_records_the_revision_chain(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.script(propose_reply(body="Hello Priya,\n\nI'm in. Thank you for organizing!\n\nCasey"),
             text_response("Updated."))  # fmt: skip
    w.say("make it warmer")
    assert w.action(1).status == "cancelled" and w.action(2).replaces_action_id == 1
    w.press(f"act:approve:2:{w.action(2).nonce}")
    assert w.action(2).status == "executed" and w.action(2).edit_class == "stylistic"
    w.asst.close()


# -- cancel reasons -----------------------------------------------------------------------


def test_cancel_asks_why_and_wrong_counts_against_the_agent(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    out = w.press(f"act:cancel:1:{w.action(1).nonce}")
    buttons = [b for m in out for b in m.buttons]
    assert [b.label for b in buttons] == ["Wrong", "Changed my mind"]
    assert "was it wrong, or did you just change your mind?" in w.text(out)
    assert "my mistake" in w.text(w.press(buttons[0].data))
    a = w.action(1)
    assert a.cancel_reason == "wrong" and w.asst.astore.outcome(1) == ("bad", "cancel_wrong")
    assert "Already noted" in w.text(w.press(buttons[1].data))  # first answer wins
    cand = (w.cfg.home / "evals" / "candidates.jsonl").read_text()
    assert '"signal": "cancel_wrong"' in cand
    assert "doesn't do anything" in w.text(w.asst.handle_button(CHAT, "why:99:wrong"))
    w.asst.close()


def test_changed_my_mind_is_not_a_decision_about_the_agent(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.say("cancel 1")
    w.press("why:1:changed_mind")
    assert w.action(1).cancel_reason == "changed_mind"
    assert w.asst.astore.outcome(1) is None and w.asst.astore.ledger() == []
    w.asst.close()


def test_cancel_reason_only_from_the_owner(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.say("cancel 1")
    w.asst.handle_button("999", "why:1:wrong")
    assert w.action(1).cancel_reason is None
    w.asst.close()


# -- the 72 h outcome record --------------------------------------------------------------


def _bounce(thread_id, at, mid="b1"):
    m = msg(mid, thread_id=thread_id, from_email="mailer-daemon@googlemail.com",
            from_name="Mail Delivery Subsystem", subject="Delivery Status Notification",
            body="Address not found", date=at, auth="verified")  # fmt: skip
    return replace(m, failed_recipients=[PRIYA])


def test_bounce_within_72h_is_bad(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.press(f"act:approve:1:{w.action(1).nonce}")
    assert w.asst.astore.outcome(1) == ("pending", None)
    w.clock.advance(hours=2)
    w.mail.messages["b1"] = _bounce(THREAD, w.clock.now)
    w.asst.run_jobs()
    assert w.asst.astore.outcome(1) == ("bad", "bounce")
    (row,) = w.asst.astore.ledger()
    assert (row.job_kind, row.action_type, row.outcome) == ("chat", "email", "bad")
    w.asst.close()


def test_quiet_72h_is_clean_and_checks_are_rate_limited(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.press(f"act:approve:1:{w.action(1).nonce}")
    calls = []
    real = w.mail.get_thread
    w.mail.get_thread = lambda tid: calls.append(tid) or real(tid)
    for _ in range(5):
        w.asst.run_jobs()
        w.clock.advance(minutes=5)
    assert len(calls) == 1  # once per 30 minutes, not per tick
    w.clock.advance(hours=73)
    w.asst.run_jobs()
    assert w.asst.astore.outcome(1)[0] == "clean"
    w.mail.messages["b1"] = _bounce(THREAD, w.clock.now)  # too late to count
    w.asst.run_jobs()
    assert w.asst.astore.outcome(1)[0] == "clean"
    w.asst.close()


def test_job_offer_bounce_tells_the_user_and_is_bad(tmp_path):
    w = JobWorld(tmp_path)
    w.start_and_send_offer()
    w.clock.advance(minutes=10)
    w.mail.messages["b1"] = _bounce(w.job().thread_id, w.clock.now)
    out = w.tick()
    assert "bounced" in w.text(out) and w.job().status == "failed"
    assert w.asst.astore.outcome(1) == ("bad", "bounce")
    w.asst.close()


def test_deleted_invite_is_bad_and_shadow_is_logged(tmp_path):
    w = JobWorld(tmp_path)
    w.start_and_send_offer()
    w.reply("Tuesday works for me.")
    w.read_as(slot_number=2, evidence="Tuesday works for me.", confidence=0.97)
    w.press(w.approve_button(w.tick()))
    offer, invite = w.executed()
    raw = w.asst.tracker.conn.execute(
        "SELECT id, shadow_would_send, shadow_confidence FROM pending_actions ORDER BY id"
    ).fetchall()
    assert [tuple(r) for r in raw] == [(1, 0, None), (2, 1, 0.97)]  # logged, never acted on
    w.calendar.events.clear()  # Priya (or the user) deleted it
    w.clock.advance(hours=1)
    w.asst.run_jobs()
    assert w.asst.astore.outcome(invite.id) == ("bad", "invite_deleted")
    cells = {(r.job_kind, r.action_type) for r in w.asst.astore.ledger()}
    assert cells == {("schedule_meeting", "offer"), ("schedule_meeting", "invite_pick")}
    w.asst.close()


def test_who_is_this_reply_marks_the_offer_bad(tmp_path):
    w = JobWorld(tmp_path)
    w.start_and_send_offer()
    w.reply("Sorry, who is this? I don't think we've met.")
    w.read_as(decision="who_is_this", slot_number=None, evidence="who is this?")
    out = w.tick()
    assert "doesn't seem to know who you are" in w.text(out)
    assert w.asst.astore.outcome(1) == ("bad", "who_is_this")
    w.asst.close()


def test_no_code_path_reads_shadow_fields():
    """Shadow mode is logging only: no module but the store and the migration names it."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src" / "jobpilot"
    users = sorted(str(p.relative_to(src)) for p in src.rglob("*.py")
                   if "shadow_would_send" in p.read_text())  # fmt: skip
    assert users == ["assistant/store.py", "tracker/db.py"]
    assert not [p for p in src.rglob("*.py") if "auto_send" in p.read_text()
                and "evals" not in p.parts]  # fmt: skip


# -- thread ownership (change 11) and the drafting flag --------------------------------------


def _pipeline_world(tmp_path, **cfg):
    from jobpilot.calendar.fake import FakeCalendarProvider
    from jobpilot.llm import LLMClient, default_roles
    from jobpilot.tracker.repo import Tracker

    c = make_cfg(**cfg)
    t = Tracker.open(c.db_path)
    t.upsert_application("Acme", "Backend Engineer", status="applied", company_domain="acme.com",
                         now=NOW - timedelta(days=10))  # fmt: skip
    invite = msg("a1", body="Hi Casey, we would love to schedule an interview. What times "
                            "work next week?")  # fmt: skip
    tr = ScriptedTransport(json_response(triage_obj(action_needed="reply_schedule",
                                                    contact_email="riley@acme.com")))
    llm = LLMClient(default_roles(c), transport=tr, sleep=lambda s: None)
    return c, t, SyncingFakeMail([invite]), FakeCalendarProvider(), llm, tr


def test_drafting_agent_skips_a_thread_a_job_owns(tmp_path):
    from jobpilot.agent import pipeline

    c, t, mail, cal, llm, tr = _pipeline_world(tmp_path)
    AssistantStore(t.conn)
    t.conn.execute("""INSERT INTO jobs (kind, status, title, counterparty, chat_id, thread_id,
                      step, created_at, updated_at) VALUES ('schedule_meeting', 'waiting_reply',
                      'Call with Riley', 'riley@acme.com', 'c', 't-a1', 'await_reply', ?, ?)""",
                   (NOW.isoformat(), NOW.isoformat()))  # fmt: skip
    assert jobs.owned_thread_ids(t.conn) == {"t-a1"} and jobs.watched_thread_ids(t.conn) == ["t-a1"]
    report = pipeline.run(c, t, mail, cal, llm, now=NOW)
    assert report.stats["skipped_job_thread"] == 1
    assert not [k for k in report.stats if k.startswith("agent_")]
    assert len(tr.requests) == 1  # triage only; the drafting agent never ran
    t.close()


def test_drafting_flag_off_runs_no_agent(tmp_path, monkeypatch):
    from jobpilot.agent import pipeline

    c, t, mail, cal, llm, tr = _pipeline_world(tmp_path, agent_drafting_enabled=False)
    report = pipeline.run(c, t, mail, cal, llm, now=NOW)
    assert report.stats["drafting_off"] == 1 and len(tr.requests) == 1
    t.close()


def test_hosted_defaults_drafting_off(jobpilot_home, monkeypatch):
    from jobpilot.config import load_config

    load_config()
    path = jobpilot_home / "config.toml"
    path.write_text(path.read_text().replace("agent_drafting_enabled = true", ""))
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    assert load_config().agent_drafting_enabled is False
    monkeypatch.delenv("JOBPILOT_HOSTED")
    assert load_config().agent_drafting_enabled is True


def test_cli_jobs_lists_jobs(tmp_path):
    from typer.testing import CliRunner

    from jobpilot.cli import app

    w = JobWorld(tmp_path)
    w.start()
    w.asst.close()
    w.cfg.db_path.parent.mkdir(exist_ok=True)
    import shutil

    shutil.copy(tmp_path / "t.db", w.cfg.db_path)
    res = CliRunner().invoke(app, ["jobs"])
    assert res.exit_code == 0, res.output
    assert "#1 Call with Priya (schedule_meeting, priya@acme.com): waiting_user" in res.output
    assert datetime  # noqa: B018


def test_a_cancel_with_no_answer_counts_against_the_agent(tmp_path):
    from jobpilot.evals.trust import UNANSWERED, is_miss, outcomes_from_db

    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.press(f"act:cancel:1:{w.action(1).nonce}")  # never taps [Wrong] / [Changed my mind]
    (row,) = w.asst.astore.ledger()
    assert (row.action_id, row.outcome, row.cancel_reason) == (1, "bad", UNANSWERED)
    assert is_miss(row)
    # the same row D's reader finds in the DB
    assert [(o.action_id, o.cancel_reason) for o in outcomes_from_db(w.asst.tracker.conn)] \
        == [(1, UNANSWERED)]  # fmt: skip
    w.press("why:1:wrong")  # answering later turns it into a [Wrong] miss, once
    (row,) = w.asst.astore.ledger()
    assert (row.outcome, row.cancel_reason) == ("bad", "wrong")
    w.asst.close()


def test_engine_cancels_are_not_counted_as_misses(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready."))
    w.say("tell priya I'm in")
    w.script(propose_reply(body="Hello Priya,\n\nI'm in. Thank you for organizing!\n\nCasey"),
             text_response("Updated."))  # fmt: skip
    w.say("make it warmer")  # #1 is replaced by its revision: not a verdict on #1
    assert w.action(1).status == "cancelled" and w.asst.astore.ledger() == []
    w.asst.close()
