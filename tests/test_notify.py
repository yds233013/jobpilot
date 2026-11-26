"""Phase 7 proactive notifications: alerts, dedupe, quiet hours, hourly cap, the brief,
and the monitor's notifications section. Deterministic: fixture DB + fixed clock."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from phase2_helpers import make_cfg

from jobpilot.agent.store import Store
from jobpilot.assistant.channels.telegram import to_html
from jobpilot.assistant.notify import (
    Notifier,
    build_brief,
    collect_alerts,
    in_quiet_hours,
    notification_stats,
)
from jobpilot.tracker.repo import Tracker

LA = ZoneInfo("America/Los_Angeles")
# Thu Oct 29 2026. 08:00 in LA is 15:00 UTC (PDT).
MORNING = datetime(2026, 10, 29, 8, 0, tzinfo=LA).astimezone(UTC)
AFTERNOON = datetime(2026, 10, 29, 14, 0, tzinfo=LA).astimezone(UTC)
NIGHT = datetime(2026, 10, 28, 23, 30, tzinfo=LA).astimezone(UTC)


class Outbox:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.down = False

    def __call__(self, messages) -> None:
        if self.down:
            raise ConnectionError("telegram down")
        self.texts += [m.text for m in messages]
        assert all(not m.buttons for m in messages)  # alerts never carry action buttons


@pytest.fixture
def world():
    cfg = make_cfg(telegram_owner_chat_id="4242", max_alerts_per_hour=4)
    tracker = Tracker.open(cfg.db_path)
    store = Store(tracker.conn)
    yield cfg, tracker, store
    tracker.close()


_n = iter(range(1, 10_000))


def app(tracker, company="Acme", role="Backend Engineer", status="applied"):
    return tracker.upsert_application(company, role, status=status,
                                      now=MORNING - timedelta(days=20))  # fmt: skip


def triage(store, label, *, at, application=None, decision="applied", **extra):
    n = next(_n)
    rec = store.save_triage(f"m{n}", "inbox", {
        "status": "verified", "label": label, "company": extra.pop("company", "Acme"),
        "role": extra.pop("role", "Backend Engineer"), "confidence": 0.95,
        "message_date": at.isoformat(), "thread_id": f"t{n}", **extra,
    }, at=at)  # fmt: skip
    store.set_decision(rec.id, decision, "test", action_state="none",
                       application_id=application.id if application else None)  # fmt: skip
    return rec


def notifier(cfg, tracker, outbox, *, owner="4242", pending=None):
    return Notifier(cfg, tracker.conn, outbox, owner=lambda: owner,
                    pending_actions=pending)  # fmt: skip


def baseline(n: Notifier, at=None):
    return n.tick(at or (MORNING - timedelta(days=5)))


# -- alerts ---------------------------------------------------------------------------------


def test_first_run_is_a_baseline_and_never_replays_history(world):
    cfg, tracker, store = world
    a = app(tracker)
    triage(store, "offer", at=AFTERNOON - timedelta(hours=1), application=a)
    out = Outbox()
    res = notifier(cfg, tracker, out).tick(AFTERNOON)
    assert res.baseline == 1 and out.texts == []
    assert notifier(cfg, tracker, out).tick(AFTERNOON).sent == []


def test_each_kind_of_alert_is_sent_once_with_a_next_step_in_words(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n)
    a = app(tracker)
    b = app(tracker, "Globex", "Data Scientist")
    t = AFTERNOON - timedelta(minutes=30)
    triage(store, "interview_invite", at=t, application=a)
    triage(store, "offer", at=t, application=b)
    res = n.tick(AFTERNOON)
    assert len(res.sent) == 2
    assert out.texts[0].startswith("Big news: Globex sent you an offer for Data Scientist.")
    assert "Want me to" in out.texts[0]
    assert out.texts[1] == ("Good news: Acme wants to interview you for Backend Engineer. "
                            "Want me to reply with your free times?")  # fmt: skip
    assert n.tick(AFTERNOON + timedelta(minutes=5)).sent == []  # dedupe
    assert len(out.texts) == 2


def test_alert_wording_for_reschedule_rejection_assessment_bounce_and_question(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n)
    a = app(tracker)
    t = AFTERNOON - timedelta(hours=1)
    triage(store, "interview_rescheduled", at=t, application=a,
           interview_at=(AFTERNOON + timedelta(days=1)).isoformat())  # fmt: skip
    triage(store, "rejection", at=t, application=a)
    triage(store, "assessment", at=t, application=a,
           deadline=(AFTERNOON + timedelta(days=2)).isoformat())  # fmt: skip
    triage(store, "assessment", at=t, application=a)  # no deadline: no alert
    triage(store, "delivery_failure", at=t, application=a, contact_email="jo@acme.com")
    store.add_question(task_id=None, application_id=a.id, thread_id="t", question=(
        "What is your earliest start date?"), options=["Jan 5", "Feb 1"], why=None,
        transcript=None, run_id=None, at=t)  # fmt: skip
    cfg2 = make_cfg(telegram_owner_chat_id="4242", max_alerts_per_hour=10)
    texts = [a.text for a in collect_alerts(tracker.conn, cfg2, AFTERNOON)]
    assert len(texts) == 5
    assert texts[0] == ("Acme asked to move your interview for Backend Engineer. Want me to "
                        "find new times that work for you?")  # fmt: skip
    assert texts[1].startswith("Quick question so I can finish your reply to Acme: What is "
                               "your earliest start date? (e.g. Jan 5 / Feb 1)")  # fmt: skip
    assert texts[2] == ("Acme sent an assessment for Backend Engineer, due Sat Oct 31, 2:00 PM. "
                        "Want me to block some time on your calendar for it?")  # fmt: skip
    assert texts[3].startswith("Heads up: your email to jo@acme.com (about Acme) bounced")
    assert "not moving forward" in texts[4] and "I'm sorry" in texts[4]


def test_unverified_sender_alerts_are_hedged(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n)
    triage(store, "offer", at=AFTERNOON - timedelta(minutes=5), decision="suggested",
           company="Initech")  # fmt: skip
    n.tick(AFTERNOON)
    assert "couldn't verify" in out.texts[0]


def test_stale_and_unhandled_items_never_alert(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n)
    a = app(tracker)
    triage(store, "offer", at=AFTERNOON - timedelta(days=4), application=a)  # backfill
    triage(store, "interview_invite", at=AFTERNOON, application=a, decision="skipped")
    triage(store, "recruiter_outreach", at=AFTERNOON, application=a)
    assert n.tick(AFTERNOON).sent == []


def test_untrusted_names_are_made_literal(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n)
    triage(store, "interview_invite", at=AFTERNOON, company="*Evil* <b>Corp</b>_x_",
           role="`role`", decision="suggested")  # fmt: skip
    n.tick(AFTERNOON)
    html = to_html(out.texts[0])
    assert "*Evil* &lt;b&gt;Corp&lt;/b&gt;_x_" in html and "`role`" in html
    assert "<b>" not in html and "<code>" not in html


def test_nobody_paired_means_nothing_is_recorded(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out, owner="")
    triage(store, "offer", at=AFTERNOON)
    assert n.tick(AFTERNOON).baseline == 0 and out.texts == []
    assert tracker.conn.execute("SELECT count(*) FROM notifications_sent").fetchone()[0] == 0


def test_hourly_cap_defers_the_rest_most_important_first(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n)
    for i in range(5):
        triage(store, "rejection", at=AFTERNOON, company=f"Co{i}")
    triage(store, "offer", at=AFTERNOON, company="Dream Co")
    res = n.tick(AFTERNOON)
    assert len(res.sent) == 4 and len(res.deferred) == 2
    assert "Dream Co sent you an offer" in out.texts[0]
    assert n.tick(AFTERNOON + timedelta(minutes=30)).sent == []
    later = n.tick(AFTERNOON + timedelta(minutes=61))
    assert len(later.sent) == 2 and len(out.texts) == 6


def test_a_failed_delivery_is_retried_next_tick(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n)
    triage(store, "offer", at=AFTERNOON)
    out.down = True
    assert n.tick(AFTERNOON).sent == []
    out.down = False
    assert len(n.tick(AFTERNOON + timedelta(minutes=1)).sent) == 1


# -- quiet hours and the brief -----------------------------------------------------------------


def test_quiet_hours_window_wraps_midnight():
    from datetime import time

    q = (time(22, 0), time(8, 0))
    at = lambda h, m=0: datetime(2026, 10, 29, h, m, tzinfo=LA)  # noqa: E731
    assert in_quiet_hours(at(23), q) and in_quiet_hours(at(7, 59), q)
    assert not in_quiet_hours(at(8), q) and not in_quiet_hours(at(21, 59), q)
    assert in_quiet_hours(at(13), (time(12, 0), time(14, 0)))
    assert not in_quiet_hours(at(3), None)


def test_quiet_hours_queue_alerts_for_the_brief(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n, NIGHT - timedelta(days=1))
    a = app(tracker)
    triage(store, "interview_invite", at=NIGHT, application=a)
    res = n.tick(NIGHT + timedelta(minutes=1))
    assert res.queued == [res.queued[0]] and out.texts == []
    assert n.tick(MORNING - timedelta(minutes=5)).sent == []  # still quiet
    res = n.tick(MORNING)
    assert res.brief and res.sent == []
    (brief,) = out.texts
    assert "While you were offline: interview invite from Acme." in brief
    rows = dict(tracker.conn.execute("SELECT key, status FROM notifications_sent").fetchall())
    assert rows[res_key(rows)] == "briefed"
    assert n.tick(MORNING + timedelta(minutes=2)).sent == []  # not sent again as an alert


def res_key(rows: dict) -> str:
    return next(k for k in rows if k.startswith("triage:"))


def test_brief_once_a_day_and_a_missed_brief_flushes_queued_alerts(world):
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n, NIGHT - timedelta(days=1))
    triage(store, "offer", at=NIGHT)
    n.tick(NIGHT)
    late = MORNING + timedelta(hours=5)  # laptop was asleep through the brief window
    res = n.tick(late)
    assert not res.brief and len(res.sent) == 1 and "offer" in out.texts[0]
    assert not n.tick(late + timedelta(minutes=1)).brief
    n2 = notifier(cfg, tracker, out)
    nxt = MORNING + timedelta(days=1, minutes=3)
    assert n2.tick(nxt).brief and not n2.tick(nxt + timedelta(minutes=1)).brief


def test_brief_content_from_a_fixture_db(world):
    cfg, tracker, store = world
    a = app(tracker)
    g = app(tracker, "Globex", "Data Scientist")
    i = app(tracker, "Initech", "ML Engineer")
    tracker.transition(a.id, "interviewing", at=MORNING - timedelta(hours=10))
    tracker.transition(g.id, "rejected", at=MORNING - timedelta(hours=9))
    tracker.transition(i.id, "assessment", at=MORNING - timedelta(days=3))  # too old
    today_2pm = datetime(2026, 10, 29, 14, 0, tzinfo=LA).astimezone(UTC)
    tomorrow = datetime(2026, 10, 30, 10, 30, tzinfo=LA).astimezone(UTC)
    triage(store, "interview_scheduled", at=MORNING - timedelta(days=1), application=a,
           interview_at=today_2pm.isoformat())  # fmt: skip
    triage(
        store,
        "interview_scheduled",
        at=MORNING - timedelta(days=1),
        application=a,
        interview_at=today_2pm.isoformat(),
    )  # a duplicate email: shown once
    triage(store, "interview_invite", at=MORNING - timedelta(days=1), application=i,
           interview_at=tomorrow.isoformat())  # fmt: skip
    triage(store, "assessment", at=MORNING - timedelta(days=1), application=i,
           deadline=(MORNING + timedelta(hours=30)).isoformat(timespec="seconds"))  # fmt: skip
    triage(store, "assessment", at=MORNING - timedelta(days=1), application=i,
           deadline=(MORNING + timedelta(days=5)).isoformat())  # beyond 48h  # fmt: skip
    store.add_question(task_id=None, application_id=i.id, thread_id="t",
                       question="Do you need visa sponsorship?", options=None, why=None,
                       transcript=None, run_id=None, at=MORNING)  # fmt: skip
    t = store.ensure_task("follow_up:1:m", kind="follow_up", application_id=g.id,
                          thread_id="t", message_id="m", at=MORNING)  # fmt: skip
    store.finish_task(t.task_key, "done", "drafted", draft_id="r1", at=MORNING - timedelta(hours=2))
    for k in range(3):
        rec = triage(store, "interview_invite", at=MORNING, company=f"S{k}", decision="suggested")
        store.add_suggestion(triage_id=rec.id, message_id=rec.message_id, application_id=None,
                             kind="create", proposed={"company": f"S{k}", "role": "r"},
                             reason="r", run_id=None)  # fmt: skip
    brief = build_brief(tracker.conn, cfg, MORNING, since=MORNING - timedelta(days=1),
                        pending_actions=2)  # fmt: skip
    lines = brief.splitlines()
    assert 5 <= len(lines) <= 8, brief
    assert lines == [
        "Good morning, Casey! Here's your day.",
        "Since yesterday: Acme moved to interviews and Globex passed.",
        "Today: interview with Acme at 2:00 PM.",
        "Tomorrow: interview with Initech at 10:30 AM.",
        "Due in the next 48h: Initech assessment (tomorrow 2:00 PM).",
        "Waiting on you: 2 things for you to approve and 1 new draft ready in Gmail.",
        "I have a question: Do you need visa sponsorship?",
        "3 new tracker updates to confirm (say \"show suggestions\").",
    ]


def test_quiet_day_brief_is_one_line(world):
    cfg, tracker, _ = world
    brief = build_brief(tracker.conn, cfg, MORNING, since=MORNING - timedelta(days=1))
    assert (
        brief == "Good morning, Casey! Nothing needs you today. I'll text you if anything comes in."
    )


def test_brief_counts_pending_actions_from_the_assistant(world):
    cfg, tracker, _ = world
    out = Outbox()
    n = notifier(cfg, tracker, out, pending=lambda: [{"id": 1}, {"id": 2}, {"id": 3}])
    baseline(n, MORNING - timedelta(days=1))
    assert n.tick(MORNING).brief
    assert "3 things for you to approve" in out.texts[0]


def test_system_alert_once_per_key(world):
    cfg, tracker, _ = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    assert n.system_alert("system:auth:2026-10-29", "sign in again", NIGHT)  # even at night
    assert not n.system_alert("system:auth:2026-10-29", "sign in again", NIGHT)
    assert out.texts == ["sign in again"]


# -- monitor ----------------------------------------------------------------------------------


def test_monitor_report_shows_notification_volume(world):
    from jobpilot.monitor.report import html_page, report_data, text_lines

    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n, MORNING - timedelta(days=1))
    n.tick(MORNING)  # brief
    triage(store, "offer", at=AFTERNOON)
    n.tick(AFTERNOON)
    stats = notification_stats(tracker.conn, now=AFTERNOON)
    assert stats["sent_24h"] == 1 and stats["briefs_7d"] == 1
    assert stats["by_kind_7d"] == {"offer": 1}
    data = report_data(tracker.conn, now=AFTERNOON)
    text = "\n".join(text_lines(data))
    assert "Notifications (texts from jobpilot serve):" in text
    assert "alerts sent: 1 in 24h, 1 in 7 days (offer 1)" in text
    assert "<h2>Notifications</h2>" in html_page(data)


def test_monitor_report_without_the_table(world):
    from jobpilot.monitor.report import report_data, text_lines

    cfg, tracker, _ = world
    data = report_data(tracker.conn, now=AFTERNOON)
    assert "none yet" in "\n".join(text_lines(data))
    assert notification_stats(tracker.conn, now=AFTERNOON) == {}


def test_alerts_skip_threads_a_job_owns(world, monkeypatch):
    """Review change 11: a thread an active job watches gets the job's text, not an alert."""
    from jobpilot.assistant import jobs

    cfg, tracker, store = world
    a = app(tracker)
    t = AFTERNOON - timedelta(minutes=30)
    owned = triage(store, "interview_invite", at=t, application=a)
    triage(store, "offer", at=t, application=app(tracker, "Globex", "Data Scientist"))
    thread = tracker.conn.execute("SELECT thread_id FROM triage_results WHERE id = ?",
                                  (owned.id,)).fetchone()[0]  # fmt: skip
    monkeypatch.setattr(jobs, "owned_thread_ids", lambda conn: {thread}, raising=False)
    texts = [a.text for a in collect_alerts(tracker.conn, cfg, AFTERNOON)]
    assert len(texts) == 1 and "Globex" in texts[0]
    monkeypatch.setattr(jobs, "owned_thread_ids", lambda conn: set())
    assert len(collect_alerts(tracker.conn, cfg, AFTERNOON)) == 2


