"""Regressions from the first live dry run: stale actions, ordering, bounces, dry-run
task listing, prompt rules for gig invites and recruiting marketplaces."""

from datetime import timedelta

import pytest
from conftest import gmail_message, part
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
from jobpilot.agent.digest import build_digest
from jobpilot.agent.store import Store
from jobpilot.agent.triage import bounce_recipient, is_bounce
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.llm import LLMClient, default_roles
from jobpilot.mail.mime import parse_message
from jobpilot.tracker.repo import Tracker


@pytest.fixture
def cfg():
    return make_cfg()


@pytest.fixture
def tracker(cfg):
    t = Tracker.open(cfg.db_path)
    t.upsert_application("Acme", "Backend Engineer", status="applied", company_domain="acme.com",
                         now=NOW - timedelta(days=40))  # fmt: skip
    yield t
    t.close()


def llm_with(cfg, *items):
    t = ScriptedTransport(*items)
    return LLMClient(default_roles(cfg), transport=t, sleep=lambda s: None), t


def run(cfg, tracker, mail, *items, dry_run=False):
    llm, t = llm_with(cfg, *items)
    return pipeline.run(cfg, tracker, mail, FakeCalendarProvider(), llm, now=NOW,
                        dry_run=dry_run), t  # fmt: skip


INVITE_BODY = "We would love to schedule an interview for the Backend Engineer role."


# -- 1. stale actions ----------------------------------------------------------------------


def test_already_replied_means_no_action(cfg, tracker):
    invite = msg("a1", thread_id="t1", body=INVITE_BODY, date=NOW - timedelta(days=3))
    mine = msg("a2", thread_id="t1", from_email=ME, to=("riley@acme.com",), labels=("SENT",),
               subject="Re: Interview with Acme", body="Tuesday works!",
               date=NOW - timedelta(days=2))  # fmt: skip
    mail = SyncingFakeMail([invite, mine])
    report, t = run(cfg, tracker, mail, json_response(triage_obj(action_needed="reply_schedule")))
    store = Store(tracker.conn)
    rec = store.get_triage("a1")
    assert rec.action_state == "none" and "already replied" in rec.decision_reason
    assert tracker.get(1).status == "interviewing"  # the tracker still updates
    assert tracker.get(1).next_action is None
    assert len(t.requests) == 1 and mail.drafts == {}  # no agent call
    assert report.stats["action_gated_already_replied"] == 1


@pytest.mark.parametrize("field", ["deadline", "interview_at"])
def test_past_deadline_or_interview_means_no_action(cfg, tracker, field):
    past = (NOW - timedelta(days=17)).isoformat()  # e.g. an assessment due Oct 10
    m = msg("a1", body="Please complete the take-home assessment.", date=NOW - timedelta(days=5))
    label = "assessment" if field == "deadline" else "interview_rescheduled"
    mail = SyncingFakeMail([m])
    _, t = run(cfg, tracker, mail, json_response(triage_obj(
        label, action_needed="complete_assessment" if field == "deadline" else "reply_general",
        evidence=["complete the take-home assessment"], **{field: past})))  # fmt: skip
    store = Store(tracker.conn)
    rec = store.get_triage("a1")
    assert rec.action_state == "none" and "in the past" in rec.decision_reason
    assert tracker.get(1).next_action is None and mail.drafts == {} and len(t.requests) == 1
    assert any(e["message_id"] == "a1" for e in tracker.events(1))  # still an event
    md = build_digest(tracker, store, cfg, now=NOW).markdown()
    assert "past: " not in md  # older than 7 days: event only


def test_recent_past_is_shown_as_past(cfg, tracker):
    when = (NOW - timedelta(days=2)).isoformat()
    m = msg("a1", subject="Interview moved", body="Your interview is moved to Sunday.",
            date=NOW - timedelta(days=4))  # fmt: skip
    _, _ = run(cfg, tracker, SyncingFakeMail([m]), json_response(triage_obj(
        "interview_rescheduled", interview_at=when, action_needed="reply_general",
        evidence=["Your interview is moved to Sunday"])))  # fmt: skip
    md = build_digest(tracker, Store(tracker.conn), cfg, now=NOW).markdown()
    assert "## Recently past" in md and "past: Interview" in md


def test_old_mail_updates_tracker_but_never_drafts(cfg, tracker):
    old = msg("a1", body=INVITE_BODY, date=NOW - timedelta(days=cfg.action_max_age_days + 2))
    mail = SyncingFakeMail([old])
    _, t = run(cfg, tracker, mail, json_response(triage_obj(action_needed="reply_schedule")))
    rec = Store(tracker.conn).get_triage("a1")
    assert tracker.get(1).status == "interviewing"
    assert tracker.get(1).next_action == "Reply with availability"  # tracker still updated
    assert rec.action_state == "none" and "older than 10 days" in rec.decision_reason
    assert len(t.requests) == 1 and mail.drafts == {}


