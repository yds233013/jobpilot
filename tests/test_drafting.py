import logging
import re
from datetime import UTC, datetime, timedelta

import pytest

from jobpilot.drafting import create_draft_once, reconcile_query
from jobpilot.errors import AuthExpiredError, DuplicateDraftError, ProviderTimeout
from jobpilot.faults import FaultInjector
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.tracker.repo import Tracker

NOW = datetime(2026, 10, 28, 12, tzinfo=UTC)
ARGS = dict(
    kind="follow_up",
    to="Riley <riley@heynoah.io>",
    subject="Re: Next steps",
    body="Just checking in.",
    thread_id="t1",
    in_reply_to="<m1@x>",
)


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "t.db"


@pytest.fixture
def tracker(db_path):
    t = Tracker.open(db_path)
    yield t
    t.close()


@pytest.fixture
def app_id(tracker):
    return tracker.upsert_application("Noah", "SWE", status="applied", now=NOW).id


def run(tracker, mail, app_id, run_id="run-a", now=NOW):
    return create_draft_once(tracker, mail, application_id=app_id, run_id=run_id, now=now, **ARGS)


def test_creates_once_and_is_idempotent(tracker, app_id):
    mail = FakeMailProvider()
    a = run(tracker, mail, app_id)
    b = run(tracker, mail, app_id, run_id="run-b")
    assert (a.status, b.status) == ("created", "existing")
    assert a.draft_id == b.draft_id
    assert len(mail.list_drafts()) == 1
    rec = tracker.get_draft(app_id, "follow_up", "t1")
    assert rec.gmail_draft_id == a.draft_id and rec.run_id == "run-a"


def test_timeout_after_write_reconciles_without_duplicate(tracker, app_id):
    mail = FakeMailProvider()
    inj = FaultInjector(mail).inject("create_draft", "timeout_after_write", on_calls={1})
    out = run(tracker, inj, app_id)
    assert out.status == "reconciled"
    assert [d.id for d in mail.list_drafts()] == [out.draft_id]
    assert tracker.get_draft(app_id, "follow_up", "t1").gmail_draft_id == out.draft_id
    assert run(tracker, inj, app_id).status == "existing"
    assert len(mail.list_drafts()) == 1


def test_ambiguous_timeout_keeps_reservation_and_same_run_can_retry(tracker, app_id):
    mail = FakeMailProvider()
    inj = FaultInjector(mail).inject("create_draft", "timeout", on_calls={1})
    with pytest.raises(ProviderTimeout):
        run(tracker, inj, app_id)
    pending = tracker.get_draft(app_id, "follow_up", "t1")
    assert pending is not None and pending.pending and pending.run_id == "run-a"
    with pytest.raises(DuplicateDraftError):
        tracker.record_draft("other", app_id, "follow_up", "t1")
    out = run(tracker, inj, app_id)  # same run retries immediately
    assert out.status == "created"
    assert [d.id for d in mail.list_drafts()] == [out.draft_id]


def test_definite_failure_releases_reservation(tracker, app_id):
    mail = FakeMailProvider()
    inj = FaultInjector(mail).inject("create_draft", "auth_expired", on_calls={1})
    with pytest.raises(AuthExpiredError):
        run(tracker, inj, app_id)
    assert tracker.get_draft(app_id, "follow_up", "t1") is None
    assert run(tracker, inj, app_id, run_id="run-b").status == "created"
    assert len(mail.list_drafts()) == 1


def test_does_not_adopt_a_draft_recorded_for_something_else(tracker, app_id):
    mail = FakeMailProvider()
    other = tracker.upsert_application("Acme", "SWE", status="applied", now=NOW).id
    first = create_draft_once(tracker, mail, application_id=other, run_id="x", now=NOW, **ARGS)
    inj = FaultInjector(mail).inject("create_draft", "timeout", on_calls={1})
    with pytest.raises(ProviderTimeout):
        run(tracker, inj, app_id)
    assert tracker.get_draft(app_id, "follow_up", "t1").pending
    assert tracker.get_draft(other, "follow_up", "t1").gmail_draft_id == first.draft_id


