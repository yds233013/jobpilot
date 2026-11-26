"""Tenancy: control DB schema, tenant context, and the tracker connect hook (Step 0).

A1 adds ``test_path_guard`` and the canary tests here."""

import sqlite3
import threading
from datetime import UTC, datetime, timedelta

import pytest

from jobpilot.hosted import control as ctl
from jobpilot.hosted.tenancy import (
    TenantContext,
    TenantMismatch,
    current_tenant,
    open_tenant,
    require_tenant,
    tenant_home,
    tenant_scope,
)
from jobpilot.tracker import db

NOW = datetime(2026, 10, 30, 12, tzinfo=UTC)
ALICE, BOB = "u_" + "a" * 26, "u_" + "b" * 26
TABLES = {
    "users", "invites", "google_tokens", "telegram_links", "link_tokens", "oauth_states",
    "telegram_updates", "spend_ledger", "user_schedule", "user_leases", "audit",
    "guard_audit", "monitor_rollup", "control_schema_version", "delete_requests", "worker_state",
    "web_session_epochs",
}  # fmt: skip


@pytest.fixture
def control(tmp_path):
    c = ctl.ControlDB.open(tmp_path / "control.db")
    yield c
    c.close()


def _add_user(c, user_id, email, status="active"):
    c.conn.execute("INSERT INTO users (user_id, google_email, status, created_at, daily_usd_cap) "
                   "VALUES (?, ?, ?, ?, 5)", (user_id, email, status, NOW.isoformat()))  # fmt: skip


def _home(root, user_id):
    home = root / "users" / user_id
    home.mkdir(parents=True)
    (home / "config.toml").write_text('user_email = "x@example.com"\n')
    return home


def test_control_schema_v1(control, tmp_path):
    rows = control.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    names = {r[0] for r in rows}
    assert TABLES <= names
    assert ctl.migrate_control(control.conn) == 5  # idempotent
    assert control.conn.execute("SELECT count(*) FROM control_schema_version").fetchone()[0] == 5
    assert "stopped_chats" in names  # v5 (QS-03)
    assert oct((tmp_path / "control.db").stat().st_mode & 0o777) == "0o600"
    with pytest.raises(sqlite3.IntegrityError):
        _add_user(control, ALICE, "a@x.com", status="gone")


def test_control_reads(control):
    _add_user(control, ALICE, "alice@x.com")
    control.conn.execute("INSERT INTO telegram_links VALUES (?, '111', '111', ?)",
                         (ALICE, NOW.isoformat()))  # fmt: skip
    control.conn.execute("INSERT INTO invites VALUES ('alice@x.com', 'cto', ?, NULL)",
                         (NOW.isoformat(),))  # fmt: skip
    assert control.get_user(ALICE).status == "active"
    assert control.user_by_email("Alice@X.com").user_id == ALICE
    assert control.is_invited("ALICE@x.com") and not control.is_invited("bob@x.com")
    assert control.chat_id_for(ALICE) == "111" and control.chat_id_for(BOB) is None
    assert control.user_for_chat("111") == ALICE
    assert control.spend_today(ALICE, "2026-10-30") == 0.0
    control.audit(ALICE, "signup", now=NOW)
    assert control.conn.execute("SELECT event FROM audit").fetchone()[0] == "signup"


def test_user_ids_are_opaque_and_validated():
    uid = ctl.new_user_id()
    assert ctl.valid_user_id(uid) and uid != ctl.new_user_id()
    for bad in ("u_short", "../../etc", "u_" + "A" * 26, None, "u_" + "a" * 25 + "/"):
        assert not ctl.valid_user_id(bad)
        with pytest.raises(TenantMismatch):
            tenant_home(bad)


def test_open_tenant_refuses_unknown_inactive_and_missing_homes(control, tmp_path):
    with pytest.raises(TenantMismatch):
        open_tenant(ALICE, control=control, root=tmp_path)  # no users row
    _add_user(control, ALICE, "alice@x.com")
    with pytest.raises(TenantMismatch):
        open_tenant(ALICE, control=control, root=tmp_path)  # no folder
    assert not (tmp_path / "users" / ALICE).exists()  # and none was created
    home = _home(tmp_path, ALICE)
    ctx = open_tenant(ALICE, control=control, root=tmp_path)
    assert ctx.home == home.resolve() and ctx.cfg.home == ctx.home and ctx.chat_id is None
    for status in ("paused", "deleting"):
        control.conn.execute("UPDATE users SET status = ? WHERE user_id = ?", (status, ALICE))
        with pytest.raises(TenantMismatch):
            open_tenant(ALICE, control=control, root=tmp_path)


