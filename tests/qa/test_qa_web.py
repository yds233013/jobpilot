"""QA red team, part 2: attack the hosted web app with the Django test client on
production-like HTTPS settings (SSL redirect, secure cookies, enforce_csrf_checks, a real
Origin). Fake Google behind the real send guard; temp $JOBPILOT_DATA; no network."""

from __future__ import annotations

import json
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
from telegram_fakes import FakeTelegram
from web_fakes import BASE, NOW, WEBHOOK_SECRET, hosted_django, hosted_env, install_fake_google

from jobpilot.hosted import linking
from jobpilot.hosted.admin import add_invite
from jobpilot.hosted.control import ControlDB, control_path

pytest.importorskip("django")
HOST = BASE.removeprefix("https://")
HDR = "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN"


def ctrl() -> ControlDB:
    return ControlDB.open(control_path())


def count(table: str, where: str = "", args=()) -> int:
    c = ctrl()
    try:
        return c.conn.execute(f"SELECT count(*) FROM {table} {where}", args).fetchone()[0]
    finally:
        c.close()


@pytest.fixture
def google(monkeypatch, tmp_path):
    hosted_env(monkeypatch, tmp_path)
    return install_fake_google(monkeypatch)


@pytest.fixture
def https(google, monkeypatch):
    """A browser factory on HTTPS settings with CSRF enforced."""
    from django.test import Client
    from django.test.utils import override_settings

    from jobpilot.hosted_web import views

    clock = {"now": NOW}
    monkeypatch.setattr(views, "_now", lambda: clock["now"])
    with hosted_django(), override_settings(
            ALLOWED_HOSTS=[HOST], SECURE_SSL_REDIRECT=True, CSRF_TRUSTED_ORIGINS=[BASE],
            CSRF_COOKIE_SECURE=True, SESSION_COOKIE_SECURE=True,
            SECURE_HSTS_SECONDS=3600):  # fmt: skip

        class Browser:
            def __init__(self):
                self.c = Client(enforce_csrf_checks=True, HTTP_HOST=HOST)
                self.c.get("/", secure=True)  # picks up the csrftoken cookie

            @property
            def csrf(self):
                return self.c.cookies["csrftoken"].value

            def get(self, path, data=None, **kw):
                return self.c.get(path, data, secure=True, **kw)

            def post(self, path, data=None, *, csrf=True, origin=BASE, **kw):
                data = dict(data or {})
                if csrf:
                    data["csrfmiddlewaretoken"] = self.csrf
                extra = {"HTTP_ORIGIN": origin} if origin else {}
                return self.c.post(path, data, secure=True, **extra, **kw)

            @property
            def cookies(self):
                return self.c.cookies

        Browser.clock = clock
        yield Browser


def _user(email: str) -> str:
    c = ctrl()
    add_invite(c, email, invited_by="qa", now=NOW)
    uid = c.upsert_user(email, timezone="UTC", daily_usd_cap=5, now=NOW).user_id
    c.close()
    return uid


def _login(browser, uid: str):
    c = ctrl()
    tok = linking.issue_link_token(c, uid, "web_login", now=NOW)
    c.close()
    resp = browser.post(f"/login/{tok}")
    assert resp.status_code == 303, resp.status_code
    return resp


# -- CSRF ----------------------------------------------------------------------------------------

POSTS = ["/oauth/start", "/connect", "/logout", "/account/unlink", "/account/pause",
         "/account/disconnect", "/account/timezone", "/account/delete",
         "/account/delete-confirm"]  # fmt: skip


@pytest.mark.parametrize("path", POSTS)
def test_every_state_change_needs_csrf_token_and_same_origin(https, path):
    uid = _user("alice@example.com")
    b = https()
    _login(b, uid)
    assert b.post(path, csrf=False).status_code == 403  # no token
    assert b.post(path, origin="https://evil.example").status_code == 403  # cross-site
    assert b.post(path, origin="null").status_code == 403
    assert b.post(path, {"csrfmiddlewaretoken": "x" * 64}, csrf=False).status_code == 403
    c = ctrl()
    user = c.get_user(uid)
    c.close()
    assert (user.status, user.auth_state, user.timezone) == ("active", "ok", "UTC")


def test_login_link_post_needs_csrf_too_so_a_cross_site_form_cannot_burn_it(https):
    uid = _user("alice@example.com")
    c = ctrl()
    tok = linking.issue_link_token(c, uid, "web_login", now=NOW)
    c.close()
    b = https()
    assert b.post(f"/login/{tok}", origin="https://evil.example").status_code == 403
    assert b.post(f"/login/{tok}").status_code == 303  # still unused after the forged POST


