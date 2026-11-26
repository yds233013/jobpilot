"""B1: Google sign-in on the hosted web app, against a fake Google behind the real guard.

Done test (review): non-invitee -> no users or google_tokens row; reused or expired state
-> 400; missing scope -> the missing-scopes message."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from web_fakes import BASE, CLIENT_ID, NOW, hosted_django, hosted_env, install_fake_google

from jobpilot.google_auth import SCOPES
from jobpilot.hosted import oauth_web
from jobpilot.hosted.admin import add_invite
from jobpilot.hosted.control import ControlDB, control_path, secret_hash
from jobpilot.hosted.crypto import KeyRing, decrypt

pytest.importorskip("django")


@pytest.fixture
def google(monkeypatch, tmp_path):
    hosted_env(monkeypatch, tmp_path)
    return install_fake_google(monkeypatch)


@pytest.fixture
def client(google, monkeypatch):
    from django.test import Client

    from jobpilot.hosted_web import views

    clock = {"now": NOW}
    monkeypatch.setattr(views, "_now", lambda: clock["now"])
    with hosted_django():
        c = Client()
        c.clock = clock
        yield c


def ctrl() -> ControlDB:
    return ControlDB.open(control_path())


def invite(email="alice@example.com"):
    c = ctrl()
    add_invite(c, email, invited_by="test", now=NOW)
    c.close()


def start(client) -> str:
    resp = client.post("/oauth/start")
    assert resp.status_code == 302
    return resp["Location"]


def callback(client, google, url, *, code="4/0A-code-ok", state=None):
    q = parse_qs(urlsplit(url).query)
    google.codes.add(code)
    return client.get("/oauth/callback", {"code": code, "state": state or q["state"][0]})


def rows(table: str) -> int:
    c = ctrl()
    try:
        return c.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    finally:
        c.close()


def db_bytes() -> bytes:
    return b"".join(p.read_bytes() for p in control_path().parent.glob("control.db*"))


def test_start_asks_for_exactly_the_four_scopes_with_pkce_and_a_hashed_state(client):
    url = start(client)
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == oauth_web.AUTH_URL
    q = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert q["scope"].split() == list(SCOPES) and len(SCOPES) == 4
    assert q["client_id"] == CLIENT_ID and q["redirect_uri"] == f"{BASE}/oauth/callback"
    assert (q["access_type"], q["prompt"], q["include_granted_scopes"]) == (
        "offline", "consent", "true")
    assert q["response_type"] == "code" and q["code_challenge_method"] == "S256"
    c = ctrl()
    row = c.conn.execute("SELECT * FROM oauth_states").fetchone()
    c.close()
    assert row["state_hash"] == secret_hash(q["state"]) and q["state"].encode() not in db_bytes()
    want = base64.urlsafe_b64encode(hashlib.sha256(row["code_verifier"].encode()).digest())
    assert q["code_challenge"] == want.decode().rstrip("=")
    assert 43 <= len(row["code_verifier"]) <= 128
    assert "jp_oauth" in client.cookies


def test_start_is_post_only(client):
    assert client.get("/oauth/start").status_code == 405
    assert rows("oauth_states") == 0


def test_invitee_signs_in_token_stored_encrypted_and_bound_to_the_user(client, google):
    invite()
    resp = callback(client, google, start(client))
    assert resp.status_code == 303 and resp["Location"] == "/connect"
    assert client.cookies["jp_session"].value
    assert client.cookies.get("jp_oauth") is None or client.cookies["jp_oauth"].value == ""
    (form,) = google.token_calls()
    assert form["grant_type"] == "authorization_code" and form["code"] == "4/0A-code-ok"
    assert form["redirect_uri"] == f"{BASE}/oauth/callback" and form["client_id"] == CLIENT_ID
    assert len(form["code_verifier"]) >= 43  # PKCE verifier sent to the guarded endpoint
    c = ctrl()
    user = c.user_by_email("alice@example.com")
    tok = c.conn.execute("SELECT * FROM google_tokens").fetchone()
    accepted = c.conn.execute("SELECT accepted_at FROM invites").fetchone()[0]
    sched = c.conn.execute("SELECT next_pipeline_at FROM user_schedule").fetchone()
    c.close()
    assert user.status == "active" and user.daily_usd_cap == 5.0 and accepted
    assert sched is not None  # the worker's first sync is due now
    assert tok["user_id"] == user.user_id and set(tok["scopes"].split()) == set(SCOPES)
    plain = json.loads(decrypt(tok["ciphertext"], user_id=user.user_id, key_id=tok["key_id"],
                               keys=KeyRing.from_env()))  # fmt: skip
    assert plain["refresh_token"] == "1//refresh-ALICE" and plain["client_id"] == CLIENT_ID
    assert b"refresh-ALICE" not in db_bytes() and b"ya29.ACCESS" not in db_bytes()
    assert client.get("/connect").status_code == 200  # signed in


def test_non_invitee_token_is_discarded_and_no_rows_are_written(client, google):
    invite("someone-else@example.com")
    resp = callback(client, google, start(client))
    assert resp.status_code == 403
    assert b"invite" in resp.content.lower()
    assert rows("users") == 0 and rows("google_tokens") == 0 and rows("telegram_links") == 0
    assert b"refresh-ALICE" not in db_bytes() and b"alice@example.com" not in db_bytes()
    c = ctrl()
    assert [tuple(r) for r in c.conn.execute("SELECT user_id, event FROM audit")] == [
        (None, "signin_not_invited")]
    c.close()
    assert "jp_session" not in client.cookies


def test_reused_state_is_400_even_with_the_browser_cookie(client, google):
    invite()
    url = start(client)
    cookie = client.cookies["jp_oauth"].value
    assert callback(client, google, url).status_code == 303
    client.cookies["jp_oauth"] = cookie  # replay the same browser binding
    assert callback(client, google, url, code="4/0A-code-two").status_code == 400
    assert len(google.token_calls()) == 1


def test_expired_state_is_400(client, google):
    invite()
    url = start(client)
    client.clock["now"] = NOW + timedelta(minutes=15, seconds=1)
    resp = callback(client, google, url)
    assert resp.status_code == 400 and google.token_calls() == [] and rows("users") == 0


def test_state_from_another_browser_is_400(client, google):
    from django.test import Client

    invite()
    url = start(client)
    other = Client()  # no jp_oauth cookie: a callback URL forwarded to someone else
    q = parse_qs(urlsplit(url).query)
    google.codes.add("4/x")
    resp = other.get("/oauth/callback", {"code": "4/x", "state": q["state"][0]})
    assert resp.status_code == 400 and google.token_calls() == [] and rows("users") == 0


def test_unknown_state_is_400(client, google):
    invite()
    start(client)
    resp = client.get("/oauth/callback", {"code": "4/x", "state": "not-the-state-" * 3})
    assert resp.status_code == 400


def test_missing_scope_shows_the_missing_scopes_message_and_writes_nothing(client, google):
    invite()
    google.scope = " ".join(s for s in SCOPES if not s.endswith("calendar.events"))
    resp = callback(client, google, start(client))
    assert resp.status_code == 400
    text = resp.content.decode()
    # plain names, as on the help page and Google's consent screen (QS-06)
    assert "Some permissions were not ticked" in text and "View and edit events" in text
    assert "googleapis.com" not in text
    assert "tick every checkbox" in text
    assert rows("users") == 0 and rows("google_tokens") == 0


def test_google_refusing_the_code_is_400(client, google):
    invite()
    google.token_status = 400
    assert callback(client, google, start(client)).status_code == 400
    assert rows("users") == 0


def test_cancelled_consent_is_a_friendly_400(client):
    resp = client.get("/oauth/callback", {"error": "access_denied"})
    assert resp.status_code == 400 and b"Access blocked" in resp.content


def test_paused_user_signing_in_again_chooses_resume_or_delete(client, google):
    """QS-03: signing in again refreshes the token but does NOT resume a paused account
    (she may only want to delete); she lands on /account, and only Resume reads mail."""
    invite()
    callback(client, google, start(client))
    c = ctrl()
    uid = c.user_by_email("alice@example.com").user_id
    c.conn.execute("UPDATE users SET status = 'paused', auth_state = 'expired'")
    c.close()
    google.refresh_token = "1//refresh-NEW"
    resp = callback(client, google, start(client), code="4/0A-code-2")
    assert resp.status_code == 303 and resp["Location"] == "/account"
    c = ctrl()
    user = c.get_user(uid)
    assert (user.status, user.auth_state) == ("paused", "ok") and rows("users") == 1
    c.close()
    page = client.get("/account").content.decode()
    assert "JobPilot is paused" in page and "Resume JobPilot" in page and "Delete my data" in page
    assert client.post("/account/resume").status_code == 303
    c = ctrl()
    assert c.get_user(uid).status == "active"
    c.close()


def test_new_user_gets_the_google_calendar_time_zone(client, google):
    """QS-02: the zone comes from Google Calendar's settings at sign-up; a zone Google
    doesn't give (or a bogus one) falls back to the default."""
    invite()
    invite("bob@example.com")
    google.calendar_tz = "America/New_York"
    callback(client, google, start(client))
    google.email, google.calendar_tz = "bob@example.com", "Not/AZone"
    callback(client, google, start(client), code="4/0A-code-bob")
    c = ctrl()
    assert c.user_by_email("alice@example.com").timezone == "America/New_York"
    assert c.user_by_email("bob@example.com").timezone == oauth_web.DEFAULT_TIMEZONE
    c.close()


