"""Installed-app OAuth for Gmail + Calendar, with the token cached in ~/.jobpilot.

Hosted mode (``JOBPILOT_HOSTED=1`` or ``hosted_mode``) never touches ``token.json``: the
worker installs a :class:`~jobpilot.hosted.crypto.TokenStore` with
:func:`use_token_store`, credentials are read for the current tenant only, and a refreshed
token is re-encrypted into the store. Sign-in happens on the web (``hosted/oauth_web``).
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime

from google.auth.exceptions import RefreshError, TransportError
from google.oauth2.credentials import Credentials

from jobpilot.config import Config, write_private_file
from jobpilot.errors import (
    AuthExpiredError,
    AuthRequiredError,
    CredentialsMissingError,
    NetworkError,
)
from jobpilot.send_guard import guarded_auth_request, post_form

SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar.readonly",
    # Phase 7: invites the user approves in the assistant (events.insert, executor only)
    "https://www.googleapis.com/auth/calendar.events",
)

_RERUN = "Run `jobpilot auth` to sign in again."
_RECONNECT = "Reconnect Google from your JobPilot account page (send /account)."


class AuthRevokedError(AuthRequiredError):
    """Hosted: the user disconnected Google (or is being deleted) while this unit ran.
    Not an expiry: the worker must leave ``auth_state='revoked'`` alone so the grant is
    revoked at Google."""


# The hosted token store. A process-wide service object, not user data: each load/save
# is for the current tenant only (the store refuses any other user).
_store: dict = {"store": None}
_store_lock = threading.Lock()


def hosted(config: Config | None = None) -> bool:
    return os.environ.get("JOBPILOT_HOSTED") == "1" or bool(getattr(config, "hosted_mode", False))


def use_token_store(store) -> Callable[[], None]:
    """Hosted worker start-up: read and write Google tokens through ``store``. Returns a
    function that uninstalls it."""
    with _store_lock:
        _store["store"] = store

    def remove() -> None:
        with _store_lock:
            if _store["store"] is store:
                _store["store"] = None

    return remove


def _tenant_store():
    from jobpilot.hosted.tenancy import require_tenant

    store = _store["store"]
    if store is None:
        raise AuthRequiredError("Hosted mode has no token store installed.")
    return store, require_tenant().user_id


def credentials_help(config: Config) -> str:
    return (
        f"OAuth client file not found at {config.credentials_path}\n"
        "Create one: Google Cloud Console -> APIs & Services -> Credentials -> "
        "Create credentials -> OAuth client ID -> Application type 'Desktop app' -> "
        f"Download JSON, then save it as:\n  {config.credentials_path}\n"
        "(Also enable the Gmail API and Google Calendar API for that project.)"
    )


def _scope_set(value) -> set[str]:
    if not value:
        return set()
    return set(value.split()) if isinstance(value, str) else set(value)


def missing_scopes(granted) -> set[str]:
    return set(SCOPES) - _scope_set(granted)


def save_token(config: Config, creds: Credentials) -> None:
    if hosted(config):  # never a token.json in a hosted home
        store, user_id = _tenant_store()
        _save_refreshed(store, user_id, creds)
        return
    write_private_file(config.token_path, creds.to_json())


def run_auth_flow(config: Config) -> Credentials:
    """Open the browser for consent and cache the resulting token (mode 600).

    Documented exception to the send guard: the one-time authorization-code exchange
    inside ``InstalledAppFlow`` is done by google-auth-oauthlib (requests-oauthlib) and
    talks only to Google's OAuth token endpoint. Every later request is guarded.
    """
    from google_auth_oauthlib.flow import InstalledAppFlow

    if hosted(config):
        raise AuthRequiredError(f"Hosted mode signs in on the web. {_RECONNECT}")
    if not config.credentials_path.exists():
        raise CredentialsMissingError(credentials_help(config))
    config.credentials_path.chmod(0o600)
    flow = InstalledAppFlow.from_client_secrets_file(str(config.credentials_path), SCOPES)
    # prompt=consent + offline guarantees a refresh token even on re-auth.
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    missing = missing_scopes(getattr(creds, "granted_scopes", None) or creds.scopes)
    if missing:
        raise AuthRequiredError(
            "Some permissions were not granted: "
            + ", ".join(sorted(missing))
            + ". Run `jobpilot auth` again and tick every checkbox on the consent screen."
        )
    save_token(config, creds)
    return creds


def load_credentials(config: Config, *, refresh: bool = True) -> Credentials:
    """Return valid cached credentials, refreshing them if needed. Never opens a browser."""
    if hosted(config):
        return _load_hosted(refresh=refresh)
    path = config.token_path
    if not path.exists():
        raise AuthRequiredError(f"Not signed in (no {path}). {_RERUN}")
    try:
        # The token's own granted scopes: refreshing must not ask for a scope the user has
        # not consented to yet (doctor reports missing ones; `jobpilot auth` adds them).
        creds = Credentials.from_authorized_user_file(str(path))
    except (ValueError, json.JSONDecodeError) as e:
        raise AuthRequiredError(f"{path} is unreadable ({e}). {_RERUN}") from e
    if creds.valid or not refresh:
        return creds
    _refresh(creds, _RERUN)
    save_token(config, creds)
    return creds


def _refresh(creds: Credentials, rerun: str) -> None:
    if not creds.refresh_token:
        raise AuthExpiredError(f"Token expired and has no refresh token. {rerun}")
    try:
        creds.refresh(guarded_auth_request())
    except RefreshError as e:
        raise AuthExpiredError(
            "Google rejected the saved refresh token: it expired or was revoked. "
            "Apps whose OAuth consent screen is in 'Testing' mode get refresh tokens "
            f"that expire after 7 days. {rerun}"
        ) from e
    except TransportError as e:
        raise NetworkError(f"Could not reach Google to refresh the token: {e}") from e


def _load_hosted(*, refresh: bool) -> Credentials:
    """The current tenant's token from the store; a refresh is re-encrypted into it."""
    store, user_id = _tenant_store()
    raw = store.load(user_id)
    if raw is None:  # every hosted user gets a row at sign-in: gone means disconnected
        raise AuthRevokedError(f"Google is not connected. {_RECONNECT}")
    try:
        creds = Credentials.from_authorized_user_info(json.loads(raw))
    except (ValueError, json.JSONDecodeError) as e:
        raise AuthRequiredError(f"The stored Google token is unreadable. {_RECONNECT}") from e
    if creds.valid or not refresh:
        return creds
    _refresh(creds, _RECONNECT)
    _save_refreshed(store, user_id, creds)
    return creds


