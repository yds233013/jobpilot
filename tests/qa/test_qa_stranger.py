"""QA "stranger" pass: three invited friends walk the whole hosted journey, in process.

invite -> landing -> Continue with Google (fake Google behind the real send guard) ->
/connect -> t.me ``/start`` through the real webhook view -> worker ingress (welcome) ->
first pipeline + onboarding brief -> a schedule_meeting job with a simulated counterparty
-> approval taps (outreach, then the invite) -> /account (magic link from the bot) ->
/stop -> /delete -> deletion scan.

Each friend has a different situation: Alice has a busy inbox and runs the job, Bob has an
EMPTY inbox, Carol is in New York (and never touches the time-zone picker). Every inbox
carries its owner's canary; nothing may cross over. Fakes only: no Google, Telegram or
Anthropic traffic, no email sent, nothing under ~/.jobpilot.

Findings were pinned as ``xfail(strict=True)`` tests named after their QS-nn id in
``specs/qa_stranger.md``. Fixed ones (sprint-A: QS-01..06, 08, 09, 10) are plain tests
now; QS-11 (inbound rate limit) is still pinned.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from web_fakes import (
    BASE,
    BOT,
    KEYS,
    WEBHOOK_SECRET,
    hosted_django,
    hosted_env,
    install_fake_google,
)

pytest.importorskip("django")
HDR = "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN"
HOST = BASE.removeprefix("https://")


# -- the world ------------------------------------------------------------------------------------


def _model(uid, log):
    """Triage answers that parse; chat turns that start a schedule_meeting job on "call
    with <addr>"; the J1 reader picks slot 1 when the counterparty says so."""
    from phase2_helpers import json_response, response, tool_response, triage_obj

    def transport(req):
        log.append((uid, json.dumps(req)))
        fmt = (req.get("output_config") or {}).get("format")
        if fmt:
            if "slot_number" in json.dumps(fmt):
                return json_response({"decision": "picked_slot", "slot_number": 1,
                                      "evidence": "The first time works for me.",
                                      "confidence": 0.97})  # fmt: skip
            return json_response(triage_obj(action_needed="reply"))
        last = req["messages"][-1]
        content = last["content"] if isinstance(last["content"], list) else []
        results = [b for b in content if b.get("type") == "tool_result"]
        said = last["content"] if isinstance(last["content"], str) else " ".join(
            b.get("text", "") for b in content if b.get("type") == "text")  # fmt: skip
        if req.get("tools") and not results and "call with" in said:
            who = re.search(r"call with (\S+@\S+)", said).group(1)
            return tool_response(("start_job", {
                "kind": "schedule_meeting", "counterparty_email": who,
                "counterparty_name": "Priya", "title": "Intro call", "duration": 30,
                "window": "next_week", "thread_id": None, "notes": None}))  # fmt: skip
        return response([{"type": "text", "text": "Done."}], model=req["model"])

    return transport


@pytest.fixture
def world(tmp_path, monkeypatch):
    from test_worker import World

    from jobpilot import cli
    from jobpilot.assistant.api import Assistant
    from jobpilot.calendar.fake import FakeCalendarProvider
    from jobpilot.hosted.crypto import KeyRing
    from jobpilot.hosted.worker import install, run_pipeline
    from jobpilot.hosted_web import views
    from jobpilot.llm import LLMClient, default_roles

    hosted_env(monkeypatch, tmp_path)
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "qa-stranger-" + "k" * 40)
    google = install_fake_google(monkeypatch)
    root = tmp_path / "data"
    w = World(root, n=0)
    ring = KeyRing.parse(KEYS)
    w.worker.keys = ring
    w.revoked = []
    w.worker.revoker = lambda raw: w.revoked.append(raw) or True
    remove = install(w.control, keys=ring, clock=w.clock)
    monkeypatch.setattr(views, "_now", w.clock)

    w.boxes, w.calendars, w.requests = {}, {}, []

    def mail_for(cfg):
        return w.boxes[w.email_of[cfg.home.name]]

    def cal_for(cfg):
        return w.calendars.setdefault(cfg.home.name, FakeCalendarProvider())

    def llm_for(cfg, **kw):
        return LLMClient(default_roles(cfg), transport=_model(cfg.home.name, w.requests),
                         sleep=lambda s: None)  # fmt: skip

    monkeypatch.setattr(cli, "make_mail_provider", mail_for)
    monkeypatch.setattr(cli, "make_calendar_provider", cal_for)
    monkeypatch.setattr(cli, "make_llm_client", llm_for)
    w.worker.assistant_factory = lambda cfg: Assistant(
        cfg, llm=llm_for(cfg), mail=mail_for(cfg), calendar=cal_for(cfg),
        tracker_path=cfg.db_path, clock=w.clock)  # fmt: skip
    w.worker.pipeline_runner = run_pipeline
    w.worker.notifier_factory = None
    w.email_of = {}
    w.google = google
    w.data = root
    with hosted_django():
        yield w
    remove()
    w.close()


