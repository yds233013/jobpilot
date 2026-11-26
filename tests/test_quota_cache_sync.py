"""Gmail quota limiting, rate-limit retries, the message cache and incremental sync,
all against a fake Gmail service that enforces a per-minute unit budget."""

import logging
import sqlite3
from datetime import UTC, datetime

import pytest
from fake_gmail_service import FakeClock, FakeGmailService, gmail_resource, http_error

from jobpilot.drafting import create_draft_once
from jobpilot.errors import RateLimitError, ServerError
from jobpilot.faults import FaultInjector
from jobpilot.mail.gmail import GmailProvider
from jobpilot.quota import QuotaLimiter, shared_limiter
from jobpilot.retry import RetryPolicy, call_with_retry
from jobpilot.sync import HISTORY_KEY, sync_mailbox
from jobpilot.tracker.cache import SqliteMessageCache
from jobpilot.tracker.repo import Tracker

NOW = datetime(2026, 10, 28, 12, tzinfo=UTC)


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def tracker(tmp_path):
    t = Tracker.open(tmp_path / "t.db")
    yield t
    t.close()


def provider(svc, clock, *, units=3000, cache=None, policy=RetryPolicy()):
    limiter = QuotaLimiter(units, clock=clock, sleep=clock.sleep)
    return GmailProvider(
        svc,
        user_email="me@example.com",
        limiter=limiter,
        cache=cache,
        sleep=clock.sleep,
        policy=policy,
    )


# --- (a) token bucket ---------------------------------------------------------------


def test_limiter_sliding_window(clock):
    lim = QuotaLimiter(100, clock=clock, sleep=clock.sleep)
    assert lim.acquire(60) == 0
    clock.t += 30
    assert lim.acquire(40) == 0  # 100 used in the window
    waited = lim.acquire(10)  # must wait until the first 60 ages out (t0 + 60)
    assert waited == pytest.approx(30)
    assert lim.total_units == 110
    with pytest.raises(ValueError):
        lim.acquire(101)


def test_shared_limiter_is_per_user_and_process_wide():
    a = shared_limiter("Me@Example.com", 3000)
    assert shared_limiter("me@example.com") is a
    assert shared_limiter("other@example.com") is not a
    assert a.units_per_minute == 3000


def test_costs_are_charged_in_gmail_units(clock):
    svc = FakeGmailService(clock, n_messages=100)
    gmail = provider(svc, clock)
    found = gmail.search("in:inbox", max_results=100)
    assert len(found) == 100 and not found[0].is_full
    assert svc.calls["users.messages.list"] == 1 and svc.calls["users.messages.get"] == 100
    assert gmail._limiter.total_units == svc.units_spent == 5 + 100 * 5


def test_client_limiter_keeps_us_under_gmails_budget(clock):
    """Gmail allows 300 units/min here; a 300-unit client budget means zero 403s."""
    svc = FakeGmailService(clock, n_messages=100, units_per_minute=300)
    gmail = provider(svc, clock, units=300)
    assert len(gmail.search("x", max_results=100)) == 100
    assert svc.rejected == 0
    assert gmail._limiter.total_wait >= 60  # it paused instead of hammering
    assert clock.t - 1000 < 3 * 60


# --- (b) rate-limit retries ----------------------------------------------------------


def test_403_rate_limit_backs_off_and_halves_the_budget(clock, caplog):
    """Our budget (1000) is above Gmail's (600): the first 403 waits ~10s and halves
    our budget to 500, after which the limiter keeps us under Gmail's limit."""
    svc = FakeGmailService(clock, n_messages=200, units_per_minute=600)
    gmail = provider(svc, clock, units=1000)
    with caplog.at_level(logging.INFO):
        found = gmail.search("x", max_results=200)
    assert len(found) == 200 and svc.rejected == 1
    assert 8 <= max(clock.sleeps[:3] or [0]) <= 12 or any(8 <= s <= 12 for s in clock.sleeps)
    assert gmail._limiter.units_per_minute == 500
    assert "Gmail rate limit" in caplog.text and "budget used" in caplog.text
    assert "quota budget 1000 -> 500" in caplog.text


def test_without_adaptation_backoff_is_10_20_40(clock):
    """With a limiter that cannot shrink (floor = max), only the backoff schedule helps."""
    svc = FakeGmailService(clock, n_messages=200, units_per_minute=600)
    limiter = QuotaLimiter(1000, clock=clock, sleep=clock.sleep, floor=1000)
    gmail = GmailProvider(svc, limiter=limiter, sleep=clock.sleep)
    assert len(gmail.search("x", max_results=200)) == 200
    waits = [s for s in clock.sleeps if s >= 5]
    assert 8 <= waits[0] <= 12 and 16 <= waits[1] <= 24


