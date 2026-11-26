import sqlite3
import stat
from datetime import UTC, datetime, timedelta

import pytest

from jobpilot.errors import DuplicateDraftError, IllegalTransitionError, LeaseLostError
from jobpilot.tracker import db
from jobpilot.tracker.repo import TRANSITIONS, Status, Tracker

NOW = datetime(2026, 10, 28, 12, tzinfo=UTC)


@pytest.fixture
def tracker(tmp_path):
    t = Tracker.open(tmp_path / "jobpilot.db")
    yield t
    t.close()


# --- connection & migrations ---------------------------------------------------------


def test_db_file_mode_wal_and_foreign_keys(tmp_path, tracker):
    path = tmp_path / "jobpilot.db"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert tracker.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert tracker.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        tracker.record_event(999, "x", occurred_at=NOW)


def test_migrations_are_versioned_and_idempotent(tmp_path):
    conn = db.connect(tmp_path / "m.db")
    assert db.migrate(conn) == len(db.MIGRATIONS)
    assert db.migrate(conn) == len(db.MIGRATIONS)  # re-run is a no-op
    assert conn.execute("SELECT count(*) FROM schema_version").fetchone()[0] == len(db.MIGRATIONS)


def test_v1_database_upgrades_to_v2_keeping_data(tmp_path):
    conn = db.connect(tmp_path / "old.db")
    db.migrate(conn, db.MIGRATIONS[:1])  # a database created by the first release
    conn.execute(
        "INSERT INTO applications (company, company_key, role, status, created_at, updated_at)"
        " VALUES ('Acme', 'acme', 'SWE', 'applied', ?, ?)",
        (NOW.isoformat(), NOW.isoformat()),
    )
    conn.execute(
        "INSERT INTO processed_messages (message_id, processed_at) VALUES ('m1', ?)",
        (NOW.isoformat(),),
    )
    t = Tracker(conn)  # opening runs pending migrations
    assert db.schema_version(conn) == len(db.MIGRATIONS)
    assert t.is_processed("m1")  # pre-existing rows default to status 'done'
    assert "run_id" in [r[1] for r in conn.execute("PRAGMA table_info(drafts)")]
    assert t.list_applications()[0].company == "Acme"


def test_migration_upgrades_old_db_and_failed_migration_rolls_back(tmp_path):
    conn = db.connect(tmp_path / "m.db")
    db.migrate(conn)
    v2 = "ALTER TABLE applications ADD COLUMN salary TEXT;"
    n = len(db.MIGRATIONS)
    assert db.migrate(conn, (*db.MIGRATIONS, v2)) == n + 1
    assert "salary" in [r[1] for r in conn.execute("PRAGMA table_info(applications)")]

    broken = "CREATE TABLE half_done (x INT); THIS IS NOT SQL;"
    with pytest.raises(sqlite3.Error):
        db.migrate(conn, (*db.MIGRATIONS, v2, broken))
    assert db.schema_version(conn) == n + 1
    assert conn.execute("SELECT name FROM sqlite_master WHERE name='half_done'").fetchone() is None
    assert not conn.in_transaction


def test_refuses_db_from_newer_version(tmp_path):
    conn = db.connect(tmp_path / "m.db")
    db.migrate(conn, (*db.MIGRATIONS, "SELECT 1;"))
    with pytest.raises(RuntimeError, match="newer"):
        db.migrate(conn)


# --- applications --------------------------------------------------------------------


def test_upsert_dedupes_messy_company_names(tracker):
    a = tracker.upsert_application("Noah Inc.", "Software Engineer", now=NOW)
    b = tracker.upsert_application("HeyNoah", "software engineer", source="referral", now=NOW)
    c = tracker.upsert_application("heynoah.io", "Software Engineer ", notes="hi", now=NOW)
    assert a.id == b.id == c.id
    assert c.source == "referral" and c.notes == "hi"
    assert c.company == "Noah Inc."  # first spelling kept
    assert len(tracker.list_applications()) == 1
    other_role = tracker.upsert_application("Noah", "Data Scientist", now=NOW)
    assert other_role.id != a.id


