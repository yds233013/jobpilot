"""The hosted worker: per-user serial executor, inbox ingress through B's channel and
linking, the scheduler (pipeline -> run_jobs -> notify), the watched-thread poll, the
Outbox, crash-safe leases, revoke on disconnect, and the unapproved-send alarm."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from telegram_fakes import FakeTelegram, make_api

from jobpilot.assistant.api import Button, OutMessage
from jobpilot.hosted import control as ctl
from jobpilot.hosted import linking
from jobpilot.hosted.crypto import KeyRing
from jobpilot.hosted.outbox import ChannelPoster, Outbox
from jobpilot.hosted.tenancy import TenantMismatch, open_tenant, tenant_scope
from jobpilot.hosted.worker import (
    SerialExecutor,
    Settings,
    Worker,
    install,
    materialize_home,
)

NOW = datetime(2026, 10, 31, 17, tzinfo=UTC)  # 10:00 in Los Angeles: not quiet hours


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


class Killed(BaseException):
    """Stands in for the process dying mid-unit (nothing below catches it)."""


# -- the executor ------------------------------------------------------------------------


def test_executor_is_serial_per_lane_ordered_and_caps_background():
    ex = SerialExecutor(slots=8, background_slots=3)
    lock = threading.Lock()
    in_flight, max_user, order = {}, {}, {}
    bg = {"now": 0, "max": 0}

    def unit(user, lane, i):
        def run():
            with lock:
                in_flight[(user, lane)] = in_flight.get((user, lane), 0) + 1
                max_user[(user, lane)] = max(max_user.get((user, lane), 0),
                                             in_flight[(user, lane)])  # fmt: skip
                order.setdefault((user, lane), []).append(i)
                if lane == "background":
                    bg["now"] += 1
                    bg["max"] = max(bg["max"], bg["now"])
            time.sleep(0.01)
            with lock:
                in_flight[(user, lane)] -= 1
                if lane == "background":
                    bg["now"] -= 1

        return run

    for i in range(5):
        for u in range(10):
            ex.submit(f"u{u}", "chat", f"c{u}-{i}", unit(f"u{u}", "chat", i))
            ex.submit(f"u{u}", "background", f"b{u}-{i}", unit(f"u{u}", "background", i))
    assert not ex.submit("u0", "chat", "c0-4", lambda: None)  # still queued: deduped
    assert ex.wait_idle(10)
    assert set(max_user.values()) == {1}
    assert all(v == list(range(5)) for v in order.values())
    assert bg["max"] <= 3
    ex.shutdown(1)


def test_chat_never_waits_for_saturated_background():
    ex = SerialExecutor(slots=8, background_slots=3)
    release, done = threading.Event(), threading.Event()
    for u in range(6):
        ex.submit(f"u{u}", "background", f"slow{u}", lambda: release.wait(5))
    ex.submit("u0", "chat", "chat0", done.set)  # u0's own pipeline is running, too
    assert done.wait(2)
    release.set()
    assert ex.wait_idle(10)
    ex.shutdown(1)


# -- a world of tenants --------------------------------------------------------------------


class EchoAssistant:
    """The Assistant contract, recording calls; replies carry an approval preview."""

    lock = threading.Lock()

    def __init__(self, world, cfg):
        self.world, self.cfg = world, cfg
        self.uid = cfg.home.name

    def _enter(self):
        with self.lock:
            w = self.world
            w.in_flight[self.uid] = w.in_flight.get(self.uid, 0) + 1
            w.max_in_flight = max(w.max_in_flight, w.in_flight[self.uid])

    def _leave(self):
        with self.lock:
            self.world.in_flight[self.uid] -= 1

    def handle_message(self, chat_id, text):
        self._enter()
        try:
            time.sleep(self.world.think)
            with self.lock:
                self.world.calls.append((self.uid, text))
            n = len([c for c in self.world.calls if c[0] == self.uid])
            return [OutMessage(f"echo {text}", (Button("Send", f"act:approve:{n}:nonce{n}"),))]
        finally:
            self._leave()

    def handle_button(self, chat_id, data):
        with self.lock:
            self.world.calls.append((self.uid, f"button {data}"))
        return [OutMessage(f"pressed {data}")]

    def mark_delivered(self, ids):
        with self.lock:
            self.world.delivered.append((self.uid, tuple(ids)))
        return [i for i, _ in ids]

    def close(self):
        pass


class World:
    def __init__(self, tmp_path, n=2, *, think=0.0, **worker_kw):
        self.root, self.clock, self.think = tmp_path, Clock(), think
        self.control = ctl.ControlDB.open(tmp_path / "control.db")
        self.fake = FakeTelegram()
        self.api = make_api(self.fake)
        self.calls, self.delivered, self.in_flight, self.max_in_flight = [], [], {}, 0
        self.users, self.chats = [], {}
        for i in range(n):
            email = f"user{i}@x.com"
            self.control.add_invite(email, invited_by="test", now=NOW)
            uid = self.control.upsert_user(email, timezone="America/Los_Angeles",
                                           daily_usd_cap=5, now=NOW).user_id  # fmt: skip
            materialize_home(self.control, uid, tmp_path)
            chat = str(5000 + i)
            assert self.control.link_telegram(uid, chat, chat, now=NOW)
            self.users.append(uid)
            self.chats[uid] = chat
        self.worker = self.new_worker(**worker_kw)

    def new_worker(self, **kw):
        kw.setdefault("assistant_factory", lambda cfg: EchoAssistant(self, cfg))
        kw.setdefault("pipeline_runner", lambda ctx, now, **k: "ok")
        kw.setdefault("watched_poller", lambda ctx, a, now: False)
        return Worker(self.control, ChannelPoster(self.api), api=self.api, root=self.root,
                      clock=self.clock, **kw)  # fmt: skip

    def text(self, uid, text, **kw):
        update = self.fake.text(text, chat_id=self.chats[uid], **kw)
        assert linking.store_update(self.control, update, now=self.clock())
        return update

    def press(self, uid, data):
        update = self.fake.press(data, chat_id=self.chats[uid])
        assert linking.store_update(self.control, update, now=self.clock())
        return update

    def drain(self, worker=None, timeout=20.0):
        w = worker or self.worker
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            w.ingress_once()
            w.units.wait_idle(timeout, lane="chat")
            if self.control.inbox_depth() == 0:
                return
            time.sleep(0.01)
        raise AssertionError("inbox did not drain")

    def sent_texts(self, chat):
        return [p["text"] for p in self.fake.sent(chat)]

    def close(self):
        self.worker.shutdown(5)
        self.control.close()


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s" * 32)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobpilot.test")
    return tmp_path


@pytest.fixture
def guards(hosted):
    holder = {}

    def arm(control):
        ring = KeyRing.parse(f"k1:{base64.b64encode(os.urandom(32)).decode()}")
        holder["remove"] = install(control, keys=ring)
        return ring

    yield arm
    if "remove" in holder:
        holder["remove"]()


# -- the worker done test ----------------------------------------------------------------------


def test_burst_of_50_updates_over_10_tenants(hosted, guards):
    """Worker done test: 10 fake tenants, a 50-update burst: <= 1 in flight per user,
    update_id order per user, every reply in its own chat, under load within 10 s, with
    the background slots saturated by slow pipeline runs."""
    w = World(hosted, n=10, think=0.02)
    guards(w.control)
    release = threading.Event()
    for uid in w.users[:4]:  # 3 run, 1 waits: the background cap
        w.worker.units.submit(uid, "background", f"slow:{uid}", lambda: release.wait(15))
    updates = {uid: [] for uid in w.users}
    for i in range(5):
        for uid in w.users:
            updates[uid].append(w.text(uid, f"msg {i} for {uid[-4:]}"))
    started = time.monotonic()
    w.drain()
    elapsed = time.monotonic() - started
    release.set()
    assert elapsed < 10, elapsed
    assert w.max_in_flight == 1
    for uid in w.users:
        mine = [t for u, t in w.calls if u == uid]
        assert mine == [f"msg {i} for {uid[-4:]}" for i in range(5)]  # update_id order
        assert w.sent_texts(w.chats[uid]) == [f"echo {t}" for t in mine]  # only its own
        assert [ids for u, ids in w.delivered if u == uid] == [
            ((n, f"nonce{n}"),) for n in range(1, 6)
        ]  # marked delivered once each
    rows = w.control.conn.execute("SELECT status, payload FROM telegram_updates").fetchall()
    assert {(r[0], r[1]) for r in rows} == {("done", None)}
    assert not list(hosted.rglob("outbox/*.json"))
    w.close()


@pytest.mark.parametrize("kill_at", ["post", "finish", "lease_kept"])
def test_a_killed_worker_resumes_without_duplicates(hosted, guards, kill_at):
    """Worker done test: the worker dies (a) after the Assistant answered, before the
    reply went out; (b) after it went out, before the update was marked done; (c) as (b)
    without even releasing its leases. A new worker, after the leases run out, finishes
    the job: every reply posted exactly once, the Assistant asked exactly once."""
    w = World(hosted, n=2)
    guards(w.control)
    a = w.users[0]
    w.text(a, "first")
    w.text(a, "second")
    if kill_at == "post":
        w.fake.fail("sendMessage", Killed())
    else:
        real = w.control.finish_update
        state = {"armed": True}

        def dying_finish(update_id, status):
            if state["armed"]:
                state["armed"] = False
                raise Killed()
            real(update_id, status)

        w.control.finish_update = dying_finish
        if kill_at == "lease_kept":
            w.worker._release = lambda uid, lane: None
    w.worker.ingress_once()
    w.worker.units.wait_idle(5)
    if kill_at != "post":
        w.control.finish_update = real
    assert w.calls == [(a, "first")]
    w.worker.shutdown(5)
    # a new process: same control DB, new holder; the update's lease must run out first
    w2 = w.new_worker()
    w2.ingress_once()
    w2.units.wait_idle(5)
    assert w.calls == [(a, "first")]  # nothing re-claimed while the lease is live
    w.clock.advance(minutes=3)
    w.drain(w2)
    assert w.calls == [(a, "first"), (a, "second")]  # never asked twice
    posted = w.sent_texts(w.chats[a])
    if kill_at == "post":
        assert posted[0] == "echo first"  # the attempt that died: Telegram never took it
        posted = posted[1:]
    assert posted == ["echo first", "echo second"]  # never posted twice
    w2.shutdown(5)
    w.control.close()


def test_unknown_chat_start_link_and_stop(hosted, guards):
    w = World(hosted, n=1)
    guards(w.control)
    stranger = w.fake.text("hello?", chat_id="777")
    linking.store_update(w.control, stranger, now=NOW)
    linking.store_update(w.control, w.fake.text("again", chat_id="777"), now=NOW)
    w.drain()
    assert len(w.sent_texts("777")) == 1  # rate-limited signup pointer
    assert "friends-only beta" in w.sent_texts("777")[0]
    # a new user links through /start <token> (the token stored hashed by the webhook)
    w.control.add_invite("new@x.com", invited_by="t", now=NOW)
    uid = w.control.upsert_user("new@x.com", timezone="UTC", daily_usd_cap=5, now=NOW).user_id
    token = w.control.issue_link_token(uid, "telegram_link", now=NOW)
    update = w.fake.text(f"/start {token}", chat_id="888")
    linking.store_update(w.control, update, now=NOW)
    assert token not in w.control.conn.execute("SELECT payload FROM telegram_updates "
                                               "WHERE kind = 'start'").fetchone()[0]  # fmt: skip
    w.drain()
    assert w.control.chat_id_for(uid) == "888"
    assert "linked to your Google account" in w.sent_texts("888")[0]
    # /stop: paused and unlinked; the reply still reaches that chat
    a = w.users[0]
    w.text(a, "/stop")
    w.drain()
    assert w.control.chat_id_for(a) is None and w.control.get_user(a).status == "paused"
    assert "Paused" in w.sent_texts(w.chats[a])[-1]
    assert not [c for c in w.calls if c[0] == a]  # never reached the Assistant
    w.close()


def test_forwarded_send_17_is_not_a_typed_approval(hosted, guards):
    w = World(hosted, n=1)
    guards(w.control)
    a = w.users[0]
    update = w.fake.forward("send 17", chat_id=w.chats[a])
    linking.store_update(w.control, update, now=NOW)
    w.drain()
    assert w.calls == []  # never reached handle_message
    assert "forwarded" in w.sent_texts(w.chats[a])[0]
    w.close()


def test_paused_or_deleting_tenant_updates_are_refused(hosted, guards):
    w = World(hosted, n=1)
    guards(w.control)
    a = w.users[0]
    w.text(a, "hi")
    w.control.conn.execute("UPDATE users SET status = 'deleting' WHERE user_id = ?", (a,))
    w.drain()
    assert w.calls == [] and w.fake.sent() == []
    assert w.control.conn.execute("SELECT status FROM telegram_updates").fetchone()[0] == "refused"
    w.close()


# -- the scheduler -----------------------------------------------------------------------------


def test_scheduler_runs_pipeline_then_jobs_then_notify_with_first_sync_caps(hosted, guards):
    seen, lock = [], threading.Lock()
    bg = {"now": 0, "max": 0}

    def runner(ctx, now, *, first_sync, settings, google_email):
        with lock:
            bg["now"] += 1
            bg["max"] = max(bg["max"], bg["now"])
            seen.append((ctx.user_id, first_sync, google_email))
        time.sleep(0.05)
        with lock:
            bg["now"] -= 1
        return "ok"

    class JobsAssistant(EchoAssistant):
        def __init__(self, world, cfg):
            super().__init__(world, cfg)
            from jobpilot.tracker import db

            self.tracker = type("T", (), {"conn": db.connect(cfg.db_path)})()

        def run_jobs(self, now):
            return [OutMessage(f"job update for {self.uid[-4:]}")]

        def recheck_pending(self):
            return []

        def pending_actions(self):
            return []

        def close(self):
            self.tracker.conn.close()

    notified = []

    class FakeNotifier:
        def __init__(self, cfg, conn, deliver, *, owner, pending_actions):
            self.owner = owner

        def tick(self, now):
            notified.append(self.owner())

    w = World(hosted, n=6, pipeline_runner=runner, notifier_factory=FakeNotifier)
    w.worker.assistant_factory = lambda cfg: JobsAssistant(w, cfg)
    guards(w.control)
    w.worker.schedule_once()
    w.worker.units.wait_idle(10)
    assert sorted(u for u, _, _ in seen) == sorted(w.users)
    assert all(first for _, first, _ in seen) and bg["max"] <= 3
    assert {e for _, _, e in seen} == {f"user{i}@x.com" for i in range(6)}
    for uid in w.users:
        assert w.sent_texts(w.chats[uid]) == [f"job update for {uid[-4:]}"]
        assert w.control.schedule(uid)["last_ok_at"] is not None
    assert sorted(notified) == sorted(w.chats.values())
    # not due again until ~15 min later; the next run is not a first sync
    seen.clear()
    w.clock.advance(minutes=1)
    w.worker.schedule_once()
    w.worker.units.wait_idle(10)
    assert seen == []
    w.clock.advance(minutes=20)
    w.worker.schedule_once()
    w.worker.units.wait_idle(10)
    assert len(seen) == 6 and not any(first for _, first, _ in seen)
    w.close()


def test_watched_thread_poll_runs_every_minute_without_the_pipeline(hosted, guards):
    polls = []

    class A(EchoAssistant):
        tracker = None

        def run_jobs(self, now):
            return [OutMessage("Priya picked Tuesday 2pm. Send the invite?")] if polls else []

        def recheck_pending(self):
            return []

        def pending_actions(self):
            return []

    def poller(ctx, assistant, now):
        polls.append((ctx.user_id, now))
        return True

    class NoNotifier:
        def __init__(self, *a, **k):
            pass

        def tick(self, now):
            pass

    w = World(hosted, n=1, watched_poller=poller, notifier_factory=NoNotifier)
    w.worker.assistant_factory = lambda cfg: A(w, cfg)
    guards(w.control)
    a = w.users[0]
    w.control.record_pipeline(a, now=NOW, next_at=NOW + timedelta(hours=1))  # not due
    for _ in range(3):
        w.worker.schedule_once()
        w.worker.units.wait_idle(5)
        w.clock.advance(seconds=61)
    assert len(polls) == 3
    assert w.sent_texts(w.chats[a])[0].startswith("Priya picked Tuesday")
    w.close()


def test_background_messages_are_held_in_quiet_hours(hosted, guards):
    w = World(hosted, n=1)
    guards(w.control)
    a = w.users[0]
    ctx = open_tenant(a, control=w.control, root=hosted)
    w.clock.now = datetime(2026, 11, 1, 7, tzinfo=UTC)  # midnight in Los Angeles
    with tenant_scope(ctx):
        out = w.worker.outbox
        assert out.deliver(a, [OutMessage("Priya replied")], key="bg1", hold_quiet=True) == 0
        assert out.deliver(a, [OutMessage("chat reply")]) == 1  # chat is never held
        w.clock.now = datetime(2026, 11, 1, 16, tzinfo=UTC)  # 08:00 / 09:00 local
        assert out.flush(a) == 1
    assert w.sent_texts(w.chats[a]) == ["chat reply", "Priya replied"]
    w.close()


def test_outbox_only_reaches_the_current_tenants_linked_chat(hosted, guards):
    w = World(hosted, n=2)
    guards(w.control)
    a, b = w.users
    out = Outbox(w.control, ChannelPoster(w.api), clock=w.clock)
    with pytest.raises(TenantMismatch):
        out.deliver(a, [OutMessage("x")])  # no scope
    with tenant_scope(open_tenant(a, control=w.control, root=hosted)):
        with pytest.raises(TenantMismatch):
            out.deliver(b, [OutMessage("x")])
        w.control.unlink_telegram(a)
        assert out.deliver(a, [OutMessage("x")]) == 0  # unlinked: re-resolved, dropped
    group = {"message": {"chat": {"id": -100, "type": "group"}, "from": {"id": 5}}}
    with pytest.raises(TenantMismatch):
        out.reply_in_update_chat(group, [OutMessage("x")])
    assert w.fake.sent() == []
    w.close()


def test_materialize_home_never_overwrites_an_imported_config(hosted):
    c = ctl.ControlDB.open(hosted / "control.db")
    c.add_invite("f@x.com", invited_by="t", now=NOW)
    uid = c.upsert_user("f@x.com", timezone="UTC", daily_usd_cap=25, now=NOW).user_id
    home = hosted / "users" / uid
    home.mkdir(parents=True)
    (home / "config.toml").write_text('user_email = "f@x.com"\nagent_drafting_enabled = true\n')
    assert not materialize_home(c, uid, hosted)
    assert "agent_drafting_enabled = true" in (home / "config.toml").read_text()
    c.set_status(uid, "deleting", now=NOW)
    (home / "config.toml").unlink()
    assert not materialize_home(c, uid, hosted)  # never for a user being deleted
    c.set_status(uid, "active", now=NOW)
    assert materialize_home(c, uid, hosted)
    from jobpilot.config import load_config

    cfg = load_config(home)
    assert cfg.user_email == "f@x.com" and cfg.hosted_mode and not cfg.agent_drafting_enabled
    assert cfg.job_kinds_enabled == ("schedule_meeting",) and cfg.daily_usd_cap == 25
    assert oct(home.stat().st_mode & 0o777) == "0o700"
    c.close()


# -- revoke on disconnect / delete ---------------------------------------------------------------


def test_disconnect_revokes_at_google_then_deletes_the_row(hosted, guards):
    revoked = []
    answers = [False, True, True]  # Google errors once: the row stays for the next pass
    w = World(hosted, n=2, revoker=lambda raw: revoked.append(json.loads(raw)) or
              answers.pop(0))  # fmt: skip
    ring = guards(w.control)
    w.worker.keys = ring
    from jobpilot.hosted.oauth_web import save_token

    a, b = w.users
    for uid in (a, b):
        save_token(w.control, uid, json.dumps({"refresh_token": f"1//{uid}"}), scopes=(),
                   keys=ring, now=NOW)  # fmt: skip
    w.control.conn.execute("UPDATE users SET status = 'paused', auth_state = 'revoked' "
                           "WHERE user_id = ?", (a,))  # B's request_disconnect  # fmt: skip
    assert w.control.revoke_pending() == [a]
    w.worker.schedule_once()
    w.worker.units.wait_idle(5)
    assert w.control.revoke_pending() == [a]  # Google said no: retried later
    w.worker.schedule_once()
    w.worker.units.wait_idle(5)
    assert [r["refresh_token"] for r in revoked] == [f"1//{a}", f"1//{a}"]
    assert w.control.revoke_pending() == []
    tokens = [r[0] for r in w.control.conn.execute("SELECT user_id FROM google_tokens")]
    assert tokens == [b] and w.control.get_user(a).auth_state == "revoked"
    # a delete revokes too
    w.control.set_status(b, "deleting", now=NOW)
    w.worker.revoke_unit(b)
    assert w.control.conn.execute("SELECT count(*) FROM google_tokens").fetchone()[0] == 0
    w.close()


# -- the unapproved-send alarm (Guard-audit done test) ------------------------------------------


def test_redeem_without_approved_at_fires_the_alarm(hosted, guards):
    """Guard-audit done test: a test-only redeem whose action has no approved_at in the
    tenant's DB fires the alarm; an approved action does not; each row alarms once."""
    from types import SimpleNamespace

    from jobpilot.assistant import approval
    from jobpilot.send_guard import DRAFTS_SEND, redeem
    from jobpilot.tracker.repo import Tracker

    alarms = []
    w = World(hosted, n=1, on_alarm=alarms.append)
    guards(w.control)
    a = w.users[0]
    ctx = open_tenant(a, control=w.control, root=hosted)
    with tenant_scope(ctx):
        t = Tracker.open(ctx.cfg.db_path)
        ts = NOW.isoformat()
        for aid, approved in ((1, ts), (2, None)):
            t.conn.execute(
                "INSERT INTO pending_actions (id, chat_id, kind, payload, payload_sha, nonce, "
                "status, created_at, expires_at, approved_at, updated_at) VALUES "
                "(?, '5000', 'email', '{}', 'x', 'n', 'executed', ?, ?, ?, ?)",
                (aid, ts, ts, approved, ts))  # fmt: skip
        t.close()
        for aid in (1, 2):
            cap = approval._mint(SimpleNamespace(kind="email", id=aid,
                                                 payload={"draft_id": f"r-{aid}"}))  # fmt: skip
            redeem(cap, DRAFTS_SEND, target=f"r-{aid}", body_obj={"id": f"r-{aid}"})
    hits = w.worker.check_alarm()
    assert [(r["user_id"], r["action_id"]) for r in hits] == [(a, 2)]
    assert len(alarms) == 1 and w.worker.check_alarm() == []
    events = [r[0] for r in w.control.conn.execute("SELECT event FROM audit")]
    assert "alarm:unapproved_send" in events
    w.close()