def test_adaptive_budget_halves_floors_and_recovers(clock, caplog):
    lim = QuotaLimiter(3000, clock=clock, sleep=clock.sleep)
    for expected in (1500, 750, 375, 250, 250):
        lim.penalize()
        assert lim.units_per_minute == expected
    clock.t += 299
    lim.acquire(1)
    assert lim.units_per_minute == 250  # not 5 clean minutes yet
    clock.t += 1
    with caplog.at_level(logging.INFO, logger="jobpilot.quota"):
        lim.acquire(1)
    assert lim.units_per_minute == 275 and "275 units/min" in caplog.text
    for _ in range(60):  # keeps growing 10% per clean 5 minutes, capped at the max
        clock.t += 300
        lim.acquire(1)
    assert lim.units_per_minute == 3000
    lim.penalize()
    clock.t += 100
    lim.acquire(1)
    assert lim.units_per_minute == 1500  # a new 403 restarts the clean-period clock


def test_retry_after_is_honoured(clock):
    calls = []

    def fn():
        calls.append(clock())
        if len(calls) == 1:
            raise http_error(429, retry_after=7)
        return "ok"

    assert call_with_retry(fn, sleep=clock.sleep) == "ok"
    assert len(clock.sleeps) == 1 and 7.0 <= clock.sleeps[0] <= 7.0 * 1.2  # jittered up only


def test_rate_limit_gives_up_within_about_three_minutes(clock, caplog):
    def always():
        raise http_error(403, "userRateLimitExceeded")

    with caplog.at_level(logging.ERROR, logger="jobpilot.retry"), pytest.raises(RateLimitError):
        call_with_retry(always, sleep=clock.sleep)
    assert len(clock.sleeps) == 4
    assert 104 <= sum(clock.sleeps) <= 180  # 10+20+40+60 = 130 +/- 20%
    assert "giving up" in caplog.text


def test_retry_after_larger_than_budget_gives_up(clock):
    with pytest.raises(RateLimitError):
        call_with_retry(
            lambda: (_ for _ in ()).throw(http_error(429, retry_after=600)), sleep=clock.sleep
        )
    assert clock.sleeps == []


def test_server_errors_keep_the_short_schedule(clock):
    attempts = []

    def flaky():
        attempts.append(1)
        raise http_error(503)

    with pytest.raises(ServerError):
        call_with_retry(flaky, sleep=clock.sleep)
    assert len(attempts) == 4 and sum(clock.sleeps) < 10


# --- (c)+(d) metadata search, lazy full fetch, cache ---------------------------------


def test_rerun_never_refetches(clock, tracker):
    svc = FakeGmailService(clock, n_messages=100)
    gmail = provider(svc, clock, cache=SqliteMessageCache(tracker.conn))
    first = gmail.search("x", max_results=100)
    assert svc.calls["users.messages.get"] == 100
    second = gmail.search("x", max_results=100)
    assert svc.calls["users.messages.get"] == 100  # zero new gets
    assert [m.id for m in first] == [m.id for m in second]
    assert svc.calls["users.messages.list"] == 2


def test_get_message_is_a_lazy_full_fetch_and_cached(clock, tracker):
    svc = FakeGmailService(clock, n_messages=3)
    cache = SqliteMessageCache(tracker.conn)
    gmail = provider(svc, clock, cache=cache)
    meta = gmail.search("x", max_results=1)[0]
    assert not meta.is_full and meta.body_text == "" and meta.subject
    full = gmail.get_message(meta.id)
    assert full.is_full and full.body_text.startswith("Body of message")
    gets = svc.calls["users.messages.get"]
    assert gmail.get_message(meta.id).body_text == full.body_text
    assert svc.calls["users.messages.get"] == gets  # served from cache
    gmail.search("x", max_results=1)  # a later metadata fetch never downgrades
    assert cache.get(meta.id)[0] == "full"


def test_cache_table_columns(clock, tracker):
    svc = FakeGmailService(clock, n_messages=1)
    provider(svc, clock, cache=SqliteMessageCache(tracker.conn)).search("x", 1)
    row = tracker.conn.execute("SELECT * FROM message_cache").fetchone()
    assert row["message_id"] == "m0" and row["history_id"] and row["internal_date"]
    assert row["format"] == "metadata" and row["fetched_at"]


