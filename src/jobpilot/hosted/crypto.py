"""Google tokens at rest: AES-256-GCM, bound to the user it was issued for.

AAD is ``"<user_id>|<key_id>"``, so a ciphertext copied to another user's row (or
relabelled with another key id) fails authentication instead of decrypting. Keys come
from ``TOKEN_ENC_KEYS`` (``kid:base64,kid:base64``; the first is current, the rest only
decrypt, for rotation). A blob is ``nonce (12 bytes) || ciphertext+tag``.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from jobpilot.errors import ConfigError, JobPilotError

KEYS_ENV = "TOKEN_ENC_KEYS"
NONCE_BYTES = 12
_KID = re.compile(r"[A-Za-z0-9_-]{1,32}")


class TokenDecryptError(JobPilotError):
    """Wrong user, wrong key id, unknown key or tampered ciphertext. Never says which."""


@dataclass(frozen=True)
class KeyRing:
    keys: tuple[tuple[str, bytes], ...]  # (key_id, 32-byte key); the first is current

    def __post_init__(self) -> None:
        if not self.keys:
            raise ConfigError(f"{KEYS_ENV} has no keys")
        kids = [k for k, _ in self.keys]
        if len(set(kids)) != len(kids):
            raise ConfigError(f"{KEYS_ENV} repeats a key id")
        for kid, key in self.keys:
            if not _KID.fullmatch(kid) or len(key) != 32:
                raise ConfigError(f"{KEYS_ENV}: key {kid!r} must be a short id and 32 bytes")

    @classmethod
    def parse(cls, value: str) -> KeyRing:
        keys = []
        for item in (v.strip() for v in value.split(",")):
            if not item:
                continue
            kid, sep, b64 = item.partition(":")
            try:
                key = base64.b64decode(b64, validate=True) if sep else b""
            except (binascii.Error, ValueError):
                key = b""
            keys.append((kid, key))
        return cls(tuple(keys))

    @classmethod
    def from_env(cls) -> KeyRing:
        return cls.parse(os.environ.get(KEYS_ENV, ""))

    @property
    def current_id(self) -> str:
        return self.keys[0][0]

    def key(self, key_id: str) -> bytes | None:
        return next((k for kid, k in self.keys if kid == key_id), None)


def _aad(user_id: str, key_id: str) -> bytes:
    return f"{user_id}|{key_id}".encode()


def encrypt(plaintext: bytes, *, user_id: str, keys: KeyRing) -> tuple[str, bytes]:
    """Encrypt for ``user_id`` under the current key; returns ``(key_id, blob)``."""
    if not user_id:
        raise ValueError("user_id is required")
    kid = keys.current_id
    nonce = os.urandom(NONCE_BYTES)
    blob = nonce + AESGCM(keys.key(kid)).encrypt(nonce, plaintext, _aad(user_id, kid))
    return kid, blob


def decrypt(blob: bytes, *, user_id: str, key_id: str, keys: KeyRing) -> bytes:
    key = keys.key(key_id)
    if key is None or not user_id or len(blob) <= NONCE_BYTES:
        raise TokenDecryptError("stored Google token cannot be decrypted")
    try:
        return AESGCM(key).decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], _aad(user_id, key_id))
    except InvalidTag:
        raise TokenDecryptError("stored Google token cannot be decrypted") from None


class TokenStore(Protocol):
    """Where hosted mode keeps each user's Google token (never ``token.json``).

    ``token_json`` is the authorized-user JSON that ``Credentials.to_json()`` writes and
    ``Credentials.from_authorized_user_info`` reads. Implementations encrypt with
    :func:`encrypt` (AAD binds the row to ``user_id``) and refuse a ``user_id`` other than
    the current tenant's.
    """

    def load(self, user_id: str) -> str | None:
        """The decrypted token JSON, or None when the user has no token row."""
        ...

    def save(self, user_id: str, token_json: str, *, scopes: Sequence[str], now: datetime
             ) -> None:  # fmt: skip
        """Insert or replace (a refresh re-encrypts under the current key)."""
        ...

    def delete(self, user_id: str) -> bool:
        """Remove the row (disconnect / delete). True when one existed."""
        ...


class ControlTokenStore:
    """The :class:`TokenStore` over ``control.google_tokens``.

    Every call names a ``user_id`` that must be the active ``current_tenant`` (the worker
    runs each unit of work in a tenant scope); the web process, which never opens a
    tenant, builds one with ``require_scope=False`` to store a token at sign-in. Either
    way AAD binds each row to its user, so a ciphertext copied into another user's row
    does not decrypt.

    ``issued_at`` is when Google issued the refresh token (Testing-mode apps lose it 7
    days later): a save carrying a new refresh token resets it; a save after an access
    token refresh only sets ``refreshed_at``."""

    def __init__(self, control, keys: KeyRing, *, require_scope: bool = True) -> None:
        self.control, self.keys, self.require_scope = control, keys, require_scope

    def _check(self, user_id: str) -> None:
        from jobpilot.hosted.tenancy import TenantMismatch, current_tenant

        ctx = current_tenant.get()
        if ctx is None and not self.require_scope:
            return
        if ctx is None or ctx.user_id != user_id:
            raise TenantMismatch("a Google token for a user other than the current tenant")

    def _row(self, user_id: str):
        return self.control.conn.execute(
            "SELECT ciphertext, key_id FROM google_tokens WHERE user_id = ?", (user_id,)
        ).fetchone()

    def load(self, user_id: str) -> str | None:
        self._check(user_id)
        with self.control._lock:
            r = self._row(user_id)
        if r is None:
            return None
        return decrypt(bytes(r[0]), user_id=user_id, key_id=r[1], keys=self.keys).decode()

    def save(self, user_id: str, token_json: str, *, scopes: Sequence[str], now: datetime
             ) -> bool:  # fmt: skip
        """The TokenStore write (a refresh): UPDATE-only, see :meth:`save_refreshed`.
        Sign-in rows are created by the web (``oauth_web.save_token``) or, in tests, by
        :meth:`insert_signin`."""
        return self.save_refreshed(user_id, token_json, scopes=scopes, now=now)

    def insert_signin(self, user_id: str, token_json: str, *, scopes: Sequence[str],
                      now: datetime) -> None:  # fmt: skip
        """Insert or replace the row at sign-in (what B's ``oauth_web.save_token`` does)."""
        import json

        from jobpilot.hosted.control import ts

        self._check(user_id)
        kid, blob = encrypt(token_json.encode(), user_id=user_id, keys=self.keys)
        refresh = (json.loads(token_json) or {}).get("refresh_token")
        with self.control._lock:
            old = self._row(user_id)
            try:
                same = old is not None and refresh and json.loads(decrypt(
                    bytes(old[0]), user_id=user_id, key_id=old[1], keys=self.keys
                )).get("refresh_token") == refresh  # fmt: skip
            except TokenDecryptError:
                same = False
            if same:
                self.control.conn.execute(
                    "UPDATE google_tokens SET ciphertext = ?, key_id = ?, refreshed_at = ?, "
                    "scopes = ? WHERE user_id = ?",
                    (blob, kid, ts(now), " ".join(sorted(scopes)), user_id),
                )  # fmt: skip
            else:
                self.control.conn.execute(
                    "INSERT INTO google_tokens (user_id, ciphertext, key_id, issued_at, "
                    "refreshed_at, scopes) VALUES (?, ?, ?, ?, NULL, ?) ON CONFLICT (user_id) "
                    "DO UPDATE SET ciphertext = excluded.ciphertext, key_id = excluded.key_id, "
                    "issued_at = excluded.issued_at, refreshed_at = NULL, scopes = excluded.scopes",
                    (user_id, blob, kid, ts(now), " ".join(sorted(scopes))),
                )  # fmt: skip

    def save_refreshed(self, user_id: str, token_json: str, *, scopes: Sequence[str],
                       now: datetime) -> bool:  # fmt: skip
        """Write back a refreshed token: an UPDATE only, and only while the user's
        ``auth_state`` is ``ok`` or ``expiring``, so a refresh racing a disconnect (a
        pending revoke, or the row already gone) or a delete writes nothing; False then."""
        from jobpilot.hosted.control import ts

        self._check(user_id)
        kid, blob = encrypt(token_json.encode(), user_id=user_id, keys=self.keys)
        with self.control._lock:
            cur = self.control.conn.execute(
                "UPDATE google_tokens SET ciphertext = ?, key_id = ?, refreshed_at = ?, "
                "scopes = ? WHERE user_id = ? AND EXISTS (SELECT 1 FROM users WHERE "
                "users.user_id = google_tokens.user_id AND users.auth_state IN "
                "('ok', 'expiring') AND users.status = 'active')",
                (blob, kid, ts(now), " ".join(sorted(scopes)), user_id),
            )  # fmt: skip
        return cur.rowcount == 1

    def delete(self, user_id: str) -> bool:
        self._check(user_id)
        with self.control._lock:
            cur = self.control.conn.execute("DELETE FROM google_tokens WHERE user_id = ?",
                                            (user_id,))  # fmt: skip
        return cur.rowcount == 1