# -- QA-02: the onboarding mini brief ---------------------------------------------------------


def _synced(store, at):
    store.start_run("r-first", "run", dry_run=False, at=at - timedelta(minutes=1))
    store.finish_run("r-first", "ok", {}, at=at)


def test_onboarding_brief_waits_for_the_first_sync_then_goes_once_at_any_hour(world):
    import dataclasses

    from jobpilot.assistant import notify

    cfg, tracker, store = world
    cfg = dataclasses.replace(cfg, job_kinds_enabled=("schedule_meeting",))
    three_pm = AFTERNOON + timedelta(hours=1)  # outside the morning brief window
    triage(store, "interview_invite", at=three_pm - timedelta(days=1), action_needed=
           "reply_schedule", contact_name="Priya Raman", company="Acme")  # fmt: skip
    triage(store, "offer", at=three_pm - timedelta(days=2), company="Globex")
    triage(store, "job_alert", at=three_pm - timedelta(days=1), company="Spam Co")
    triage(store, "interview_invite", at=three_pm - timedelta(days=9), company="Old Corp")
    assert notify.onboarding_brief(tracker.conn, cfg, three_pm) is None  # not synced yet
    _synced(store, three_pm)
    msg = notify.onboarding_brief(tracker.conn, cfg, three_pm)
    text = msg.text
    assert text.startswith("I read your last 7 days. What needs you:")
    assert "Priya Raman wants to interview you" in text and "Globex sent an offer" in text
    assert "Spam Co" not in text and "Old Corp" not in text
    assert 'Want me to set up a call with Priya Raman?' in text and not msg.buttons
    assert notify.onboarding_brief(tracker.conn, cfg, three_pm) is None  # once only


