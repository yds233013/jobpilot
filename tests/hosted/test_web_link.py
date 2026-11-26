"""B2: link tokens, ``/connect``, the bot's ``/start <token>``, ``/login/<token>``.

Done test (review): the token works once, expires at 15 min, and a GET doesn't consume
it; a second chat can't link to the same user; one chat can't link to two users. Plus
onboarding's first text (no LLM, no Google) comes straight back from the link."""

from __future__ import annotations

import json
import time
from datetime import timedelta

import pytest
from telegram_fakes import FakeTelegram
from web_fakes import BOT, NOW, WEBHOOK_SECRET, hosted_django, hosted_env

from jobpilot.hosted import linking
from jobpilot.hosted.control import ControlDB, control_path, secret_hash

pytest.importorskip("django")
ALICE, BOB = "u_" + "a" * 26, "u_" + "b" * 26
ALICE_CHAT, BOB_CHAT = "5001", "5002"


@pytest.fixture
def ctrl(monkeypatch, tmp_path):
    hosted_env(monkeypatch, tmp_path)
    c = ControlDB.open(control_path())
    for uid, email in ((ALICE, "alice@example.com"), (BOB, "bob@example.com")):
        c.conn.execute("INSERT INTO users (user_id, google_email, status, created_at, "
                       "daily_usd_cap) VALUES (?, ?, 'active', ?, 5)",
                       (uid, email, NOW.isoformat()))  # fmt: skip
    yield c
    c.close()


@pytest.fixture
def web(ctrl, monkeypatch):
    from django.test import Client

    from jobpilot.hosted_web import auth, views

    clock = {"now": NOW}
    monkeypatch.setattr(views, "_now", lambda: clock["now"])
    with hosted_django():
        def as_user(user_id):
            from django.http import HttpResponse

            c = Client()
            resp = HttpResponse()
            auth.sign_in(resp, user_id)
            c.cookies["jp_session"] = resp.cookies["jp_session"].value
            return c

        as_user.clock = clock
        yield as_user


def start_update(fake, token, chat_id):
    return fake.text(f"/start {token}", chat_id=chat_id)


def via_webhook(ctrl, update):
    """What production does: the webhook stores it (token hashed), the worker completes."""
    assert linking.store_update(ctrl, update, now=NOW)
    row = ctrl.conn.execute("SELECT kind, payload FROM telegram_updates WHERE update_id = ?",
                            (update["update_id"],)).fetchone()  # fmt: skip
    assert row["kind"] == "start"
    return linking.complete_start(ctrl, row["payload"], now=NOW)


# -- tokens --------------------------------------------------------------------------------------


def test_token_shape_and_hashed_storage(ctrl):
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    assert linking.well_formed(tok) and len(tok) == 32
    row = ctrl.conn.execute("SELECT * FROM link_tokens").fetchone()
    assert row["token_hash"] == secret_hash(tok) and tok not in json.dumps(dict(row))
    assert row["expires_at"] == (NOW + timedelta(minutes=15)).isoformat()


def test_token_works_once(ctrl):
    tok = linking.issue_link_token(ctrl, ALICE, "web_login", now=NOW)
    assert linking.consume_link_token(ctrl, tok, "web_login", now=NOW) == ALICE
    assert linking.consume_link_token(ctrl, tok, "web_login", now=NOW) is None


def test_token_expires_at_15_minutes(ctrl):
    a = linking.issue_link_token(ctrl, ALICE, "web_login", now=NOW)
    b = linking.issue_link_token(ctrl, ALICE, "web_login", now=NOW)
    edge = NOW + timedelta(minutes=15)
    assert linking.consume_link_token(ctrl, a, "web_login", now=edge - timedelta(seconds=1)) \
        == ALICE  # fmt: skip
    assert linking.consume_link_token(ctrl, b, "web_login", now=edge) is None


def test_token_is_bound_to_its_purpose(ctrl):
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    assert linking.consume_link_token(ctrl, tok, "web_login", now=NOW) is None
    assert linking.peek_link_token(ctrl, tok, "telegram_link", now=NOW) == ALICE
    assert linking.consume_link_token(ctrl, tok, "telegram_link", now=NOW) == ALICE


def test_malformed_tokens_are_refused_without_a_query(ctrl):
    for bad in ("", "x" * 31, "x" * 33, "a" * 31 + "!", None):
        assert linking.consume_link_token(ctrl, bad, "web_login", now=NOW) is None


# -- /login/<token>: GET renders, POST consumes ---------------------------------------------------


def test_login_get_does_not_consume_and_post_works_once(ctrl, web):
    from django.test import Client

    tok = linking.issue_link_token(ctrl, ALICE, "web_login", now=NOW)
    c = Client()
    for _ in range(3):  # a link scanner / preview fetching it
        resp = c.get(f"/login/{tok}")
        assert resp.status_code == 200 and b"Continue" in resp.content
    assert ctrl.conn.execute("SELECT used_at FROM link_tokens").fetchone()[0] is None
    resp = c.post(f"/login/{tok}")
    assert resp.status_code == 303 and resp["Location"] == "/account"
    assert c.get("/account").status_code == 200
    again = Client()
    assert again.post(f"/login/{tok}").status_code == 410
    assert again.get(f"/login/{tok}").status_code == 410