def test_unique_index_enforced_at_db_level(tracker):
    tracker.upsert_application("Acme", "SWE", now=NOW)
    with pytest.raises(sqlite3.IntegrityError):
        tracker.conn.execute(
            "INSERT INTO applications (company, company_key, role, status, created_at, updated_at)"
            " VALUES ('ACME', 'acmex', 'swe', 'applied', 'x', 'x')"
        )


def test_upsert_applied_sets_applied_at_and_rejects_unknown_fields(tracker):
    a = tracker.upsert_application("Acme", "SWE", status="applied", now=NOW)
    assert a.status is Status.APPLIED and a.applied_at == NOW
    with pytest.raises(TypeError):
        tracker.upsert_application("Acme", "SWE", salary="1M")
    with pytest.raises(ValueError):
        tracker.upsert_application(" ", "SWE")
    with pytest.raises(ValueError):
        tracker.upsert_application("Acme", "SWE", next_action_due=datetime(2026, 1, 1))


@pytest.mark.parametrize("field", ["applied_at", "last_contact_at", "next_action_due"])
@pytest.mark.parametrize(
    "bad,exc", [(datetime(2026, 1, 1), ValueError), ("2026-01-01T00:00:00+00:00", TypeError)]
)
def test_datetime_fields_reject_naive_and_strings(tracker, field, bad, exc):
    with pytest.raises(exc):
        tracker.upsert_application("Acme", "SWE", now=NOW, **{field: bad})
    tracker.upsert_application("Acme", "SWE", now=NOW)
    with pytest.raises(exc):  # the update path validates too
        tracker.upsert_application("Acme", "SWE", now=NOW, **{field: bad})


