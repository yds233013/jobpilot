"""QA red team, part 1: a staging-style multi-tenant soak, in process, with fakes for
Google, Telegram and the LLM (no network).

Ten tenants, each with a realistic fake inbox carrying its own canary
(``CANARY-<n>-<hex>`` in subject, body and sender). Every tenant runs the real pipeline
(sync, triage, digest), the real Assistant (search, read, propose), real approvals and
the real worker (ingress, per-user lanes, Outbox, scheduler minute ticks, the alarm)
under A's installed guards (path guard, TokenStore, budget gate, guard audit). Then:

* a burst of webhook updates with replays and duplicate update_ids;
* double taps on the real approve button, plus a typed ``send 1`` on top;
* chat bursts while pipeline and minute ticks run on the background lanes;
* the worker "killed" (a BaseException nobody catches) at several points: after the
  Gmail send but before the action is recorded, while posting to Telegram, after the
  update finished but before its lease was released, and inside a pipeline run;
  then a fresh worker (new holder) takes over after the leases run out.

Asserted: 0 duplicate sends (Gmail SENT copies and guard_audit rows), 0 duplicate
texts, 0 unapproved executions (the alarm), 0 cross-tenant canary leaks on every surface
(LLM requests, Telegram calls, tenant files, control.db, logs, /ops HTML, trust-report
HTML), and per-user order of chat turns."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from datetime import timedelta

import pytest

N_TENANTS = 10


# -- the scripted model ------------------------------------------------------------------------


def _model(uid, log, kills=None):
    """test_isolation's scripted model, plus an order probe that answers in plain text.
    ``kills[uid] = n``: the next n structured (triage) calls die like a killed process."""
    from phase2_helpers import response
    from test_isolation import _scripted_model
    from test_worker import Killed

    inner = _scripted_model(uid, log)

    def transport(req):
        if kills and kills.get(uid) and (req.get("output_config") or {}).get("format"):
            kills[uid] -= 1
            raise Killed()
        last = req["messages"][-1]
        content = last["content"]
        said = content if isinstance(content, str) else " ".join(
            b.get("text", "") for b in content if b.get("type") == "text")  # fmt: skip
        fresh = not any(isinstance(content, list) and b.get("type") == "tool_result"
                        for b in content) if not isinstance(content, str) else True  # fmt: skip
        if "order-probe" in said and req.get("tools") and fresh:
            log.append((uid, json.dumps(req)))
            n = re.search(r"order-probe-(\d+)", said).group(1)
            return response([{"type": "text", "text": f"ack {n}"}], model=req["model"])
        return inner(req)

    return transport


def _inbox(canary: str, when, k: int):
    from phase2_helpers import SyncingFakeMail, msg

    body = "Hi, we would love to schedule an interview for the Backend Engineer role."
    msgs = [
        msg(
            f"c{k}",
            subject=f"Interview {canary}",
            date=when,
            body=f"{body} Reference {canary}.",
            from_email=f"{canary.lower()}@globex.com",
        )
    ]
    for i in range(6):  # filler: newsletters, receipts, a recruiter ping
        msgs.append(msg(f"f{k}-{i}", subject=f"Weekly digest {i}",
                        date=when - timedelta(hours=i + 1),
                        from_email=f"news{i}@list.example", body="Top stories this week.",
                        list_id=f"<news{i}.list.example>"))  # fmt: skip
    box = SyncingFakeMail(msgs)
    return box


# -- the world ---------------------------------------------------------------------------------


@pytest.fixture
def soak(tmp_path, monkeypatch):
    from test_worker import World

    from jobpilot.hosted.crypto import KeyRing
    from jobpilot.hosted.worker import install

    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s" * 32)
    monkeypatch.setenv("ADMIN_EMAILS", "user0@x.com")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "qa-" + "k" * 40)
    monkeypatch.setenv("JOBPILOT_WEB_TESTING", "1")
    w = World(tmp_path, n=N_TENANTS)
    remove = install(w.control, keys=KeyRing.parse("k1:" + "A" * 43 + "="), clock=w.clock)
    yield w
    remove()
    w.close()


def _wire(w, monkeypatch):
    from jobpilot import cli
    from jobpilot.assistant.api import Assistant
    from jobpilot.calendar.fake import FakeCalendarProvider
    from jobpilot.hosted.worker import run_pipeline
    from jobpilot.llm import LLMClient, default_roles

    when = w.clock() - timedelta(hours=2)
    canaries, boxes, requests, kills = {}, {}, [], {}
    for k, uid in enumerate(w.users):
        canaries[uid] = f"CANARY-{k}-{uuid.uuid4().hex[:10]}"
        boxes[uid] = _inbox(canaries[uid], when, k)
        boxes[uid].now = w.clock()

    def mail_for(cfg):
        return boxes[cfg.home.name]

    def llm_for(cfg, **kw):
        return LLMClient(default_roles(cfg), transport=_model(cfg.home.name, requests, kills),
                         sleep=lambda s: None)  # fmt: skip

    monkeypatch.setattr(cli, "make_mail_provider", mail_for)
    monkeypatch.setattr(cli, "make_calendar_provider", lambda cfg: FakeCalendarProvider())
    monkeypatch.setattr(cli, "make_llm_client", llm_for)

    def assistant(cfg):
        return Assistant(cfg, llm=llm_for(cfg), mail=mail_for(cfg),
                         calendar=FakeCalendarProvider(), tracker_path=cfg.db_path,
                         clock=w.clock)  # fmt: skip

    w.worker.assistant_factory = assistant
    w.worker.pipeline_runner = run_pipeline
    w.factory = assistant
    w.kills = kills
    return canaries, boxes, requests


def _sent(box):
    return [m for m in box.messages.values() if "SENT" in m.labels]


def _buttons(w, uid, prefix="act:approve:"):
    out = []
    for p in w.fake.sent(w.chats[uid]):
        for row in (p.get("reply_markup") or {}).get("inline_keyboard", []):
            out += [b["callback_data"] for b in row if b["callback_data"].startswith(prefix)]
    return out


def _actions(w, uid):
    conn = sqlite3.connect(w.root / "users" / uid / "jobpilot.db")
    try:
        return conn.execute("SELECT id, status, approved_at, error FROM pending_actions "
                            "ORDER BY id").fetchall()  # fmt: skip
    finally:
        conn.close()


def _drain_with_background(w, worker, rounds=3):
    """Chat drains on this thread while the scheduler queues pipelines and minute ticks."""
    stop = threading.Event()

    def bg():
        while not stop.is_set():
            worker.schedule_once()
            time.sleep(0.005)

    t = threading.Thread(target=bg, daemon=True)
    t.start()
    try:
        for _ in range(rounds):
            w.drain(worker)
    finally:
        stop.set()
        t.join(5)
    worker.units.wait_idle(30)


def _ops_html(w):
    from django.http import HttpResponse
    from django.test import Client
    from web_fakes import hosted_django

    from jobpilot.hosted_web import auth, views

    real_now, views._now = views._now, w.clock  # the page's "today" is the world's
    try:
        return _ops_page(w, Client, HttpResponse, hosted_django, auth)
    finally:
        views._now = real_now


def _ops_page(w, Client, HttpResponse, hosted_django, auth):
    with hosted_django():
        c = Client()
        resp = HttpResponse()
        auth.sign_in(resp, w.users[0])  # user0@x.com is the admin
        c.cookies["jp_session"] = resp.cookies["jp_session"].value
        page = c.get("/ops")
        assert page.status_code == 200, page.status_code
        return page.content.decode()


def _trust_html(w):
    from jobpilot.hosted import admin

    got = admin.d_report(w.control, root=w.root)
    if got is not None:
        return got[1]
    rows, notes = admin.trust_rows(w.control, root=w.root)
    return admin.trust_html(rows, notes, now=w.clock())


def test_ten_tenant_soak(soak, monkeypatch, caplog):
    from test_worker import Killed

    from jobpilot.assistant import executor
    from jobpilot.hosted import linking
    from jobpilot.hosted.worker import install_log_scrubber

    w = soak
    caplog.set_level(logging.DEBUG)
    scrub = install_log_scrubber()
    caplog.handler.filters.insert(0, scrub)
    canaries, boxes, requests = _wire(w, monkeypatch)
    try:
        # 1. first sync for everyone (background lanes, 3 at a time)
        for uid in w.users:
            w.worker.units.submit(uid, "background", f"pipeline:{uid}",
                                  lambda u=uid: w.worker.pipeline_unit(u))  # fmt: skip
        assert w.worker.units.wait_idle(120)
        for uid in w.users:
            assert w.control.schedule(uid)["last_error"] is None, uid

        # 2. a burst: a proposal each, order probes, webhook replays of every update
        bursts = {}
        for uid in w.users:
            ups = [w.text(uid, "any interview emails? draft a yes to the latest one")]
            ups += [w.text(uid, f"order-probe-{i}") for i in range(4)]
            bursts[uid] = ups
        for ups in bursts.values():  # Telegram retries every delivery: all duplicates
            for u in ups:
                assert not linking.store_update(w.control, u, now=w.clock())
        w.clock.advance(minutes=16)  # pipelines are due again: they run during the burst
        for uid in w.users[:2]:  # and two of them die inside triage
            boxes[uid].add(
                _inbox(canaries[uid], w.clock(), 90 + w.users.index(uid)).messages[
                    f"c{90 + w.users.index(uid)}"
                ]
            )
            w.kills[uid] = 1
        _drain_with_background(w, w.worker)

        for uid in w.users:
            acts = _actions(w, uid)
            assert [r[1] for r in acts][:1] == ["pending"], (uid, acts)

        # 3. double taps: the real approve button twice, and a typed `send 1` on top
        for uid in w.users:
            (button,) = set(_buttons(w, uid))
            w.press(uid, button)
            w.press(uid, button)
            w.text(uid, "send 1")
        _drain_with_background(w, w.worker)

        # 4. a second proposal each, then approvals under injected deaths
        for uid in w.users:
            w.text(uid, "any interview emails? draft a yes to the latest one")
        w.drain()
        victims = w.users[:4]
        real_deliver = executor._deliver_draft
        died = set()

        def deliver_then_die(mail, draft_id, cap, cfg, now):
            res = real_deliver(mail, draft_id, cap, cfg, now)  # Gmail took it ...
            uid = cfg.home.name
            if uid == victims[0] and uid not in died:
                died.add(uid)
                raise Killed()  # ... and the process died before recording it
            return res

        monkeypatch.setattr(executor, "_deliver_draft", deliver_then_die)
        real_finish = w.control.finish_update
        finished_once = set()

        def finish_then_die(update_id, status):
            real_finish(update_id, status)
            row = w.control.conn.execute("SELECT user_id FROM telegram_updates WHERE "
                                         "update_id = ?", (update_id,)).fetchone()  # fmt: skip
            if row and row[0] == victims[1] and victims[1] not in finished_once:
                finished_once.add(victims[1])
                raise Killed()  # died after marking done, leases never released

        w.control.finish_update = finish_then_die
        from telegram_fakes import FakeTelegram

        real_call, post_died = FakeTelegram.__call__, set()

        def post_then_die(self, url, payload, timeout):
            if url.endswith("/sendMessage") and str(payload.get("chat_id")) == \
                    w.chats[victims[2]] and not post_died:  # fmt: skip
                post_died.add(victims[2])
                raise Killed()  # died while posting this tenant's reply
            return real_call(self, url, payload, timeout)

        monkeypatch.setattr(FakeTelegram, "__call__", post_then_die)
        for uid in w.users:
            approve2 = [b for b in _buttons(w, uid) if b.startswith("act:approve:2:")]
            assert approve2, (uid, w.sent_texts(w.chats[uid])[-2:])
            w.press(uid, approve2[0])
            w.press(uid, approve2[0])  # double tap again
        for _ in range(3):
            w.worker.ingress_once()
            w.worker.units.wait_idle(30)
        w.control.finish_update = real_finish
        monkeypatch.setattr(FakeTelegram, "__call__", real_call)
        monkeypatch.setattr(executor, "_deliver_draft", real_deliver)
        w.worker.shutdown(5)

        # 5. a new process: new holder, after every lease ran out
        w2 = w.new_worker(assistant_factory=w.factory)
        from jobpilot.hosted.worker import run_pipeline

        w2.pipeline_runner = run_pipeline
        w.worker = w2
        w.clock.advance(minutes=3)
        _drain_with_background(w, w2)
        w.clock.advance(minutes=6)  # executing past its lease: reconcile from Gmail
        w2.schedule_once()
        w2.units.wait_idle(30)
        w.clock.advance(minutes=20)
        _drain_with_background(w, w2)
        hits = w2.check_alarm()
        # positive controls: every injected death really happened
        assert died == {victims[0]} and finished_once == {victims[1]}
        assert post_died == {victims[2]}
        assert not any(w.kills.values())
        runs = w.control.conn.execute("SELECT count(*) FROM audit").fetchone()[0]
        assert runs >= 0
    finally:
        for lg in [logging.getLogger(), *logging.Logger.manager.loggerDict.values()]:
            for h in getattr(lg, "handlers", ()):
                h.removeFilter(scrub)
        caplog.handler.removeFilter(scrub)

    # -- 0 duplicate sends, 0 unapproved executions -------------------------------------------
    for uid in w.users:
        sent = _sent(boxes[uid])
        assert len(sent) == 2, (uid, [m.subject for m in sent], _actions(w, uid))
        acts = _actions(w, uid)
        assert acts[0][1] == "executed", (uid, acts)
        executed = [a for a in acts if a[1] == "executed"]
        assert len(executed) == len(sent), (uid, acts, len(sent))
        assert all(a[2] for a in executed)  # approved_at on every executed action
    audit = w.control.conn.execute("SELECT user_id, action_id, count(*) FROM guard_audit "
                                   "GROUP BY user_id, action_id").fetchall()  # fmt: skip
    assert all(r[2] == 1 for r in audit), [tuple(r) for r in audit]
    assert hits == []
    assert w.control.conn.execute("SELECT count(*) FROM audit WHERE event = "
                                  "'alarm:unapproved_send'").fetchone()[0] == 0  # fmt: skip

    # -- 0 duplicate texts ----------------------------------------------------------------------
    for uid in w.users:
        texts = w.sent_texts(w.chats[uid])
        acks = [t.split("\n", 1)[0] for t in texts if t.startswith("ack ")]
        assert acks == [f"ack {i}" for i in range(4)], (uid, acks)  # once each, in order
        went = [t for t in texts if "Sent" in t and "#1" in t]
        assert len(went) <= 1, (uid, went)

    # -- per-user ordering of chat turns -------------------------------------------------------
    for uid in w.users:
        seen = [int(m) for u, r in requests if u == uid
                for m in re.findall(r'"order-probe-(\d+)"', r)[-1:]]  # fmt: skip
        firsts = list(dict.fromkeys(seen))
        assert firsts == sorted(firsts) == [0, 1, 2, 3], (uid, firsts)

    # -- 0 cross-tenant leaks, on every surface ------------------------------------------------
    leaks = []
    for uid in w.users:
        others = [c for u, c in canaries.items() if u != uid]
        mine_req = [r for u, r in requests if u == uid]
        for c in others:
            if any(c in r for r in mine_req):
                leaks.append(f"LLM request of {uid[-4:]} has {c}")
            if any(c in json.dumps(p) for p in w.fake.sent(w.chats[uid])):
                leaks.append(f"telegram to {uid[-4:]} has {c}")
        for path in (w.root / "users" / uid).rglob("*"):
            if path.is_file():
                blob = path.read_bytes()
                leaks += [f"{path.relative_to(w.root)} has {c}" for c in others
                          if c.encode() in blob]  # fmt: skip
        # positive control: the tenant's own canary did reach its own surfaces
        assert any(canaries[uid] in r for r in mine_req), uid
    w.control.conn.execute("PRAGMA wal_checkpoint(FULL)")
    for path in w.root.glob("control.db*"):
        blob = path.read_bytes()
        leaks += [f"control {path.name} has {c}" for c in canaries.values() if c.encode() in blob]
    ops, trust = _ops_html(w), _trust_html(w)
    assert "spend" in ops.lower() or "$" in ops  # spend is visible in /ops
    for c in canaries.values():
        if c in ops or c.lower() in ops:
            leaks.append(f"/ops has {c}")
        if c in trust or c.lower() in trust:
            leaks.append(f"trust-report has {c}")
        if c in caplog.text or c.lower() in caplog.text:
            leaks.append(f"logs have {c}")
    assert not any(f"user{i}@x.com" in ops for i in range(N_TENANTS))  # no addresses either
    assert not leaks, leaks
    # every tenant was charged for its own LLM work
    spenders = {r[0] for r in w.control.conn.execute("SELECT user_id FROM spend_ledger "
                                                     "WHERE calls > 0")}  # fmt: skip
    assert spenders == set(w.users)