# -- approver review regressions (scratchpad/revA probes, inverted) ----------------------------


def test_pool_thread_never_keeps_a_tenant_after_a_raising_unit(hosted, guards):  # P1
    from jobpilot.hosted.tenancy import current_tenant

    w = World(hosted, n=2)
    guards(w.control)
    a, b = w.users
    ctx = open_tenant(a, control=w.control, root=hosted)
    ex = SerialExecutor(1, 1)
    seen = []

    def boom():
        with tenant_scope(ctx):
            raise RuntimeError("x")

    ex.submit(a, "chat", "k1", boom)
    ex.wait_idle(5)
    ex.submit(b, "chat", "k2", lambda: seen.append(current_tenant.get()))
    ex.wait_idle(5)
    assert seen == [None]
    ex.shutdown(5)
    w.close()


class _BgAssistant:
    def __init__(self, cfg):
        from types import SimpleNamespace

        self.tracker = SimpleNamespace(conn=None)

    def run_jobs(self, now):
        return []

    def recheck_pending(self):
        return []

    def pending_actions(self):
        return []

    def mark_delivered(self, ids):
        return []

    def close(self):
        pass


def test_a_telegram_blip_on_a_notifier_alert_sends_it_once(hosted, guards):  # P2 / review 3
    state = {"sent": False}

    class NotifierLike:  # notify.py: on a deliver error, un-claim the row and retry
        def __init__(self, cfg, conn, deliver, owner, pending_actions):
            self.deliver = deliver

        def tick(self, now):
            if state["sent"]:
                return
            try:
                self.deliver([OutMessage("Alert: Priya replied")])
            except Exception:  # noqa: BLE001
                return
            state["sent"] = True

    class Flaky:
        def __init__(self, inner):
            self.inner, self.failed = inner, False

        def post(self, chat_id, message):
            if not self.failed:
                self.failed = True
                raise ConnectionError("telegram 502")
            return self.inner.post(chat_id, message)

    w = World(hosted, n=1, notifier_factory=NotifierLike, assistant_factory=_BgAssistant)
    guards(w.control)
    a = w.users[0]
    w.worker.poster = w.worker.outbox.poster = Flaky(w.worker.poster)
    w.worker.minute_unit(a)
    w.clock.advance(minutes=1)
    w.worker.minute_unit(a)
    assert w.sent_texts(w.chats[a]) == ["Alert: Priya replied"]
    assert not list(hosted.rglob("outbox/*.json"))
    w.close()