def test_backfill_is_processed_oldest_first(cfg, tracker):
    # Queue order would handle the newer rejection first; the drain sorts by date.
    newer = msg("a1", subject="Update", body="Unfortunately we will not move forward.",
                date=NOW - timedelta(days=1))  # fmt: skip
    older = msg("a2", body=INVITE_BODY, date=NOW - timedelta(days=6))
    mail = SyncingFakeMail([newer, older])
    _, t = run(
        cfg, tracker, mail,
        json_response(triage_obj()),  # a2 (older) comes first
        json_response(triage_obj("rejection", evidence=["we will not move forward"])),
    )  # fmt: skip
    assert "schedule an interview" in t.requests[0]["messages"][0]["content"]  # older first
    assert "not move forward" in t.requests[1]["messages"][0]["content"]
    assert tracker.get(1).status == "rejected"
    statuses = [e["event_type"] for e in tracker.events(1) if e["event_type"].startswith("status")]
    assert statuses[-2:] == ["status:interviewing", "status:rejected"]


def test_older_mail_never_overwrites_a_newer_status(cfg, tracker):
    newer = msg("a1", subject="Update", body="Unfortunately we will not move forward.",
                date=NOW - timedelta(days=1))  # fmt: skip
    mail = SyncingFakeMail([newer])
    run(
        cfg,
        tracker,
        mail,
        json_response(triage_obj("rejection", evidence=["we will not move forward"])),
    )
    assert tracker.get(1).status == "rejected"
    # a later run (e.g. a backfill page) brings an OLDER invite and an older offer
    mail.add(msg("a2", body=INVITE_BODY, date=NOW - timedelta(days=6)),
             msg("a3", subject="Offer", body="We are pleased to offer you the role.",
                 date=NOW - timedelta(days=3)))  # fmt: skip
    run(
        cfg,
        tracker,
        mail,
        json_response(triage_obj()),
        json_response(triage_obj("offer", evidence=["We are pleased to offer you the role"])),
    )
    store = Store(tracker.conn)
    assert tracker.get(1).status == "rejected"
    assert store.suggestions() == []  # no reopen suggestion from stale mail either
    for mid in ("a2", "a3"):
        rec = store.get_triage(mid)
        assert rec.decision == "applied" and "newer email already set the status" in (
            rec.decision_reason
        )
        assert any(e["message_id"] == mid and e["event_type"].startswith("email:")
                   for e in tracker.events(1))  # fmt: skip


def test_newer_mail_still_moves_status_forward(cfg, tracker):
    run(
        cfg,
        tracker,
        SyncingFakeMail([msg("a1", body=INVITE_BODY, date=NOW - timedelta(days=6))]),
        json_response(triage_obj()),
    )
    mail = SyncingFakeMail(
        [
            msg(
                "a2",
                subject="Offer",
                body="We are pleased to offer you the role.",
                date=NOW - timedelta(days=1),
            )
        ]
    )
    run(
        cfg,
        tracker,
        mail,
        json_response(triage_obj("offer", evidence=["We are pleased to offer you the role"])),
    )
    assert tracker.get(1).status == "offer"


# -- 2. bounces ------------------------------------------------------------------------------


def bounce_resource(**kw):
    dsn = part("message/delivery-status",
               "Reporting-MTA: dns; googlemail.com\n\nFinal-Recipient: rfc822; jo@acme.com\n"
               "Action: failed\nStatus: 5.1.1\n")  # fmt: skip
    text = part("text/plain", "Address not found. Your message wasn't delivered.")
    payload = part("multipart/report", parts=[text, dsn])
    return gmail_message(
        payload,
        id="b1",
        thread_id="t1",
        headers=[{"name": "X-Failed-Recipients", "value": "jo@acme.com"}],
        **kw,
    )


def test_mime_reads_failed_recipients():
    m = parse_message(bounce_resource())
    assert m.failed_recipients == ["jo@acme.com"]
    no_header = bounce_resource()
    no_header["payload"]["headers"] = [h for h in no_header["payload"]["headers"]
                                       if h["name"] != "X-Failed-Recipients"]  # fmt: skip
    assert parse_message(no_header).failed_recipients == ["jo@acme.com"]


@pytest.mark.parametrize("body,expected", [
    ("Your message wasn't delivered to jo@acme.com because the address couldn't be found.",
     "jo@acme.com"),
    ("Delivery to the following recipient failed permanently:\n\n     jo@acme.com", "jo@acme.com"),
    ("<jo@acme.com>: host mx.acme.com said: 550 unknown user jo@acme.com", "jo@acme.com"),
    ("Something went wrong with your mail.", None),
])  # fmt: skip
def test_bounce_recipient_from_body(body, expected):
    m = msg(from_email="mailer-daemon@googlemail.com", from_name="Mail Delivery Subsystem",
            subject="Delivery Status Notification (Failure)", body=body)  # fmt: skip
    assert is_bounce(m)
    assert bounce_recipient(m, [ME]) == expected