def _inbox(w, email, canary, *, empty=False):
    from phase2_helpers import SyncingFakeMail, msg

    when = w.clock() - timedelta(hours=3)
    msgs = [] if empty else [
        msg(f"{canary}-1", subject=f"Interview {canary}", date=when,
            from_email=f"{canary.lower()}@globex.com", from_name="Riley Recruiter",
            body=f"We would love to schedule an interview. Ref {canary}.", to=(email,)),
        msg(f"{canary}-2", subject="Weekly digest", date=when - timedelta(hours=1),
            from_email="news@list.example", body="Top stories.", list_id="<n.list.example>",
            to=(email,)),
    ]  # fmt: skip
    box = SyncingFakeMail(msgs)
    box.now = w.clock()
    box.me = email
    return box


class Browser:
    def __init__(self):
        from django.test import Client

        self.c = Client(enforce_csrf_checks=True)
        self.c.get("/")

    def get(self, path, data=None):
        return self.c.get(path, data)

    def post(self, path, data=None):
        data = dict(data or {})
        data["csrfmiddlewaretoken"] = self.c.cookies["csrftoken"].value
        return self.c.post(path, data)


def _hook(w, update):
    from django.test import Client

    resp = Client().post("/telegram/webhook", json.dumps(update),
                         content_type="application/json", **{HDR: WEBHOOK_SECRET})  # fmt: skip
    assert resp.status_code == 200
    return update


def _say(w, chat, text):
    return _hook(w, w.fake.text(text, chat_id=chat))


def _press(w, chat, data):
    return _hook(w, w.fake.press(data, chat_id=chat))


def _buttons(w, chat, prefix=""):
    out = []
    for p in w.fake.sent(chat):
        for row in (p.get("reply_markup") or {}).get("inline_keyboard", []):
            out += [b["callback_data"] for b in row if b["callback_data"].startswith(prefix)]
    return out


def _tick(w, minutes=1, rounds=1):
    for _ in range(rounds):
        w.clock.advance(minutes=minutes)
        w.worker.schedule_once()
        w.worker.units.wait_idle(30)
        w.drain()


def _sign_up(w, email, chat, *, canary, empty=False):
    """The web half of onboarding, exactly as a friend clicks it. Returns (browser, uid)."""
    from jobpilot.hosted.admin import add_invite
    from jobpilot.hosted.control import ControlDB, control_path

    c = ControlDB.open(control_path())
    add_invite(c, email, invited_by="founder", now=w.clock())
    c.close()
    w.boxes[email] = _inbox(w, email, canary, empty=empty)

    b = Browser()
    landing = b.get("/").content.decode()
    assert "Continue with Google" in landing and "/help" in landing
    start = b.post("/oauth/start")
    assert start.status_code == 302 and start["Location"].startswith("https://accounts.google.com/")
    q = parse_qs(urlsplit(start["Location"]).query)
    code = f"4/0A-{uuid.uuid4().hex}"
    w.google.codes.add(code)
    w.google.email = email
    cb = b.get("/oauth/callback", {"state": q["state"][0], "code": code})
    assert cb.status_code == 303 and cb["Location"] == "/connect", cb.content[:300]
    page = b.get("/connect").content.decode()
    assert "One more step" in page
    page = b.post("/connect").content.decode()
    token = re.search(r"\?start=([A-Za-z0-9_-]{32})", page).group(1)
    assert f"https://t.me/{BOT}?start={token}" in page
    uid = w.control.conn.execute("SELECT user_id FROM users WHERE google_email = ?",
                                 (email,)).fetchone()[0]  # fmt: skip
    w.email_of[uid] = email
    # the friend taps Open Telegram, then Start: Telegram sends "/start <token>"
    _say(w, chat, f"/start {token}")
    w.drain()
    return b, uid


def _scan(root, needle: str) -> list[str]:
    hits = []
    for p in root.rglob("*"):
        if p.is_file() and needle.lower().encode() in p.read_bytes().lower():
            hits.append(str(p.relative_to(root)))
    return hits


# -- the journey ------------------------------------------------------------------------------