def test_a_turn_killed_after_heard_is_answered_on_retry(hosted, guards):  # P3 / review 4
    calls = []

    def channel_factory(api, assistant, owner, sink, *, transcriber=None):
        class VoiceLike:  # telegram.py: deliver(Heard) then the Assistant turn
            def handle_update(self, update):
                sink(owner, [OutMessage('Heard: "move my 3pm to Friday"')])
                calls.append("assistant")
                if len(calls) == 1:
                    raise Killed()
                sink(owner, [OutMessage("Moved. Here's the invite preview...")])

        return VoiceLike()

    w = World(hosted, n=1, channel_factory=channel_factory)
    guards(w.control)
    a = w.users[0]
    w.text(a, "(voice note)")
    w.worker.ingress_once()
    w.worker.units.wait_idle(5)
    w.worker.shutdown(5)
    w.clock.advance(minutes=3)
    w2 = w.new_worker(channel_factory=channel_factory)
    w.drain(w2)
    assert calls == ["assistant", "assistant"]  # the turn ran again
    assert w.sent_texts(w.chats[a])[-1] == "Moved. Here's the invite preview..."
    w2.shutdown(5)
    w.control.close()


def test_exception_text_never_reaches_the_logs(hosted, guards, caplog):  # P4 / review 5
    import logging

    from jobpilot.hosted.worker import install_log_scrubber

    canary = "CANARY-BOB-subject-Offer-from-Globex"

    class Raising:
        def __init__(self, cfg):
            pass

        def handle_message(self, chat_id, text):
            raise KeyError(f"{canary} from bob@globex.com")

        def mark_delivered(self, ids):
            return []

        def close(self):
            pass

    caplog.set_level(logging.INFO)
    # (B's Django LOGGING puts its own handler on "jobpilot" when the web tests ran first:
    # scrub every handler, as worker.main() does)
    scrub = install_log_scrubber()
    caplog.handler.filters.insert(0, scrub)
    try:
        w = World(hosted, n=1, assistant_factory=Raising)
        guards(w.control)
        w.text(w.users[0], "hi")
        w.drain()
        logging.getLogger("jobpilot.test").warning("mail from %s failed: %s", "bob@globex.com",
                                                   ValueError(canary))  # fmt: skip
        assert canary not in caplog.text and "bob@globex.com" not in caplog.text
        assert "KeyError at" in caplog.text and "<email:" in caplog.text
        w.close()
    finally:
        for lg in [logging.getLogger(), *logging.Logger.manager.loggerDict.values()]:
            for h in getattr(lg, "handlers", ()):
                h.removeFilter(scrub)
        caplog.handler.removeFilter(scrub)


