"""Follow-up policy, per application, mirroring real (anonymized) cases from the live
end-to-end run: interviews in other threads, replies in other threads, the user's own
follow-ups, the nag cap, the most recent thread, scheduled sends, the dry-run "why"."""

import dataclasses
from datetime import timedelta

import pytest
from phase2_helpers import (
    ME,
    NOW,
    ScriptedTransport,
    SyncingFakeMail,
    json_response,
    make_cfg,
    msg,
    triage_obj,
)
from rich.console import Console
from typer.testing import CliRunner

from jobpilot import cli
from jobpilot.agent import pipeline
from jobpilot.agent.actions import follow_up_candidates
from jobpilot.agent.store import Store
from jobpilot.calendar.base import Event
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.llm import LLMClient, default_roles
from jobpilot.tracker.repo import Tracker


@pytest.fixture
def cfg():
    return make_cfg()


@pytest.fixture
def tracker(cfg):
    t = Tracker.open(cfg.db_path)
    yield t
    t.close()


def days_ago(n, hour=0):
    return NOW - timedelta(days=n, hours=hour)


def outreach(id, thread, to, when, subject="Interested in joining"):
    return msg(id, thread_id=thread, from_email=ME, to=(to,), subject=subject,
               body="Hi, I'd love to talk about roles on your team.", date=when,
               labels=("SENT",))  # fmt: skip


def seeded_app(tracker, company, domain, first):
    app = tracker.upsert_application(company, "Engineer", status="interested",
                                     company_domain=domain, source="seed:cold_outreach",
                                     now=first.date)  # fmt: skip
    tracker.record_event(app.id, "seed:sent", occurred_at=first.date, message_id=first.id,
                         thread_id=first.thread_id, triage_id=900 + app.id)  # fmt: skip
    return app


def candidates(tracker, mail, cfg, **kw):
    return follow_up_candidates(tracker, mail, cfg, NOW, **kw)


def test_plain_cold_outreach_is_eligible_with_a_why(cfg, tracker):
    first = outreach("o1", "t1", "ceo@quietco.ai", days_ago(9))
    seeded_app(tracker, "QuietCo", "quietco.ai", first)
    cands, _ = candidates(tracker, SyncingFakeMail([first]), cfg)
    (c,) = cands
    assert c.thread.id == "t1"
    assert (
        c.why == f"last message from you {first.date.astimezone(cfg.tz):%Y-%m-%d}, no reply in "
        "9 days, 1 unanswered"
    )


# Real case: "Hyperbolic" -- the cold email thread had only the user's message, but the
# company had since invited them to interviews in OTHER threads (another domain too).
def test_interview_in_another_thread_blocks_follow_up(cfg, tracker):
    first = outreach("o1", "t1", "founder@parabola.ai", days_ago(27))
    app = seeded_app(tracker, "Parabola", "parabola.ai", first)
    invite = msg("i1", thread_id="t2", from_email="talent@parabola.xyz", auth="none",
                 subject="Interview with Parabola",
                 body="We would love to schedule an interview for the Engineer role.",
                 date=days_ago(15))  # fmt: skip
    mail = SyncingFakeMail([first, invite])
    # inbox triage linked the invite to the application as a (pending) suggestion
    llm = LLMClient(default_roles(cfg), transport=ScriptedTransport(json_response(triage_obj(
        company="Parabola", role="Engineer",
        evidence=["schedule an interview for the Engineer role"]))))  # fmt: skip
    pipeline.run(cfg, tracker, mail, FakeCalendarProvider(), llm, now=NOW)
    assert Store(tracker.conn).get_triage("i1").application_id == app.id
    cands, skipped = candidates(tracker, mail, cfg)
    assert cands == []
    assert any("they wrote after" in r or "moved on" in r for _, r in skipped)


def test_pending_interview_suggestion_blocks_even_if_older_than_outreach(cfg, tracker):
    invite = msg("i1", thread_id="t2", from_email="talent@parabola.xyz", auth="none",
                 body="We would love to schedule an interview for the Engineer role.",
                 date=days_ago(30))  # fmt: skip
    first = outreach("o1", "t1", "founder@parabola.ai", days_ago(20))
    app = seeded_app(tracker, "Parabola", "parabola.ai", first)
    store = Store(tracker.conn)
    rec = store.save_triage("i1", "inbox", {"status": "verified", "label": "interview_invite",
                                            "message_date": invite.date.isoformat(),
                                            "sender_class": "employer"})  # fmt: skip
    store.set_decision(rec.id, "suggested", "x", application_id=app.id, action_state="none")
    cands, skipped = candidates(tracker, SyncingFakeMail([first, invite]), cfg)
    assert cands == [] and any("moved on (interview_invite)" in r for _, r in skipped)