def test_plain_http_is_redirected_to_https_and_cookies_are_secure(https):
    from django.test import Client

    uid = _user("alice@example.com")
    plain = Client(HTTP_HOST=HOST)
    r = plain.get("/account")
    assert r.status_code == 301 and r["Location"].startswith("https://")
    b = https()
    resp = _login(b, uid)
    morsel = resp.cookies["jp_session"]
    assert morsel["secure"] and morsel["httponly"] and morsel["samesite"] == "Lax"
    assert resp["Strict-Transport-Security"].startswith("max-age=")


def test_foreign_host_header_is_refused(https):
    from django.test import Client

    c = Client(HTTP_HOST="evil.example")
    assert c.get("/", secure=True).status_code == 400


# -- OAuth -------------------------------------------------------------------------------------


def _oauth(b, google, code="4/0A-qa-code-1"):
    start = b.post("/oauth/start")
    assert start.status_code == 302
    q = parse_qs(urlsplit(start["Location"]).query)
    google.codes.add(code)
    return q["state"][0], code


def test_oauth_callback_replay_after_success_is_refused_and_not_exchanged_again(https, google):
    _user("alice@example.com")
    b = https()
    state, code = _oauth(b, google)
    oauth_cookie = b.cookies["jp_oauth"].value
    ok = b.get("/oauth/callback", {"state": state, "code": code})
    assert ok.status_code == 303
    b.cookies["jp_oauth"] = oauth_cookie  # replay exactly what the browser sent
    google.codes.add(code)  # even if Google would accept the code again
    again = b.get("/oauth/callback", {"state": state, "code": code})
    assert again.status_code == 400
    assert len(google.token_calls()) == 1


def test_forwarded_callback_url_cannot_log_a_victim_into_the_attackers_account(https, google):
    """Login CSRF: Mallory starts sign-in in her browser, stops at the callback URL and
    sends it to Alice. Alice's browser has no jp_oauth cookie for that state."""
    _user("mallory@example.com")
    mallory, alice = https(), https()
    state, code = _oauth(mallory, google)
    google.email = "mallory@example.com"
    resp = alice.get("/oauth/callback", {"state": state, "code": code})
    assert resp.status_code == 400 and "jp_session" not in alice.cookies
    assert google.token_calls() == []
    # and the state is not burned for Mallory by Alice's attempt? It is consumed only by
    # a matching browser: Mallory can still finish.
    assert mallory.get("/oauth/callback", {"state": state, "code": code}).status_code == 303


def test_non_invitee_sign_in_writes_no_rows_and_no_address(https, google):
    google.email = "stranger@example.com"
    b = https()
    state, code = _oauth(b, google)
    resp = b.get("/oauth/callback", {"state": state, "code": code})
    assert resp.status_code == 403 and "jp_session" not in b.cookies
    assert count("users") == 0 and count("google_tokens") == 0
    blob = b"".join(p.read_bytes() for p in control_path().parent.glob("control.db*"))
    assert b"stranger@example.com" not in blob and b"refresh-ALICE" not in blob


def test_non_invitee_grant_is_revoked_at_google(https, google):
    google.email = "stranger@example.com"
    b = https()
    state, code = _oauth(b, google)
    assert b.get("/oauth/callback", {"state": state, "code": code}).status_code == 403
    assert any(u == "oauth2.googleapis.com/revoke" for _, u, _ in google.requests)


def test_invited_email_case_and_whitespace_variants_map_to_one_user(https, google):
    _user("alice@example.com")
    for i, email in enumerate(("Alice@Example.com", " alice@example.com ")):
        google.email = email
        b = https()
        state, code = _oauth(b, google, code=f"4/0A-qa-code-{i}")
        assert b.get("/oauth/callback", {"state": state, "code": code}).status_code == 303
    assert count("users") == 1


# -- link tokens: replay and race --------------------------------------------------------------