# --- (e) incremental sync -------------------------------------------------------------


def test_first_sync_is_bounded_full_then_incremental(clock, tracker):
    svc = FakeGmailService(clock, n_messages=5)
    cache = SqliteMessageCache(tracker.conn)
    gmail = provider(svc, clock, cache=cache)
    first = sync_mailbox(gmail, tracker, full_sync_days=14, max_full_results=50)
    assert first.full and len(first.added) == 5 and first.history_id == "5000"
    assert tracker.get_state(HISTORY_KEY) == "5000"

    gmail.search("x", 5)  # cache everything
    svc.msgs["m9"] = gmail_resource(9, history_id=5003)
    svc.hist = [
        {"id": "5001", "messagesAdded": [{"message": {"id": "m9"}}]},
        {"id": "5002", "labelsAdded": [{"message": {"id": "m1"}, "labelIds": ["STARRED"]}]},
        {
            "id": "5003",
            "labelsRemoved": [{"message": {"id": "m1"}, "labelIds": ["INBOX"]}],
            "messagesDeleted": [{"message": {"id": "m2"}}],
        },
    ]
    svc.history_id = 5003
    second = sync_mailbox(gmail, tracker)
    assert not second.full and second.added == ["m9"] and second.deleted == ["m2"]
    assert second.label_changes == 2 and tracker.get_state(HISTORY_KEY) == "5003"
    assert svc.calls["users.history.list"] == 2  # paginated
    assert cache.get("m1")[1]["labelIds"] == ["STARRED"]
    assert cache.get("m2") is None


def test_too_old_history_id_falls_back_to_bounded_full_sync(clock, tracker, caplog):
    svc = FakeGmailService(clock, n_messages=8, oldest_history_id=4500)
    gmail = provider(svc, clock)
    tracker.set_state(HISTORY_KEY, "100")  # far too old: Gmail answers 404
    with caplog.at_level(logging.WARNING, logger="jobpilot.mail.gmail"):
        result = sync_mailbox(gmail, tracker, full_sync_days=7, max_full_results=5)
    assert result.full and len(result.added) == 5  # bounded
    assert tracker.get_state(HISTORY_KEY) == "5000"
    assert "too old" in caplog.text


def test_failed_sync_does_not_advance_history_id(clock, tracker):
    svc = FakeGmailService(clock, n_messages=1)
    tracker.set_state(HISTORY_KEY, "4900")
    gmail = provider(svc, clock, policy=RetryPolicy(rate_limit_delays=()))
    svc.units_per_minute = 1  # everything is rejected
    with pytest.raises(RateLimitError):
        sync_mailbox(gmail, tracker)
    assert tracker.get_state(HISTORY_KEY) == "4900"


# --- drafts on the real-Gmail-like service --------------------------------------------


def test_reconcile_on_gmail_like_service(clock, tracker):
    svc = FakeGmailService(clock)
    gmail = provider(svc, clock)
    app = tracker.upsert_application("Acme", "SWE", status="applied", now=NOW).id
    args = dict(
        to="Riley <riley@acme.example>", subject='Re: "Next" steps', body="hi", thread_id="t1"
    )
    gmail.create_draft(args["to"], args["subject"], "look-alike", thread_id="t1")
    inj = FaultInjector(gmail).inject("create_draft", "timeout_after_write", on_calls={1})
    out = create_draft_once(
        tracker, inj, application_id=app, kind="follow_up", run_id="a", now=NOW, **args
    )
    rec = tracker.get_draft(app, "follow_up", "t1")
    assert out.status == "reconciled" and len(svc.draft_store) == 2
    stored = svc.draft_store[out.draft_id]["message"]["payload"]["headers"]
    hdr = {h["name"]: h["value"] for h in stored}
    assert hdr["X-Correlation-ID"] == rec.message_uuid
    assert "X-Draft-Ref" not in hdr and "X-Entity-Ref-ID" not in hdr
    assert hdr["Message-ID"].endswith("@mail.gmail.com>")
    assert gmail.list_drafts(query=rec.message_uuid) == []  # custom header not searchable


# --- round 5: durable queue, crash safety, filtering, truncation, hygiene ----------

from jobpilot.sync import process_pending  # noqa: E402


class Crash(BaseException):
    """Simulates the process dying mid-run (not an ordinary Exception)."""