def test_three_friends_walk_the_whole_hosted_journey(world):
    w = world
    people = {
        "alice": ("alice@gmail.com", "7101", f"CANARY-ALICE-{uuid.uuid4().hex[:10]}", False),
        "bob": ("bob@gmail.com", "7102", f"CANARY-BOB-{uuid.uuid4().hex[:10]}", True),
        "carol": ("carol@gmail.com", "7103", f"CANARY-CAROL-{uuid.uuid4().hex[:10]}", False),
    }
    ids, browsers = {}, {}
    for name, (email, chat, canary, empty) in people.items():
        browsers[name], ids[name] = _sign_up(w, email, chat, canary=canary, empty=empty)
        texts = w.sent_texts(chat)
        assert len(texts) == 1 and "linked to your Google account" in texts[0], texts
        assert "all set" in browsers[name].get("/connect").content.decode()

    # first pipeline for everyone, then minute ticks: the onboarding brief arrives
    _tick(w, minutes=1, rounds=3)
    for name, (_email, chat, _canary, empty) in people.items():
        texts = w.sent_texts(chat)
        assert len(texts) >= 2, (name, texts)
        if empty:
            assert any("nothing needs you right now" in t for t in texts), texts
        else:
            assert any("What needs you" in t for t in texts), texts

    # Alice: a schedule_meeting job with a simulated counterparty
    a_email, a_chat, a_canary, _ = people["alice"]
    priya = "priya@globex-partners.com"
    _say(w, a_chat, f"set up a 30 min call with {priya} next week")
    w.drain()
    offer = _buttons(w, a_chat, "act:approve:")
    assert offer, w.sent_texts(a_chat)[-3:]
    _press(w, a_chat, offer[-1])
    w.drain()
    sent = [m for m in w.boxes[a_email].messages.values() if "SENT" in m.labels]
    assert len(sent) == 1 and sent[0].to == [priya], sent
    _tick(w, minutes=2)
    from phase2_helpers import msg

    w.boxes[a_email].add(msg("priya-r1", thread_id=sent[0].thread_id, from_email=priya,
                             from_name="Priya", subject="Re: Intro call",
                             body="The first time works for me.", date=w.clock(),
                             to=(a_email,)))  # fmt: skip
    _tick(w, minutes=6, rounds=2)
    invite = [d for d in _buttons(w, a_chat, "act:approve:") if d not in offer]
    assert invite, w.sent_texts(a_chat)[-4:]
    _press(w, a_chat, invite[-1])
    w.drain()
    events = [e for e in w.calendars[ids["alice"]].events if e.attendees]
    assert len(events) == 1 and tuple(events[0].attendees) == (priya,), events

    # /account from the bot: a magic link that works on the web
    _say(w, a_chat, "/account")
    w.drain()
    link = re.search(r"https://\S+/login/(\S+)", w.sent_texts(a_chat)[-1]).group(1)
    fresh = Browser()
    assert fresh.get(f"/login/{link}").status_code == 200
    assert fresh.post(f"/login/{link}").status_code == 303
    acct = fresh.get("/account").content.decode()
    assert a_email in acct and "Linked" in acct and "daily limit" in acct

    # isolation: nobody's canary in anyone else's texts, folder or LLM requests
    for name, (_email, _chat, canary, _) in people.items():
        for other, (_, ochat, _, _) in people.items():
            if other == name:
                continue
            assert not any(canary in t for t in w.sent_texts(ochat)), (name, other)
            assert _scan(w.data / "users" / ids[other], canary) == [], (name, other)
        assert not any(canary in r for u, r in w.requests if u != ids[name]), name

    # Carol: /stop, then /delete
    c_email, c_chat, c_canary, _ = people["carol"]
    _say(w, c_chat, "/stop")
    w.drain()
    assert "Paused" in w.sent_texts(c_chat)[-1]
    w.clock.advance(minutes=11)  # past the stranger-refusal throttle
    _say(w, c_chat, "/delete")
    w.drain()
    # (QS-03: that /delete is answered as a stranger is pinned in its own test)
    assert w.control.get_user(ids["carol"]).status == "paused"

    # Alice deletes from Telegram, Bob from the web account page
    _say(w, a_chat, "/delete")
    w.drain()
    (data,) = _buttons(w, a_chat, "acct:del:")
    _press(w, a_chat, data)
    w.drain()
    b_email, b_chat, b_canary, _ = people["bob"]
    bb = browsers["bob"]
    assert "Delete my data" in bb.get("/account").content.decode()
    confirm = bb.post("/account/delete").content.decode()
    assert "delete-confirm" in confirm
    gone = bb.post("/account/delete-confirm")
    assert gone.status_code == 200
    for _ in range(3):
        _tick(w, minutes=1)

    for name in ("alice", "bob"):
        uid = ids[name]
        email, chat, canary, _ = people[name]
        assert w.control.get_user(uid) is None
        assert not (w.data / "users" / uid).exists()
        w.control.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        assert _scan(w.data, canary) == [], (name, _scan(w.data, canary))
        # only the audit trail (kept by design: ids, no content) may still name the id
        assert set(_scan(w.data, uid)) <= {"control.db"}, _scan(w.data, uid)
        for t in (
            "users",
            "google_tokens",
            "telegram_links",
            "link_tokens",
            "spend_ledger",
            "user_schedule",
            "telegram_updates",
        ):
            n = w.control.conn.execute(f"SELECT count(*) FROM {t} WHERE user_id = ?",
                                       (uid,)).fetchone()[0]  # fmt: skip
            assert n == 0, (name, t)
    # the deletion confirmation went to the chat that pressed the button
    assert any("Goodbye" in t for t in w.sent_texts(a_chat))
    assert len(w.revoked) == 2
    import os

    if os.environ.get("QA_DUMP"):
        for n, (_, ch, _, _) in people.items():
            print("=====", n)
            for p in w.fake.sent(ch):
                print("---", p["text"], (p.get("reply_markup") or {}).get("inline_keyboard"))
    # Carol is untouched by the others' deletes (paused, data kept)
    assert w.control.get_user(ids["carol"]).status == "paused"
    assert (w.data / "users" / ids["carol"] / "jobpilot.db").exists()