def test_dry_run_links_also_block(cfg, tracker):
    first = outreach("o1", "t1", "founder@parabola.ai", days_ago(20))
    app = seeded_app(tracker, "Parabola", "parabola.ai", first)
    cands, skipped = candidates(
        tracker,
        SyncingFakeMail([first]),
        cfg,
        extra_links=[(app.id, days_ago(25), "interview_scheduled")],
    )
    assert cands == [] and any("moved on" in r for _, r in skipped)


def test_upcoming_calendar_interview_blocks(cfg, tracker):
    first = outreach("o1", "t1", "founder@parabola.ai", days_ago(20))
    seeded_app(tracker, "Parabola", "parabola.ai", first)
    cal = FakeCalendarProvider(
        [
            Event(
                "e1",
                "Chat",
                NOW + timedelta(days=3),
                NOW + timedelta(days=3, hours=1),
                attendees=(ME, "recruiter@careers.parabola.ai"),
            )
        ]
    )
    cands, skipped = candidates(tracker, SyncingFakeMail([first]), cfg, calendar=cal)
    assert cands == [] and any("upcoming calendar event" in r for _, r in skipped)
    other = FakeCalendarProvider(
        [
            Event(
                "e1",
                "Dentist",
                NOW + timedelta(days=3),
                NOW + timedelta(days=3, hours=1),
                attendees=(ME, "desk@dentist.example"),
            )
        ]
    )
    assert len(candidates(tracker, SyncingFakeMail([first]), cfg, calendar=other)[0]) == 1


# Real case: "Asteroid" -- the founder replied in a DIFFERENT thread the tracker never
# linked, and the user followed up there yesterday.
def test_reply_in_unlinked_thread_blocks(cfg, tracker):
    first = outreach("o1", "t1", "david@meteor.ai", days_ago(18))
    seeded_app(tracker, "Meteor", "meteor.ai", first)
    reply = msg("r1", thread_id="t9", from_email="david@meteor.ai", auth="none",
                subject="Interested in building at Meteor", body="Let's chat!",
                date=days_ago(12))  # fmt: skip
    mine = outreach(
        "o2", "t9", "david@meteor.ai", days_ago(1), subject="Re: Interested in building at Meteor"
    )
    mail = SyncingFakeMail([first, reply, mine])
    cands, skipped = candidates(tracker, mail, cfg)
    assert cands == []
    # without the user's later note it is still blocked: they replied after the outreach
    del mail.messages["o2"]
    cands, skipped = candidates(tracker, mail, cfg)
    assert cands == [] and any("they wrote after your last message" in r for _, r in skipped)


# Real cases: "Greptile" / "Sequence" -- the user already followed up once themself.
def test_nag_cap_counts_the_users_own_follow_ups(cfg, tracker):
    first = outreach("o1", "t1", "team@grepco.dev", days_ago(18))
    again = outreach("o2", "t1", "team@grepco.dev", days_ago(8), subject="Re: Interested")
    seeded_app(tracker, "Grepco", "grepco.dev", first)
    mail = SyncingFakeMail([first, again])
    cands, skipped = candidates(tracker, mail, cfg)
    assert cands == [] and any("2 unanswered messages already (max 2)" in r for _, r in skipped)
    roomy = dataclasses.replace(cfg, max_unanswered_messages=3)
    (c,) = candidates(tracker, mail, roomy)[0]
    assert c.last.id == "o2" and c.why.endswith("2 unanswered")


def test_follow_up_goes_in_the_most_recent_thread(cfg, tracker):
    first = outreach("o1", "tA", "hi@seqco.io", days_ago(22))
    second = outreach("o2", "tB", "hi@seqco.io", days_ago(8), subject="Quick follow-up")
    seeded_app(tracker, "Seqco", "seqco.io", first)  # only the OLD thread is linked
    mail = SyncingFakeMail([first, second])
    assert candidates(tracker, mail, cfg)[0] == []  # 2 unanswered: capped
    (c,) = candidates(tracker, mail, dataclasses.replace(cfg, max_unanswered_messages=3))[0]
    assert c.thread.id == "tB" and c.last.id == "o2"