def test_onboarding_brief_is_honest_when_nothing_needs_them(world):
    from jobpilot.assistant import notify

    cfg, tracker, store = world
    _synced(store, AFTERNOON)
    text = notify.onboarding_brief(tracker.conn, cfg, AFTERNOON).text
    assert text == ("I read your last 7 days; nothing needs you right now. I'll text you "
                    "when something comes in.")


def test_onboarding_brief_skips_job_owned_threads_and_makes_names_literal(world, monkeypatch):
    from jobpilot.assistant import jobs, notify

    cfg, tracker, store = world
    rec = triage(store, "interview_invite", at=AFTERNOON - timedelta(hours=2),
                 action_needed="reply_schedule", contact_name="Pri*ya_")  # fmt: skip
    owned_rec = triage(store, "offer", at=AFTERNOON - timedelta(hours=1), company="Owned Inc")
    thread = tracker.conn.execute("SELECT thread_id FROM triage_results WHERE id = ?",
                                  (owned_rec.id,)).fetchone()[0]  # fmt: skip
    monkeypatch.setattr(jobs, "owned_thread_ids", lambda conn: {thread})
    _synced(store, AFTERNOON)
    text = notify.onboarding_brief(tracker.conn, cfg, AFTERNOON).text
    assert "Owned Inc" not in text and "Pri\\*ya\\_" in text and rec.id