# --- overlapping runs ---------------------------------------------------------------


def test_live_reservation_from_another_run_is_left_alone(tracker, app_id):
    mail = FakeMailProvider()
    tracker.reserve_draft(app_id, "follow_up", "t1", run_id="run-a", at=NOW)
    out = run(tracker, mail, app_id, run_id="run-b", now=NOW + timedelta(minutes=9))
    assert out.status == "in_progress" and out.draft_id is None
    assert mail.list_drafts() == []


def test_expired_reservation_is_taken_over_and_reconciled(tracker, app_id):
    mail = FakeMailProvider()
    # run-a reserved, created the draft, then died before confirming.
    tracker.reserve_draft(app_id, "follow_up", "t1", run_id="run-a", at=NOW)
    rec = tracker.get_draft(app_id, "follow_up", "t1")
    orphan = mail.create_draft(
        ARGS["to"], ARGS["subject"], ARGS["body"], thread_id="t1", draft_ref=rec.message_uuid
    )
    # a look-alike without our Message-ID must not be adopted
    mail.create_draft(ARGS["to"], ARGS["subject"], ARGS["body"], thread_id="t1")
    out = run(tracker, mail, app_id, run_id="run-b", now=NOW + timedelta(minutes=11))
    assert out == type(out)("reconciled", orphan)
    assert len(mail.list_drafts()) == 2  # nothing new created
    assert tracker.get_draft(app_id, "follow_up", "t1").run_id == "run-b"


def test_expired_reservation_without_draft_creates_one(tracker, app_id):
    mail = FakeMailProvider()
    tracker.reserve_draft(app_id, "follow_up", "t1", run_id="run-a", at=NOW)
    out = run(tracker, mail, app_id, run_id="run-b", now=NOW + timedelta(minutes=11))
    assert out.status == "created" and len(mail.list_drafts()) == 1


def test_concurrent_runs_on_two_connections_make_one_draft(db_path, tracker, app_id):
    """Run B starts while run A is inside Gmail's create_draft call."""
    other_conn = Tracker.open(db_path)
    seen = {}

    class SlowMail(FakeMailProvider):
        def create_draft(self, *args, **kwargs):
            seen["b"] = run(other_conn, self, app_id, run_id="run-b")
            return super().create_draft(*args, **kwargs)

    mail = SlowMail()
    a = run(tracker, mail, app_id, run_id="run-a")
    assert a.status == "created"
    assert seen["b"].status == "in_progress"
    assert len(mail.list_drafts()) == 1
    assert run(other_conn, mail, app_id, run_id="run-b").status == "existing"
    other_conn.close()


def test_two_runs_racing_to_take_over_only_one_wins(tracker, app_id):
    tracker.reserve_draft(app_id, "follow_up", "t1", run_id="dead", at=NOW)
    stale = tracker.get_draft(app_id, "follow_up", "t1")
    later = NOW + timedelta(minutes=11)
    assert tracker.take_over_reservation(stale, run_id="b", at=later)
    assert not tracker.take_over_reservation(stale, run_id="c", at=later)


# --- reconcile beyond the first page ---------------------------------------------


def _fill(mail, n):
    for i in range(n):
        mail.create_draft(f"user{i}@example.com", f"Unrelated {i}", "x", thread_id=f"other{i}")


def test_drafts_carry_the_reservation_ref_and_gmail_assigns_the_message_id(tracker, app_id):
    mail = FakeMailProvider()
    out = run(tracker, mail, app_id)
    rec = tracker.get_draft(app_id, "follow_up", "t1")
    d = mail.drafts[out.draft_id]
    assert d.draft_ref == rec.message_uuid and re.fullmatch(r"[0-9a-f]{32}", d.draft_ref)
    assert d.rfc822_message_id.endswith("@mail.gmail.com>")  # ours never survives
    other = tracker.upsert_application("Acme", "SWE", status="applied", now=NOW).id
    out2 = create_draft_once(tracker, mail, application_id=other, run_id="x", now=NOW, **ARGS)
    assert mail.drafts[out2.draft_id].draft_ref != d.draft_ref


