"""Google tokens at rest: AES-GCM bound to the user (AAD = user_id|key_id)."""

import base64
import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from jobpilot import google_auth
from jobpilot.config import load_config
from jobpilot.errors import AuthRequiredError, ConfigError
from jobpilot.hosted import control as ctl
from jobpilot.hosted import crypto
from jobpilot.hosted.crypto import (
    ControlTokenStore,
    KeyRing,
    TokenDecryptError,
    decrypt,
    encrypt,
)
from jobpilot.hosted.tenancy import TenantMismatch, open_tenant, tenant_scope

ALICE, BOB = "u_" + "a" * 26, "u_" + "b" * 26
TOKEN = b'{"refresh_token": "1//secret", "client_id": "x"}'


def _ring(*kids: str) -> KeyRing:
    return KeyRing.parse(",".join(f"{k}:{base64.b64encode(os.urandom(32)).decode()}"
                                  for k in kids))  # fmt: skip


def test_round_trip_under_the_current_key():
    ring = _ring("k2", "k1")
    kid, blob = encrypt(TOKEN, user_id=ALICE, keys=ring)
    assert kid == "k2" and TOKEN not in blob
    assert decrypt(blob, user_id=ALICE, key_id=kid, keys=ring) == TOKEN


def test_alices_token_does_not_decrypt_as_bob():
    ring = _ring("k1")
    kid, blob = encrypt(TOKEN, user_id=ALICE, keys=ring)
    with pytest.raises(TokenDecryptError):
        decrypt(blob, user_id=BOB, key_id=kid, keys=ring)


def test_relabelled_key_id_tampering_and_unknown_keys_fail():
    ring = _ring("k1", "k0")
    kid, blob = encrypt(TOKEN, user_id=ALICE, keys=ring)
    with pytest.raises(TokenDecryptError):  # same key bytes would still fail: AAD has kid
        decrypt(blob, user_id=ALICE, key_id="k0", keys=ring)
    with pytest.raises(TokenDecryptError):
        decrypt(blob, user_id=ALICE, key_id="nope", keys=ring)
    flipped = blob[:-1] + bytes([blob[-1] ^ 1])
    with pytest.raises(TokenDecryptError):
        decrypt(flipped, user_id=ALICE, key_id=kid, keys=ring)
    with pytest.raises(TokenDecryptError):
        decrypt(b"short", user_id=ALICE, key_id=kid, keys=ring)


def test_rotation_old_key_still_decrypts():
    old = _ring("k1")
    kid, blob = encrypt(TOKEN, user_id=ALICE, keys=old)
    rotated = KeyRing((("k2", os.urandom(32)), *old.keys))
    assert decrypt(blob, user_id=ALICE, key_id=kid, keys=rotated) == TOKEN
    assert encrypt(TOKEN, user_id=ALICE, keys=rotated)[0] == "k2"


def test_nonces_are_fresh():
    ring = _ring("k1")
    assert encrypt(TOKEN, user_id=ALICE, keys=ring) != encrypt(TOKEN, user_id=ALICE, keys=ring)


@pytest.mark.parametrize("value", ["", "k1", "k1:notbase64!", "k1:" + base64.b64encode(
    b"short").decode(), "k1:{k},k1:{k}", "bad id!:{k}"])  # fmt: skip
def test_bad_key_config_is_refused(value):
    k = base64.b64encode(os.urandom(32)).decode()
    with pytest.raises(ConfigError):
        KeyRing.parse(value.replace("{k}", k))


def test_from_env(monkeypatch):
    k = base64.b64encode(os.urandom(32)).decode()
    monkeypatch.setenv(crypto.KEYS_ENV, f"main:{k}")
    assert KeyRing.from_env().current_id == "main"


# -- A2: the encrypted TokenStore and google_auth in hosted mode ---------------------------


NOW = datetime(2026, 10, 30, 12, tzinfo=UTC)


def _token(refresh="1//alice-refresh", access="ya29.alice", expiry=None):
    return json.dumps({
        "token": access, "refresh_token": refresh, "client_id": "cid.apps.googleusercontent.com",
        "client_secret": "csecret", "token_uri": "https://oauth2.googleapis.com/token",
        "scopes": list(google_auth.SCOPES),
        "expiry": (expiry or NOW + timedelta(hours=1)).replace(tzinfo=None).isoformat(),
    })  # fmt: skip