def test_a_revoke_racing_a_reconnect_keeps_the_new_token(hosted, guards):  # P5 / review 10
    from jobpilot.hosted.oauth_web import save_token

    w = World(hosted, n=1)
    ring = guards(w.control)
    a = w.users[0]
    w.worker.keys = ring
    save_token(w.control, a, json.dumps({"refresh_token": "1//OLD"}), scopes=(), keys=ring,
               now=NOW)  # fmt: skip
    w.control.conn.execute("UPDATE users SET status='paused', auth_state='revoked' "
                           "WHERE user_id = ?", (a,))  # fmt: skip

    def revoker(raw):  # the friend reconnects on the web while Google revokes the old grant
        assert json.loads(raw)["refresh_token"] == "1//OLD"
        save_token(w.control, a, json.dumps({"refresh_token": "1//NEW"}), scopes=(),
                   keys=ring, now=NOW)  # fmt: skip
        w.control.conn.execute("UPDATE users SET status='active', auth_state='ok' "
                               "WHERE user_id = ?", (a,))  # fmt: skip
        return True

    w.worker.revoker = revoker
    assert w.worker.revoke_unit(a)
    u = w.control.get_user(a)
    n = w.control.conn.execute("SELECT count(*) FROM google_tokens").fetchone()[0]
    assert (u.status, u.auth_state, n) == ("active", "ok", 1)
    w.close()