def test_deleting_user_cannot_sign_in(client, google):
    invite()
    callback(client, google, start(client))
    c = ctrl()
    c.conn.execute("UPDATE users SET status = 'deleting'")
    c.close()
    assert callback(client, google, start(client), code="4/0A-code-2").status_code == 409


def test_founder_gets_the_founder_cap(client, google):
    invite("founder@example.com")
    google.email = "Founder@Example.com"
    callback(client, google, start(client))
    c = ctrl()
    assert c.user_by_email("founder@example.com").daily_usd_cap == 25.0
    c.close()


def test_every_google_request_went_through_the_allow_list(client, google):
    invite()
    callback(client, google, start(client))
    assert [(m, u) for m, u, _ in google.requests] == [
        ("POST", "oauth2.googleapis.com/token"),
        ("GET", "gmail.googleapis.com/gmail/v1/users/me/profile"),
        ("GET", "www.googleapis.com/calendar/v3/users/me/settings/timezone"),  # QS-02
    ]


# -- S2: any failure after the code exchange takes the grant back, exactly once ------------


def revokes(google) -> list[dict]:
    return [f for _m, u, f in google.requests if u == "oauth2.googleapis.com/revoke"]


@pytest.fixture
def web_log():
    import io
    import logging

    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    logger = logging.getLogger("jobpilot.hosted.web")
    logger.addHandler(handler)
    old = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        yield buf
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old)