def test_scheduled_send_in_thread_blocks(cfg, tracker):
    first = outreach("o1", "t1", "ceo@quietco.ai", days_ago(9))
    seeded_app(tracker, "QuietCo", "quietco.ai", first)
    queued = dataclasses.replace(outreach("o2", "t1", "ceo@quietco.ai", NOW + timedelta(days=1)),
                                 labels=["SCHEDULED"])  # fmt: skip
    mail = SyncingFakeMail([first, queued])
    cands, skipped = candidates(tracker, mail, dataclasses.replace(cfg, max_unanswered_messages=5))
    assert cands == []


def test_interviewing_apps_never_get_follow_ups(cfg, tracker):
    first = outreach("o1", "t1", "ceo@quietco.ai", days_ago(9))
    app = seeded_app(tracker, "QuietCo", "quietco.ai", first)
    tracker.conn.execute("UPDATE applications SET status = 'interviewing' WHERE id = ?",
                         (app.id,))  # fmt: skip
    assert candidates(tracker, SyncingFakeMail([first]), cfg)[0] == []


# Real case: "Ciridae" -- ME, THEM, THEM: a reply is needed (reply_general), not a follow-up.
def test_reply_general_after_two_inbound_and_dry_run_why(cfg, tracker, monkeypatch):
    first = outreach("o1", "t1", "jo@ciridae.example", days_ago(2))
    app = seeded_app(tracker, "Ciridae", "ciridae.example", first)
    them1 = msg("c1", thread_id="t1", from_email="jo@ciridae.example", auth="none",
                subject="Re: Interested in joining", body="Thanks! Quick question first.",
                date=days_ago(1, 12))  # fmt: skip
    them2 = msg("c2", thread_id="t1", from_email="jo@ciridae.example", auth="verified",
                subject="Re: Interested in joining",
                body="Could you share which team you're most interested in?",
                date=days_ago(1))  # fmt: skip
    tracker.conn.execute("UPDATE applications SET company_domain = 'ciridae.example'")
    tracker.close()
    mail = SyncingFakeMail([first, them1, them2])
    obj = triage_obj("networking_reply", company="Ciridae", role="Engineer",
                     action_needed="reply_general",
                     evidence=["share which team you're most interested in"])  # fmt: skip
    script = ScriptedTransport(
        json_response({**obj, "evidence": ["Quick question first"], "action_needed": "none"}),
        json_response(obj),
    )
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    monkeypatch.setattr(cli, "console", Console(width=300))
    monkeypatch.setattr(cli, "make_mail_provider", lambda c: mail)
    monkeypatch.setattr(cli, "make_calendar_provider", lambda c: FakeCalendarProvider())
    monkeypatch.setattr(cli, "make_llm_client", lambda c, **kw: LLMClient(
        default_roles(c), transport=script, sleep=lambda s: None))  # fmt: skip
    r = CliRunner().invoke(cli.app, ["run", "--dry-run"])
    assert r.exit_code == 0, r.output
    assert "reply_general" in r.output and "follow_up" not in r.output.split("would start")[1]
    assert "networking_reply email on" in r.output and "needs a reply (reply_general)" in r.output
    assert f"#{app.id} Ciridae" in r.output


def test_dry_run_why_for_follow_up(cfg, tracker):
    first = outreach("o1", "t1", "ceo@quietco.ai", days_ago(9))
    seeded_app(tracker, "QuietCo", "quietco.ai", first)
    llm = LLMClient(default_roles(cfg), transport=ScriptedTransport())
    report = pipeline.run(cfg, tracker, SyncingFakeMail([first]), FakeCalendarProvider(), llm,
                          now=NOW, dry_run=True)  # fmt: skip
    (w,) = report.rc.would_run
    assert w.kind == "follow_up" and "no reply in 9 days, 1 unanswered" in w.why


def test_max_unanswered_messages_config():
    assert make_cfg(max_unanswered_messages=3).max_unanswered_messages == 3