def test_an_undecryptable_token_is_kept_not_forgotten(hosted, guards):  # review 13
    from jobpilot.hosted.oauth_web import save_token

    w = World(hosted, n=1)
    guards(w.control)
    a = w.users[0]
    other = KeyRing.parse(f"old:{base64.b64encode(os.urandom(32)).decode()}")
    w.worker.keys = KeyRing.parse(f"new:{base64.b64encode(os.urandom(32)).decode()}")
    save_token(w.control, a, json.dumps({"refresh_token": "1//x"}), scopes=(), keys=other,
               now=NOW)  # fmt: skip
    w.control.conn.execute("UPDATE users SET auth_state='revoked' WHERE user_id = ?", (a,))
    w.worker.revoker = lambda raw: pytest.fail("can't revoke what can't be decrypted")
    assert not w.worker.revoke_unit(a)
    assert w.control.revoke_pending() == [a]  # still queued until the key is back
    w.close()


def test_budget_reserves_calls_in_flight(hosted, guards):  # P6 / review 8
    from jobpilot.hosted.budget import BudgetExceededError, BudgetGate, estimate_usd
    from jobpilot.hosted.control import utc_day

    w = World(hosted, n=1)
    guards(w.control)
    a = w.users[0]
    req = {"model": "claude-opus-5-5", "max_tokens": 8000, "messages": [{"content": "x" * 30000}]}
    est = estimate_usd(req)
    w.control.record_spend(a, utc_day(NOW), 5.0 - est * 1.01)  # exactly one more call fits
    gate = BudgetGate(w.control, global_cap=1000, clock=lambda: NOW)
    with tenant_scope(open_tenant(a, control=w.control, root=hosted)):
        gate.before("assistant", req)  # the chat lane's call, in flight
        result = {}

        def other_lane():
            with tenant_scope(open_tenant(a, control=w.control, root=hosted)):
                try:
                    gate.before("assistant", req)
                    result["ok"] = True
                except BudgetExceededError:
                    result["ok"] = False

        t = threading.Thread(target=other_lane)
        t.start()
        t.join()
        assert result == {"ok": False}  # the background lane is refused at the edge
        gate.abort("assistant")  # the chat call failed: its reservation is released
        gate.before("assistant", req)
        gate.after("assistant", est)
    assert w.control.spend_today(a, utc_day(NOW)) <= 5.0
    w.close()


