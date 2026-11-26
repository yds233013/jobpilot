"""QA red team, part 4: delete and disconnect under load.

* Delete in the middle of a live J1 job (real Assistant, real pipeline, a job waiting
  for the counterparty's reply), with a background tick of that user still running when
  the [Delete everything] press lands; then her reply arrives, ticks and texts keep
  coming. Afterwards a full deletion scan: no file on the volume and no byte of
  control.db (or its WAL) may contain the user's canary.
* Disconnect racing a token refresh in another thread: the grant is revoked exactly
  once, and no refresh can write the token back."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid

import pytest
from test_qa_soak import _buttons, _wire


@pytest.fixture
def two(tmp_path, monkeypatch):
    from test_worker import World

    from jobpilot.hosted.crypto import KeyRing
    from jobpilot.hosted.worker import install

    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s" * 32)
    ring = KeyRing.parse("k1:" + "A" * 43 + "=")
    revoked = []
    w = World(tmp_path, n=2, revoker=lambda raw: revoked.append(raw) or True)
    w.worker.keys = ring
    remove = install(w.control, keys=ring, clock=w.clock)
    w.ring, w.revoked = ring, revoked
    yield w
    remove()
    w.close()


def _scan(root, canary: str) -> list[str]:
    hits = []
    for p in root.rglob("*"):
        if p.is_file():
            blob = p.read_bytes()
            if canary.encode() in blob or canary.lower().encode() in blob:
                hits.append(str(p.relative_to(root)))
    return hits


def _press_delete(w, uid):
    w.text(uid, "/delete")
    w.drain()
    (data,) = [d for d in _buttons(w, uid, prefix="acct:del:")]
    w.press(uid, data)
    w.drain()
    assert w.control.get_user(uid).status == "deleting"


def test_delete_mid_job_with_a_tick_in_flight_leaves_no_trace(two, monkeypatch):
    from phase2_helpers import msg

    from jobpilot.hosted.oauth_web import save_token

    w = two
    canaries, boxes, requests = _wire(w, monkeypatch)
    alice, bob = w.users
    canary = canaries[bob]
    for uid in (alice, bob):
        save_token(w.control, uid, json.dumps({"refresh_token": f"1//{uid}"}), scopes=(),
                   keys=w.ring, now=w.clock())  # fmt: skip
    for uid in (alice, bob):
        w.worker.pipeline_unit(uid)
    counterparty = f"{canary.lower()}@globex.com"
    w.text(bob, f"remember {canary} for me")
    w.text(bob, f"set up a 30 min call with {counterparty} next week")
    w.drain()
    offer = [b for b in _buttons(w, bob)]
    assert offer, w.sent_texts(w.chats[bob])
    w.press(bob, offer[-1])
    w.drain()
    w.clock.advance(minutes=2)
    w.worker.schedule_once()  # the job sees the send: waiting for her reply
    w.worker.units.wait_idle(20)
    conn = sqlite3.connect(w.root / "users" / bob / "jobpilot.db")
    job = conn.execute("SELECT status, thread_id FROM jobs").fetchone()
    conn.close()
    assert job and job[0] == "waiting_reply", job

    # a nightly backup of Bob, the way the volume backups are laid out
    day = w.root / "backups" / "2026-10-31"
    day.mkdir(parents=True)
    (day / f"{bob}.db").write_bytes((w.root / "users" / bob / "jobpilot.db").read_bytes())

    # Bob's background tick is running (slow watched poll) when the press lands
    entered, release = threading.Event(), threading.Event()

    def slow_poll(ctx, assistant, now):
        if ctx.user_id == bob:
            entered.set()
            release.wait(10)
        return False

    w.worker.watched_poller = slow_poll
    w.clock.advance(minutes=2)
    w.worker.schedule_once()
    assert entered.wait(5)
    _press_delete(w, bob)
    w.worker.schedule_once()  # delete_unit is queued behind the running tick
    time.sleep(0.2)
    # (that the delete waits for the running tick is QA-01, its own xfail test below)
    release.set()
    w.worker.units.wait_idle(20)
    w.worker.schedule_once()
    w.worker.units.wait_idle(20)
    assert w.control.get_user(bob) is None, w.control.get_user(bob)
    assert not (w.root / "users" / bob).exists()

    # her reply lands after the delete; Bob keeps texting; ticks keep running
    boxes[bob].add(msg("late", thread_id=job[1], from_email=counterparty,
                       subject=f"Re: {canary}", body=f"Tuesday works {canary}",
                       date=w.clock()))  # fmt: skip
    w.text(bob, f"hello? {canary}")
    for _ in range(3):
        w.clock.advance(minutes=16)
        w.worker.schedule_once()
        w.worker.units.wait_idle(20)
        w.drain()
    assert not (w.root / "users" / bob).exists()
    assert len(w.revoked) == 1

    # the deletion scan
    w.control.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    hits = _scan(w.root, canary)
    assert hits == [], hits
    rows = {t: w.control.conn.execute(f"SELECT count(*) FROM {t} WHERE user_id = ?",
                                      (bob,)).fetchone()[0]  # fmt: skip
            for t in ("users", "google_tokens", "telegram_links", "link_tokens",
                      "telegram_updates", "spend_ledger", "user_schedule", "user_leases",
                      "delete_requests", "monitor_rollup")}  # fmt: skip
    assert set(rows.values()) == {0}, rows
    # Alice untouched and still working
    assert w.control.get_user(alice).status == "active"
    assert canaries[alice] in json.dumps([r for u, r in requests if u == alice])


def test_deleted_rows_leave_no_copy_in_the_wal_even_with_a_concurrent_reader(two):
    """QA-05: a reader blocks the TRUNCATE checkpoint; the next scheduler pass's
    pending purge must clear the WAL once the reader is gone."""
    w = two
    alice, bob = w.users
    canary = f"CANARY-WAL-{uuid.uuid4().hex[:10]}"
    w.text(bob, f"my secret is {canary}")  # an inbox row with the canary in its payload
    reader = sqlite3.connect(w.root / "control.db")
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM users").fetchone()  # the web: a read in flight
    try:
        w.control.set_status(bob, "deleting", now=w.clock())
        assert w.worker.delete_unit(bob)
    finally:
        reader.rollback()
        reader.close()
    assert w.control.get_user(bob) is None
    w.worker.schedule_once()  # the follow-up purge
    hits = [p.name for p in w.root.glob("control.db*") if canary.encode() in p.read_bytes()]
    assert hits == [], hits


def test_a_deleted_users_old_session_magic_link_and_start_token_are_dead(two, monkeypatch):
    from jobpilot.hosted import linking

    w = two
    _, bob = w.users
    login = linking.issue_link_token(w.control, bob, "web_login", now=w.clock())
    tg = linking.issue_link_token(w.control, bob, "telegram_link", now=w.clock())
    w.control.set_status(bob, "deleting", now=w.clock())
    assert w.worker.delete_unit(bob)
    assert linking.consume_link_token(w.control, login, "web_login", now=w.clock()) is None
    update = w.fake.text(f"/start {tg}", chat_id="9999")
    assert linking.complete_start(w.control, update, now=w.clock()).user_id is None
    assert w.control.chat_id_for(bob) is None


def test_disconnect_racing_refreshes_revokes_once_and_never_resurrects(two):
    """A refresh loop (the TokenStore save after every Google refresh) in one thread; the
    web's Disconnect and the worker's revoke in another."""
    from jobpilot.hosted.crypto import ControlTokenStore
    from jobpilot.hosted.linking import request_disconnect
    from jobpilot.hosted.oauth_web import save_token
    from jobpilot.hosted.tenancy import open_tenant, tenant_scope

    w = two
    a = w.users[0]
    save_token(w.control, a, json.dumps({"refresh_token": "1//OLD", "token": "t0"}),
               scopes=(), keys=w.ring, now=w.clock())  # fmt: skip
    store = ControlTokenStore(w.control, w.ring)
    ctx = open_tenant(a, control=w.control, root=w.root)
    stop, saved, errors = threading.Event(), [], []

    def refresher():
        with tenant_scope(ctx):
            i = 0
            while not stop.is_set():
                i += 1
                try:
                    saved.append(store.save(a, json.dumps({"refresh_token": "1//OLD",
                                                           "token": f"t{i}"}),
                                            scopes=(), now=w.clock()))  # fmt: skip
                except Exception as e:  # noqa: BLE001
                    errors.append(type(e).__name__)
                time.sleep(0.001)

    t = threading.Thread(target=refresher)
    t.start()
    time.sleep(0.05)
    request_disconnect(w.control, a, now=w.clock())
    assert w.worker.revoke_unit(a)
    time.sleep(0.05)
    stop.set()
    t.join(5)
    assert len(w.revoked) == 1 and "1//OLD" in w.revoked[0]
    assert w.control.token_row(a) is None
    assert w.control.get_user(a).auth_state == "revoked"
    assert saved and saved[-1] is False  # refreshes after the revoke write nothing
    assert errors == []
    # and the next pipeline run for the paused user does nothing at Google
    w.worker.schedule_once()
    w.worker.units.wait_idle(5)
    assert w.control.token_row(a) is None and len(w.revoked) == 1


# -- QA-01: the per-user lease does not exclude units of the same worker process ----------


class _Slow:
    """An Assistant whose chat turn blocks until released (and records what it saw)."""

    def __init__(self, cfg, entered, release):
        self.uid, self.entered, self.release = cfg.home.name, entered, release

    def handle_message(self, chat_id, text):
        from jobpilot.assistant.api import OutMessage

        self.entered.set()
        self.release.wait(10)
        return [OutMessage(f"reply to {text}")]

    def handle_button(self, chat_id, data):
        return []

    def mark_delivered(self, ids):
        return []

    def run_jobs(self, now):
        return []

    def recheck_pending(self):
        return []

    def close(self):
        pass


def test_delete_waits_for_an_in_process_background_tick(two):
    w = two
    _, bob = w.users
    entered, release = threading.Event(), threading.Event()

    def slow_poll(ctx, assistant, now):
        entered.set()
        release.wait(10)
        return False

    w.worker.watched_poller = slow_poll
    w.worker.assistant_factory = lambda cfg: _Slow(cfg, threading.Event(), threading.Event())
    w.worker.units.submit(bob, "poll", f"minute:{bob}", lambda: w.worker.minute_unit(bob))
    assert entered.wait(5)
    w.control.set_status(bob, "deleting", now=w.clock())
    try:
        ran = w.worker.delete_unit(bob)
        assert not ran and (w.root / "users" / bob).is_dir()
    finally:
        release.set()
        w.worker.units.wait_idle(10)


def test_delete_during_a_chat_turn_waits_and_never_recreates_the_folder(two):
    w = two
    _, bob = w.users
    entered, release = threading.Event(), threading.Event()
    w.worker.assistant_factory = lambda cfg: _Slow(cfg, entered, release)
    w.text(bob, "a long question")
    w.worker.ingress_once()
    assert entered.wait(5)
    w.control.set_status(bob, "deleting", now=w.clock())
    ran = w.worker.delete_unit(bob)
    release.set()
    w.worker.units.wait_idle(10)
    assert not ran
    assert not (w.root / "users" / bob).exists() or (w.root / "users" / bob / "config.toml"
                                                     ).is_file()  # fmt: skip


def test_minute_tick_skips_while_that_users_pipeline_runs(two):
    w = two
    a = w.users[0]
    entered, release, polled = threading.Event(), threading.Event(), []

    def slow_pipeline(ctx, now, **kw):
        entered.set()
        release.wait(10)
        return "ok"

    w.worker.pipeline_runner = slow_pipeline
    w.worker.watched_poller = lambda ctx, assistant, now: polled.append(now) or False
    w.worker.assistant_factory = lambda cfg: _Slow(cfg, threading.Event(), threading.Event())
    w.worker.units.submit(a, "background", f"pipeline:{a}", lambda: w.worker.pipeline_unit(a))
    assert entered.wait(5)
    try:
        w.worker.minute_unit(a)  # the docstring: "the user's pipeline run is going"
        assert polled == []
    finally:
        release.set()
        w.worker.units.wait_idle(10)