# -- findings pinned as tests (ids from specs/qa_stranger.md) ----------------------------------


def _first_texts(w, *, at=None, minutes=3):
    """One friend (Alice, recruiter mail in the inbox) signs up; the texts of her first
    few minutes."""
    if at is not None:
        w.clock.now = at
    _b, uid = _sign_up(w, "alice@gmail.com", "7201", canary="CANARY-A1")
    _tick(w, minutes=1, rounds=minutes)
    return uid, w.sent_texts("7201")


@pytest.mark.parametrize("utc_hour", [
    pytest.param(17, id="10am-LA"),
    pytest.param(22, id="3pm-LA"),
])  # fmt: skip
def test_qs04_signup_texts_one_brief_not_two(world, utc_hour):
    """QS-04 (fixed): a friend who signs up inside the morning-brief window used to get
    the onboarding brief and, a minute later, a second "Good morning! Here's your day."
    with a "1 suggestion to confirm." she can't act on. Now the onboarding brief stands
    in for today's, and hosted briefs never count suggestions. At 3 PM: one brief too."""
    from datetime import UTC, datetime

    _uid, texts = _first_texts(world, at=datetime(2026, 10, 31, utc_hour, 0, tzinfo=UTC))
    if os.environ.get("QA_DUMP"):
        print(texts)
    briefs = [t for t in texts if "Good morning" in t or "What needs you" in t
              or "nothing needs you" in t]  # fmt: skip
    assert len(briefs) == 1 and not any("suggestion to confirm" in t for t in texts), texts


def test_qs02_new_user_gets_her_google_calendar_time_zone_and_is_told(world):
    """QS-02 (fixed): Carol lives in New York. Her zone comes from her Google Calendar
    settings at sign-up; the welcome and the "all set" page say which zone is in use and
    how to change it."""
    w = world
    w.google.calendar_tz = "America/New_York"
    b, uid = _sign_up(w, "carol@gmail.com", "7203", canary="CANARY-C1")
    assert w.control.get_user(uid).timezone == "America/New_York"
    welcome = w.sent_texts("7203")[0]
    assert "time zone" in welcome and "Eastern time" in welcome and "/account" in welcome
    page = b.get("/connect").content.decode()
    assert "all set" in page and "Eastern time (New York)" in page
    assert 'action="/account/timezone"' in page


def test_qs02_without_a_calendar_zone_the_friend_is_told_and_can_pick(world):
    """No zone from Google: the default is used, but never silently."""
    w = world
    b, uid = _sign_up(w, "dana@gmail.com", "7204", canary="CANARY-D1")
    assert w.control.get_user(uid).timezone == "America/Los_Angeles"
    assert "Pacific time" in w.sent_texts("7204")[0]
    tok = b.c.cookies["csrftoken"].value
    assert b.c.post("/account/timezone", {"timezone": "America/Chicago",
                                          "csrfmiddlewaretoken": tok}).status_code == 303
    assert w.control.get_user(uid).timezone == "America/Chicago"


xfail = pytest.mark.xfail(strict=True)


def test_qs03_after_stop_delete_is_unreachable_without_resuming_mail_reading(world):
    """QS-03 (fixed): signing in again after /stop used to RESUME the account (and the
    next scheduler pass read her mail) before she could reach Delete. Now sign-in leaves
    her paused on the account page, with Resume or Delete."""
    w = world
    b, uid = _sign_up(w, "carol@gmail.com", "7303", canary="CANARY-C3")
    _tick(w, minutes=1, rounds=2)
    _say(w, "7303", "/stop")
    w.drain()
    runs_before = w.control.schedule(uid)["last_ok_at"]
    # Carol wants her data gone: she signs in again as the STOPPED text suggests
    start = b.post("/oauth/start")
    q = parse_qs(urlsplit(start["Location"]).query)
    w.google.codes.add("4/0A-carol-again")
    w.google.email = "carol@gmail.com"
    assert b.get("/oauth/callback", {"state": q["state"][0], "code": "4/0A-carol-again"}
                 ).status_code == 303  # fmt: skip
    w.clock.advance(minutes=20)
    w.worker.schedule_once()
    w.worker.units.wait_idle(30)
    resumed = w.control.get_user(uid).status == "active"
    read_again = w.control.schedule(uid)["last_ok_at"] != runs_before
    assert not resumed and not read_again, (resumed, read_again)
    page = b.get("/account").content.decode()
    assert "JobPilot is paused" in page and "Delete my data" in page and "Resume" in page
    assert "delete-confirm" in b.post("/account/delete").content.decode()