def test_hosted_morning_brief_never_goes_before_the_first_sync(world):
    import dataclasses

    cfg, tracker, store = world
    hosted = dataclasses.replace(cfg, hosted_mode=True)
    out = Outbox()
    n = notifier(hosted, tracker, out)
    baseline(n)
    assert n.tick(MORNING).brief is False and out.texts == []
    _synced(store, MORNING)
    assert n.tick(MORNING + timedelta(minutes=1)).brief is True


def test_a_company_s_repeat_news_is_texted_once_a_day(world):
    """Larkspur's three scheduling emails became three identical texts (2026-10-30)."""
    cfg, tracker, store = world
    out = Outbox()
    n = notifier(cfg, tracker, out)
    baseline(n)
    for k in range(3):
        triage(store, "interview_rescheduled", at=AFTERNOON - timedelta(minutes=10 - k),
               company="Larkspur")  # fmt: skip
    triage(store, "interview_invite", at=AFTERNOON - timedelta(minutes=5), company="Larkspur")
    n.tick(AFTERNOON)
    assert sum("asked to move" in t for t in out.texts) == 1
    assert sum("wants to interview" in t for t in out.texts) == 1  # other news still goes
    triage(store, "interview_rescheduled", at=AFTERNOON + timedelta(hours=2), company="Larkspur")
    n.tick(AFTERNOON + timedelta(hours=2, minutes=1))
    assert sum("asked to move" in t for t in out.texts) == 1  # same day: still once
    triage(store, "interview_rescheduled", at=AFTERNOON + timedelta(hours=26),
           company="Larkspur")  # fmt: skip
    n.tick(AFTERNOON + timedelta(hours=26, minutes=1))
    assert sum("asked to move" in t for t in out.texts) == 2  # a day later: new news


def test_the_brief_counts_only_new_suggestions(world):
    cfg, tracker, store = world
    old = triage(store, "interview_invite", at=MORNING - timedelta(days=5), company="Old",
                 decision="suggested")  # fmt: skip
    store.add_suggestion(triage_id=old.id, message_id=old.message_id, application_id=None,
                         kind="create", proposed={"company": "Old", "role": "r"}, reason="r",
                         run_id=None, at=MORNING - timedelta(days=5))  # fmt: skip
    brief = build_brief(tracker.conn, cfg, MORNING, since=MORNING - timedelta(days=1))
    assert "tracker update" not in brief and "suggestion" not in brief