def test_crash_mid_processing_loses_nothing(clock, tracker):
    svc = FakeGmailService(clock, n_messages=5)
    gmail = provider(svc, clock)
    sync_mailbox(gmail, tracker)
    assert len(tracker.pending_message_ids()) == 5 and tracker.get_state(HISTORY_KEY)
    seen = []

    def work(claim):
        if len(seen) == 2:
            raise Crash
        seen.append(claim.message_id)

    with pytest.raises(Crash):
        process_pending(tracker, work)
    assert len(tracker.pending_message_ids()) == 3  # 2 done, 3 still queued

    # next run: nothing new in Gmail, yet the 3 unprocessed messages are delivered
    second = sync_mailbox(gmail, tracker)
    assert second.added == []
    report = process_pending(tracker, lambda c: seen.append(c.message_id))
    assert len(report.processed) == 3 and tracker.pending_message_ids() == []
    assert sorted(seen) == sorted(svc.msgs)  # every message exactly once


def test_failing_message_stays_queued_others_proceed(clock, tracker):
    svc = FakeGmailService(clock, n_messages=3)
    sync_mailbox(provider(svc, clock), tracker)
    bad = tracker.pending_message_ids()[1]

    def work(claim):
        if claim.message_id == bad:
            raise ValueError("classifier failed")

    report = process_pending(tracker, work)
    assert report.failed == [bad] and len(report.processed) == 2
    assert tracker.pending_message_ids() == [bad]
    assert process_pending(tracker, lambda c: None).processed == [bad]