def test_other_timestamp_params_reject_naive_and_strings(tracker):
    a = tracker.upsert_application("Acme", "SWE", now=NOW)
    with pytest.raises(ValueError):
        tracker.upsert_application("Acme", "SWE", now=datetime(2026, 1, 1))
    with pytest.raises(TypeError):
        tracker.record_event(a.id, "email", occurred_at="2026-01-01")
    with pytest.raises(ValueError):
        tracker.transition(a.id, "applied", at=datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        tracker.due_follow_ups(datetime(2026, 1, 1))


def test_timestamps_stored_as_utc_iso(tracker):
    from zoneinfo import ZoneInfo

    la = datetime(2026, 10, 28, 9, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
    a = tracker.upsert_application("Acme", "SWE", status="applied", applied_at=la, now=la)
    raw = tracker.conn.execute("SELECT applied_at, created_at FROM applications").fetchone()
    assert tuple(raw) == ("2026-10-28T16:00:00+00:00", "2026-10-28T16:00:00+00:00")
    assert a.applied_at == la


def test_upsert_is_atomic_on_illegal_transition(tracker):
    a = tracker.upsert_application("Acme", "SWE", status="offer", notes="orig", now=NOW)
    with pytest.raises(IllegalTransitionError):
        tracker.upsert_application("Acme", "SWE", status="applied", notes="CHANGED", now=NOW)
    after = tracker.get(a.id)
    assert after.notes == "orig" and after.status == "offer"
    assert after.updated_at == a.updated_at
    assert not tracker.conn.in_transaction


def test_upsert_survives_insert_race(tracker, monkeypatch):
    """Another writer inserted the same application between our lookup and insert."""
    first = tracker.upsert_application("Acme", "SWE", now=NOW)
    monkeypatch.setattr(tracker, "find_application", lambda company, role: None)
    again = tracker.upsert_application("ACME", "swe", notes="from run 2", now=NOW)
    assert again.id == first.id and again.notes == "from run 2"
    assert len(tracker.list_applications()) == 1


# --- state machine -------------------------------------------------------------------


def test_happy_path_and_events(tracker):
    a = tracker.upsert_application("Acme", "SWE", now=NOW)
    assert a.status is Status.INTERESTED
    for s in ("applied", "assessment", "interviewing", "offer"):
        a = tracker.transition(a.id, s, at=NOW, message_id=f"msg-{s}")
    assert a.status is Status.OFFER and a.applied_at == NOW
    assert a.last_contact_at == NOW
    types = [e["event_type"] for e in tracker.events(a.id)]
    assert types == ["status:applied", "status:assessment", "status:interviewing", "status:offer"]


@pytest.mark.parametrize("start", ["interested", "applied", "assessment", "interviewing", "offer"])
@pytest.mark.parametrize("end", ["rejected", "withdrawn", "ghosted"])
def test_exit_states_reachable_from_every_active_state(tracker, start, end):
    a = tracker.upsert_application("Acme", "SWE", now=NOW)
    path = ["interested", "applied", "assessment", "interviewing", "offer"]
    for s in path[1 : path.index(start) + 1]:
        tracker.transition(a.id, s, at=NOW)
    assert tracker.transition(a.id, end, at=NOW).status == end


@pytest.mark.parametrize(
    "old,new",
    [
        ("interested", "interviewing"),
        ("interested", "offer"),
        ("applied", "offer"),
        ("offer", "applied"),
        ("interviewing", "applied"),
        ("rejected", "applied"),
        ("withdrawn", "interviewing"),
        ("rejected", "ghosted"),
    ],
)
def test_illegal_transitions_raise(tracker, old, new):
    a = tracker.upsert_application("Acme", "SWE", now=NOW)
    tracker.conn.execute("UPDATE applications SET status = ? WHERE id = ?", (old, a.id))
    with pytest.raises(IllegalTransitionError):
        tracker.transition(a.id, new, at=NOW)
    assert tracker.get(a.id).status == old
    assert tracker.events(a.id) == []  # the failed transition left no trace


def test_ghosted_can_be_revived_and_same_status_is_noop(tracker):
    a = tracker.upsert_application("Acme", "SWE", status="applied", now=NOW)
    tracker.transition(a.id, "ghosted", at=NOW)
    assert tracker.transition(a.id, "interviewing", at=NOW).status == "interviewing"
    tracker.transition(a.id, "interviewing", at=NOW)
    assert len(tracker.events(a.id)) == 2
    assert TRANSITIONS[Status.REJECTED] == TRANSITIONS[Status.WITHDRAWN] == frozenset()


def test_upsert_with_status_goes_through_state_machine(tracker):
    # A new row may start in any status (e.g. importing an existing offer)...
    tracker.upsert_application("Acme", "SWE", status="offer", now=NOW)
    with pytest.raises(IllegalTransitionError):
        tracker.upsert_application("Acme", "SWE", status="applied", now=NOW)


def test_terminal_states_need_explicit_reopen(tracker):
    a = tracker.upsert_application("Acme", "SWE", status="applied", now=NOW)
    tracker.transition(a.id, "interviewing", at=NOW)
    tracker.transition(a.id, "rejected", at=NOW)
    with pytest.raises(IllegalTransitionError, match="reopen"):
        tracker.transition(a.id, "interviewing", at=NOW)
    with pytest.raises(ValueError):
        tracker.reopen(a.id, "  ")
    later = NOW + timedelta(days=1)
    back = tracker.reopen(a.id, "Recruiter reached out about a new team", at=later)
    assert back.status == "interviewing"  # last active status before closing
    ev = tracker.events(a.id)[-1]
    assert ev["event_type"] == "reopened"
    assert "rejected -> interviewing" in ev["summary"] and "new team" in ev["summary"]
    with pytest.raises(IllegalTransitionError):
        tracker.reopen(a.id, "not closed any more")


def test_reopen_explicit_target_and_validation(tracker):
    a = tracker.upsert_application("Acme", "SWE", status="withdrawn", now=NOW)
    assert tracker.reopen(a.id, "changed my mind").status == "applied"  # no history
    tracker.transition(a.id, "withdrawn", at=NOW)
    with pytest.raises(IllegalTransitionError):
        tracker.reopen(a.id, "x", to_status="ghosted")
    assert tracker.reopen(a.id, "x", to_status="assessment").status == "assessment"


# --- idempotency & drafts ------------------------------------------------------------


def test_processed_messages_idempotency(tracker):
    a = tracker.upsert_application("Acme", "SWE", now=NOW)
    assert not tracker.is_processed("m1")
    assert tracker.mark_processed("m1", label="recruiter_reply", application_id=a.id, run_id="r1")
    assert tracker.is_processed("m1")
    assert not tracker.mark_processed("m1", label="other", run_id="r2")  # second claim loses
    row = tracker.conn.execute("SELECT * FROM processed_messages").fetchone()
    assert (row["label"], row["run_id"]) == ("recruiter_reply", "r1")


def test_process_once_runs_once_and_records_label(tracker):
    a = tracker.upsert_application("Acme", "SWE", now=NOW)
    calls = []

    def work(claim):
        calls.append(claim.message_id)
        claim.label, claim.application_id = "recruiter_reply", a.id
        return "ok"

    first = tracker.process_once("m1", work, run_id="r1", now=NOW)
    second = tracker.process_once("m1", work, run_id="r2", now=NOW)
    assert (first.ran, first.result) == (True, "ok")
    assert (second.ran, second.skipped) == (False, "done")
    assert calls == ["m1"] and tracker.is_processed("m1")
    row = tracker.conn.execute("SELECT * FROM processed_messages").fetchone()
    assert (row["label"], row["application_id"], row["run_id"], row["status"]) == (
        "recruiter_reply",
        a.id,
        "r1",
        "done",
    )


def test_process_once_failure_releases_claim_for_retry(tracker):
    def boom(claim):
        raise RuntimeError("classifier crashed")

    with pytest.raises(RuntimeError):
        tracker.process_once("m1", boom, run_id="r1", now=NOW)
    assert not tracker.is_processed("m1")
    assert tracker.conn.execute("SELECT count(*) FROM processed_messages").fetchone()[0] == 0
    assert tracker.process_once("m1", lambda c: 1, run_id="r2", now=NOW).ran


def test_process_once_respects_live_claim_and_takes_over_stale(tracker):
    tracker.conn.execute(
        "INSERT INTO processed_messages (message_id, status, processed_at, run_id)"
        " VALUES ('m1', 'processing', ?, 'other')",
        (NOW.isoformat(),),
    )
    live = tracker.process_once("m1", lambda c: 1, run_id="me", now=NOW + timedelta(minutes=5))
    assert (live.ran, live.skipped) == (False, "in_progress")
    assert not tracker.is_processed("m1")
    stale = tracker.process_once("m1", lambda c: 2, run_id="me", now=NOW + timedelta(minutes=11))
    assert stale.ran and stale.result == 2 and tracker.is_processed("m1")


class Clock:
    def __init__(self, start):
        self.t = start

    def __call__(self):
        return self.t


def test_process_once_detects_lost_lease(tracker):
    clock = Clock(NOW)
    other = {}

    def slow(claim):
        clock.t = NOW + timedelta(minutes=11)  # took longer than the lease, no renew
        other["b"] = tracker.process_once("m1", lambda c: "B", run_id="b", now=clock.t, clock=clock)
        return "A"

    with pytest.raises(LeaseLostError):
        tracker.process_once("m1", slow, run_id="a", now=NOW, clock=clock)
    assert other["b"].ran and other["b"].result == "B"
    row = tracker.conn.execute("SELECT run_id, status FROM processed_messages").fetchone()
    assert tuple(row) == ("b", "done")  # A's late result did not overwrite B's


def test_renew_keeps_the_lease_and_reports_loss(tracker):
    clock = Clock(NOW)
    seen = {}

    def heartbeat(claim):
        clock.t = NOW + timedelta(minutes=9)
        claim.renew()  # lease now runs to +19
        clock.t = NOW + timedelta(minutes=15)
        seen["b"] = tracker.process_once("m1", lambda c: 1, run_id="b", now=clock.t, clock=clock)
        return "A"

    assert tracker.process_once("m1", heartbeat, run_id="a", now=NOW, clock=clock).ran
    assert seen["b"].skipped == "in_progress"

    def loser(claim):
        clock.t = NOW + timedelta(minutes=30)
        tracker.process_once("m2", lambda c: 1, run_id="b", now=clock.t, clock=clock)
        claim.renew()

    clock.t = NOW
    with pytest.raises(LeaseLostError):
        tracker.process_once("m2", loser, run_id="a", now=NOW, clock=clock)
    assert tracker.is_processed("m2")


def test_two_processes_upgrade_a_v1_database_at_once(tmp_path):
    import multiprocessing as mp

    from _mp_worker import open_tracker

    path = tmp_path / "shared.db"
    conn = db.connect(path)
    db.migrate(conn, db.MIGRATIONS[:1])
    conn.close()
    ctx = mp.get_context("spawn")
    barrier, out = ctx.Barrier(4), ctx.Queue()
    procs = [ctx.Process(target=open_tracker, args=(str(path), barrier, out)) for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
    results = [out.get(timeout=5) for _ in procs]
    assert results == [len(db.MIGRATIONS)] * 4, results
    conn = db.connect(path)
    versions = [r[0] for r in conn.execute("SELECT version FROM schema_version ORDER BY 1")]
    assert versions == list(range(1, len(db.MIGRATIONS) + 1))  # each step exactly once


def test_v3_backfills_unique_message_uuids(tmp_path):
    conn = db.connect(tmp_path / "v2.db")
    db.migrate(conn, db.MIGRATIONS[:2])
    conn.execute(
        "INSERT INTO applications (company, company_key, role, status, created_at, updated_at)"
        " VALUES ('Acme', 'acme', 'SWE', 'applied', ?, ?)",
        (NOW.isoformat(), NOW.isoformat()),
    )
    for kind in ("a", "b"):
        conn.execute(
            "INSERT INTO drafts (application_id, kind, thread_id, created_at)"
            " VALUES (1, ?, 't', ?)",
            (kind, NOW.isoformat()),
        )
    Tracker(conn)
    uuids = [r[0] for r in conn.execute("SELECT message_uuid FROM drafts ORDER BY kind")]
    assert len(set(uuids)) == 2 and all(len(u) == 32 for u in uuids)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE drafts SET message_uuid = ? WHERE kind = 'b'", (uuids[0],))


def test_future_dated_claim_counts_as_stale(tracker):
    tracker.conn.execute(
        "INSERT INTO processed_messages (message_id, status, processed_at, run_id)"
        " VALUES ('m1', 'processing', ?, 'skewed')",
        ((NOW + timedelta(minutes=30)).isoformat(),),
    )
    assert tracker.process_once("m1", lambda c: 1, run_id="me", now=NOW).ran
    tracker.conn.execute(  # within the 5-minute skew allowance: still live
        "INSERT INTO processed_messages (message_id, status, processed_at, run_id)"
        " VALUES ('m2', 'processing', ?, 'other')",
        ((NOW + timedelta(minutes=3)).isoformat(),),
    )
    assert tracker.process_once("m2", lambda c: 1, run_id="me", now=NOW).skipped == "in_progress"


def test_migration_steps_are_idempotent(tmp_path):
    conn = db.connect(tmp_path / "m.db")
    db.migrate(conn)
    for step in db.MIGRATIONS:  # re-running any step by hand is harmless
        if callable(step):
            step(conn)
        else:
            for statement in db._statements(step):
                conn.execute(statement)


def test_process_once_work_can_use_the_tracker(tracker):
    a = tracker.upsert_application("Acme", "SWE", status="applied", now=NOW)

    def work(claim):
        tracker.transition(a.id, "interviewing", at=NOW, message_id=claim.message_id)

    assert tracker.process_once("m1", work, now=NOW).ran
    assert tracker.get(a.id).status == "interviewing"


def test_duplicate_draft_protection(tracker):
    a = tracker.upsert_application("Acme", "SWE", now=NOW)
    tracker.record_draft("g1", a.id, "follow_up", "t1")
    with pytest.raises(DuplicateDraftError):
        tracker.record_draft("g2", a.id, "follow_up", "t1")
    tracker.record_draft("g3", a.id, "follow_up", "t2")  # other thread ok
    tracker.record_draft("g4", a.id, "thank_you", "t1")  # other kind ok
    tracker.record_draft("g5", a.id, "follow_up", None)
    with pytest.raises(DuplicateDraftError):  # NULL thread is still unique
        tracker.record_draft("g6", a.id, "follow_up", None)
    assert tracker.known_draft_ids() == {"g1", "g3", "g4", "g5"}


# --- queries -------------------------------------------------------------------------


def test_list_filters_and_sender_matching(tracker):
    noah = tracker.upsert_application("Noah", "SWE", status="applied", now=NOW)
    acme = tracker.upsert_application(
        "Acme Robotics", "SWE", status="applied", company_domain="jobs.acme.example", now=NOW
    )
    tracker.upsert_application("Zed", "SWE", now=NOW)
    tracker.transition(acme.id, "rejected", at=NOW)
    assert [a.company for a in tracker.list_applications(status="applied")] == ["Noah"]
    assert len(tracker.list_applications(status=["applied", "rejected"])) == 2
    assert {a.company for a in tracker.list_applications(active_only=True)} == {"Noah", "Zed"}
    assert [a.id for a in tracker.list_applications(company="heynoah.io")] == [noah.id]
    [m] = tracker.match_sender("riley@heynoah.io")
    assert (m.application.id, m.kind) == (noah.id, "suggest")  # name match only
    [m] = tracker.match_sender("x@mail.acme.example", authenticated=True)
    assert (m.application.id, m.kind, m.confidence) == (acme.id, "assign", 1.0)
    assert list(tracker.match_sender("noah@gmail.com")) == []
    assert list(tracker.match_sender("no-reply@greenhouse.io")) == []


def test_match_sender_ignores_ats_and_notifications(tracker):
    tracker.upsert_application("Google", "SWE", status="applied", now=NOW)
    tracker.upsert_application("Zoom", "SWE", status="applied", now=NOW)
    tracker.upsert_application("Acme", "SWE", status="applied", now=NOW)
    for sender, cls in (
        ("calendar-notification@google.com", "notification"),
        ("no-reply@zoom.us", "notification"),
        ("acme@acme.wd5.myworkdayjobs.com", "ats"),
        ("noreply@acme.taleo.net", "ats"),
        ("jobs@acme.applytojob.com", "ats"),
        ("acme@gmail.com", "freemail"),
    ):
        result = tracker.match_sender(sender)
        assert (result.sender_class, list(result)) == (cls, []), sender
    [m] = tracker.match_sender("recruiter@google.com")
    assert m.kind == "suggest" and m.application.company == "Google"


@pytest.mark.parametrize(
    "company,domain,sender",
    [
        ("Zoom", "zoom.us", "jane@zoom.us"),
        ("Workday", "workday.com", "talent@workday.com"),
        ("DocuSign", "docusign.com", "hr@docusign.com"),
        ("Berkeley Lab", "berkeley.edu", "pi@berkeley.edu"),
        ("Greenhouse", "greenhouse.io", "sam@greenhouse.io"),
        ("HEY", "hey.com", "jason@hey.com"),  # free mail, but we recorded the domain
    ],
)
def test_recorded_company_domain_beats_blocklists(tracker, company, domain, sender):
    app = tracker.upsert_application(
        company, "SWE", status="applied", company_domain=domain, now=NOW
    )
    result = tracker.match_sender(sender, authenticated=True)
    assert result.best is not None
    assert (result.best.application.id, result.best.kind, result.best.confidence) == (
        app.id,
        "assign",
        1.0,
    )
    assert result.sender_class in ("employer", "freemail")


def test_automated_sender_at_recorded_domain_is_only_a_suggestion(tracker):
    app = tracker.upsert_application(
        "Zoom", "SWE", status="applied", company_domain="zoom.us", now=NOW
    )
    result = tracker.match_sender("no-reply@zoom.us")
    assert result.sender_class == "notification"
    assert (result.best.application.id, result.best.kind) == (app.id, "suggest")


def test_reply_to_is_used_for_ats_mail(tracker):
    acme = tracker.upsert_application(
        "Acme", "SWE", status="applied", company_domain="acme.example", now=NOW
    )
    result = tracker.match_sender(
        "no-reply@us.greenhouse-mail.io", reply_to="riley@acme.example", authenticated=True
    )
    assert result.sender_class == "ats"  # caller knows: ATS mail
    # Reply-To is sender-controlled: a hint, never an assignment on its own
    assert (result.best.application.id, result.best.kind, result.best.confidence) == (
        acme.id,
        "suggest",
        0.7,
    )
    assert result.best.via == "riley@acme.example"
    result = tracker.match_sender(
        "no-reply@hire.lever.co", reply_to=["noreply@acme.example", "riley@acme.example"]
    )
    assert result.best.kind == "suggest" and result.best.confidence == 0.7
    assert list(tracker.match_sender("no-reply@hire.lever.co")) == []


@pytest.mark.parametrize("authenticated", [False, True])
def test_reply_to_alone_never_assigns(tracker, authenticated):
    acme = tracker.upsert_application(
        "Acme", "SWE", status="applied", company_domain="acme.com", now=NOW
    )
    result = tracker.match_sender(
        "stranger@gmail.com", ["recruiter@acme.com"], authenticated=authenticated
    )
    assert result.sender_class == "freemail"
    assert [(m.application.id, m.kind, m.confidence) for m in result] == [(acme.id, "suggest", 0.7)]


def test_trusted_from_upgrades_to_assign(tracker):
    acme = tracker.upsert_application(
        "Acme", "SWE", status="applied", company_domain="acme.com", now=NOW
    )
    unauth = tracker.match_sender("jane@acme.com", ["recruiter@acme.com"])
    assert (unauth.best.kind, unauth.best.confidence) == ("suggest", 0.7)
    weak = tracker.match_sender("jane@acme.com", ["recruiter@acme.com"], auth="weak")
    assert (weak.best.kind, weak.best.confidence) == ("suggest", 0.8)
    trusted = tracker.match_sender("jane@acme.com", ["recruiter@acme.com"], authenticated=True)
    assert (trusted.best.application.id, trusted.best.kind, trusted.best.via) == (
        acme.id,
        "assign",
        "jane@acme.com",
    )


def test_match_message_uses_sender_authenticated(tracker):
    from jobpilot.mail.models import Message

    acme = tracker.upsert_application(
        "Acme", "SWE", status="applied", company_domain="acme.com", now=NOW
    )
    msg = Message(
        id="m",
        thread_id="t",
        rfc822_message_id=None,
        from_name="",
        to=[],
        cc=[],
        from_email="jane@acme.com",
        subject="",
        date=NOW,
    )
    assert tracker.match_message(msg).best.kind == "suggest"
    from dataclasses import replace

    best = tracker.match_message(replace(msg, sender_auth="verified")).best
    assert (best.application.id, best.kind) == (acme.id, "assign")


def test_match_sender_assign_beats_suggest(tracker):
    exact = tracker.upsert_application(
        "Noah Health", "SWE", status="applied", company_domain="heynoah.io", now=NOW
    )
    alias = tracker.upsert_application("Noah", "PM", status="applied", now=NOW)
    matches = tracker.match_sender("riley@careers.heynoah.io", authenticated=True)
    assert [(m.application.id, m.kind) for m in matches] == [
        (exact.id, "assign"),
        (alias.id, "suggest"),
    ]


def test_alias_false_positives_do_not_merge_applications(tracker):
    a = tracker.upsert_application("Getaround", "SWE", now=NOW)
    b = tracker.upsert_application("Around", "SWE", now=NOW)
    c = tracker.upsert_application("Rad AI", "SWE", now=NOW)
    d = tracker.upsert_application("Radio", "SWE", now=NOW)
    assert len({a.id, b.id, c.id, d.id}) == 4


def test_due_follow_ups(tracker):
    old = tracker.upsert_application(
        "Old", "SWE", status="applied", applied_at=NOW - timedelta(days=10), now=NOW
    )
    tracker.upsert_application(
        "Fresh", "SWE", status="applied", applied_at=NOW - timedelta(days=2), now=NOW
    )
    contacted = tracker.upsert_application(
        "Contacted", "SWE", status="applied", applied_at=NOW - timedelta(days=30), now=NOW
    )
    tracker.record_event(
        contacted.id, "email", occurred_at=NOW - timedelta(days=1), message_id="m9"
    )
    explicit = tracker.upsert_application(
        "Explicit",
        "SWE",
        status="interviewing",
        next_action="send thank-you",
        next_action_due=NOW - timedelta(hours=1),
        now=NOW,
    )
    tracker.upsert_application(
        "Later",
        "SWE",
        status="applied",
        applied_at=NOW - timedelta(days=30),
        next_action_due=NOW + timedelta(days=1),
        now=NOW,
    )
    tracker.upsert_application("Interested", "SWE", now=NOW - timedelta(days=60))
    dead = tracker.upsert_application(
        "Dead", "SWE", status="applied", applied_at=NOW - timedelta(days=30), now=NOW
    )
    tracker.transition(dead.id, "rejected", at=NOW)

    due = tracker.due_follow_ups(NOW, after_days=7)
    assert {a.company for a in due} == {"Old", "Explicit"}
    assert {a.id for a in due} == {old.id, explicit.id}


def test_last_contact_only_moves_forward(tracker):
    a = tracker.upsert_application("Acme", "SWE", now=NOW)
    tracker.record_event(a.id, "email", occurred_at=NOW, message_id="m1")
    tracker.record_event(a.id, "email", occurred_at=NOW - timedelta(days=3), message_id="m0")
    assert tracker.get(a.id).last_contact_at == NOW


# -- plain-English event text (digest, dashboard, CLI) ---------------------------------


def test_every_recorded_event_type_has_plain_text():
    from jobpilot.agent.prompts import TRIAGE_LABELS
    from jobpilot.tracker.db import STATUSES
    from jobpilot.tracker.events import describe_event, describe_ops

    raw = [f"status:{s}" for s in STATUSES] + [f"email:{lbl}" for lbl in TRIAGE_LABELS]
    raw += ["email:merged", "auto_created", "confirmed", "reopened", "seed:sent",
            "domain:acme.com", "agent_note:follow_up:12:sim0042:1",
            "agent_note:triage:7:2"]  # fmt: skip
    for r in raw:
        text = describe_event(r)
        assert text and ":" not in text.split("(")[0] and "_" not in text, (r, text)
    assert describe_event("status:interviewing") == "Moved to interviewing"
    assert describe_event("email:interview_invite") == "Interview invite"
    assert describe_event("seed:sent") == "Seeded from your sent mail"
    note = "agent_note:follow_up:12:sim0042:1"
    assert describe_event(note) == "Follow-up note"
    tasks = {"follow_up:12:sim0042": ("follow_up", True)}
    assert describe_event(note, tasks=tasks) == "Follow-up drafted"
    assert describe_event(
        "agent_note:triage:7:2", tasks={"triage:7": ("reply_schedule", True)}
    ) == ("Reply with times drafted")
    assert describe_event("something_new:42:abcdef01234567") == "Something new"  # fallback
    ops = [{"kind": "transition", "status": "interviewing"},
           {"kind": "event", "event_type": "email:interview_invite"},
           {"kind": "set_domain", "company_domain": "acme.com"}]  # fmt: skip
    assert describe_ops(ops) == "Moved to interviewing; Interview invite; Record domain acme.com"