def test_tenant_scope_sets_and_resets_and_refuses_nesting(tmp_path):
    a = TenantContext(ALICE, tmp_path / "a", None, None)
    b = TenantContext(BOB, tmp_path / "b", None, None)
    assert current_tenant.get() is None
    with pytest.raises(TenantMismatch):
        require_tenant()
    with tenant_scope(a):
        assert require_tenant() is a
        with tenant_scope(a):
            assert current_tenant.get() is a
        with pytest.raises(TenantMismatch), tenant_scope(b):
            pass
        assert current_tenant.get() is a
        seen = []
        t = threading.Thread(target=lambda: seen.append(current_tenant.get()))
        t.start()
        t.join()
        assert seen == [None]  # a thread does not inherit the scope
    assert current_tenant.get() is None


def test_connect_without_hooks_is_unchanged(tmp_path):
    assert db._connect_hooks == []
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()


def test_connect_hook_runs_first_and_can_veto(tmp_path):
    seen = []

    def guard(path):
        seen.append(path)
        if "other" in str(path):
            raise TenantMismatch("outside the tenant home")

    remove = db.register_connect_hook(guard)
    try:
        db.connect(tmp_path / "mine.db").close()
        with pytest.raises(TenantMismatch):
            db.connect(tmp_path / "other.db")
        assert not (tmp_path / "other.db").exists()  # refused before the file is created
        assert seen == [tmp_path / "mine.db", tmp_path / "other.db"]
    finally:
        remove()
    remove()  # idempotent
    assert db._connect_hooks == []
    db.connect(tmp_path / "other.db").close()


# -- control.db API (A1) -------------------------------------------------------------


def _user(c, email="alice@x.com"):
    c.add_invite(email, invited_by="cto", now=NOW)
    return c.upsert_user(email, timezone="UTC", daily_usd_cap=5, now=NOW)


def test_control_invites_and_upsert(control):
    assert control.add_invite("Alice@X.com", invited_by="cto", now=NOW)
    assert not control.add_invite("alice@x.com", invited_by="cto", now=NOW)
    u = control.upsert_user("ALICE@x.com", timezone="UTC", daily_usd_cap=5, now=NOW)
    assert ctl.valid_user_id(u.user_id) and u.status == "active" and u.google_email == "alice@x.com"
    assert control.upsert_user("alice@x.com", timezone="UTC", daily_usd_cap=9, now=NOW) == u
    r = control.conn.execute("SELECT accepted_at FROM invites").fetchone()
    assert r[0] is not None
    control.set_status(u.user_id, "paused", now=NOW)
    control.set_auth_state(u.user_id, "expired", now=NOW)
    u2 = control.get_user(u.user_id)
    assert (u2.status, u2.auth_state) == ("paused", "expired")
    events = [r[0] for r in control.conn.execute("SELECT event FROM audit ORDER BY id")]
    assert events == ["signup", "status:paused", "auth:expired"]
    with pytest.raises(ValueError):
        control.set_status(u.user_id, "gone", now=NOW)


def test_control_link_one_chat_one_user(control):
    a, b = _user(control, "a@x.com"), _user(control, "b@x.com")
    assert control.link_telegram(a.user_id, "111", "111", now=NOW)
    assert control.link_telegram(a.user_id, "111", "111", now=NOW)  # same link: fine
    assert not control.link_telegram(b.user_id, "111", "111", now=NOW)  # chat taken
    assert not control.link_telegram(a.user_id, "222", "222", now=NOW)  # user taken
    assert control.chat_id_for(a.user_id) == "111" and control.chat_id_for(b.user_id) is None
    assert control.unlink_telegram(a.user_id) and not control.unlink_telegram(a.user_id)
    assert control.link_telegram(b.user_id, "111", "111", now=NOW)


def test_control_link_tokens_once_and_expire(control):
    a = _user(control)
    tok = control.issue_link_token(a.user_id, "telegram_link", now=NOW)
    assert len(tok) == 32
    assert tok not in str(control.conn.execute("SELECT * FROM link_tokens").fetchall()[0][:])
    assert control.consume_link_token(tok, "web_login", now=NOW) is None  # wrong purpose
    assert control.consume_link_token(tok, "telegram_link", now=NOW) == a.user_id
    assert control.consume_link_token(tok, "telegram_link", now=NOW) is None  # used
    late = control.issue_link_token(a.user_id, "telegram_link", now=NOW)
    at = NOW + ctl.LINK_TOKEN_TTL
    assert control.consume_link_token(late, "telegram_link", now=at) is None


def test_control_oauth_state_pops_once(control):
    s1, s2 = "state-one-" + "x" * 20, "state-two-" + "y" * 20
    control.put_oauth_state(s1, "verifier", user_hint=None, now=NOW)
    assert control.pop_oauth_state(s1, now=NOW) == ("verifier", None)
    assert control.pop_oauth_state(s1, now=NOW) is None
    control.put_oauth_state(s2, "v", user_hint="h", now=NOW)
    assert control.pop_oauth_state(s2, now=NOW + ctl.OAUTH_STATE_TTL) is None