def test_queue_and_history_id_commit_together(clock, tracker, monkeypatch):
    svc = FakeGmailService(clock, n_messages=3)
    gmail = provider(svc, clock)
    tracker.set_state(HISTORY_KEY, "4900")

    def boom(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")

    original = tracker.set_state
    monkeypatch.setattr(tracker, "set_state", boom)
    with pytest.raises(sqlite3.OperationalError):
        sync_mailbox(gmail, tracker)
    monkeypatch.setattr(tracker, "set_state", original)
    assert tracker.pending_message_ids() == []  # rolled back together
    assert tracker.get_state(HISTORY_KEY) == "4900"


def test_history_drops_spam_trash_drafts_and_sent(clock, tracker):
    svc = FakeGmailService(clock, n_messages=1)
    gmail = provider(svc, clock)
    tracker.set_state(HISTORY_KEY, "4999")
    svc.hist = [
        {
            "id": "5001",
            "messagesAdded": [
                {"message": {"id": "inbox1", "labelIds": ["INBOX", "UNREAD"]}},
                {"message": {"id": "spam1", "labelIds": ["SPAM"]}},
                {"message": {"id": "trash1", "labelIds": ["TRASH"]}},
                {"message": {"id": "draft1", "labelIds": ["DRAFT"]}},  # e.g. our own draft
                {"message": {"id": "sent1", "labelIds": ["SENT"]}},
                {"message": {"id": "chat1", "labelIds": ["CHAT"]}},
            ],
        }
    ]
    result = sync_mailbox(gmail, tracker)
    assert result.added == ["inbox1"] and result.skipped == 5
    assert tracker.pending_message_ids() == ["inbox1"]


def test_moved_to_spam_or_deleted_is_unqueued(clock, tracker):
    svc = FakeGmailService(clock, n_messages=1)
    gmail = provider(svc, clock)
    tracker.commit_sync(HISTORY_KEY, "4999", ["a", "b", "c"])
    svc.hist = [
        {
            "id": "5001",
            "labelsAdded": [{"message": {"id": "a"}, "labelIds": ["SPAM"]}],
            "messagesDeleted": [{"message": {"id": "b"}}],
        }
    ]
    sync_mailbox(gmail, tracker)
    assert tracker.pending_message_ids() == ["c"]


def test_own_drafts_never_show_up_as_new_mail(clock, tracker):
    svc = FakeGmailService(clock)
    gmail = provider(svc, clock)
    tracker.set_state(HISTORY_KEY, "4999")
    did = gmail.create_draft("a@x.io", "Hello", "b")
    svc.hist = [
        {
            "id": "5001",
            "messagesAdded": [
                {"message": {"id": svc.draft_store[did]["message"]["id"], "labelIds": ["DRAFT"]}}
            ],
        }
    ]
    assert sync_mailbox(gmail, tracker).added == []


def test_full_sync_pages_until_done_and_excludes_non_inbox(clock, tracker):
    svc = FakeGmailService(clock, n_messages=1200)
    result = sync_mailbox(provider(svc, clock), tracker, max_full_results=2000)
    assert result.full and len(result.added) == 1200 and not result.truncated
    assert svc.calls["users.messages.list"] == 3  # 500 + 500 + 200
    q = svc.queries[0]
    assert "newer_than:30d" in q and "-in:sent" in q and "-in:drafts" in q


def test_full_sync_truncation_is_flagged_and_logged(clock, tracker, caplog):
    svc = FakeGmailService(clock, n_messages=120)
    with caplog.at_level(logging.WARNING):
        result = sync_mailbox(provider(svc, clock), tracker, max_full_results=50)
    assert result.truncated and len(result.added) == 50
    assert len(tracker.pending_message_ids()) == 50
    assert "will be backfilled" in caplog.text


def test_cache_prune_and_metadata_never_stores_bodies(clock, tracker):
    cache = SqliteMessageCache(tracker.conn)
    res = gmail_resource(1, history_id=1)
    cache.put("m1", res, "metadata")
    assert "body" not in cache.get("m1")[1]["payload"]
    cache.put("m2", res, "full")
    assert cache.get("m2")[1]["payload"]["body"]["data"]
    tracker.conn.execute(
        "UPDATE message_cache SET fetched_at = '2020-01-01T00:00:00+00:00' WHERE message_id = 'm1'"
    )
    assert cache.prune(90) == 1 and cache.get("m1") is None and cache.get("m2")


def test_sync_prunes_the_cache(clock, tracker):
    cache = SqliteMessageCache(tracker.conn)
    cache.put("old", gmail_resource(1, history_id=1), "full")
    tracker.conn.execute("UPDATE message_cache SET fetched_at = '2020-01-01T00:00:00+00:00'")
    svc = FakeGmailService(clock, n_messages=1)
    sync_mailbox(provider(svc, clock, cache=cache), tracker, cache=cache, max_cache_age_days=90)
    assert cache.get("old") is None


def test_owned_cache_connection_is_closed(tmp_path):
    cache = SqliteMessageCache.open(tmp_path / "c.db")
    with cache:
        cache.put("m", gmail_resource(1, history_id=1), "metadata")
    with pytest.raises(sqlite3.ProgrammingError):
        cache.conn.execute("SELECT 1")
    shared = Tracker.open(tmp_path / "s.db")
    SqliteMessageCache(shared.conn).close()  # does not own it: still usable
    shared.conn.execute("SELECT 1")
    shared.close()


def test_provider_close_closes_its_cache(clock, tmp_path):
    cache = SqliteMessageCache.open(tmp_path / "c.db")
    gmail = provider(FakeGmailService(clock), clock, cache=cache)
    gmail.close()
    with pytest.raises(sqlite3.ProgrammingError):
        cache.conn.execute("SELECT 1")


# --- round 6: spam rescue, poison messages, backfill, quota recovery --------------


def test_spam_rescue_queues_once(clock, tracker):
    svc = FakeGmailService(clock, n_messages=1)
    gmail = provider(svc, clock)
    tracker.set_state(HISTORY_KEY, "4999")
    svc.hist = [{"id": "5001", "messagesAdded": [{"message": {"id": "s1", "labelIds": ["SPAM"]}}]}]
    assert sync_mailbox(gmail, tracker).added == []  # arrives in spam: not queued
    svc.history_id = 5003
    svc.hist = [
        {
            "id": "5002",
            "labelsRemoved": [
                {"message": {"id": "s1", "labelIds": ["UNREAD"]}, "labelIds": ["SPAM"]}
            ],
        },
        {
            "id": "5003",
            "labelsAdded": [
                {"message": {"id": "s1", "labelIds": ["INBOX", "UNREAD"]}, "labelIds": ["INBOX"]}
            ],
        },
    ]
    result = sync_mailbox(gmail, tracker)
    assert result.rescued == ["s1"] and result.added == ["s1"]
    assert tracker.pending_message_ids() == ["s1"]
    svc.history_id = 5004  # a later sync must not queue it again
    svc.hist = []
    sync_mailbox(gmail, tracker)
    assert tracker.pending_message_ids() == ["s1"]


@pytest.mark.parametrize(
    "labels,queued",
    [
        (["INBOX"], True),  # restored from trash to the inbox
        (["CATEGORY_UPDATES"], False),  # restored but archived: not inbox
        (["INBOX", "TRASH"], False),
    ],
)
def test_trash_restore_needs_inbox(clock, tracker, labels, queued):
    svc = FakeGmailService(clock, n_messages=1)
    tracker.set_state(HISTORY_KEY, "4999")
    svc.hist = [
        {
            "id": "5001",
            "labelsRemoved": [{"message": {"id": "t1", "labelIds": labels}, "labelIds": ["TRASH"]}],
        }
    ]
    sync_mailbox(provider(svc, clock), tracker)
    assert (tracker.pending_message_ids() == ["t1"]) is queued


def test_poison_message_becomes_dead_letter_after_5_failures(clock, tracker):
    tracker.commit_sync(HISTORY_KEY, "1", ["bad", "good"])

    def work(claim):
        if claim.message_id == "bad":
            raise ValueError("parser exploded")

    for attempt in range(1, 5):
        report = process_pending(tracker, work)
        assert report.failed == ["bad"], attempt
    report = process_pending(tracker, work)
    assert report.dead == ["bad"] and tracker.pending_message_ids() == []
    [row] = tracker.dead_letters()
    assert (row["message_id"], row["attempts"]) == ("bad", 5)
    assert "parser exploded" in row["last_error"]
    assert process_pending(tracker, work).dead == []  # skipped from now on
    assert tracker.retry_dead("bad") and tracker.pending_message_ids() == ["bad"]
    assert not tracker.retry_dead("good")


def test_not_found_is_dead_immediately(clock, tracker):
    from jobpilot.errors import NotFoundError

    tracker.commit_sync(HISTORY_KEY, "1", ["gone"])

    def work(claim):
        raise NotFoundError("404 message deleted", status=404)

    assert process_pending(tracker, work).dead == ["gone"]
    assert tracker.dead_letters()[0]["attempts"] == 1


def test_backfill_2500_with_bound_2000_queues_everything_exactly_once(clock, tracker):
    svc = FakeGmailService(clock, n_messages=2500)
    gmail = provider(svc, clock)
    first = sync_mailbox(gmail, tracker, max_full_results=2000)
    assert first.truncated and len(tracker.pending_message_ids()) == 2000
    assert tracker.get_state("gmail.backfill")
    processed = []
    process_pending(tracker, lambda c: processed.append(c.message_id))
    second = sync_mailbox(gmail, tracker, max_full_results=2000)  # history + backfill
    assert not second.full and tracker.get_state("gmail.backfill") is None
    process_pending(tracker, lambda c: processed.append(c.message_id))
    assert len(processed) == 2500 and set(processed) == set(svc.msgs)  # exactly once
    sync_mailbox(gmail, tracker, max_full_results=2000)
    assert tracker.pending_message_ids() == []


def test_backfill_restart_never_requeues_processed_mail(clock, tracker):
    svc = FakeGmailService(clock, n_messages=30)
    gmail = provider(svc, clock)
    sync_mailbox(gmail, tracker, max_full_results=10)
    process_pending(tracker, lambda c: None)
    tracker.set_state("gmail.backfill", '{"query": "x", "token": null}')  # restart window
    sync_mailbox(gmail, tracker, max_full_results=100)
    assert len(tracker.pending_message_ids()) == 20  # the first 10 are not queued again


def test_expired_backfill_token_restarts_window(clock, tracker, monkeypatch):
    from jobpilot.errors import ClientError

    svc = FakeGmailService(clock, n_messages=30)
    gmail = provider(svc, clock)
    sync_mailbox(gmail, tracker, max_full_results=10)
    real = gmail.backfill
    calls = []

    def flaky(query, token, n):
        calls.append(token)
        if token:
            raise ClientError("400 invalid pageToken", status=400)
        return real(query, token, n)

    monkeypatch.setattr(gmail, "backfill", flaky)
    sync_mailbox(gmail, tracker, max_full_results=100)
    assert calls[0] and calls[1] is None
    assert len(tracker.pending_message_ids()) == 30


def test_quota_recovery_uses_elapsed_clean_time(clock):
    lim = QuotaLimiter(3000, clock=clock, sleep=clock.sleep)
    for _ in range(4):
        lim.penalize()
    assert lim.units_per_minute == 250
    clock.t += 25 * 60  # 25 idle minutes, no calls in between
    lim.acquire(1)  # one call computes all five steps at once
    assert lim.units_per_minute == int(int(int(int(int(250 * 1.1) * 1.1) * 1.1) * 1.1) * 1.1)
    clock.t += 3 * 3600
    lim.acquire(1)
    assert lim.units_per_minute == 3000
