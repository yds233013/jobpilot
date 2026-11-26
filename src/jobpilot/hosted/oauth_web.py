"""Google sign-in for the hosted web app: the OAuth 2.0 web-server flow with PKCE.

``begin`` makes a random ``state`` and PKCE ``code_verifier``, stores the state's SHA-256
(with the verifier) in ``control.oauth_states`` for 15 minutes, and returns Google's
consent URL for exactly :data:`jobpilot.google_auth.SCOPES` (``access_type=offline``,
``prompt=consent``, ``include_granted_scopes=true``, S256 challenge).

``finish`` pops that state exactly once (a reused or expired state is refused), exchanges
the code through ``send_guard.post_form`` (``POST oauth2.googleapis.com/token``, already
allow-listed), refuses a token that lacks a scope, reads the address with the guarded
``users.getProfile`` (no openid scope needed), and then:

- **not invited** -> the token is dropped on the floor: no ``users`` row, no
  ``google_tokens`` row, nothing but a code in ``audit``;
- invited -> the user row is created (or found) and the token is stored encrypted
  (:func:`jobpilot.hosted.crypto.encrypt`, AAD = ``user_id|key_id``).

The web process never writes a user's folder; the worker materializes it from ``users``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from urllib.parse import urlencode

from jobpilot.errors import ConfigError, JobPilotError
from jobpilot.google_auth import SCOPES, missing_scopes
from jobpilot.hosted.control import (
    OAUTH_STATE_TTL,
    ControlDB,
    canonical_email,
    new_user_id,
    secret_hash,
)
from jobpilot.hosted.crypto import KeyRing, encrypt
from jobpilot.send_guard import guarded_http, post_form
from jobpilot.tracker.db import transaction

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"  # the browser goes here, not us
TOKEN_URL = "https://oauth2.googleapis.com/token"
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
# settings.get for the user's Google Calendar time zone (calendar.readonly is granted)
CALENDAR_TZ_URL = "https://www.googleapis.com/calendar/v3/users/me/settings/timezone"
CALLBACK_PATH = "/oauth/callback"
FOUNDER_CAP, FRIEND_CAP = 25.0, 5.0  # daily_usd_cap defaults (review change 30)
# Used only when Google Calendar doesn't tell us the user's zone; the welcome text says
# which zone is in use and how to change it (QS-02).
DEFAULT_TIMEZONE = "America/Los_Angeles"
# The /account picker: a short list, not every IANA zone (a zone Google Calendar gave us
# that isn't listed is added for that user).
TIMEZONES = (
    "America/Los_Angeles", "America/Denver", "America/Phoenix", "America/Chicago",
    "America/New_York", "America/Anchorage", "Pacific/Honolulu", "Europe/London",
    "Europe/Berlin", "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney", "UTC",
)  # fmt: skip
TIMEZONE_LABELS = MappingProxyType({
    "America/Los_Angeles": "Pacific time (Los Angeles)",
    "America/Denver": "Mountain time (Denver)",
    "America/Phoenix": "Arizona time (Phoenix)",
    "America/Chicago": "Central time (Chicago)",
    "America/New_York": "Eastern time (New York)",
    "America/Anchorage": "Alaska time (Anchorage)",
    "Pacific/Honolulu": "Hawaii time (Honolulu)",
    "Europe/London": "UK time (London)",
    "Europe/Berlin": "Central European time (Berlin)",
    "Asia/Kolkata": "India time (Kolkata)",
    "Asia/Singapore": "Singapore time",
    "Asia/Tokyo": "Japan time (Tokyo)",
    "Australia/Sydney": "Sydney time",
    "UTC": "UTC",
})


def timezone_label(tz: str) -> str:
    """Plain words for a zone: "Eastern time (New York)"; an unlisted zone by its city."""
    if tz in TIMEZONE_LABELS:
        return TIMEZONE_LABELS[tz]
    city = tz.rsplit("/", 1)[-1].replace("_", " ")
    return f"{city} time"


# Plain names, the same words as the help page and Google's consent screen (QS-06).
SCOPE_NAMES = MappingProxyType({
    "https://www.googleapis.com/auth/gmail.readonly": "Read your email",
    "https://www.googleapis.com/auth/gmail.compose": "Manage drafts and send email",
    "https://www.googleapis.com/auth/calendar.readonly": "See your calendars",
    "https://www.googleapis.com/auth/calendar.events": "View and edit events",
})
MISSING_SCOPES = ("Some permissions were not ticked: {scopes}. Go back, sign in again and "
                  "tick every checkbox on the consent screen.")  # fmt: skip
NO_GMAIL = ("JobPilot needs a Gmail inbox, and this Google account doesn't have Gmail turned "
            "on. Please try again and sign in with your Gmail account (the one you were "
            "invited with). Nothing was saved, and JobPilot's access to this account has "
            "been removed.")  # fmt: skip
NOT_CONFIGURED = ("JobPilot isn't set up correctly right now, so it couldn't save your "
                  "sign-in. Nothing was kept, and JobPilot's access to your Google account "
                  "has been removed. Please tell the person who invited you, and try again "
                  "later.")  # fmt: skip
SIGNIN_FAILED = ("Something went wrong while finishing your sign-in. Nothing was kept, and "
                 "JobPilot's access to your Google account has been removed. Please try "
                 "again in a few minutes.")  # fmt: skip


def scope_names(scopes) -> list[str]:
    """Plain-English names for scope URLs (an unknown scope keeps its last path part)."""
    return [SCOPE_NAMES.get(s, s.rsplit("/", 1)[-1]) for s in sorted(scopes)]


class OAuthError(JobPilotError):
    """A sign-in that must not proceed. ``code`` is safe to log; ``status`` is the HTTP
    status the web view returns."""

    def __init__(self, code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.status = code, status


@dataclass(frozen=True)
class GoogleClient:
    client_id: str
    client_secret: str
    redirect_uri: str  # ${PUBLIC_BASE_URL}/oauth/callback, registered on the client

    @classmethod
    def from_env(cls) -> GoogleClient:
        base = (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
        cid, secret = os.environ.get("GOOGLE_CLIENT_ID"), os.environ.get("GOOGLE_CLIENT_SECRET")
        if not (base and cid and secret):
            raise OAuthError("not_configured", "Google sign-in is not configured.", status=503)
        return cls(cid, secret, base + CALLBACK_PATH)


@dataclass(frozen=True)
class SignIn:
    user_id: str
    email: str
    created: bool


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _ts(now: datetime) -> str:
    return now.astimezone(UTC).isoformat()


# -- state ------------------------------------------------------------------------------------


def put_state(ctrl: ControlDB, state: str, code_verifier: str, *, user_hint: str | None,
              now: datetime) -> None:  # fmt: skip
    ctrl.conn.execute("DELETE FROM oauth_states WHERE expires_at <= ?", (_ts(now),))
    ctrl.conn.execute(
        "INSERT INTO oauth_states (state_hash, code_verifier, user_hint, expires_at) "
        "VALUES (?, ?, ?, ?)",
        (secret_hash(state), code_verifier, user_hint, _ts(now + OAUTH_STATE_TTL)),
    )


def pop_state(ctrl: ControlDB, state: str, *, now: datetime) -> tuple[str, str | None] | None:
    """``(code_verifier, user_hint)`` exactly once; None when unknown, reused or expired
    (the row is deleted either way)."""
    if not isinstance(state, str) or not 20 <= len(state) <= 200:
        return None
    rows = ctrl.conn.execute(
        "DELETE FROM oauth_states WHERE state_hash = ? RETURNING code_verifier, user_hint, "
        "expires_at", (secret_hash(state),)).fetchall()  # fmt: skip
    if not rows or rows[0]["expires_at"] <= _ts(now):
        return None
    return rows[0]["code_verifier"], rows[0]["user_hint"]


def begin(ctrl: ControlDB, client: GoogleClient, *, now: datetime,
          user_hint: str | None = None) -> tuple[str, str]:  # fmt: skip
    """``(consent URL, state)``. The caller also binds ``state`` to the browser (a signed
    cookie), so a callback URL forwarded to someone else's browser is refused."""
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)  # 86 chars, inside RFC 7636's 43..128
    put_state(ctrl, state, verifier, user_hint=user_hint, now=now)
    params = {
        "client_id": client.client_id,
        "redirect_uri": client.redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
    }
    if user_hint:
        params["login_hint"] = user_hint
    return f"{AUTH_URL}?{urlencode(params)}", state