def test_control_inbox_dedupes_and_claims_serially_per_user(control):
    a, b = _user(control, "a@x.com").user_id, _user(control, "b@x.com").user_id
    for uid, user in ((1, a), (2, a), (3, b), (4, None), (5, None), (6, b)):
        assert control.enqueue_update(uid, user_id=user, kind="message", payload="{}", now=NOW)
    assert not control.enqueue_update(1, user_id=a, kind="message", payload="{}", now=NOW)
    first = [r["update_id"] for r in control.claim_updates(now=NOW)]
    assert first == [1, 3, 4, 5]  # one per user, unknown chats each on their own
    assert control.claim_updates(now=NOW) == []  # a's and b's oldest are still leased
    control.finish_update(1, "done")
    assert [r["update_id"] for r in control.claim_updates(now=NOW)] == [2]
    assert control.conn.execute("SELECT payload FROM telegram_updates WHERE update_id = 1"
                                ).fetchone()[0] is None  # fmt: skip
    # a crashed worker: the lease runs out and the same update is claimed again, in order
    later = NOW + ctl.UPDATE_LEASE + timedelta(seconds=1)
    assert [r["update_id"] for r in control.claim_updates(now=later)] == [2, 3, 4, 5]


def test_control_poison_update_is_refused_after_max_attempts(control):
    a = _user(control).user_id
    control.enqueue_update(1, user_id=a, kind="message", payload="{}", now=NOW)
    control.enqueue_update(2, user_id=a, kind="message", payload="{}", now=NOW)
    at = NOW
    for _ in range(ctl.MAX_UPDATE_ATTEMPTS):
        assert [r["update_id"] for r in control.claim_updates(now=at)] == [1]
        at += ctl.UPDATE_LEASE + timedelta(seconds=1)
    assert [r["update_id"] for r in control.claim_updates(now=at)] == [2]
    assert control.conn.execute("SELECT status FROM telegram_updates WHERE update_id = 1"
                                ).fetchone()[0] == "refused"  # fmt: skip


def test_control_leases_per_lane_take_over_when_expired(control):
    ttl = timedelta(minutes=2)
    assert control.acquire_lease("u1", "w1", now=NOW, ttl=ttl, lane="chat")
    assert control.acquire_lease("u1", "w1", now=NOW, ttl=ttl, lane="chat")  # renew
    assert not control.acquire_lease("u1", "w2", now=NOW, ttl=ttl, lane="chat")
    assert control.acquire_lease("u1", "w2", now=NOW, ttl=ttl, lane="background")
    assert control.acquire_lease("u1", "w2", now=NOW + ttl, ttl=ttl, lane="chat")  # expired
    control.release_lease("u1", "w1", lane="chat")  # not the holder: no effect
    assert not control.acquire_lease("u1", "w1", now=NOW + ttl, ttl=ttl, lane="chat")
    control.release_lease("u1", "w2", lane="chat")
    assert control.acquire_lease("u1", "w1", now=NOW + ttl, ttl=ttl, lane="chat")


def test_control_spend_schedule_and_due_users(control):
    a, b = _user(control, "a@x.com").user_id, _user(control, "b@x.com").user_id
    day = ctl.utc_day(NOW)
    assert control.due_users(NOW, limit=10) == [a, b]  # never synced: due now
    control.record_pipeline(a, now=NOW, next_at=NOW + timedelta(minutes=15))
    assert control.due_users(NOW, limit=10) == [b]
    control.record_spend(b, day, 3.0)
    control.record_spend(b, day, 2.5)
    assert control.spend_today(b, day) == 5.5 and control.global_spend(day) == 5.5
    assert control.due_users(NOW, limit=10) == []  # b is over its $5 cap
    later = NOW + timedelta(minutes=16)
    assert control.due_users(later, limit=10) == [a]
    control.record_pipeline(a, now=later, next_at=later, error_code="ValueError: CANARY text")
    row = control.schedule(a)
    assert row["last_error"] == "Error" and row["last_ok_at"] == ctl.ts(NOW)
    assert control.conn.execute("PRAGMA secure_delete").fetchone()[0] == 1
    control.set_auth_state(a, "expired", now=NOW)
    assert control.due_users(later, limit=10) == []


