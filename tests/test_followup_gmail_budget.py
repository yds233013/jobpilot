"""The follow-up check is Gmail-frugal: local data first, one drafts.list per run, each
thread read once, a per-run unit budget, and a usage line. Call counts are measured on
a counting fake; the target is <= 3 Gmail calls per candidate application (warm cache)."""

import json
import time
from collections import Counter
from datetime import timedelta

import pytest
from phase2_helpers import ME, NOW, ScriptedTransport, SyncingFakeMail, make_cfg, msg
from rich.console import Console
from typer.testing import CliRunner

from jobpilot import cli
from jobpilot.agent import pipeline
from jobpilot.agent.actions import DEFERRED_BUDGET, follow_up_candidates
from jobpilot.agent.digest import build_digest
from jobpilot.agent.runmail import RunMail
from jobpilot.agent.store import Store
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.llm import LLMClient, default_roles
from jobpilot.tracker.repo import Tracker

N_APPS = 54


class CountingMail(SyncingFakeMail):
    """Counts every provider call, by method."""

    def __init__(self, messages=()):
        super().__init__(messages)
        self.n = Counter()

    def get_thread(self, thread_id):
        self.n["get_thread"] += 1
        return super().get_thread(thread_id)

    def get_message(self, id):
        self.n["get_message"] += 1
        return super().get_message(id)

    def search(self, query, max_results=25):
        self.n["search"] += 1
        return super().search(query, max_results)

    def list_drafts(self, query=None, max_results=100):
        self.n["list_drafts"] += 1
        return super().list_drafts(query, max_results)

    def list_draft_threads(self):
        self.n["list_draft_threads"] += 1
        return super().list_draft_threads()


@pytest.fixture
def cfg():
    return make_cfg()


@pytest.fixture
def tracker(cfg):
    t = Tracker.open(cfg.db_path)
    yield t
    t.close()


def resource(m) -> dict:
    """A Gmail message resource (headers only) for the message cache."""
    return {
        "id": m.id, "threadId": m.thread_id, "labelIds": list(m.labels),
        "internalDate": str(int(m.date.timestamp() * 1000)),
        "payload": {"mimeType": "text/plain", "body": {}, "headers": [
            {"name": "From", "value": m.from_email}, {"name": "To", "value": ", ".join(m.to)},
            {"name": "Subject", "value": m.subject}]},
    }  # fmt: skip


def world(tracker, *, warm: bool, days=9, n=N_APPS):
    """n seeded cold-outreach applications, one sent thread each, no replies."""
    msgs = []
    for i in range(n):
        m = msg(f"o{i}", thread_id=f"t{i}", from_email=ME, to=(f"ceo@co{i}.example",),
                subject="Interested in joining", body="Hi!", date=NOW - timedelta(days=days),
                labels=("SENT",))  # fmt: skip
        app = tracker.upsert_application(f"Co{i}", "Engineer", status="interested",
                                         company_domain=f"co{i}.example",
                                         source="seed:cold_outreach", now=m.date)  # fmt: skip
        tracker.record_event(app.id, "seed:sent", occurred_at=m.date, message_id=m.id,
                             thread_id=m.thread_id, triage_id=1000 + i)  # fmt: skip
        msgs.append(m)
        if warm:  # what sync/seed leave in the cache
            tracker.conn.execute(
                """INSERT INTO message_cache (message_id, thread_id, internal_date, format,
                   data, fetched_at) VALUES (?, ?, ?, 'full', ?, ?)""",
                (m.id, m.thread_id, int(m.date.timestamp() * 1000), json.dumps(resource(m)),
                 NOW.isoformat()),
            )  # fmt: skip
    return CountingMail(msgs)


def test_warm_cache_54_apps_calls_per_candidate(cfg, tracker):
    mail = world(tracker, warm=True)
    rm = RunMail(mail)
    started = time.monotonic()
    cands, skipped = follow_up_candidates(tracker, rm, cfg, NOW)
    elapsed = time.monotonic() - started
    assert len(cands) == N_APPS and skipped == []
    # measured: one thread read per candidate, ONE drafts listing for the whole run, no
    # per-draft gets, and per CANDIDATE one search of the user's sent mail to them (the
    # cache never has sent mail; the nag cap must be counted on complete data)
    assert mail.n == Counter({"get_thread": N_APPS, "search": N_APPS, "list_draft_threads": 1})
    total = sum(mail.n.values())
    assert total / N_APPS <= 3
    assert rm.units_used == 20 * N_APPS + 5  # thread 10 + list 5 + one get 5
    assert elapsed < 10  # far inside the 60 s target
    print(f"warm: {dict(mail.n)} -> {total / N_APPS:.2f} calls/app, {rm.units_used} units, "
          f"{elapsed:.2f}s")  # fmt: skip


def test_cold_cache_falls_back_to_one_search_per_app(cfg, tracker):
    mail = world(tracker, warm=False, n=10)
    rm = RunMail(mail)
    cfg_big = make_cfg(followup_gmail_budget_units=100_000)
    cands, _ = follow_up_candidates(tracker, rm, cfg_big, NOW)
    assert len(cands) == 10
    # each app: its uncached thread (read once, reused for the candidate) + ONE search
    assert mail.n == Counter({"get_thread": 10, "search": 10, "list_draft_threads": 1})
    assert sum(mail.n.values()) / 10 <= 3


def test_threads_are_read_once_per_run(cfg, tracker):
    mail = world(tracker, warm=False, n=3)
    rm = RunMail(mail)
    for _ in range(3):
        rm.get_thread("t0")
        rm.get_message("o0")  # served from the thread just read
    assert mail.n["get_thread"] == 1 and mail.n["get_message"] == 0