SECRETS = ("ya29.ACCESS", "refresh-ALICE", "4/0A-code", "Traceback")


def assert_friendly_and_clean(resp, log: str) -> str:
    text = resp.content.decode()
    assert "JobPilot" in text and "access to your Google account has been removed" in text
    for s in SECRETS:
        assert s not in text and s not in log, s
    assert "jp_session" not in resp.cookies
    return text


def test_network_error_reading_the_gmail_address_revokes(client, google, monkeypatch, web_log):
    """S2(a): users.getProfile times out / resets -> was a bare 500 with the grant kept."""
    invite()
    real = google.request

    def flaky(uri, method="GET", body=None, headers=None, *a, **kw):
        if "/gmail/v1/users/me/profile" in uri:
            raise OSError("connection reset while sending Bearer ya29.ACCESS")
        return real(uri, method, body, headers, *a, **kw)

    monkeypatch.setattr(google, "request", flaky)
    resp = callback(client, google, start(client))
    assert resp.status_code == 503
    assert_friendly_and_clean(resp, web_log.getvalue())
    (form,) = revokes(google)
    assert form["token"] == "1//refresh-ALICE"
    assert rows("users") == 0 and rows("google_tokens") == 0


def test_signing_in_while_being_deleted_revokes_the_new_grant(client, google, web_log):
    """S2(b): a 'deleting' user signs in -> 409; the fresh grant used to stay at Google."""
    invite()
    callback(client, google, start(client))
    c = ctrl()
    c.conn.execute("UPDATE users SET status = 'deleting'")
    c.close()
    google.refresh_token = "1//refresh-ALICE-2"
    resp = callback(client, google, start(client), code="4/0A-code-2")
    assert resp.status_code == 409
    assert "being deleted" in assert_friendly_and_clean(resp, web_log.getvalue())
    (form,) = revokes(google)
    assert form["token"] == "1//refresh-ALICE-2"
    c = ctrl()
    (stored,) = c.conn.execute("SELECT ciphertext, key_id, user_id FROM google_tokens")
    plain = json.loads(decrypt(stored[0], user_id=stored[2], key_id=stored[1],
                               keys=KeyRing.from_env()))  # fmt: skip
    events = [r[0] for r in c.conn.execute("SELECT event FROM audit")]
    c.close()
    assert plain["refresh_token"] == "1//refresh-ALICE"  # the new grant was not stored
    assert "signin_deleting" in events