def test_qs03_delete_from_telegram_still_works_after_stop(world):
    """QS-03 (fixed): after /stop, the same chat can still send /delete and press the
    button; nothing resumes and no mail is read. Other texts get a short paused note,
    not the stranger reply."""
    w = world
    _b, uid = _sign_up(w, "erin@gmail.com", "7304", canary="CANARY-E3")
    _tick(w, minutes=1, rounds=2)
    _say(w, "7304", "/stop")
    w.drain()
    assert "send /delete here" in w.sent_texts("7304")[-1]
    runs_before = w.control.schedule(uid)["last_ok_at"]
    requests_before = len(w.requests)
    _say(w, "7304", "hello?")
    w.drain()
    assert "paused" in w.sent_texts("7304")[-1] and "invite" not in w.sent_texts("7304")[-1]
    _say(w, "7304", "/delete")
    w.drain()
    (data,) = _buttons(w, "7304", "acct:del:")
    assert w.control.get_user(uid).status == "paused"
    _press(w, "7304", data)
    w.drain()
    assert w.control.get_user(uid).status == "deleting"
    _tick(w, minutes=1, rounds=2)
    assert w.control.get_user(uid) is None and not (w.data / "users" / uid).exists()
    assert len(w.requests) == requests_before, "no LLM call after /stop"
    assert any("Goodbye" in t or "deleted" in t for t in w.sent_texts("7304")[-2:])
    assert w.control.conn.execute("SELECT count(*) FROM stopped_chats").fetchone()[0] == 0
    assert runs_before is not None


def test_qs03_stopped_chat_only_reaches_its_own_paused_user(world):
    """Isolation: another chat's /delete after someone's /stop is a stranger's."""
    w = world
    _b, uid = _sign_up(w, "finn@gmail.com", "7305", canary="CANARY-F3")
    _tick(w, minutes=1)
    _say(w, "7305", "/stop")
    w.drain()
    _say(w, "7399", "/delete")
    w.drain()
    assert _buttons(w, "7399", "acct:del:") == []
    assert "invite" in w.sent_texts("7399")[-1]
    assert w.control.get_user(uid).status == "paused"


def test_qs01_preflight_rejects_a_malformed_token_key(tmp_path, monkeypatch):
    """`jobpilot-hosted check` says "ready" with TOKEN_ENC_KEYS=notakey (or a 5-byte key),
    and with a TELEGRAM_WEBHOOK_SECRET Telegram will refuse. The first friend then
    grants Google access and gets a 500 on /oauth/callback (see the next test)."""
    from jobpilot.hosted_web.supervise import REQUIRED_ENV, preflight

    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    env = {k: "x" for k in REQUIRED_ENV} | {
        "JOBPILOT_HOSTED": "1", "PUBLIC_BASE_URL": "https://jp.example.test",
        "TOKEN_ENC_KEYS": "notakey", "TELEGRAM_WEBHOOK_SECRET": "has spaces & bang!"}  # fmt: skip
    problems = preflight(env, worker=False)
    assert any("TOKEN_ENC_KEYS" in p for p in problems), problems
    assert any("TELEGRAM_WEBHOOK_SECRET" in p for p in problems), problems




def test_qs01_preflight_accepts_good_values(tmp_path, monkeypatch):
    from jobpilot.hosted_web.supervise import REQUIRED_ENV, preflight

    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    env = {k: "x" for k in REQUIRED_ENV} | {
        "JOBPILOT_HOSTED": "1", "PUBLIC_BASE_URL": "https://jp.example.test",
        "TOKEN_ENC_KEYS": KEYS, "TELEGRAM_WEBHOOK_SECRET": WEBHOOK_SECRET}  # fmt: skip
    assert preflight(env, worker=False) == []
    for bad in ("k1:c2hvcnQ=", "k1:" + "A" * 43 + "=,k1:" + "B" * 43 + "="):
        assert any("TOKEN_ENC_KEYS" in p for p in preflight(env | {"TOKEN_ENC_KEYS": bad},
                                                              worker=False))  # fmt: skip