def test_budget_defers_the_rest(cfg, tracker):
    mail = world(tracker, warm=False, n=20)
    # a search reserves its worst case (1 list + 50 gets = 255 units) before it runs
    tight = make_cfg(followup_gmail_budget_units=400)
    rm = RunMail(mail)
    cands, skipped = follow_up_candidates(tracker, rm, tight, NOW)
    deferred = [a for a, why in skipped if why == DEFERRED_BUDGET]
    assert cands and deferred and len(cands) + len(deferred) == 20
    assert rm.units_used <= 400
    # What run 1 read is now in message_cache (GmailProvider caches every read), so run 2
    # spends almost nothing on those apps and reaches previously deferred ones.
    for m in rm._messages.values():
        tracker.conn.execute(
            """INSERT OR IGNORE INTO message_cache (message_id, thread_id, internal_date,
               format, data, fetched_at) VALUES (?, ?, ?, 'full', ?, ?)""",
            (m.id, m.thread_id, int(m.date.timestamp() * 1000), json.dumps(resource(m)),
             NOW.isoformat()),
        )  # fmt: skip
    rm2 = RunMail(mail)
    cands2, skipped2 = follow_up_candidates(tracker, rm2, tight, NOW)
    assert {c.application.id for c in cands2} & set(deferred)
    assert rm2.units_used <= 400


def test_drafts_are_listed_without_per_draft_gets():
    from fake_gmail_service import FakeClock, FakeGmailService

    from jobpilot.mail.gmail import GmailProvider
    from jobpilot.quota import QuotaLimiter

    clock = FakeClock()
    gmail = GmailProvider(FakeGmailService(clock),
                          limiter=QuotaLimiter(3000, clock=clock, sleep=clock.sleep))  # fmt: skip
    for i in range(30):
        gmail.create_draft(["a@b.example"], f"s{i}", "b", thread_id=f"t{i}")
    gmail.calls.clear()
    gmail.usage.clear()
    threads = gmail.list_draft_threads()
    assert set(threads.values()) == {f"t{i}" for i in range(30)}
    assert dict(gmail.calls) == {"users.drafts.list": 1}  # no users.drafts.get at all
    assert dict(gmail.usage) == {"users.drafts.list": 5}


def test_run_prints_gmail_usage_line(cfg, tracker, monkeypatch):
    mail = world(tracker, warm=True, n=3)
    tracker.close()
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    monkeypatch.setattr(cli, "console", Console(width=300))
    monkeypatch.setattr(cli, "make_mail_provider", lambda c: mail)
    monkeypatch.setattr(cli, "make_calendar_provider", lambda c: FakeCalendarProvider())
    monkeypatch.setattr(cli, "make_llm_client", lambda c, **kw: LLMClient(
        default_roles(c), transport=ScriptedTransport(), sleep=lambda s: None))  # fmt: skip
    r = CliRunner().invoke(cli.app, ["run", "--dry-run"])
    assert r.exit_code == 0, r.output
    # per candidate: its thread + one sent-mail search (1 list + 1 get) for the nag cap
    assert (
        "Gmail this run (estimated): drafts.list 1x/5u, messages.get 3x/15u, "
        "messages.list 3x/15u, threads.get 3x/30u; 65 units" in r.output
    )


# -- follow_up_max_age_days: weeks of silence -> ghosted, not nagged ----------------------


def test_long_silence_marks_ghosted_instead_of_following_up(cfg, tracker):
    mail = world(tracker, warm=True, n=1, days=30)
    llm = LLMClient(default_roles(cfg), transport=ScriptedTransport())
    report = pipeline.run(cfg, tracker, mail, FakeCalendarProvider(), llm, now=NOW)
    assert report.rc.would_run == [] and mail.drafts == {}
    assert report.stats["went_quiet"] == 1 and report.stats.get("agent_done", 0) == 0
    app = tracker.get(1)
    assert app.status == "ghosted"
    (ev,) = [e for e in tracker.events(1) if e["event_type"] == "status:ghosted"]
    assert ev["summary"] == "no reply in 30 days"
    md = build_digest(tracker, Store(tracker.conn), cfg, now=NOW, run_id=report.run_id).markdown()
    assert "## Went quiet" in md and "Co0 / Engineer: marked ghosted - no reply in 30 days" in md
    # idempotent: a ghosted application is not reconsidered
    report2 = pipeline.run(cfg, tracker, mail, FakeCalendarProvider(), llm, now=NOW)
    assert "went_quiet" not in report2.stats
    # reversible: a later reply from the company revives it
    tracker.transition(1, "applied", at=NOW)
    assert tracker.get(1).status == "applied"


def test_long_silence_dry_run_only_lists(cfg, tracker):
    mail = world(tracker, warm=True, n=1, days=30)
    llm = LLMClient(default_roles(cfg), transport=ScriptedTransport())
    report = pipeline.run(cfg, tracker, mail, FakeCalendarProvider(), llm, now=NOW, dry_run=True)
    assert tracker.get(1).status == "interested"
    ((app, reason),) = report.rc.went_quiet
    assert app.id == 1 and reason == "no reply in 30 days"


def test_follow_up_window_between_spacing_and_max_age(cfg, tracker):
    mail = world(tracker, warm=True, n=1, days=20)  # 20 < 21: still a follow-up
    assert len(follow_up_candidates(tracker, mail, cfg, NOW)[0]) == 1
    assert make_cfg(follow_up_max_age_days=14).follow_up_max_age_days == 14