def test_a_long_turn_keeps_its_update_lease(hosted, guards):  # P8 / review 9
    release = threading.Event()

    class Slow:
        def __init__(self, cfg):
            pass

        def handle_message(self, chat_id, text):
            release.wait(10)
            return [OutMessage("done")]

        def mark_delivered(self, ids):
            return []

        def close(self):
            pass

    w = World(hosted, n=1, assistant_factory=Slow)
    guards(w.control)
    w.text(w.users[0], "plan my week")
    for _ in range(ctl.MAX_UPDATE_ATTEMPTS + 1):
        w.worker.ingress_once()
        time.sleep(0.05)
        w.clock.advance(minutes=1)
        w.worker.renew_leases()  # the keeper thread, every 30 s in production
        w.clock.advance(minutes=1, seconds=1)
        w.worker.renew_leases()
    st = w.control.conn.execute("SELECT status, attempts FROM telegram_updates").fetchone()
    assert (st[0], st[1]) == ("processing", 1)
    release.set()
    w.worker.units.wait_idle(10)
    assert w.control.conn.execute("SELECT status FROM telegram_updates").fetchone()[0] == "done"
    w.close()


def test_a_disconnect_during_a_unit_is_still_revoked(hosted, guards):  # P9 / review 1
    from google.oauth2.credentials import Credentials

    from jobpilot import google_auth
    from jobpilot.hosted.crypto import ControlTokenStore
    from jobpilot.hosted.oauth_web import save_token

    w = World(hosted, n=1)
    ring = guards(w.control)
    a = w.users[0]
    w.worker.keys = ring
    save_token(w.control, a, json.dumps({"refresh_token": "1//OLD"}), scopes=(), keys=ring,
               now=NOW)  # fmt: skip
    remove = google_auth.use_token_store(ControlTokenStore(w.control, ring))

    def runner(ctx, now, **kw):
        linking.request_disconnect(w.control, a, now=now)  # the web's Disconnect, mid-unit
        creds = Credentials(token="ya29.x", refresh_token="1//OLD",
                            token_uri="https://oauth2.googleapis.com/token", client_id="c",
                            client_secret="s", scopes=list(google_auth.SCOPES))  # fmt: skip
        google_auth.save_token(ctx.cfg, creds)  # what _load_hosted does after a refresh
        return "ok"

    w.worker.pipeline_runner = runner
    w.worker.pipeline_unit(a)
    assert w.control.get_user(a).auth_state == "revoked"
    assert w.control.revoke_pending() == [a]
    w.control.set_auth_state(a, "expired", now=NOW)  # nothing may overwrite 'revoked'
    assert w.control.get_user(a).auth_state == "revoked"
    revoked = []
    w.worker.revoker = lambda raw: revoked.append(raw) or True
    w.worker.schedule_once()
    w.worker.units.wait_idle(5)
    assert len(revoked) == 1 and w.control.revoke_pending() == []
    assert w.control.conn.execute("SELECT count(*) FROM google_tokens").fetchone()[0] == 0
    remove()
    w.close()


def test_a_broken_config_is_refused_once_not_retried_forever(hosted, guards):  # review 14
    w = World(hosted, n=1)
    guards(w.control)
    a = w.users[0]
    (hosted / "users" / a / "config.toml").write_text("daily_usd_cap = 'lots'\n")
    w.text(a, "hi")
    w.drain()
    assert w.control.conn.execute("SELECT status FROM telegram_updates").fetchone()[0] == "refused"
    assert "account settings" in w.sent_texts(w.chats[a])[0]
    w.worker.pipeline_unit(a)
    assert w.control.schedule(a)["last_error"] == "ConfigError"
    assert w.control.due_users(w.clock(), limit=5) == []  # not due again every 30 s
    w.close()


def test_poll_ticks_are_not_starved_by_first_syncs(hosted, guards):  # review 12
    release, polled = threading.Event(), []

    class NoNotifier:
        def __init__(self, *a, **k):
            pass

        def tick(self, now):
            pass

    w = World(hosted, n=6, notifier_factory=NoNotifier, assistant_factory=_BgAssistant,
              pipeline_runner=lambda ctx, now, **k: release.wait(10) and "ok",
              watched_poller=lambda ctx, a, now: polled.append(ctx.user_id))  # fmt: skip
    guards(w.control)
    first = w.users[:3]  # three slow first syncs fill the background slots
    for uid in w.users[3:]:
        w.control.record_pipeline(uid, now=NOW, next_at=NOW + timedelta(hours=1))
    for uid in first:
        w.worker.units.submit(uid, "background", f"pipeline:{uid}",
                              lambda u=uid: w.worker.pipeline_unit(u))  # fmt: skip
    time.sleep(0.1)
    w.worker.schedule_once()  # minute ticks for the other three
    deadline = time.monotonic() + 5
    while len(polled) < 3 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert sorted(polled) == sorted(w.users[3:])
    release.set()
    w.worker.units.wait_idle(10)
    w.close()