def test_login_token_race_consumes_exactly_once(google):
    """Eight browsers POST the same magic link at the same instant (separate
    connections, like gunicorn workers): exactly one gets the user."""
    uid = _user("alice@example.com")
    c = ctrl()
    tok = linking.issue_link_token(c, uid, "web_login", now=NOW)
    c.close()
    barrier, got, lock = threading.Barrier(8), [], threading.Lock()

    def racer():
        own = ctrl()
        try:
            barrier.wait(5)
            r = linking.consume_link_token(own, tok, "web_login", now=NOW)
            with lock:
                got.append(r)
        finally:
            own.close()

    threads = [threading.Thread(target=racer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(map(str, got)) == sorted([uid] + ["None"] * 7)


def test_start_token_race_from_two_chats_links_exactly_one(google):
    uid = _user("alice@example.com")
    c = ctrl()
    tok = linking.issue_link_token(c, uid, "telegram_link", now=NOW)
    c.close()
    fake = FakeTelegram()
    updates = [fake.text(f"/start {tok}", chat_id=chat) for chat in ("7001", "7002", "7003")]
    barrier, replies, lock = threading.Barrier(3), [], threading.Lock()

    def racer(update):
        own = ctrl()
        try:
            barrier.wait(5)
            r = linking.complete_start(own, update, now=NOW)
            with lock:
                replies.append(r)
        finally:
            own.close()

    threads = [threading.Thread(target=racer, args=(u,)) for u in updates]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    c = ctrl()
    links = c.conn.execute("SELECT user_id, chat_id FROM telegram_links").fetchall()
    c.close()
    assert len(links) == 1 and links[0][0] == uid
    welcomed = [r for r in replies if r is not None and r.user_id == uid]
    assert len(welcomed) == 1 and welcomed[0].chat_id == links[0][1]


def test_login_token_of_another_purpose_is_refused(https):
    uid = _user("alice@example.com")
    c = ctrl()
    tg = linking.issue_link_token(c, uid, "telegram_link", now=NOW)
    c.close()
    b = https()
    assert b.get(f"/login/{tg}").status_code == 410
    assert b.post(f"/login/{tg}").status_code == 410
    assert "jp_session" not in b.cookies or not b.cookies["jp_session"].value


# -- sessions ----------------------------------------------------------------------------------


def test_session_fixation_a_planted_cookie_is_replaced_on_sign_in(https):
    """Mallory plants her own valid session cookie in Alice's browser; Alice's magic-link
    sign-in must leave Alice (not Mallory) signed in."""
    from django.http import HttpResponse

    from jobpilot.hosted_web import auth

    alice, mallory = _user("alice@example.com"), _user("mallory@example.com")
    planted = HttpResponse()
    auth.sign_in(planted, mallory)
    b = https()
    b.cookies["jp_session"] = planted.cookies["jp_session"].value
    _login(b, alice)
    page = b.get("/account").content.decode()
    assert "alice@example.com" in page and "mallory@example.com" not in page


def test_forged_or_cross_salt_session_cookies_are_refused(https):
    from django.core import signing

    alice = _user("alice@example.com")
    b = https()
    for value in (signing.dumps({"u": alice}),  # right key, wrong salt (e.g. the oauth one)
                  signing.dumps({"u": alice}, salt="jobpilot.hosted.oauth"),
                  json.dumps({"u": alice}), alice):  # fmt: skip
        b.cookies["jp_session"] = value
        assert b.get("/account").status_code == 303  # back to the landing page


def test_a_copied_session_cookie_dies_at_logout(https):
    alice = _user("alice@example.com")
    b = https()
    _login(b, alice)
    stolen = b.cookies["jp_session"].value
    assert b.post("/logout").status_code == 303
    thief = https()
    thief.cookies["jp_session"] = stolen
    assert thief.get("/account").status_code == 303


# -- IDOR on /account ---------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["unlink", "pause", "disconnect", "delete-confirm"])
def test_account_actions_only_ever_touch_the_session_user(https, action):
    alice, bob = _user("alice@example.com"), _user("bob@example.com")
    c = ctrl()
    linking.link_telegram(c, bob, "6002", "6002", now=NOW)
    c.conn.execute("INSERT INTO google_tokens (user_id, ciphertext, key_id, issued_at, scopes) "
                   "VALUES (?, x'00', 'k1', ?, '')", (bob, NOW.isoformat()))  # fmt: skip
    c.close()
    b = https()
    _login(b, alice)
    for smuggle in ({"user_id": bob}, {"uid": bob}, {"u": bob}):
        b.post(f"/account/{action}?user_id={bob}", smuggle)
    c = ctrl()
    after = c.get_user(bob)
    linked = c.chat_id_for(bob)
    c.close()
    assert (after.status, after.auth_state, linked) == ("active", "ok", "6002")


def test_ops_is_404_for_a_non_admin_and_for_no_session(https):
    alice = _user("alice@example.com")
    assert https().get("/ops").status_code == 404
    b = https()
    _login(b, alice)
    assert b.get("/ops").status_code == 404


# -- the Telegram webhook ---------------------------------------------------------------------


def _hook(b, body, secret=WEBHOOK_SECRET, **kw):
    extra = {HDR: secret} if secret is not None else {}
    return b.c.post("/telegram/webhook", body, content_type="application/json", secure=True,
                    **extra, **kw)  # fmt: skip


@pytest.mark.parametrize("secret", [None, "", "wrong", WEBHOOK_SECRET[:-1],
                                    WEBHOOK_SECRET + "x", WEBHOOK_SECRET.upper(),
                                    " " + WEBHOOK_SECRET, "é" * 8])  # fmt: skip
def test_webhook_without_or_with_a_wrong_secret_stores_nothing(https, secret):
    update = FakeTelegram().text("send 1", chat_id="5001")
    assert _hook(https(), json.dumps(update), secret=secret).status_code == 403
    assert count("telegram_updates") == 0


def test_webhook_secret_in_the_query_string_is_not_accepted(https):
    update = FakeTelegram().text("hi", chat_id="5001")
    b = https()
    r = b.c.post(f"/telegram/webhook?secret_token={WEBHOOK_SECRET}", json.dumps(update),
                 content_type="application/json", secure=True)  # fmt: skip
    assert r.status_code == 403 and count("telegram_updates") == 0


def test_webhook_oversized_payload_is_refused_and_not_stored(https):
    update = FakeTelegram().text("x" * 1_100_000, chat_id="5001")
    r = _hook(https(), json.dumps(update))
    assert r.status_code in (400, 413) and count("telegram_updates") == 0


def test_webhook_replays_and_duplicates_store_once(https):
    fake = FakeTelegram()
    update = fake.text("send 1", chat_id="5001")
    b = https()
    for _ in range(5):
        assert _hook(b, json.dumps(update)).status_code == 200
    # same update_id, different content (a forged replay): still the first one only
    forged = json.loads(json.dumps(update))
    forged["message"]["text"] = "send 2"
    assert _hook(b, json.dumps(forged)).status_code == 200
    c = ctrl()
    rows = c.conn.execute("SELECT payload FROM telegram_updates").fetchall()
    c.close()
    assert len(rows) == 1 and "send 1" in rows[0][0]


@pytest.mark.parametrize("body", [
    "[" * 200_000,  # deeply nested JSON: RecursionError in json.loads
    '{"update_id": 99999999999999999999999, "message": {"chat": {"id": 1, "type": "private"}}}',
])  # fmt: skip
def test_webhook_hostile_json_is_a_clean_answer_not_a_500(https, body):
    b = https()
    b.c.raise_request_exception = False
    r = _hook(b, body)
    assert r.status_code in (200, 400, 413)


def test_forwarded_start_through_the_webhook_never_links_or_burns_the_token(https):
    uid = _user("alice@example.com")
    c = ctrl()
    tok = linking.issue_link_token(c, uid, "telegram_link", now=NOW)
    c.close()
    fake = FakeTelegram()
    b = https()
    fwd_variants = []
    for field in ({"forward_origin": {"type": "user", "date": 1,
                                      "sender_user": {"id": 99, "is_bot": False}}},
                  {"forward_from": {"id": 99, "is_bot": False}}, {"forward_date": 1},
                  {"forward_sender_name": "Mallory"}):  # fmt: skip
        u = fake.text(f"/start {tok}", chat_id="7007")
        u["message"].update(field)
        fwd_variants.append(u)
        assert _hook(b, json.dumps(u)).status_code == 200
    c = ctrl()
    rows = c.conn.execute("SELECT kind, payload FROM telegram_updates").fetchall()
    assert {r[0] for r in rows} == {"message"}  # never a 'start' row
    for u in fwd_variants:
        assert linking.complete_start(c, u, now=NOW) is None
    assert c.chat_id_for(uid) is None
    assert linking.peek_link_token(c, tok, "telegram_link", now=NOW) == uid  # still unused
    c.close()


def test_a_forwarded_start_token_is_never_stored_in_clear(https):
    uid = _user("alice@example.com")
    c = ctrl()
    tok = linking.issue_link_token(c, uid, "telegram_link", now=NOW)
    c.close()
    u = FakeTelegram().text(f"/start {tok}", chat_id="7007")
    u["message"]["forward_date"] = 1
    _hook(https(), json.dumps(u))
    blob = b"".join(p.read_bytes() for p in control_path().parent.glob("control.db*"))
    assert tok.encode() not in blob


@pytest.mark.parametrize("text", [
    "/start@other_bot {tok}", "/start  {tok}",
    "/START {tok}",
])  # fmt: skip
def test_start_variants_never_store_the_raw_token(https, text):
    uid = _user("alice@example.com")
    c = ctrl()
    tok = linking.issue_link_token(c, uid, "telegram_link", now=NOW)
    c.close()
    u = FakeTelegram().text(text.format(tok=tok), chat_id="7008")
    assert _hook(https(), json.dumps(u)).status_code == 200
    blob = b"".join(p.read_bytes() for p in control_path().parent.glob("control.db*"))
    assert tok.encode() not in blob, text