def test_qs01_bad_key_after_google_consent_is_friendly_and_revoked(world, monkeypatch):
    """QS-01 (fixed): with a broken key the friend used to get Django's bare 500 after
    granting Google access, and the grant stayed. Now: a JobPilot page, nothing stored,
    the grant revoked."""
    from django.test import Client

    from jobpilot.hosted.admin import add_invite
    from jobpilot.hosted.control import ControlDB, control_path

    monkeypatch.setenv("TOKEN_ENC_KEYS", "notakey")
    c = ControlDB.open(control_path())
    add_invite(c, "dave@gmail.com", invited_by="founder", now=world.clock())
    c.close()
    b = Client(raise_request_exception=False)
    b.get("/")
    start = b.post("/oauth/start", {"csrfmiddlewaretoken": b.cookies["csrftoken"].value})
    q = parse_qs(urlsplit(start["Location"]).query)
    world.google.codes.add("4/0A-dave-code")
    world.google.email = "dave@gmail.com"
    resp = b.get("/oauth/callback", {"state": q["state"][0], "code": "4/0A-dave-code"})
    text = resp.content.decode()
    assert resp.status_code == 503, text[-900:]
    assert "JobPilot" in text and "access to your Google account has been removed" in text
    assert any("revoke" in u for _m, u, _f in world.google.requests)
    for t in ("users", "google_tokens"):
        assert world.control.conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0


def test_qs05_google_account_without_gmail_gets_an_actionable_message(world, monkeypatch):
    """A Google account that has no Gmail (e.g. a Google account made on a work or Yahoo
    address): users.getProfile fails. She is told "Couldn't read your Gmail address.
    Please try again." (retrying never helps) and her grant is left in place at Google."""
    from web_fakes import _Resp

    from jobpilot.hosted.admin import add_invite
    from jobpilot.hosted.control import ControlDB, control_path

    g = world.google
    real = g.request

    def no_gmail(uri, method="GET", body=None, headers=None, *a, **kw):
        if "/gmail/v1/users/me/profile" in uri:
            g.requests.append((method, "gmail profile", {}))
            return (
                _Resp(400),
                b'{"error": {"code": 400, "message": "Mail service not enabled",'
                b' "status": "FAILED_PRECONDITION"}}',
            )
        return real(uri, method, body, headers, *a, **kw)

    monkeypatch.setattr(g, "request", no_gmail)
    c = ControlDB.open(control_path())
    add_invite(c, "erin@yahoo.com", invited_by="founder", now=world.clock())
    c.close()
    b = Browser()
    start = b.post("/oauth/start")
    q = parse_qs(urlsplit(start["Location"]).query)
    g.codes.add("4/0A-erin-code")
    page = b.get("/oauth/callback", {"state": q["state"][0], "code": "4/0A-erin-code"})
    text = page.content.decode()
    assert page.status_code == 400 and "try again" in text
    revoked = [r for r in g.requests if "revoke" in r[1]]
    assert "Gmail" in text and "needs a Gmail" in text.replace("requires", "needs"), text
    assert revoked, "the grant of a sign-in we refused is left at Google (like QA-07)"



def test_qs06_missing_permission_page_names_permissions_not_scope_urls(world):
    from jobpilot.hosted.admin import add_invite
    from jobpilot.hosted.control import ControlDB, control_path

    c = ControlDB.open(control_path())
    add_invite(c, "fay@gmail.com", invited_by="founder", now=world.clock())
    c.close()
    world.google.email = "fay@gmail.com"
    world.google.scope = "https://www.googleapis.com/auth/gmail.readonly"
    b = Browser()
    q = parse_qs(urlsplit(b.post("/oauth/start")["Location"]).query)
    world.google.codes.add("4/0A-fay-code")
    text = b.get(
        "/oauth/callback", {"state": q["state"][0], "code": "4/0A-fay-code"}
    ).content.decode()
    assert "permission was left unticked" in text
    assert "googleapis.com" not in text, "raw scope URLs (and they overflow a phone screen)"



def test_qs09_error_pages_are_jobpilot_pages_not_django_defaults(world):
    """404 (a mistyped or trailing-slash URL), 405 (re-opening /account/delete), 403
    CSRF (cookies blocked, an in-app browser) are Django's bare pages; the CSRF one is a
    developer explanation about Referer headers."""
    from django.test import Client

    c = Client(enforce_csrf_checks=True)
    pages = {"404": c.get("/connect/"), "405": c.get("/account/delete"),
             "403": c.post("/oauth/start", {})}  # fmt: skip
    bare = {k: r.status_code for k, r in pages.items() if b"JobPilot" not in r.content}
    assert bare == {}, bare
    # (fixed) re-opening the confirm page's URL goes back to the account page
    assert pages["405"].status_code == 302 and pages["405"]["Location"] == "/account"
    assert pages["404"].status_code == 404 and b"Page not found" in pages["404"].content
    assert pages["403"].status_code == 403 and b"blocked a cookie" in pages["403"].content
    assert b"Referer" not in pages["403"].content
    other = c.get("/account/delete-confirm")
    assert other.status_code == 405 and b"JobPilot" in other.content