# -- delete (change 19) ---------------------------------------------------------------------------


def test_delete_everything_removes_the_tenant_and_confirms(hosted, guards):
    """Change 19: [Delete everything] -> under both leases the worker revokes at Google,
    removes the folder and its backups, deletes the control rows (keeping invites and
    audit), audits `deleted`, confirms to the chat the press came from; nothing re-creates
    the user afterwards, and a scan of the volume finds no trace of their canary."""
    import uuid

    from jobpilot.hosted.oauth_web import save_token

    canary = f"CANARY-DEL-{uuid.uuid4().hex[:10]}"
    revoked = []
    w = World(hosted, n=2, revoker=lambda raw: revoked.append(raw) or True)
    ring = guards(w.control)
    w.worker.keys = ring
    a, b = w.users
    for uid in (a, b):
        save_token(w.control, uid, json.dumps({"refresh_token": f"1//{uid}"}), scopes=(),
                   keys=ring, now=NOW)  # fmt: skip
    # Alice's data everywhere: chat (inbox payload, outbox, tenant DB), a backup, spend
    w.text(a, f"remember {canary} please")
    w.drain()
    home = hosted / "users" / a
    (home / "digests").mkdir()
    (home / "digests" / "today.md").write_text(f"Digest: {canary}")
    backup = hosted / "backups" / "2026-10-31" / a
    backup.mkdir(parents=True)
    (backup / "jobpilot.db").write_text(canary)
    w.control.record_spend(a, "2026-10-31", 0.5)
    # /delete, then press the button
    w.text(a, "/delete")
    w.drain()
    button = [b_ for p in w.fake.sent(w.chats[a]) for row in
              (p.get("reply_markup") or {}).get("inline_keyboard", []) for b_ in row
              if b_["callback_data"].startswith("acct:del:")][0]  # fmt: skip
    w.press(a, button["callback_data"])
    w.drain()
    assert w.control.get_user(a).status == "deleting"
    w.worker.schedule_once()
    w.worker.units.wait_idle(10)
    assert w.control.get_user(a) is None and not home.exists() and not backup.exists()
    assert revoked == [json.dumps({"refresh_token": f"1//{a}"})]
    assert "everything JobPilot had about you is deleted" in w.sent_texts(w.chats[a])[-1]
    events = [r[0] for r in w.control.conn.execute(
        "SELECT event FROM audit WHERE user_id = ? ORDER BY id", (a,))]  # fmt: skip
    assert events[-1] == "deleted" and "google_revoked" in events
    assert w.control.is_invited("user0@x.com")
    # nothing brings Alice back
    w.text(a, "hello again")  # her old chat is an unknown chat now
    w.worker.pipeline_unit(a)
    w.worker.minute_unit(a)
    w.drain()
    assert not home.exists()
    # Bob is untouched
    assert w.control.get_user(b).status == "active" and (hosted / "users" / b).is_dir()
    # the deletion scan: no file anywhere on the volume (control.db-wal included: the
    # delete truncated it itself), and no control row, has the canary
    wal = hosted / "control.db-wal"
    assert not wal.exists() or canary.encode() not in wal.read_bytes()
    hits = [str(p.relative_to(hosted)) for p in hosted.rglob("*")
            if p.is_file() and canary.encode() in p.read_bytes()]  # fmt: skip
    assert hits == []
    leftovers = {t: w.control.conn.execute(f"SELECT count(*) FROM {t} WHERE user_id = ?",
                                           (a,)).fetchone()[0]  # fmt: skip
                 for t in ("users", "google_tokens", "telegram_links", "link_tokens",
                           "telegram_updates", "spend_ledger", "user_schedule", "user_leases",
                           "delete_requests")}  # fmt: skip
    assert set(leftovers.values()) == {0}, leftovers
    w.close()


def test_delete_waits_for_google_and_for_both_leases(hosted, guards):
    from jobpilot.hosted.oauth_web import save_token

    answers = [False, True]
    w = World(hosted, n=1, revoker=lambda raw: answers.pop(0))
    ring = guards(w.control)
    w.worker.keys = ring
    a = w.users[0]
    save_token(w.control, a, json.dumps({"refresh_token": "1//a"}), scopes=(), keys=ring,
               now=NOW)  # fmt: skip
    w.control.set_status(a, "deleting", now=NOW)
    assert not w.worker.delete_unit(a)  # Google said no: nothing deleted yet
    assert (hosted / "users" / a).is_dir()
    w.control.acquire_lease(a, "someone-else", now=NOW, ttl=timedelta(minutes=2), lane="chat")
    assert not w.worker.delete_unit(a)  # a chat unit elsewhere still runs
    w.clock.advance(minutes=3)
    assert w.worker.delete_unit(a)
    assert not (hosted / "users" / a).exists() and w.control.get_user(a) is None
    w.close()


# -- timezone, alarm sweep, global-cap alert ----------------------------------------------------


def test_the_users_row_timezone_wins_over_config_toml(hosted, guards):
    """/account changes users.timezone; open_tenant applies it, so quiet hours and the
    brief follow at once (config.toml is written once)."""
    w = World(hosted, n=1)
    guards(w.control)
    a = w.users[0]
    assert open_tenant(a, control=w.control, root=hosted).cfg.timezone == "America/Los_Angeles"
    w.control.conn.execute("UPDATE users SET timezone = 'Asia/Kolkata' WHERE user_id = ?", (a,))
    ctx = open_tenant(a, control=w.control, root=hosted)
    assert ctx.cfg.timezone == "Asia/Kolkata" and str(ctx.cfg.tz) == "Asia/Kolkata"
    # 17:00 UTC = 22:30 in Kolkata (quiet), 10:00 in Los Angeles (not)
    from jobpilot.hosted.outbox import in_quiet_hours

    assert in_quiet_hours(ctx.cfg, NOW)
    with tenant_scope(ctx):
        assert w.worker.outbox.deliver(a, [OutMessage("job news")], key="bg1",
                                       hold_quiet=True) == 0  # fmt: skip
    w.control.conn.execute("UPDATE users SET timezone = 'Not/AZone' WHERE user_id = ?", (a,))
    assert open_tenant(a, control=w.control, root=hosted).cfg.timezone == "America/Los_Angeles"
    w.close()