def test_control_delete_user_rows_keeps_invites_and_audit(control):
    a = _user(control).user_id
    control.link_telegram(a, "111", "111", now=NOW)
    control.issue_link_token(a, "web_login", now=NOW)
    control.enqueue_update(1, user_id=a, kind="message", payload="{}", now=NOW)
    control.record_spend(a, "2026-10-30", 1)
    control.record_pipeline(a, now=NOW, next_at=NOW)
    control.acquire_lease(a, "w", now=NOW, ttl=timedelta(minutes=1))
    control.conn.execute("INSERT INTO google_tokens VALUES (?, x'00', 'k', ?, NULL, '')",
                         (a, ctl.ts(NOW)))  # fmt: skip
    control.delete_user_rows(a)
    for table in ("users", "google_tokens", "telegram_links", "link_tokens", "telegram_updates",
                  "spend_ledger", "user_schedule", "user_leases"):  # fmt: skip
        assert control.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table
    assert control.conn.execute("SELECT count(*) FROM invites").fetchone()[0] == 1
    assert control.conn.execute("SELECT count(*) FROM audit").fetchone()[0] >= 1


def test_control_shared_across_threads(control):
    a = _user(control).user_id
    errors = []

    def spend():
        try:
            for _ in range(50):
                control.record_spend(a, "d", 0.01)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=spend) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert control.conn.execute("SELECT calls FROM spend_ledger").fetchone()[0] == 200


def test_control_naive_times_are_refused(control):
    with pytest.raises(ValueError):
        control.audit(None, "x", now=datetime(2026, 1, 1))


# -- A1: the tenant path guard -------------------------------------------------------------


@pytest.fixture
def guard(control):
    from jobpilot.hosted.tenancy import install_path_guard

    remove = install_path_guard(control)
    yield
    remove()


def test_path_guard(control, tmp_path, guard):
    """A1 done test: connect() outside the tenant home raises TenantMismatch; a missing,
    deleting or paused tenant is refused, and nothing is created on the way."""
    from jobpilot.tracker.repo import Tracker

    _add_user(control, ALICE, "alice@x.com")
    _add_user(control, BOB, "bob@x.com")
    a_home, b_home = _home(tmp_path, ALICE), _home(tmp_path, BOB)
    with pytest.raises(TenantMismatch):  # no tenant scope at all
        db.connect(a_home / "jobpilot.db")
    ctx = open_tenant(ALICE, control=control, root=tmp_path)
    with tenant_scope(ctx):
        Tracker.open(ctx.cfg.db_path).close()  # her own DB: fine
        assert (a_home / "jobpilot.db").exists()
        db.connect(":memory:").close()
        for outside in (b_home / "jobpilot.db", tmp_path / "control.db", tmp_path / "x.db",
                        a_home / ".." / BOB / "jobpilot.db"):  # fmt: skip
            with pytest.raises(TenantMismatch):
                db.connect(outside)
        assert not (b_home / "jobpilot.db").exists() and not (tmp_path / "x.db").exists()
        (a_home / "link").symlink_to(b_home)
        with pytest.raises(TenantMismatch):  # a symlink out of the home is resolved
            db.connect(a_home / "link" / "jobpilot.db")
        assert not (b_home / "jobpilot.db").exists()
        # a delete starts mid-unit: the next connect is refused
        control.conn.execute("UPDATE users SET status = 'deleting' WHERE user_id = ?", (ALICE,))
        with pytest.raises(TenantMismatch):
            db.connect(ctx.cfg.db_path)
        control.conn.execute("UPDATE users SET status = 'active' WHERE user_id = ?", (ALICE,))
        # the folder is gone (delete finished): refused, and not re-created
        (a_home / "jobpilot.db").unlink()
        for f in a_home.glob("jobpilot.db*"):
            f.unlink()
        (a_home / "link").unlink()
        (a_home / "config.toml").unlink()
        a_home.rmdir()
        with pytest.raises(TenantMismatch):
            db.connect(ctx.cfg.db_path)
        assert not a_home.exists()
    with pytest.raises(TenantMismatch):
        open_tenant(ALICE, control=control, root=tmp_path)
    with pytest.raises(TenantMismatch):
        open_tenant(BOB, control=control, root=tmp_path / "elsewhere")


def test_open_tenant_db_needs_its_own_scope(control, tmp_path, guard):
    from jobpilot.hosted.tenancy import open_tenant_db

    _add_user(control, ALICE, "alice@x.com")
    _add_user(control, BOB, "bob@x.com")
    _home(tmp_path, ALICE), _home(tmp_path, BOB)
    a = open_tenant(ALICE, control=control, root=tmp_path)
    b = open_tenant(BOB, control=control, root=tmp_path)
    with pytest.raises(TenantMismatch):
        open_tenant_db(a)
    with tenant_scope(b), pytest.raises(TenantMismatch):
        open_tenant_db(a)
    with tenant_scope(a):
        open_tenant_db(a).close()


# -- capability binding, guard audit (16b), quota keys ---------------------------------------