def test_login_link_expires_at_15_minutes(ctrl, web):
    from django.test import Client

    tok = linking.issue_link_token(ctrl, ALICE, "web_login", now=NOW)
    web.clock["now"] = NOW + timedelta(minutes=15)
    assert Client().get(f"/login/{tok}").status_code == 410
    assert Client().post(f"/login/{tok}").status_code == 410


def test_reconnect_link_leads_back_into_google_sign_in(ctrl, web):
    from django.test import Client

    tok = linking.issue_link_token(ctrl, ALICE, "reconnect", now=NOW)
    c = Client()
    assert b"Reconnect Google" in c.get(f"/login/{tok}").content
    resp = c.post(f"/login/{tok}")
    assert resp.status_code == 200 and b'action="/oauth/start"' in resp.content


# -- /connect --------------------------------------------------------------------------------------


def test_connect_get_issues_nothing_and_post_gives_a_deep_link(ctrl, web):
    c = web(ALICE)
    page = c.get("/connect")
    assert page.status_code == 200 and b"Link Telegram" in page.content
    assert ctrl.conn.execute("SELECT count(*) FROM link_tokens").fetchone()[0] == 0
    resp = c.post("/connect")
    (row,) = ctrl.conn.execute("SELECT * FROM link_tokens").fetchall()
    assert row["purpose"] == "telegram_link" and row["user_id"] == ALICE
    text = resp.content.decode()
    start = text.index(f"https://t.me/{BOT}?start=") + len(f"https://t.me/{BOT}?start=")
    token = text[start:start + 32]
    assert secret_hash(token) == row["token_hash"]


def test_connect_needs_a_session(web):
    from django.test import Client

    resp = Client().get("/connect")
    assert resp.status_code == 303 and resp["Location"] == "/"


def test_connect_shows_linked_once_the_bot_linked_the_chat(ctrl, web):
    linking.link_telegram(ctrl, ALICE, ALICE_CHAT, ALICE_CHAT, now=NOW)
    c = web(ALICE)
    assert b"all set" in c.get("/connect").content
    c.post("/connect")
    assert ctrl.conn.execute("SELECT count(*) FROM link_tokens").fetchone()[0] == 0


# -- the bot's /start <token> ----------------------------------------------------------------------


def test_start_token_links_the_chat_and_the_first_text_comes_back_at_once(ctrl):
    fake = FakeTelegram()
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    update = start_update(fake, tok, ALICE_CHAT)
    t0 = time.monotonic()
    reply = via_webhook(ctrl, update)
    assert time.monotonic() - t0 < 10  # onboarding: first "Reading..." text <= 10 s
    assert reply.chat_id == ALICE_CHAT and reply.user_id == ALICE
    assert "Reading your last 7 days" in reply.messages[0].text
    assert ctrl.chat_id_for(ALICE) == ALICE_CHAT and ctrl.user_for_chat(ALICE_CHAT) == ALICE
    stored = ctrl.conn.execute("SELECT payload FROM telegram_updates").fetchone()[0]
    assert tok not in stored and secret_hash(tok) in stored  # the inbox never holds the token


def test_start_token_works_once(ctrl):
    fake = FakeTelegram()
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    assert via_webhook(ctrl, start_update(fake, tok, ALICE_CHAT)).user_id == ALICE
    linking.unlink_telegram(ctrl, ALICE)
    again = via_webhook(ctrl, start_update(fake, tok, ALICE_CHAT))
    assert "expired" in again.messages[0].text and ctrl.chat_id_for(ALICE) is None


def test_start_token_expires_at_15_minutes(ctrl):
    fake = FakeTelegram()
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW - timedelta(minutes=15))
    reply = via_webhook(ctrl, start_update(fake, tok, ALICE_CHAT))
    assert "expired" in reply.messages[0].text and ctrl.chat_id_for(ALICE) is None


def test_a_second_chat_cannot_link_to_the_same_user(ctrl):
    fake = FakeTelegram()
    via_webhook(ctrl, start_update(fake, linking.issue_link_token(
        ctrl, ALICE, "telegram_link", now=NOW), ALICE_CHAT))  # fmt: skip
    tok2 = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    reply = via_webhook(ctrl, start_update(fake, tok2, "6666"))
    assert "already linked to another Telegram" in reply.messages[0].text
    assert ctrl.chat_id_for(ALICE) == ALICE_CHAT and ctrl.user_for_chat("6666") is None
    assert linking.peek_link_token(ctrl, tok2, "telegram_link", now=NOW) == ALICE  # not burned
    assert linking.link_telegram(ctrl, ALICE, "6666", "6666", now=NOW) == "user_taken"