def test_build_mime_sets_ref_header_and_no_message_id():
    from jobpilot.mail.gmail import build_mime

    mime = build_mime(to="a@x.io", subject="s", body="b", draft_ref="abc123")
    assert mime["X-Correlation-ID"] == "abc123" and mime["Message-ID"] is None
    assert "jobpilot" not in mime.as_string().lower()


class RecordingMail(FakeMailProvider):
    def __init__(self):
        super().__init__()
        self.calls = []

    def list_drafts(self, query=None, max_results=100):
        self.calls.append((query, max_results))
        return super().list_drafts(query=query, max_results=max_results)


def test_timeout_after_write_adopts_the_right_draft_never_a_look_alike(tracker, app_id):
    mail = RecordingMail()
    # Look-alikes: same recipient and subject, but no ref / someone else's ref.
    mail.create_draft(ARGS["to"], ARGS["subject"], "old manual draft", thread_id="t1")
    mail.create_draft(ARGS["to"], ARGS["subject"], "x", thread_id="t1", draft_ref="f" * 32)
    inj = FaultInjector(mail).inject("create_draft", "timeout_after_write", on_calls={1})
    mail.create_draft(ARGS["to"], ARGS["subject"], "newer look-alike", thread_id="t1")
    out = run(tracker, inj, app_id)
    rec = tracker.get_draft(app_id, "follow_up", "t1")
    assert out.status == "reconciled"
    assert mail.drafts[out.draft_id].draft_ref == rec.message_uuid
    assert rec.gmail_draft_id == out.draft_id
    assert len(mail.drafts) == 4  # nothing duplicated
    assert mail.calls[-1] == ('to:riley@heynoah.io subject:"Re: Next steps"', 50)


def test_reconcile_with_only_look_alikes_keeps_reservation(tracker, app_id):
    mail = FakeMailProvider()
    inj = FaultInjector(mail).inject("create_draft", "timeout", on_calls={1})  # never wrote
    mail.create_draft(ARGS["to"], ARGS["subject"], ARGS["body"], thread_id="t1")
    with pytest.raises(ProviderTimeout):
        run(tracker, inj, app_id)
    assert tracker.get_draft(app_id, "follow_up", "t1").pending
    out = run(tracker, inj, app_id)  # retry creates ours; the look-alike is untouched
    assert out.status == "created" and len(mail.drafts) == 2


@pytest.mark.parametrize(
    "subject,expected",
    [
        ("Re: Next steps", 'to:riley@heynoah.io subject:"Re: Next steps"'),
        ('Re: "Senior" role', 'to:riley@heynoah.io subject:"Re: Senior role"'),
        ('a\\"b', 'to:riley@heynoah.io subject:"a b"'),
        ("", "to:riley@heynoah.io"),
    ],
)
def test_reconcile_query_escaping(subject, expected):
    assert reconcile_query("Riley <riley@heynoah.io>, hm@heynoah.io", subject) == expected


def test_quoted_subject_still_reconciles(tracker, app_id):
    mail = FakeMailProvider()
    inj = FaultInjector(mail).inject("create_draft", "timeout_after_write", on_calls={1})
    args = {**ARGS, "subject": 'Re: "Senior" Engineer'}
    out = create_draft_once(tracker, inj, application_id=app_id, run_id="a", now=NOW, **args)
    assert out.status == "reconciled" and len(mail.drafts) == 1


def test_reconcile_is_bounded_to_50_and_logs(tracker, app_id, caplog):
    mail = RecordingMail()
    tracker.reserve_draft(app_id, "follow_up", "t1", run_id="dead", at=NOW)
    rec = tracker.get_draft(app_id, "follow_up", "t1")
    lost = mail.create_draft(
        ARGS["to"], ARGS["subject"], "b", thread_id="t1", draft_ref=rec.message_uuid
    )
    for _ in range(60):  # 60 newer look-alikes push ours past the 50 checked
        mail.create_draft(ARGS["to"], ARGS["subject"], "b", thread_id="t1")
    with caplog.at_level(logging.WARNING, logger="jobpilot.drafting"):
        out = run(tracker, mail, app_id, run_id="b", now=NOW + timedelta(minutes=11))
    assert all(limit == 50 for _, limit in mail.calls)
    assert out.status == "created" and out.draft_id != lost  # documented limit
    assert "older ones were not checked" in caplog.text