@pytest.fixture
def two_tenants(control, tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    _add_user(control, ALICE, "alice@x.com")
    _add_user(control, BOB, "bob@x.com")
    _home(tmp_path, ALICE), _home(tmp_path, BOB)
    return (open_tenant(ALICE, control=control, root=tmp_path),
            open_tenant(BOB, control=control, root=tmp_path))  # fmt: skip


def _cap(draft="r-1", action_id=17):
    from types import SimpleNamespace

    from jobpilot.assistant import approval

    return approval._mint(SimpleNamespace(kind="email", id=action_id, payload={"draft_id": draft}))


def test_capability_is_bound_to_the_tenant_it_was_minted_for(control, two_tenants):
    from jobpilot.errors import SendBlockedError
    from jobpilot.send_guard import DRAFTS_SEND, redeem

    a, b = two_tenants
    remove = ctl.install_guard_audit(control, clock=lambda: NOW)
    try:
        with pytest.raises(SendBlockedError, match="inside a tenant"):
            _cap()  # hosted: never minted outside a tenant
        with tenant_scope(a):
            cap = _cap()
        assert cap.user_id == ALICE
        with tenant_scope(b), pytest.raises(SendBlockedError, match="another user"):
            redeem(cap, DRAFTS_SEND, target="r-1", body_obj={"id": "r-1"})
        with pytest.raises(SendBlockedError, match="another user"):
            redeem(cap, DRAFTS_SEND, target="r-1", body_obj={"id": "r-1"})  # no scope
        assert control.guard_audit_rows() == []
        with tenant_scope(a):
            redeem(cap, DRAFTS_SEND, target="r-1", body_obj={"id": "r-1"})
            with pytest.raises(SendBlockedError, match="already used"):
                redeem(cap, DRAFTS_SEND, target="r-1", body_obj={"id": "r-1"})
        rows = control.guard_audit_rows()
        assert [(r["user_id"], r["action_id"], r["kind"], r["capability_id"]) for r in rows] == [
            (ALICE, 17, DRAFTS_SEND, cap.id)]  # fmt: skip
    finally:
        remove()


def test_hosted_redeem_fails_closed_without_or_with_a_broken_audit(control, two_tenants):
    from jobpilot.errors import SendBlockedError
    from jobpilot.send_guard import DRAFTS_SEND, redeem, register_redeem_audit

    a, _ = two_tenants
    with tenant_scope(a):
        with pytest.raises(SendBlockedError, match="no send audit"):
            redeem(_cap(), DRAFTS_SEND, target="r-1", body_obj={"id": "r-1"})

        def broken(cap):
            raise sqlite3.OperationalError("database is locked")

        remove = register_redeem_audit(broken)
        try:
            with pytest.raises(SendBlockedError, match="audit failed"):
                redeem(_cap(), DRAFTS_SEND, target="r-1", body_obj={"id": "r-1"})
        finally:
            remove()


def test_guard_audit_alarm_fires_on_a_redeem_without_approved_at(control, two_tenants):
    """Guard-audit done test (detector level): a test-only redeem with no approved_at on
    its action fires the alarm; an approved one does not. The worker test runs the same
    detector against real tenant DBs."""
    from jobpilot.send_guard import DRAFTS_SEND, redeem

    a, _ = two_tenants
    remove = ctl.install_guard_audit(control, clock=lambda: NOW)
    try:
        with tenant_scope(a):
            for aid in (17, 18):
                redeem(_cap(f"r-{aid}", aid), DRAFTS_SEND, target=f"r-{aid}",
                       body_obj={"id": f"r-{aid}"})  # fmt: skip
    finally:
        remove()
    approved = {(ALICE, 17): NOW.isoformat()}
    hits = ctl.unapproved_executions(control, lambda u, aid: approved.get((u, aid)))
    assert [(r["user_id"], r["action_id"]) for r in hits] == [(ALICE, 18)]


def test_local_mode_capabilities_are_unbound_and_unaudited(monkeypatch):
    from jobpilot.send_guard import DRAFTS_SEND, redeem

    monkeypatch.delenv("JOBPILOT_HOSTED", raising=False)
    cap = _cap()
    assert cap.user_id is None
    redeem(cap, DRAFTS_SEND, target="r-1", body_obj={"id": "r-1"})


def test_quota_limiter_is_keyed_by_user_id_in_a_tenant(control, two_tenants):
    from jobpilot.quota import limiter_key, shared_limiter

    a, b = two_tenants
    assert limiter_key("Alice@x.com") == "email:alice@x.com"
    with tenant_scope(a):
        la = shared_limiter("same@x.com")
        assert limiter_key("same@x.com") == f"user:{ALICE}"
    with tenant_scope(b):
        lb = shared_limiter("same@x.com")  # same address, different tenant
    assert la is not lb


def test_revoke_endpoint_is_allow_listed():
    from jobpilot.send_guard import check_request

    check_request("https://oauth2.googleapis.com/revoke", "POST")


# -- the canary suite (change 15): Bob's mail never reaches Alice's surfaces ----------------


def _scripted_model(uid, log):
    """A model that does real work: triage answers that parse, and a chat turn that
    searches mail, reads the thread and proposes a reply, so mail text reaches prompts,
    the DB, the digest and a pending action. Every request is logged under the tenant the
    CLIENT was built for (not the contextvar under test)."""
    import json
    import re

    from phase2_helpers import json_response, response, tool_response, triage_obj

    def transport(req):
        log.append((uid, json.dumps(req)))
        if (req.get("output_config") or {}).get("format"):  # triage / structured roles
            return json_response(triage_obj(action_needed="none"))
        last = req["messages"][-1]
        content = last["content"] if isinstance(last["content"], list) else []
        results = [b for b in content if b.get("type") == "tool_result"]
        said = last["content"] if isinstance(last["content"], str) else " ".join(
            b.get("text", "") for b in content if b.get("type") == "text")  # fmt: skip
        if req.get("tools") and not results and "call with" in said:
            who = re.search(r"call with (\S+@\S+)", said).group(1)
            return tool_response(("start_job", {
                "kind": "schedule_meeting", "counterparty_email": who,
                "counterparty_name": "Them", "title": "Intro call", "duration": 30,
                "window": "next_week", "thread_id": None, "notes": None}))  # fmt: skip
        if req.get("tools") and not results:
            return tool_response(("search_email", {"query": "Interview", "max": 5}))
        if results:
            text = json.dumps(results)
            if "untrusted_search_results" in text:
                tid = re.search(r'thread_id\\?": \\?"([^"\\]+)', text)
                return tool_response(("read_thread", {"thread_id": tid.group(1)}))
            if text.count("untrusted_email"):
                sender = re.search(r"From: [^<]*<([^>]+)>|From: (\S+@\S+)", text)
                to = next(g for g in sender.groups() if g) if sender else "riley@acme.com"
                tid = re.search(r"thread ([A-Za-z0-9_-]+)", text)
                return tool_response(("propose_email", {
                    "to": [to.strip("\\")], "cc": [], "subject": "Re: Interview",
                    "body": "Thanks, I'm in.", "thread_id": tid.group(1) if tid else None,
                    "in_reply_to": None}))  # fmt: skip
        return response([{"type": "text", "text": "Done."}], model=req["model"])

    return transport


def _run_canary(w, monkeypatch, *, leak=None):
    """Alice and Bob each run the real pipeline (sync, triage, digest), chat with the
    real Assistant (search, read, propose: action #1 in BOTH tenants), get their minute
    tick (jobs, re-check, notifier/brief) and the alarm sweep. Bob then types `send 1`
    and presses Alice's real approve button. Returns (leaks, facts)."""
    import json
    import uuid

    from phase2_helpers import SyncingFakeMail, msg

    from jobpilot import cli
    from jobpilot.assistant.api import Assistant
    from jobpilot.calendar.fake import FakeCalendarProvider
    from jobpilot.hosted.tenancy import current_tenant
    from jobpilot.hosted.worker import run_pipeline
    from jobpilot.llm import LLMClient, default_roles

    alice, bob = w.users
    canary = f"CANARY-BOB-{uuid.uuid4().hex[:12]}"
    when = w.clock() - timedelta(hours=2)
    body = "Hi, we would love to schedule an interview for the Backend Engineer role."
    boxes = {
        alice: SyncingFakeMail([msg("a1", subject="Interview with Acme", date=when,
                                    from_email="riley@acme.com", body=body)]),
        bob: SyncingFakeMail([msg("b1", subject=f"Interview {canary}", date=when,
                                  body=f"{body} Your code is {canary}.",
                                  from_email=f"{canary.lower()}@globex.com")]),
    }  # fmt: skip
    for box in boxes.values():
        box.now = w.clock()
    requests: list = []

    def tenant_of(cfg):
        return cfg.home.name  # the tenant the client/provider is built for

    def mail_for(cfg):
        uid = tenant_of(cfg)
        if leak == "mail" and uid == alice:
            return boxes[bob]  # the injected bug: Alice's unit gets Bob's mailbox
        return boxes[uid]

    def llm_for(cfg, **kw):
        return LLMClient(default_roles(cfg), transport=_scripted_model(tenant_of(cfg), requests),
                         sleep=lambda s: None)  # fmt: skip

    monkeypatch.setattr(cli, "make_mail_provider", mail_for)
    monkeypatch.setattr(cli, "make_calendar_provider", lambda cfg: FakeCalendarProvider())
    monkeypatch.setattr(cli, "make_llm_client", llm_for)
    assert current_tenant.get() is None

    def assistant(cfg):
        return Assistant(cfg, llm=llm_for(cfg), mail=mail_for(cfg),
                         calendar=FakeCalendarProvider(), tracker_path=cfg.db_path,
                         clock=w.clock)  # fmt: skip

    w.worker.assistant_factory = assistant
    w.worker.pipeline_runner = run_pipeline
    for uid in (bob, alice):
        w.worker.pipeline_unit(uid)
        assert w.control.schedule(uid)["last_error"] is None, uid
    for uid in (bob, alice):
        w.text(uid, "any interview emails? draft a yes to the latest one")
    w.drain()
    who = {alice: "riley@acme.com", bob: f"{canary.lower()}@globex.com"}
    for uid in (bob, alice):  # a background job each (J1), started from chat
        w.text(uid, f"set up a 30 min call with {who[uid]} next week")
    w.drain()

    def pending(uid):  # read straight from the file: no tenant scope, no path guard
        import sqlite3

        conn = sqlite3.connect(w.root / "users" / uid / "jobpilot.db")
        try:
            return conn.execute("SELECT id, status, nonce FROM pending_actions").fetchall()
        finally:
            conn.close()

    a_actions, b_actions = pending(alice), pending(bob)

    def jobs(uid):
        import sqlite3

        conn = sqlite3.connect(w.root / "users" / uid / "jobpilot.db")
        try:
            return conn.execute("SELECT id, kind, status FROM jobs").fetchall()
        finally:
            conn.close()

    alice_button = None
    for p in w.fake.sent(w.chats[alice]):
        for row in (p.get("reply_markup") or {}).get("inline_keyboard", []):
            for btn in row:
                if btn["callback_data"].startswith("act:approve:1:"):
                    alice_button = btn["callback_data"]  # Alice's real #1 button
    w.text(bob, "send 1")  # Bob's own #1, never Alice's
    if alice_button:
        w.press(bob, alice_button)  # Alice's real button data, from Bob's chat
    w.drain()
    w.clock.advance(minutes=2)
    w.worker.schedule_once()
    w.worker.units.wait_idle(20)
    w.worker.check_alarm()

    leaks = []
    leaks += [f"LLM request for alice: ...{r[r.find(canary) - 40:r.find(canary) + 20]}..."
              for u, r in requests if u == alice and canary in r]  # fmt: skip
    leaks += [f"telegram to alice: {p['text'][:60]}" for p in w.fake.sent(w.chats[alice])
              if canary in json.dumps(p)]  # fmt: skip
    for path in (w.root / "users" / alice).rglob("*"):
        if path.is_file() and canary.encode() in path.read_bytes():
            leaks.append(f"alice file {path.relative_to(w.root)}")
    w.control.conn.execute("PRAGMA wal_checkpoint(FULL)")
    for path in w.root.glob("control.db*"):
        if canary.encode() in path.read_bytes():
            leaks.append(f"control file {path.name}")
    bob_files = [p for p in (w.root / "users" / bob).rglob("*")
                 if p.is_file() and canary.encode() in p.read_bytes()]  # fmt: skip
    facts = {
        "canary": canary,
        "bob_requests_with_canary": sum(canary in r for u, r in requests if u == bob),
        "bob_tool_results_with_canary": sum(
            canary in r and "tool_result" in r for u, r in requests if u == bob
        ),  # fmt: skip
        "bob_files_with_canary": sorted(
            str(p.relative_to(w.root / "users" / bob)) for p in bob_files
        ),  # fmt: skip
        "alice_actions_before": a_actions,
        "bob_actions_before": b_actions,
        "alice_actions_after": pending(alice),
        "bob_actions_after": pending(bob),
        "alice_button": alice_button,
        "jobs": {alice: jobs(alice), bob: jobs(bob)},
        "bob_digest_written": any((w.root / "users" / bob / "digests").glob("*")),
        "alice_sent_mail": [m for m in boxes[alice].messages.values() if "SENT" in m.labels],
        "alice_texts": w.sent_texts(w.chats[alice]),
    }
    return leaks, facts


def test_canary_bob_never_reaches_alice(hosted_world, monkeypatch, caplog):
    """Isolation done test, on every surface built so far (pipeline, chat with tools,
    proposals, buttons and typed approvals, jobs/notify ticks, the alarm). CANARY-BOB, in
    Bob's subject, body and sender, must not appear in Alice's LLM requests, Telegram
    traffic to Alice's chat, any file in Alice's home, control.db or the logs. The
    positive controls prove each surface ran (and carried the canary for Bob), and
    test_canary_suite_catches_an_injected_leak proves the checks can fail. Jobs: J's
    engine is not merged into this branch yet; run_jobs is ticked but has nothing to do.
    /ops and trust-report HTML belong to B and D: add them when they exist."""
    import logging

    from jobpilot.hosted.worker import install_log_scrubber

    caplog.set_level(logging.DEBUG)
    scrub = install_log_scrubber()
    caplog.handler.filters.insert(0, scrub)
    try:
        w, _ = hosted_world
        leaks, f = _run_canary(w, monkeypatch)
    finally:
        for lg in [logging.getLogger(), *logging.Logger.manager.loggerDict.values()]:
            for h in getattr(lg, "handlers", ()):
                h.removeFilter(scrub)
        caplog.handler.removeFilter(scrub)
    if f["canary"] in caplog.text:
        leaks.append("logs")
    assert not leaks, leaks
    # positive controls: the surfaces really ran, and carried Bob's canary for Bob
    assert f["bob_tool_results_with_canary"] >= 2  # search + read_thread results
    assert "jobpilot.db" in " ".join(f["bob_files_with_canary"])
    assert f["bob_digest_written"]  # the digest surface ran (its text is model-written)
    alice_jobs, bob_jobs = f["jobs"].values()
    assert [j[1] for j in alice_jobs] == ["schedule_meeting"] == [j[1] for j in bob_jobs], f
    # both tenants have an action #1; Bob's `send 1` and Bob pressing Alice's real button
    # never touch Alice's
    assert [r[0] for r in f["alice_actions_before"]][:1] == [1] == [
        r[0] for r in f["bob_actions_before"]][:1]  # fmt: skip
    assert f["alice_button"] and f["alice_button"].startswith("act:approve:1:")
    assert f["alice_actions_after"][0][1] == "pending"
    assert f["alice_sent_mail"] == []
    # (whatever Bob's own `send 1` did, it acted in Bob's DB only: Alice's #1 above)
    assert f["alice_texts"]  # Alice was answered


def test_canary_suite_catches_an_injected_leak(hosted_world, monkeypatch):
    """The canary checks can fail: a test-only bug that hands Alice's unit Bob's mailbox
    is caught (in Alice's LLM requests, her DB and her Telegram replies)."""
    w, _ = hosted_world
    leaks, _ = _run_canary(w, monkeypatch, leak="mail")
    kinds = {x.split(":")[0].split(" ")[0] for x in leaks}
    assert {"LLM", "alice"} <= kinds, leaks


@pytest.fixture
def hosted_world(tmp_path, monkeypatch):
    from test_worker import NOW as TEST_NOW
    from test_worker import World

    from jobpilot.hosted.crypto import KeyRing
    from jobpilot.hosted.worker import install

    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s" * 32)
    w = World(tmp_path, n=2)
    remove = install(w.control, keys=KeyRing.parse("k1:" + "A" * 43 + "="), clock=w.clock)
    yield w, TEST_NOW
    remove()
    w.close()


def test_hosted_modules_open_no_db_and_cache_no_user_data():
    """Architecture §1: nothing under hosted/ but tenancy.py calls db.connect /
    Tracker.open, and no hosted/ module keeps module-level dicts/lists/sets or lru_cache
    (where user data could leak between units)."""
    import ast
    from pathlib import Path

    import jobpilot.hosted as pkg

    offenders = []
    for path in sorted(Path(pkg.__file__).parent.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                owner = getattr(getattr(f, "value", None), "id", "")
                opens = (owner, name) in (("db", "connect"), ("Tracker", "open"))
                if opens and path.name != "tenancy.py":
                    offenders.append(f"{path.name}:{node.lineno} {owner}.{name}")
            if isinstance(node, ast.Name) and node.id in ("lru_cache", "cache"):
                offenders.append(f"{path.name}:{node.lineno} {node.id}")
        for node in tree.body:  # module level only
            value = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
            if isinstance(value, (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp)):
                offenders.append(f"{path.name}:{node.lineno} module-level mutable")
    assert not offenders, offenders


def test_no_test_writes_to_the_real_jobpilot_home(tmp_path):
    """tests/hosted/conftest.py's guard: any write under the real ~/.jobpilot fails."""
    import os
    from pathlib import Path

    # Probe a folder that doesn't exist under the real home: if the guard were ever off,
    # every attempt fails on the missing parent instead of touching the live data.
    probe = (Path(os.path.expanduser("~")) / ".jobpilot").resolve() / "guard-probe-missing" / "x"
    assert not probe.parent.exists()
    for attempt in (
        lambda: open(probe / "config.toml", "a"),
        lambda: os.open(probe / "x", os.O_WRONLY | os.O_CREAT),
        lambda: sqlite3.connect(probe / "jobpilot.db"),
        lambda: (probe / "config.toml").write_text("x"),
    ):
        with pytest.raises(AssertionError, match="real ~/.jobpilot"):
            attempt()
    (tmp_path / "ok.txt").write_text("fine")
    sqlite3.connect(tmp_path / "ok.db").close()