def test_one_chat_cannot_link_to_two_users(ctrl):
    fake = FakeTelegram()
    via_webhook(ctrl, start_update(fake, linking.issue_link_token(
        ctrl, ALICE, "telegram_link", now=NOW), ALICE_CHAT))  # fmt: skip
    bob_tok = linking.issue_link_token(ctrl, BOB, "telegram_link", now=NOW)
    reply = via_webhook(ctrl, start_update(fake, bob_tok, ALICE_CHAT))
    assert "already linked to another JobPilot account" in reply.messages[0].text
    assert ctrl.user_for_chat(ALICE_CHAT) == ALICE and ctrl.chat_id_for(BOB) is None
    assert linking.link_telegram(ctrl, BOB, ALICE_CHAT, ALICE_CHAT, now=NOW) == "chat_taken"
    # once Alice unlinks, Bob's still-valid token links that chat
    linking.unlink_telegram(ctrl, ALICE)
    assert via_webhook(ctrl, start_update(fake, bob_tok, ALICE_CHAT)).user_id == BOB


def test_same_pair_again_is_idempotent(ctrl):
    assert linking.link_telegram(ctrl, ALICE, ALICE_CHAT, ALICE_CHAT, now=NOW) == "linked"
    assert linking.link_telegram(ctrl, ALICE, ALICE_CHAT, ALICE_CHAT, now=NOW) == "already"


def test_start_from_a_group_or_another_sender_links_nothing(ctrl):
    fake = FakeTelegram()
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    group = fake.text(f"/start {tok}", chat_id="-100", user_id=ALICE_CHAT, chat_type="group")
    assert linking.complete_start(ctrl, group, now=NOW) is None
    relayed = fake.text(f"/start {tok}", chat_id=ALICE_CHAT, user_id="9")
    assert linking.complete_start(ctrl, relayed, now=NOW) is None
    assert linking.peek_link_token(ctrl, tok, "telegram_link", now=NOW) == ALICE


def test_start_for_a_paused_user_links_nothing(ctrl):
    fake = FakeTelegram()
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    ctrl.conn.execute("UPDATE users SET status = 'paused' WHERE user_id = ?", (ALICE,))
    reply = via_webhook(ctrl, start_update(fake, tok, ALICE_CHAT))
    assert "paused" in reply.messages[0].text and ctrl.chat_id_for(ALICE) is None


def test_bare_start_and_unknown_chats_get_the_signup_url(ctrl):
    fake = FakeTelegram()
    reply = linking.complete_start(ctrl, fake.text("/start", chat_id="777"), now=NOW)
    assert "sign in at https://jobpilot.example.test/" in reply.messages[0].text
    assert "jobpilot.example.test" in linking.unknown_chat_reply("777").messages[0].text


def test_webhook_end_to_end_links_through_the_inbox(ctrl, web):
    from django.test import Client

    fake = FakeTelegram()
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    update = start_update(fake, tok, ALICE_CHAT)
    resp = Client().post("/telegram/webhook", json.dumps(update), content_type="application/json",
                         headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET})
    assert resp.status_code == 200
    row = ctrl.conn.execute("SELECT * FROM telegram_updates").fetchone()
    assert row["user_id"] is None and row["kind"] == "start" and tok not in row["payload"]
    assert linking.complete_start(ctrl, row["payload"], now=NOW).user_id == ALICE


def test_a_forwarded_start_token_never_links(ctrl):
    fake = FakeTelegram()
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    fwd = fake.forward(f"/start {tok}", chat_id=ALICE_CHAT)
    assert linking.store_update(ctrl, fwd, now=NOW)
    row = ctrl.conn.execute("SELECT kind FROM telegram_updates").fetchone()
    assert row["kind"] == "message"  # not routed to complete_start
    assert linking.complete_start(ctrl, fwd, now=NOW) is None
    assert ctrl.chat_id_for(ALICE) is None
    assert linking.peek_link_token(ctrl, tok, "telegram_link", now=NOW) == ALICE


def test_a_retried_start_after_a_crash_gets_the_welcome_again(ctrl):
    """The worker linked the chat, then died before marking the update done: the retry
    must not say "expired", and it must not link anything new."""
    fake = FakeTelegram()
    tok = linking.issue_link_token(ctrl, ALICE, "telegram_link", now=NOW)
    update = start_update(fake, tok, ALICE_CHAT)
    assert linking.store_update(ctrl, update, now=NOW)
    payload = ctrl.conn.execute("SELECT payload FROM telegram_updates").fetchone()[0]
    first = linking.complete_start(ctrl, payload, now=NOW)
    retry = linking.complete_start(ctrl, payload, now=NOW + timedelta(minutes=20))
    assert first.messages[0].text.startswith(linking.WELCOME)
    assert retry.messages[0].text.startswith(linking.WELCOME)
    assert retry.user_id == ALICE and ctrl.chat_id_for(ALICE) == ALICE_CHAT
    # the same used token from ANOTHER chat is still just expired
    other = linking.complete_start(ctrl, start_update(fake, tok, "6666"), now=NOW)
    assert "expired" in other.messages[0].text and ctrl.user_for_chat("6666") is None
    # and after an unlink the old token doesn't come back to life
    linking.unlink_telegram(ctrl, ALICE)
    assert "expired" in linking.complete_start(ctrl, payload, now=NOW).messages[0].text