# -- the callback -------------------------------------------------------------------------------


def exchange_code(client: GoogleClient, code: str, verifier: str) -> dict:
    status, content = post_form(TOKEN_URL, {
        "code": code,
        "client_id": client.client_id,
        "client_secret": client.client_secret,
        "redirect_uri": client.redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    })  # fmt: skip
    try:
        body = json.loads(content or b"{}")
    except (ValueError, UnicodeDecodeError):
        body = {}
    if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
        raise OAuthError("exchange_failed", "Google didn't accept that sign-in. Please try "
                         "again from the start.")  # fmt: skip
    return body


def profile_email(access_token: str) -> str:
    """``users.getProfile`` through the guard (an allow-listed GET)."""
    resp, content = guarded_http(10).request(
        PROFILE_URL, "GET", headers={"Authorization": f"Bearer {access_token}"})
    try:
        status = int(resp.status)
        body = json.loads(content or b"{}")
        email = body.get("emailAddress") if status == 200 else None
    except (ValueError, UnicodeDecodeError, AttributeError, TypeError):
        status, body, email = 0, {}, None
    if status == 400 and _no_gmail(body):
        raise OAuthError("no_gmail", NO_GMAIL)
    if not isinstance(email, str) or "@" not in email:
        raise OAuthError("profile_failed", "Couldn't read your Gmail address. Please try again.")
    return email.strip().lower()