def test_custom_headers_are_not_searchable_and_msgid_never_finds_drafts():
    mail = FakeMailProvider()
    did = mail.create_draft("a@x.io", "Hello", "b", draft_ref="deadbeef" * 4)
    assert mail.list_drafts(query="deadbeef" * 4) == []
    msgid = mail.drafts[did].rfc822_message_id
    assert mail.list_drafts(query=f"rfc822msgid:{msgid.strip('<>')}") == []
    assert [d.id for d in mail.list_drafts(query='to:a@x.io subject:"Hello"')] == [did]


def test_deleted_db_does_not_adopt_an_old_draft(tmp_path):
    """DB wiped: row ids restart at 1, but the old draft's ref differs, so it is left alone."""
    mail = FakeMailProvider()
    old = Tracker.open(tmp_path / "old.db")
    a1 = old.upsert_application("Noah", "SWE", status="applied", now=NOW).id
    first = create_draft_once(old, mail, application_id=a1, run_id="r", now=NOW, **ARGS)
    old.close()
    (tmp_path / "old.db").unlink()

    fresh = Tracker.open(tmp_path / "old.db")
    a2 = fresh.upsert_application("Noah", "SWE", status="applied", now=NOW).id
    assert a2 == a1
    fresh.reserve_draft(a2, "follow_up", "t1", run_id="dead", at=NOW)
    assert fresh.get_draft(a2, "follow_up", "t1").id == 1
    out = create_draft_once(
        fresh, mail, application_id=a2, run_id="r2", now=NOW + timedelta(minutes=11), **ARGS
    )
    assert out.status == "created" and out.draft_id != first.draft_id
    assert len(mail.drafts) == 2
    fresh.close()


def test_new_ref_after_release(tracker, app_id):
    mail = FakeMailProvider()
    inj = FaultInjector(mail).inject("create_draft", "auth_expired", on_calls={1})
    rid = tracker.reserve_draft(app_id, "follow_up", "t1", run_id="x", at=NOW)
    first_ref = tracker.get_draft(app_id, "follow_up", "t1").message_uuid
    tracker.release_draft(rid)
    mail.create_draft(ARGS["to"], ARGS["subject"], "b", thread_id="t1", draft_ref=first_ref)
    with pytest.raises(AuthExpiredError):
        run(tracker, inj, app_id)
    out = run(tracker, inj, app_id)
    rec = tracker.get_draft(app_id, "follow_up", "t1")
    assert rec.message_uuid != first_ref
    assert out.status == "created" and len(mail.drafts) == 2


def test_future_dated_reservation_is_stale(tracker, app_id):
    mail = FakeMailProvider()
    tracker.reserve_draft(
        app_id, "follow_up", "t1", run_id="skewed", at=NOW + timedelta(minutes=30)
    )
    assert run(tracker, mail, app_id, run_id="b", now=NOW).status == "created"


def test_legacy_reservation_is_marked_failed_not_duplicated(tracker, app_id, caplog):
    mail = FakeMailProvider()
    rid = tracker.reserve_draft(app_id, "follow_up", "t1", run_id="old", at=NOW)
    tracker.conn.execute("UPDATE drafts SET ref_version = NULL WHERE id = ?", (rid,))  # legacy
    # its draft exists in Gmail but carries no ref we could recognise
    mail.create_draft(ARGS["to"], ARGS["subject"], ARGS["body"], thread_id="t1")
    with caplog.at_level(logging.WARNING, logger="jobpilot.drafting"):
        out = run(tracker, mail, app_id, run_id="new", now=NOW + timedelta(minutes=11))
    assert out.status == "needs_review" and out.draft_id is None
    assert len(mail.drafts) == 1  # nothing duplicated
    rec = tracker.get_draft(app_id, "follow_up", "t1")
    assert rec.failed and not rec.pending
    assert "manual review" in caplog.text
    assert run(tracker, mail, app_id, run_id="later").status == "needs_review"  # stays blocked