def test_qs09_a_server_error_is_a_jobpilot_page(world, monkeypatch):
    from django.test import Client

    from jobpilot.hosted_web import views

    def boom(request):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(views, "help_page", boom)
    from django.urls import clear_url_caches

    import jobpilot.hosted_web.urls as urls

    monkeypatch.setattr(urls.urlpatterns[1], "callback", boom)
    clear_url_caches()
    resp = Client(raise_request_exception=False).get("/help")
    assert resp.status_code == 500
    assert b"JobPilot" in resp.content and b"Something went wrong" in resp.content
    assert b"kaboom" not in resp.content



def test_qs08_help_and_account_pages_fit_a_phone():
    """dl.status is `grid-template-columns: max-content 1fr` with no narrow-screen rule:
    on a 375 px phone the help page's "If something goes wrong" answers are pushed off
    screen (page 471 px wide; measured with headless Chromium), and a long address or
    the missing-permission scope URLs overflow too."""
    from pathlib import Path

    import jobpilot.hosted_web as hw

    css = (Path(hw.__file__).parent / "templates" / "site.css").read_text()
    narrow = css[css.index("@media (max-width: 520px)") :]
    narrow = narrow[: narrow.index("}", narrow.index("{") + 1) + 1]
    assert "dl.status" in narrow or "overflow-wrap" in css, narrow



def test_qs10_invite_matches_the_gmail_address_however_the_friend_spelled_it(world):
    """The founder invites what the friend told him ("jane.doe@gmail.com"); Google reports
    the account as "janedoe@gmail.com" (same mailbox: Gmail ignores dots). Refused as
    not invited."""
    from jobpilot.hosted.admin import add_invite
    from jobpilot.hosted.control import ControlDB, control_path

    c = ControlDB.open(control_path())
    add_invite(c, "jane.doe@gmail.com", invited_by="founder", now=world.clock())
    c.close()
    world.google.email = "janedoe@gmail.com"
    b = Browser()
    q = parse_qs(urlsplit(b.post("/oauth/start")["Location"]).query)
    world.google.codes.add("4/0A-jane-code")
    resp = b.get("/oauth/callback", {"state": q["state"][0], "code": "4/0A-jane-code"})
    assert resp.status_code == 303, resp.status_code



def test_qs11_inbound_rate_limit_per_user(world):
    """Architecture: 20 msgs / 10 min and 200 / day inbound per user. Not implemented: 30
    texts in one minute all reach the Assistant (each one an LLM turn; only the $ cap
    stops it)."""
    w = world
    _b, uid = _sign_up(w, "gus@gmail.com", "7311", canary="CANARY-G")
    _tick(w, minutes=1, rounds=2)

    def chat_turns():
        return sum(1 for u, r in w.requests if u == uid and '"tools"' in r)

    before = chat_turns()
    for i in range(30):
        _say(w, "7311", f"hello {i}?")
    w.drain()
    assert chat_turns() - before <= 20, (before, chat_turns())


test_qs11_inbound_rate_limit_per_user = xfail(test_qs11_inbound_rate_limit_per_user)


def test_deleted_friend_can_sign_up_again_fresh(world):
    """Delete keeps the invite (by design), so the same friend can come back: a new
    user id, an empty home, nothing of the old account."""
    w = world
    b, uid = _sign_up(w, "hal@gmail.com", "7321", canary="CANARY-H")
    _tick(w, minutes=1, rounds=2)
    b.post("/account/delete")
    b.post("/account/delete-confirm")
    _tick(w, minutes=1, rounds=2)
    assert w.control.get_user(uid) is None
    b2, uid2 = _sign_up(w, "hal@gmail.com", "7321", canary="CANARY-H2", empty=True)
    assert uid2 != uid
    assert any("linked to your Google account" in t for t in w.sent_texts("7321")[-2:])
    _tick(w, minutes=1, rounds=2)
    w.control.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert _scan(w.data, "CANARY-H-1") == []
    assert not (w.data / "users" / uid).exists()


def _paused_before_v5(w, email, chat, canary):
    """A friend who /stopped under the pre-v5 code: paused and unlinked, with NO
    stopped_chats row (what the old stop_user left behind)."""
    _b, uid = _sign_up(w, email, chat, canary=canary)
    _say(w, chat, "hi")
    _tick(w, minutes=1, rounds=2)
    _say(w, chat, "/stop")
    w.drain()
    w.control.conn.execute("DELETE FROM stopped_chats WHERE user_id = ?", (uid,))
    assert w.control.get_user(uid).status == "paused" and w.control.chat_id_for(uid) is None
    return uid