def _no_gmail(body: object) -> bool:
    """Gmail's answer for a Google account that has no mailbox: 400 FAILED_PRECONDITION,
    "Mail service not enabled"."""
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return False
    text = f"{err.get('status', '')} {err.get('message', '')}".lower()
    return "failed_precondition" in text or "mail service not enabled" in text


def calendar_timezone(access_token: str) -> str | None:
    """The user's Google Calendar time zone (``settings.get timezone``), or None when
    Google doesn't say or names a zone we can't use. Best effort, never raises."""
    from zoneinfo import ZoneInfo

    try:
        resp, content = guarded_http(10).request(
            CALENDAR_TZ_URL, "GET", headers={"Authorization": f"Bearer {access_token}"})
        if int(resp.status) != 200:
            return None
        value = json.loads(content or b"{}").get("value")
        if not isinstance(value, str) or not 1 <= len(value) <= 64:
            return None
        ZoneInfo(value)  # a real IANA zone, or this raises
        return value
    except Exception:  # noqa: BLE001 - the default zone (and the welcome says so)
        return None


def token_json(client: GoogleClient, body: dict, *, now: datetime) -> str:
    """The authorized-user JSON ``Credentials.from_authorized_user_info`` reads."""
    expiry = now.astimezone(UTC) + timedelta(seconds=int(body.get("expires_in") or 3600))
    return json.dumps({
        "token": body["access_token"],
        "refresh_token": body.get("refresh_token"),
        "token_uri": TOKEN_URL,
        "client_id": client.client_id,
        "client_secret": client.client_secret,
        "scopes": sorted(set(str(body.get("scope") or "").split())),
        "expiry": expiry.replace(tzinfo=None).isoformat(timespec="seconds") + "Z",
    })  # fmt: skip


def _admins() -> set[str]:
    return {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()}


