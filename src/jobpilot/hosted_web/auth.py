"""Web sign-in state: two signed cookies, no server-side sessions.

- ``jp_session``: the signed-in user_id, 12 hours. Every request re-reads the user's row,
  so a paused or deleted account loses access at once.
- ``jp_oauth``: the hash of the OAuth ``state`` this browser started, 15 minutes. The
  callback refuses a ``state`` this browser didn't start (a forwarded callback URL can't
  sign someone into another person's account).
"""

from __future__ import annotations

import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.core import signing

from jobpilot.hosted.control import ControlDB, User, secret_hash, valid_user_id

SESSION_COOKIE = "jp_session"
OAUTH_COOKIE = "jp_oauth"
SESSION_AGE = timedelta(hours=12)
OAUTH_AGE = timedelta(minutes=15)
_SESSION_SALT = "jobpilot.hosted.session"
_OAUTH_SALT = "jobpilot.hosted.oauth"


def _cookie(response, name: str, value: str, age: timedelta) -> None:
    response.set_cookie(name, value, max_age=int(age.total_seconds()), httponly=True,
                        secure=bool(getattr(settings, "SESSION_COOKIE_SECURE", False)),
                        samesite="Lax", path="/")  # fmt: skip


def sign_in(response, user_id: str, ctrl: ControlDB | None = None) -> None:
    """A fresh cookie (new nonce: a session is rotated at every sign-in) bound to the
    user's current session epoch; bumping the epoch ends it server-side."""
    from jobpilot.hosted.linking import session_epoch

    own = ctrl is None
    ctrl = ctrl or ControlDB.open()
    try:
        epoch = session_epoch(ctrl, user_id)
    finally:
        if own:
            ctrl.close()
    value = {"u": user_id, "e": epoch, "n": secrets.token_urlsafe(9)}
    _cookie(response, SESSION_COOKIE, signing.dumps(value, salt=_SESSION_SALT), SESSION_AGE)


def sign_out(response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", samesite="Lax")


def session_user(request, ctrl: ControlDB) -> User | None:
    """The signed-in user, unless the cookie is bad/old or the account is being deleted."""
    raw = request.COOKIES.get(SESSION_COOKIE)
    if not raw:
        return None
    try:
        data = signing.loads(raw, salt=_SESSION_SALT, max_age=SESSION_AGE.total_seconds())
    except signing.BadSignature:
        return None
    user_id = data.get("u") if isinstance(data, dict) else None
    if not valid_user_id(user_id):
        return None
    from jobpilot.hosted.linking import session_epoch

    if data.get("e") != session_epoch(ctrl, user_id):
        return None  # signed out (or paused / disconnected / deleted) since
    user = ctrl.get_user(user_id)
    return user if user is not None and user.status != "deleting" else None


def bind_oauth_state(response, state: str) -> None:
    _cookie(response, OAUTH_COOKIE, signing.dumps(secret_hash(state), salt=_OAUTH_SALT),
            OAUTH_AGE)  # fmt: skip


def oauth_state_matches(request, state: str) -> bool:
    raw = request.COOKIES.get(OAUTH_COOKIE)
    if not raw or not state:
        return False
    try:
        want = signing.loads(raw, salt=_OAUTH_SALT, max_age=OAUTH_AGE.total_seconds())
    except signing.BadSignature:
        return False
    return isinstance(want, str) and hmac.compare_digest(want, secret_hash(state))


def clear_oauth_state(response) -> None:
    response.delete_cookie(OAUTH_COOKIE, path="/", samesite="Lax")