def test_bounce_is_linked_to_thread_without_llm_or_agent(cfg, tracker):
    mine = msg("s1", thread_id="t1", from_email=ME, to=("jo@acme.com",), labels=("SENT",),
               subject="Following up", body="Hi Jo", date=NOW - timedelta(days=1))  # fmt: skip
    tracker.record_event(1, "seed:sent", occurred_at=mine.date, message_id="s1", thread_id="t1",
                         triage_id=9)  # fmt: skip
    bounce = msg("b1", thread_id="t1", from_email="mailer-daemon@googlemail.com",
                 from_name="Mail Delivery Subsystem", auth="none",
                 subject="Delivery Status Notification (Failure)",
                 body="Your message wasn't delivered to jo@acme.com because the address "
                      "couldn't be found.")  # fmt: skip
    mail = SyncingFakeMail([mine, bounce])
    report, t = run(cfg, tracker, mail)  # no LLM responses scripted at all
    assert t.requests == [] and report.stats["bounces"] == 1
    store = Store(tracker.conn)
    rec = store.get_triage("b1")
    assert (rec.label, rec.contact_email, rec.application_id) == (
        "delivery_failure",
        "jo@acme.com",
        1,
    )
    assert tracker.get(1).status == "applied"  # never a status change
    md = build_digest(tracker, store, cfg, now=NOW, run_id=report.run_id).markdown()
    assert "Bounced: your email to jo@acme.com didn't arrive \\(check the address\\)" in md
    assert mail.drafts == {}


def test_bounce_without_readable_recipient_falls_back_to_llm(cfg, tracker):
    bounce = msg(
        "b1",
        from_email="mailer-daemon@mail.example",
        from_name="Mail Delivery System",
        auth="none",
        subject="Undeliverable: Hello",
        body="Your mail could not be processed. Recipient: hr@acme.com (rejected).",
    )
    mail = SyncingFakeMail([bounce])
    report, t = run(cfg, tracker, mail, json_response(triage_obj(
        "delivery_failure", company=None, role=None, contact_email="hr@acme.com",
        evidence=["Your mail could not be processed"])))  # fmt: skip
    assert len(t.requests) == 1  # not pre-filtered away as a notification
    rec = Store(tracker.conn).get_triage("b1")
    assert rec.application_id == 1  # linked via the recipient's domain (acme.com)
    assert any(e["event_type"] == "email:delivery_failure" for e in tracker.events(1))


# -- 3. dry run lists would-be agent tasks ----------------------------------------------------


def test_dry_run_cli_lists_agent_tasks_without_calling_agent(cfg, tracker, monkeypatch):
    tracker.close()
    mail = SyncingFakeMail([msg("a1", body=INVITE_BODY)])
    script = ScriptedTransport(json_response(triage_obj(action_needed="reply_schedule")))
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    monkeypatch.setattr(cli, "console", Console(width=250))
    monkeypatch.setattr(cli, "make_mail_provider", lambda c: mail)
    monkeypatch.setattr(cli, "make_calendar_provider", lambda c: FakeCalendarProvider())
    monkeypatch.setattr(cli, "make_llm_client", lambda c, **kw: LLMClient(
        default_roles(c), transport=script, sleep=lambda s: None))  # fmt: skip
    r = CliRunner().invoke(cli.app, ["run", "--dry-run"])
    assert r.exit_code == 0, r.output
    assert "Agent tasks a real run would start" in r.output
    assert "reply_schedule" in r.output and "Interview with Acme" in r.output
    assert len(script.requests) == 1 and mail.drafts == {}


# -- 4. prompt rules from real data ---------------------------------------------------------


def test_prompt_rules_for_gigs_and_marketplaces():
    from jobpilot.agent.prompts import TRIAGE_LABELS, TRIAGE_SCHEMA, TRIAGE_SYSTEM

    flat = " ".join(TRIAGE_SYSTEM.split())
    assert "Project Sonnet" in flat and "are job_alert, not recruiter_outreach" in flat
    assert "Paraform" in flat and "company is the hiring company it names" in flat
    assert "delivery_failure" in TRIAGE_LABELS
    assert "delivery_failure" in TRIAGE_SCHEMA["properties"]["label"]["enum"]


def test_paraform_confirmation_maps_to_hiring_company(cfg, tracker):
    tracker.upsert_application("Vals AI", "Founding Engineer", status="applied", now=NOW)
    m = msg("p1", from_email="team@paraform.com", from_name="Paraform",
            subject="Confirm your submission to Vals AI",
            body="Please confirm you'd like to be submitted to Vals AI for the Founding "
                 "Engineer role.")  # fmt: skip
    report, _ = run(cfg, tracker, SyncingFakeMail([m]), json_response(triage_obj(
        "application_followup_from_company", company="Vals AI", role="Founding Engineer",
        action_needed="reply_general", confidence=0.9,
        evidence=["confirm you'd like to be submitted to Vals AI"])))  # fmt: skip
    store = Store(tracker.conn)
    rec = store.get_triage("p1")
    assert (rec.label, rec.company, rec.action_needed) == (
        "application_followup_from_company",
        "Vals AI",
        "reply_general",
    )
    (s,) = store.suggestions()
    assert s.application_id == 2  # Vals AI, not Paraform; the agency only suggests
    assert tracker.list_applications(company="Paraform") == []


def test_action_max_age_days_config():
    cfg = make_cfg(action_max_age_days=3)
    assert cfg.action_max_age_days == 3