def save_token(ctrl: ControlDB, user_id: str, token: str, *, scopes: Sequence[str],
               keys: KeyRing, now: datetime) -> None:  # fmt: skip
    """Web-side write of a fresh sign-in (no tenant scope exists in the web process).
    The worker's TokenStore (A) reads and refreshes it."""
    kid, blob = encrypt(token.encode(), user_id=user_id, keys=keys)
    ctrl.conn.execute(
        "INSERT INTO google_tokens (user_id, ciphertext, key_id, issued_at, refreshed_at, "
        "scopes) VALUES (?, ?, ?, ?, NULL, ?) ON CONFLICT (user_id) DO UPDATE SET "
        "ciphertext = excluded.ciphertext, key_id = excluded.key_id, "
        "issued_at = excluded.issued_at, refreshed_at = NULL, scopes = excluded.scopes",
        (user_id, blob, kid, _ts(now), " ".join(sorted(scopes))),
    )


def _find_user(ctrl: ControlDB, email: str):
    r = ctrl.conn.execute("SELECT user_id, status FROM users WHERE google_email = ?",
                          (email,)).fetchone()  # fmt: skip
    if r is not None:
        return r
    want = canonical_email(email)  # e.g. invited as jane.doe@, Google says janedoe@
    for row in ctrl.conn.execute("SELECT user_id, status, google_email FROM users"):
        if canonical_email(row["google_email"]) == want:
            return row
    return None


def _upsert_user(ctrl: ControlDB, email: str, *, now: datetime,
                 timezone: str | None = None) -> tuple[str, bool]:  # fmt: skip
    r = _find_user(ctrl, email)
    if r is not None:
        if r["status"] == "deleting":
            raise OAuthError("deleting", "This account is being deleted. Nothing was kept, "
                             "and JobPilot's access to your Google account has been removed. "
                             "Try again in a few minutes to start fresh.",
                             status=409)  # fmt: skip
        # Signing in again clears an expired/revoked token. It does NOT resume a paused
        # account (QS-03): a friend who paused may be signing in only to delete; the
        # account page asks "Resume or delete" and only Resume reads mail again.
        ctrl.conn.execute("UPDATE users SET auth_state = 'ok' WHERE user_id = ?",
                          (r["user_id"],))  # fmt: skip
        return r["user_id"], False
    user_id = new_user_id()
    cap = FOUNDER_CAP if email in _admins() else float(
        os.environ.get("DAILY_USD_CAP_DEFAULT") or FRIEND_CAP)  # fmt: skip
    ctrl.conn.execute(
        "INSERT INTO users (user_id, google_email, status, auth_state, created_at, timezone, "
        "daily_usd_cap) VALUES (?, ?, 'active', 'ok', ?, ?, ?)",
        (user_id, email, _ts(now), timezone or DEFAULT_TIMEZONE, cap))
    want = canonical_email(email)
    for (invited,) in ctrl.conn.execute("SELECT email FROM invites WHERE accepted_at IS NULL"
                                        ).fetchall():  # fmt: skip
        if canonical_email(invited) == want:
            ctrl.conn.execute("UPDATE invites SET accepted_at = ? WHERE email = ?",
                              (_ts(now), invited))  # fmt: skip
    return user_id, True


def _revoke_quietly(body: dict) -> None:
    """Best effort: take back a grant we are not keeping (non-invitee, missing scope, no
    refresh token), so the person's Google account stops listing JobPilot. Never fails
    the sign-in path; the refusal page is shown either way."""
    from jobpilot.google_auth import revoke

    try:
        revoke(json.dumps({"refresh_token": body.get("refresh_token"),
                           "token": body.get("access_token")}))  # fmt: skip
    except Exception as e:  # noqa: BLE001 - a code only, never the token
        import logging

        logging.getLogger("jobpilot.hosted.web").warning("revoke failed: %s", type(e).__name__)