def test_new_reservations_record_the_ref_version(tracker, app_id):
    tracker.reserve_draft(app_id, "follow_up", "t1", run_id="x", at=NOW)
    rec = tracker.get_draft(app_id, "follow_up", "t1")
    assert rec.ref_version == 2 and not rec.legacy


def test_v5_marks_existing_reservations_as_legacy(tmp_path):
    from jobpilot.tracker import db

    conn = db.connect(tmp_path / "v4.db")
    db.migrate(conn, db.MIGRATIONS[:4])
    conn.execute(
        "INSERT INTO applications (company, company_key, role, status, created_at,"
        " updated_at) VALUES ('A', 'a', 'SWE', 'applied', ?, ?)",
        (NOW.isoformat(), NOW.isoformat()),
    )
    conn.execute(
        "INSERT INTO drafts (application_id, kind, thread_id, created_at, message_uuid)"
        " VALUES (1, 'k', 't', ?, 'u1')",
        (NOW.isoformat(),),
    )
    t = Tracker(conn)
    assert t.get_draft(1, "k", "t").legacy
    assert db.schema_version(conn) == len(db.MIGRATIONS)


@pytest.mark.parametrize("legacy_header", ["X-Draft-Ref", "X-Entity-Ref-ID"])
def test_legacy_reservation_with_legacy_header_is_reconciled(tmp_path, legacy_header):
    """A v4-era reservation whose Gmail draft carries the uuid in an older header name."""
    from conftest import RecordingHttp  # noqa: F401
    from fake_gmail_service import FakeClock, FakeGmailService

    from jobpilot.mail.gmail import GmailProvider
    from jobpilot.quota import QuotaLimiter

    clock = FakeClock()
    svc = FakeGmailService(clock)
    gmail = GmailProvider(svc, limiter=QuotaLimiter(3000, clock=clock, sleep=clock.sleep))
    t = Tracker.open(tmp_path / "t.db")
    app = t.upsert_application("Noah", "SWE", status="applied", now=NOW).id
    rid = t.reserve_draft(app, "follow_up", "t1", run_id="old", at=NOW)
    t.conn.execute("UPDATE drafts SET ref_version = NULL WHERE id = ?", (rid,))
    ref = t.get_draft(app, "follow_up", "t1").message_uuid
    did = gmail.create_draft(ARGS["to"], ARGS["subject"], "b", thread_id="t1")
    hdrs = svc.draft_store[did]["message"]["payload"]["headers"]
    hdrs.append({"name": legacy_header, "value": ref})  # as an older version wrote it
    out = create_draft_once(
        t, gmail, application_id=app, run_id="new", now=NOW + timedelta(minutes=11), **ARGS
    )
    assert (out.status, out.draft_id) == ("reconciled", did)
    assert len(svc.draft_store) == 1
    t.close()


def test_reset_clears_a_stuck_slot(tracker, app_id, caplog):
    rid = tracker.reserve_draft(app_id, "follow_up", "t1", run_id="x", at=NOW)
    tracker.fail_draft(rid)
    assert [r.id for r in tracker.draft_records(needs_review=True)] == [rid]
    with caplog.at_level(logging.WARNING, logger="jobpilot.tracker.repo"):
        assert tracker.reset_draft(rid)
    assert "resetting draft reservation" in caplog.text
    assert tracker.get_draft(app_id, "follow_up", "t1") is None
    assert run(tracker, FakeMailProvider(), app_id).status == "created"
    confirmed = tracker.get_draft(app_id, "follow_up", "t1")
    assert not tracker.reset_draft(confirmed.id)  # confirmed drafts are never reset