@pytest.fixture
def hosted_env(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    c = ctl.ControlDB.open(tmp_path / "control.db")
    ctxs = {}
    for uid, email in ((ALICE, "alice@x.com"), (BOB, "bob@x.com")):
        c.conn.execute("INSERT INTO users (user_id, google_email, status, created_at, "
                       "daily_usd_cap) VALUES (?, ?, 'active', ?, 5)",
                       (uid, email, ctl.ts(NOW)))  # fmt: skip
        home = tmp_path / "users" / uid
        home.mkdir(parents=True)
        (home / "config.toml").write_text(f'user_email = "{email}"\n')
        ctxs[uid] = open_tenant(uid, control=c, root=tmp_path)
    ring = _ring("k1")
    store = ControlTokenStore(c, ring)
    remove = google_auth.use_token_store(store)
    yield c, store, ctxs, ring
    remove()
    c.close()


def test_store_round_trip_is_encrypted_and_scoped(hosted_env):
    c, store, ctxs, _ = hosted_env
    with tenant_scope(ctxs[ALICE]):
        assert store.load(ALICE) is None
        store.insert_signin(ALICE, _token(), scopes=google_auth.SCOPES, now=NOW)
        assert json.loads(store.load(ALICE))["refresh_token"] == "1//alice-refresh"
        with pytest.raises(TenantMismatch):
            store.load(BOB)
        with pytest.raises(TenantMismatch):
            store.insert_signin(BOB, _token(), scopes=(), now=NOW)
    with pytest.raises(TenantMismatch):
        store.load(ALICE)  # no scope at all
    raw = c.conn.execute("SELECT ciphertext FROM google_tokens").fetchone()[0]
    assert b"alice-refresh" not in bytes(raw) and b"ya29" not in bytes(raw)


def test_alices_ciphertext_in_bobs_row_fails_on_aad(hosted_env):
    """A2 done test: a token encrypted for Alice and decrypted under Bob fails."""
    c, store, ctxs, _ = hosted_env
    with tenant_scope(ctxs[ALICE]):
        store.insert_signin(ALICE, _token(), scopes=google_auth.SCOPES, now=NOW)
    with tenant_scope(ctxs[BOB]):
        store.insert_signin(BOB, _token("1//bob"), scopes=google_auth.SCOPES, now=NOW)
    c.conn.execute("UPDATE google_tokens SET ciphertext = (SELECT ciphertext FROM google_tokens "
                   "WHERE user_id = ?), key_id = (SELECT key_id FROM google_tokens WHERE "
                   "user_id = ?) WHERE user_id = ?", (ALICE, ALICE, BOB))  # fmt: skip
    with tenant_scope(ctxs[BOB]), pytest.raises(TokenDecryptError):
        store.load(BOB)
    with tenant_scope(ctxs[BOB]), pytest.raises(TokenDecryptError):
        google_auth.load_credentials(ctxs[BOB].cfg)


def test_issued_at_resets_only_on_a_new_refresh_token(hosted_env):
    c, store, ctxs, _ = hosted_env

    def row():
        return c.conn.execute("SELECT issued_at, refreshed_at FROM google_tokens").fetchone()

    with tenant_scope(ctxs[ALICE]):
        store.insert_signin(ALICE, _token(), scopes=google_auth.SCOPES, now=NOW)
        later = NOW + timedelta(days=2)
        store.insert_signin(ALICE, _token(access="ya29.new"), scopes=google_auth.SCOPES, now=later)
        assert tuple(row()) == (ctl.ts(NOW), ctl.ts(later))
        again = NOW + timedelta(days=6)
        store.insert_signin(
            ALICE, _token(refresh="1//reconsented"), scopes=google_auth.SCOPES, now=again
        )
        assert tuple(row()) == (ctl.ts(again), None)
        assert store.delete(ALICE) and not store.delete(ALICE)


def test_web_store_saves_without_a_tenant_scope(hosted_env):
    c, _, ctxs, ring = hosted_env
    web = ControlTokenStore(c, ring, require_scope=False)
    web.insert_signin(ALICE, _token(), scopes=google_auth.SCOPES, now=NOW)
    with tenant_scope(ctxs[BOB]), pytest.raises(TenantMismatch):
        web.load(ALICE)  # unscoped means "no tenant", never "any tenant"


def test_hosted_load_refresh_never_writes_token_json(hosted_env, tmp_path, monkeypatch):
    """A2 done test: no token.json exists in any hosted home, even after a refresh."""
    c, store, ctxs, _ = hosted_env
    refreshed = []

    def fake_refresh(self, request):
        refreshed.append(self.refresh_token)
        self.token = "ya29.refreshed"
        self.expiry = (datetime.now(UTC) + timedelta(hours=1)).replace(tzinfo=None)

    monkeypatch.setattr(google_auth.Credentials, "refresh", fake_refresh)
    with tenant_scope(ctxs[ALICE]):
        with pytest.raises(AuthRequiredError):
            google_auth.load_credentials(ctxs[ALICE].cfg)  # not connected yet
        stale = _token(expiry=NOW - timedelta(days=1))
        store.insert_signin(ALICE, stale, scopes=google_auth.SCOPES, now=NOW)
        creds = google_auth.load_credentials(ctxs[ALICE].cfg)
        assert creds.token == "ya29.refreshed" and refreshed == ["1//alice-refresh"]
        assert json.loads(store.load(ALICE))["token"] == "ya29.refreshed"  # re-encrypted
        google_auth.save_token(ctxs[ALICE].cfg, creds)  # the local save path, hosted
        with pytest.raises(AuthRequiredError):
            google_auth.run_auth_flow(ctxs[ALICE].cfg)
    assert not list(tmp_path.rglob("token.json"))
    assert ctxs[ALICE].cfg.hosted_mode  # JOBPILOT_HOSTED=1 forces it on


def test_local_mode_still_uses_token_json(tmp_path, monkeypatch):
    monkeypatch.delenv("JOBPILOT_HOSTED", raising=False)
    (tmp_path / "config.toml").write_text('user_email = "me@x.com"\n')
    cfg = load_config(tmp_path)
    cfg.token_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.token_path.write_text(_token())
    assert google_auth.load_credentials(cfg, refresh=False).refresh_token == "1//alice-refresh"


def test_reads_the_token_b_oauth_flow_writes(hosted_env):
    """B's web sign-in (oauth_web.token_json + save_token) is what the TokenStore reads."""
    from jobpilot.hosted import oauth_web

    c, store, ctxs, ring = hosted_env
    client = oauth_web.GoogleClient("cid.apps.googleusercontent.com", "csecret", "https://x/cb")
    body = {"access_token": "ya29.web", "refresh_token": "1//web", "expires_in": 3599,
            "scope": " ".join(google_auth.SCOPES)}  # fmt: skip
    oauth_web.save_token(c, ALICE, oauth_web.token_json(client, body, now=datetime.now(UTC)),
                         scopes=google_auth.SCOPES, keys=ring, now=NOW)  # fmt: skip
    with tenant_scope(ctxs[ALICE]):
        creds = google_auth.load_credentials(ctxs[ALICE].cfg)
    assert creds.token == "ya29.web" and creds.refresh_token == "1//web" and creds.valid


def test_a_refresh_racing_a_disconnect_never_puts_the_token_back(hosted_env, monkeypatch):
    """The refreshed token is written with an UPDATE: if the row was deleted (or a
    disconnect is pending) while Google was refreshing, nothing is written back."""
    c, store, ctxs, _ = hosted_env

    def refresh_while_disconnecting(self, request):
        c.conn.execute("UPDATE users SET status = 'paused', auth_state = 'revoked' "
                       "WHERE user_id = ?", (ALICE,))  # B's request_disconnect  # fmt: skip
        self.token = "ya29.refreshed"
        self.expiry = (datetime.now(UTC) + timedelta(hours=1)).replace(tzinfo=None)

    monkeypatch.setattr(google_auth.Credentials, "refresh", refresh_while_disconnecting)
    with tenant_scope(ctxs[ALICE]):
        store.insert_signin(ALICE, _token(expiry=NOW - timedelta(days=1)), scopes=(), now=NOW)
        with pytest.raises(AuthRequiredError, match="disconnected"):
            google_auth.load_credentials(ctxs[ALICE].cfg)
        assert "ya29.refreshed" not in store.load(ALICE)  # the pending revoke still has it
        c.conn.execute("DELETE FROM google_tokens")  # the worker revoked and deleted it
        c.conn.execute("UPDATE users SET status = 'active', auth_state = 'ok'")
        assert not store.save_refreshed(ALICE, _token(), scopes=(), now=NOW)
    assert c.conn.execute("SELECT count(*) FROM google_tokens").fetchone()[0] == 0


@pytest.mark.parametrize("state,status", [("revoked", "paused"), ("expired", "active"),
                                          ("ok", "deleting")])  # fmt: skip
def test_token_save_is_an_update_only_while_ok_or_expiring(hosted_env, state, status):
    """B's convention: TokenStore.save is an UPDATE that writes only while auth_state is
    ok/expiring (and the user active); it never creates a row."""
    c, store, ctxs, _ = hosted_env
    with tenant_scope(ctxs[ALICE]):
        assert not store.save(ALICE, _token(), scopes=(), now=NOW)  # no row: not created
        store.insert_signin(ALICE, _token(), scopes=(), now=NOW)
        assert store.save(ALICE, _token(access="ya29.ok"), scopes=(), now=NOW)
        c.conn.execute("UPDATE users SET auth_state = 'expiring' WHERE user_id = ?", (ALICE,))
        assert store.save(ALICE, _token(access="ya29.expiring"), scopes=(), now=NOW)
        c.conn.execute("UPDATE users SET auth_state = ?, status = ? WHERE user_id = ?",
                       (state, status, ALICE))  # fmt: skip
        assert not store.save(ALICE, _token(access="ya29.late"), scopes=(), now=NOW)
        assert "ya29.expiring" in store.load(ALICE)