def _save_refreshed(store, user_id: str, creds: Credentials) -> None:
    """A refresh never re-creates a token row: if a disconnect/delete removed it (or one
    is pending) meanwhile, the refreshed token is dropped and the caller is told."""
    if not store.save_refreshed(user_id, creds.to_json(),
                                scopes=sorted(_scope_set(creds.scopes)), now=datetime.now(UTC)
                                ):  # fmt: skip
        raise AuthRevokedError(f"Google was disconnected. {_RECONNECT}")


def revoke(token_json: str, *, timeout: float = 10.0) -> bool:
    """Hosted disconnect/delete: revoke the grant at Google (the refresh token, which
    also kills its access tokens), in a POST body through the guard. True when Google
    revoked it or says it is already invalid (400); False on any other answer (retry).
    Network errors raise."""
    try:
        info = json.loads(token_json)
    except ValueError:
        return True  # nothing usable to revoke
    token = info.get("refresh_token") or info.get("token")
    if not token:
        return True
    status, _ = post_form("https://oauth2.googleapis.com/revoke", {"token": token},
                          timeout=timeout)  # fmt: skip
    return status in (200, 400)


def granted_scopes(creds: Credentials, *, timeout: float = 10.0) -> set[str]:
    """Ask Google which scopes the current access token actually carries.

    The token is sent in a POST body (never in a URL), through the guarded transport.
    """
    status, content = post_form(
        "https://oauth2.googleapis.com/tokeninfo", {"access_token": creds.token}, timeout=timeout
    )
    if status != 200:
        raise AuthExpiredError(f"tokeninfo rejected the access token (HTTP {status}). {_RERUN}")
    return _scope_set(json.loads(content).get("scope", ""))