def _boom(*_a, **_k):
    raise RuntimeError("leaked ya29.ACCESS refresh-ALICE")


def _locked(*_a, **_k):
    import sqlite3

    raise sqlite3.OperationalError("database is locked")


@pytest.mark.parametrize("target,fn", [
    ("is_invited", _boom),
    ("_upsert_user", _locked),
    ("save_token", _boom),
    ("token_json", _boom),
    ("calendar_timezone", _boom),
    ("missing_scopes", _boom),
])  # fmt: skip
def test_any_exception_after_the_exchange_revokes_exactly_once(client, google, monkeypatch,
                                                               web_log, target, fn):
    invite()
    if target == "is_invited":
        monkeypatch.setattr(ControlDB, "is_invited", fn)
    else:
        monkeypatch.setattr(oauth_web, target, fn)
    resp = callback(client, google, start(client))
    assert resp.status_code == 503
    assert_friendly_and_clean(resp, web_log.getvalue())
    assert "RuntimeError" in web_log.getvalue() or "OperationalError" in web_log.getvalue()
    assert len(revokes(google)) == 1
    assert rows("users") == 0 and rows("google_tokens") == 0


def test_a_failing_revoke_still_shows_the_page(client, google, monkeypatch, web_log):
    from jobpilot import google_auth

    invite()
    monkeypatch.setattr(oauth_web, "save_token", _boom)
    monkeypatch.setattr(google_auth, "revoke", _boom)
    resp = callback(client, google, start(client))
    assert resp.status_code == 503
    assert "Sign-in failed" in resp.content.decode()
    for s in SECRETS:
        assert s not in web_log.getvalue()


@pytest.mark.parametrize("setup,status", [
    (lambda g: invite("someone-else@example.com"), 403),
    (lambda g: (invite(), setattr(g, "scope", SCOPES[0])), 400),
    (lambda g: (invite(), setattr(g, "refresh_token", None)), 400),
])  # fmt: skip
def test_refusals_that_already_revoked_still_revoke_exactly_once(client, google, setup, status):
    setup(google)
    assert callback(client, google, start(client)).status_code == status
    assert len(revokes(google)) == 1  # no refresh token: the access token is revoked


def test_a_network_error_during_the_code_exchange_is_friendly(client, google, monkeypatch):
    invite()
    real = google.request

    def down(uri, method="GET", body=None, headers=None, *a, **kw):
        if uri.endswith("/token"):
            raise OSError("timed out")
        return real(uri, method, body, headers, *a, **kw)

    monkeypatch.setattr(google, "request", down)
    resp = callback(client, google, start(client))
    assert resp.status_code == 503 and "JobPilot" in resp.content.decode()
    assert revokes(google) == [] and rows("users") == 0


def test_a_successful_sign_in_revokes_nothing(client, google):
    invite()
    assert callback(client, google, start(client)).status_code == 303
    assert revokes(google) == []