def finish(ctrl: ControlDB, client: GoogleClient, *, code: str, state: str, now: datetime,
           keys: KeyRing | None = None) -> SignIn:  # fmt: skip
    popped = pop_state(ctrl, state, now=now)
    if popped is None:
        raise OAuthError("bad_state", "This sign-in link has expired or was already used. "
                         "Please start again.")  # fmt: skip
    verifier, _hint = popped
    if not isinstance(code, str) or not 10 <= len(code) <= 2048:
        raise OAuthError("no_code", "Google didn't send a sign-in code. Please start again.")
    try:
        body = exchange_code(client, code, verifier)
    except OAuthError:
        raise
    except Exception as e:  # noqa: BLE001 - e.g. a network error; no token exists yet
        _log().error("sign-in code exchange failed: %s", type(e).__name__)
        raise OAuthError("exchange_failed", SIGNIN_FAILED, status=503) from None
    # From here on Google has granted access. ANY failure takes the grant back exactly
    # once (best effort) before the refusal page; nothing below revokes on its own.
    try:
        return _finish_granted(ctrl, client, body, now=now, keys=keys)
    except OAuthError:
        _revoke_quietly(body)
        raise
    except Exception as e:  # noqa: BLE001 - a code only, never the text (it may hold data)
        _log().error("sign-in failed after consent: %s", type(e).__name__)
        _revoke_quietly(body)
        try:
            ctrl.audit(None, "signin_failed", now=now)
        except Exception:  # noqa: BLE001 - the friendly page matters more than the audit
            pass
        raise OAuthError("signin_failed", SIGNIN_FAILED, status=503) from None
    except BaseException:
        _revoke_quietly(body)
        raise


def _log():
    import logging

    return logging.getLogger("jobpilot.hosted.web")


def _finish_granted(ctrl: ControlDB, client: GoogleClient, body: dict, *, now: datetime,
                    keys: KeyRing | None) -> SignIn:  # fmt: skip
    """Everything after the code exchange. Refusals raise; :func:`finish` revokes."""
    granted = body.get("scope")
    missing = missing_scopes(granted)
    if missing:
        ctrl.audit(None, "signin_missing_scopes", now=now)
        raise OAuthError("missing_scopes",
                         MISSING_SCOPES.format(scopes=", ".join(scope_names(missing))))
    if not body.get("refresh_token"):
        raise OAuthError("no_refresh_token", "Google didn't grant offline access. Please sign "
                         "in again and approve every step.")  # fmt: skip
    try:
        email = profile_email(str(body["access_token"]))
    except OAuthError as e:  # a sign-in we refuse keeps no grant at Google (QS-05)
        ctrl.audit(None, f"signin_{e.code}", now=now)
        raise
    if not ctrl.is_invited(email):
        # Discard (no row of any kind names this person); finish revokes the grant.
        ctrl.audit(None, "signin_not_invited", now=now)
        raise OAuthError("not_invited", "JobPilot is invite-only for now, and this Google "
                         "account isn't on the list. Ask the person who invited you to add "
                         "it.", status=403)  # fmt: skip
    new = _find_user(ctrl, email) is None
    tz = calendar_timezone(str(body["access_token"])) if new else None
    try:
        keyring = keys or KeyRing.from_env()
        with transaction(ctrl.conn):
            user_id, created = _upsert_user(ctrl, email, now=now, timezone=tz)
            save_token(ctrl, user_id, token_json(client, body, now=now),
                       scopes=sorted(set(str(granted).split())), keys=keyring,
                       now=now)  # fmt: skip
            # first sync as soon as the worker sees the user (A owns the schedule otherwise)
            ctrl.conn.execute("INSERT INTO user_schedule (user_id, next_pipeline_at) VALUES "
                              "(?, ?) ON CONFLICT (user_id) DO NOTHING",
                              (user_id, _ts(now)))  # fmt: skip
            ctrl.audit(user_id, "signup" if created else "signin", now=now)
    except ConfigError as e:
        # TOKEN_ENC_KEYS is broken (QS-01): nothing was stored (the transaction rolled
        # back); finish takes back the grant and says so, never a bare 500.
        _log().error("sign-in could not store the token: %s", type(e).__name__)
        ctrl.audit(None, "signin_token_store_failed", now=now)
        raise OAuthError("not_configured", NOT_CONFIGURED, status=503) from None
    except OAuthError as e:
        if e.code == "deleting":
            ctrl.audit(None, "signin_deleting", now=now)
        raise
    return SignIn(user_id, email, created)