def test_n2_user_paused_before_the_deploy_can_delete_from_telegram(world):
    """N2: users paused before control.db v5 have no stopped_chats row. The worker's
    start-up backfill recovers their own chat (read-only, from their tenant DB), so
    /delete there works; nothing resumes and no mail is read."""
    w = world
    uid = _paused_before_v5(w, "gina@gmail.com", "7401", "CANARY-G4")
    _say(w, "7401", "/delete")
    w.drain()
    assert _buttons(w, "7401", "acct:del:") == []  # the bug: a stranger's reply
    assert w.worker.backfill_stopped_chats() == 1
    assert w.worker.backfill_stopped_chats() == 0  # idempotent
    requests_before = len(w.requests)
    _say(w, "7401", "/delete")
    w.drain()
    (data,) = _buttons(w, "7401", "acct:del:")
    assert w.control.get_user(uid).status == "paused"
    _press(w, "7401", data)
    w.drain()
    assert w.control.get_user(uid).status == "deleting"
    _tick(w, minutes=1, rounds=2)
    assert w.control.get_user(uid) is None
    assert len(w.requests) == requests_before, "no LLM call for a paused user"


def test_n2_backfill_keeps_the_stopped_chat_guarantees(world):
    """Only that user's own private chat: another chat, a spoofed sender, a group, or a
    chat now linked to someone else never reaches the paused user."""
    w = world
    uid = _paused_before_v5(w, "hal@gmail.com", "7402", "CANARY-H4")
    assert w.worker.backfill_stopped_chats() == 1
    for upd in (w.fake.text("/delete", chat_id="7499"),
                w.fake.text("/delete", chat_id="7402", user_id="7499"),
                w.fake.text("/delete", chat_id="7402", chat_type="group")):
        _hook(w, upd)
        w.drain()
    assert _buttons(w, "7499", "acct:del:") == [] and _buttons(w, "7402", "acct:del:") == []
    assert w.control.get_user(uid).status == "paused"


def test_n2_backfill_skips_a_chat_that_is_linked_or_ambiguous(world):
    from jobpilot.hosted.linking import backfill_stopped_chats
    from jobpilot.hosted.tenancy import tenant_home

    w = world
    a = _paused_before_v5(w, "ivy@gmail.com", "7403", "CANARY-I4")
    _b, other = _sign_up(w, "jo@gmail.com", "7404", canary="CANARY-J4")
    # a's tenant DB names a chat that is now someone else's linked chat -> not remembered
    conn = sqlite3.connect(tenant_home(a, w.data) / "jobpilot.db")
    conn.execute("UPDATE assistant_conversations SET chat_id = '7404'")
    conn.commit()
    assert backfill_stopped_chats(w.control, now=w.clock(), root=w.data) == 0
    # two different chats -> ambiguous -> not remembered
    conn.execute("UPDATE assistant_conversations SET chat_id = '7403'")
    conn.execute("INSERT INTO assistant_conversations (chat_id, created_at, updated_at) "
                 "VALUES ('7405', '2026-10-31', '2026-10-31')")
    conn.commit()
    conn.close()
    assert backfill_stopped_chats(w.control, now=w.clock(), root=w.data) == 0
    assert w.control.conn.execute("SELECT count(*) FROM stopped_chats").fetchone()[0] == 0
    assert w.control.chat_id_for(other) == "7404"


def _morning_briefs(texts):
    return [t for t in texts if "Good morning" in t or "nothing needs you this morning" in t]


@pytest.mark.parametrize("utc_hour,utc_minute,morning_briefs", [
    pytest.param(8, 0, 1, id="1am-LA-gets-that-mornings-brief"),
    pytest.param(11, 30, 1, id="4:30am-LA-gets-that-mornings-brief"),
    pytest.param(14, 30, 0, id="7:30am-LA-onboarding-stands-in"),
])  # fmt: skip
def test_n1_small_hours_signup_still_gets_that_mornings_brief(world, utc_hour, utc_minute,
                                                              morning_briefs):  # fmt: skip
    """N1: signing up at 1 AM used to mark that morning's brief as sent, so the first
    "Good morning" came ~31 h later. Now only a sign-up in the hour before the brief (or
    inside its window) counts as today's brief; never two in a row (QS-04)."""
    from datetime import UTC, datetime

    w = world
    _uid, first = _first_texts(w, at=datetime(2026, 10, 31, utc_hour, utc_minute, tzinfo=UTC))
    onboarding = [t for t in first if "What needs you" in t or "nothing needs you" in t]
    assert len(onboarding) == 1 and not _morning_briefs(first), first
    n = len(first)
    w.clock.now = datetime(2026, 10, 31, 15, 5, tzinfo=UTC)  # 8:05 AM in Los Angeles
    _tick(w, minutes=1, rounds=3)
    later = w.sent_texts("7201")[n:]
    assert len(_morning_briefs(later)) == morning_briefs, later
    w.clock.now = datetime(2026, 10, 31, 18, 0, tzinfo=UTC)  # 11 AM: still one at most
    _tick(w, minutes=1, rounds=2)
    assert len(_morning_briefs(w.sent_texts("7201")[n:])) == morning_briefs