def _audit_send(w, uid, action_id, approved):
    from jobpilot.tracker.repo import Tracker

    ctx = open_tenant(uid, control=w.control, root=w.root)
    with tenant_scope(ctx):
        t = Tracker.open(ctx.cfg.db_path)
        ts = NOW.isoformat()
        t.conn.execute(
            "INSERT INTO pending_actions (id, chat_id, kind, payload, payload_sha, nonce, "
            "status, created_at, expires_at, approved_at, updated_at) VALUES "
            "(?, '5000', 'email', '{}', 'x', 'n', 'executed', ?, ?, ?, ?)",
            (action_id, ts, ts, ts if approved else None, ts))  # fmt: skip
        t.close()
    w.control.guard_audit(uid, f"cap{action_id}", action_id, "gmail.drafts.send", now=NOW)


def test_alarm_sees_paused_tenants_resumes_from_its_watermark_and_survives_bad_rows(
        hosted, guards):  # fmt: skip
    w = World(hosted, n=2)
    guards(w.control)
    a, b = w.users
    _audit_send(w, a, 1, approved=True)
    _audit_send(w, a, 2, approved=False)
    w.control.set_status(a, "paused", now=NOW)  # /stop right after: still caught
    assert [r["action_id"] for r in w.worker.check_alarm()] == [2]
    mark = int(w.control.get_state(w.worker.ALARM_WATERMARK))
    # a restarted worker does not rescan (or re-alarm) the history
    w2 = w.new_worker()
    seen = []
    real = w2._approved_at
    w2._approved_at = lambda uid, aid: seen.append(aid) or real(uid, aid)
    assert w2.check_alarm() == [] and seen == []
    # one unreadable row: the others still run, and it is retried next sweep
    _audit_send(w, b, 7, approved=False)
    _audit_send(w, b, 8, approved=False)
    broken = {"on": True}

    def flaky(uid, aid):
        if aid == 7 and broken["on"]:
            raise sqlite3.DatabaseError("database disk image is malformed")
        return real(uid, aid)

    w2._approved_at = flaky
    assert [r["action_id"] for r in w2.check_alarm()] == [8]
    assert int(w2.control.get_state(w2.ALARM_WATERMARK)) == mark  # stopped before row 7
    broken["on"] = False
    assert [r["action_id"] for r in w2.check_alarm()] == [7]  # 8 is not repeated
    assert int(w2.control.get_state(w2.ALARM_WATERMARK)) > mark
    w2.shutdown(5)
    w.close()


def test_a_global_cap_trip_messages_the_founder_once(hosted, guards, monkeypatch):
    from jobpilot.hosted.budget import BudgetExceededError, BudgetGate
    from jobpilot.hosted.control import utc_day

    monkeypatch.setenv("ADMIN_EMAILS", "user0@x.com, nobody@x.com")
    w = World(hosted, n=2)
    guards(w.control)
    founder, friend = w.users
    gate = BudgetGate(w.control, global_cap=1.0, clock=w.clock, on_trip=w.worker.on_global_trip)
    w.control.record_spend(friend, utc_day(NOW), 1.0)
    req = {"model": "claude-sonnet-5-5", "max_tokens": 100, "messages": []}
    for uid in (friend, founder, friend):
        with tenant_scope(open_tenant(uid, control=w.control, root=hosted)):
            with pytest.raises(BudgetExceededError):
                gate.before("assistant", req)
    texts = w.sent_texts(w.chats[founder])
    assert len(texts) == 1 and "global daily AI budget is spent" in texts[0]
    assert w.sent_texts(w.chats[friend]) == []
    w.clock.advance(days=1)
    w.control.record_spend(friend, utc_day(w.clock()), 1.0)
    with tenant_scope(open_tenant(friend, control=w.control, root=hosted)):
        with pytest.raises(BudgetExceededError):
            gate.before("assistant", req)
    assert len(w.sent_texts(w.chats[founder])) == 2  # one per trip (per UTC day)
    w.close()


def test_a_busy_wal_checkpoint_on_delete_is_purged_by_the_next_sweep(hosted, guards):
    """QA-05: the web holds a read while the delete runs, so its TRUNCATE checkpoint is
    busy; the purge is recorded and the worker's next sweep finishes it once the read
    ends: control.db and its WAL then hold no copy of the deleted user's rows."""
    import uuid

    w = World(hosted, n=2)
    guards(w.control)
    _, bob = w.users
    canary = f"CANARY-WAL-{uuid.uuid4().hex[:10]}"
    w.text(bob, f"my secret is {canary}")
    w.control.WAL_BACKOFF = 0.001
    reader = sqlite3.connect(hosted / "control.db")
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM users").fetchone()
    try:
        w.control.set_status(bob, "deleting", now=NOW)
        assert w.worker.delete_unit(bob)
        assert w.control.get_state(ctl.WAL_PURGE_PENDING) == "1"
        w.worker.schedule_once()  # still busy: stays pending
        assert w.control.get_state(ctl.WAL_PURGE_PENDING) == "1"
    finally:
        reader.rollback()
        reader.close()
    w.worker.schedule_once()
    assert w.control.get_state(ctl.WAL_PURGE_PENDING) is None
    hits = [p.name for p in hosted.glob("control.db*") if canary.encode() in p.read_bytes()]
    assert hits == []
    w.close()


def test_first_sync_asks_the_pipeline_for_newest_first_once_it_can(hosted):
    """QA-11 (A's side): the first sync passes newest_first=True and drain_days=7 to
    pipeline.run as soon as J's run() accepts them (and nothing it doesn't)."""
    from jobpilot.agent import pipeline
    from jobpilot.hosted.worker import first_sync_drain

    def new_run(cfg, tracker, mail, calendar, llm, *, now, limit=None, since_days=30,
                newest_first=False, drain_days=None, profile=None):  # fmt: skip
        pass

    assert first_sync_drain(new_run, Settings()) == {"newest_first": True, "drain_days": 7}
    expected = {k: v for k, v in {"newest_first": True, "drain_days": 7}.items()
                if k in __import__("inspect").signature(pipeline.run).parameters}  # fmt: skip
    assert first_sync_drain(pipeline.run, Settings()) == expected
