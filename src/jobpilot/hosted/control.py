"""The control DB (``$JOBPILOT_DATA/control.db``): cross-user state, never mail content.

Rows hold ids, hashes, counts, codes and timestamps only (the isolation canary must
never appear here). The web process writes only this DB; each user's ``jobpilot.db`` has
a single writer, the worker. It has its own connector (not ``tracker.db.connect``, which
the tenant path guard watches) and its own ``control_schema_version``.

Secrets that arrive in a URL or a message (link tokens, OAuth ``state``) are stored as
SHA-256 hashes, so a leaked DB cannot replay them.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import wraps
from pathlib import Path

from jobpilot.hosted import data_root
from jobpilot.tracker.db import _statements, transaction

CONTROL_SCHEMA_VERSION = 5
USER_STATUSES = ("active", "paused", "deleting")
AUTH_STATES = ("ok", "expiring", "expired", "revoked")
LINK_PURPOSES = ("telegram_link", "web_login", "reconnect")
UPDATE_STATUSES = ("new", "processing", "done", "refused")
LINK_TOKEN_TTL = timedelta(minutes=15)
OAUTH_STATE_TTL = timedelta(minutes=15)
UPDATE_LEASE = timedelta(minutes=2)
WAL_PURGE_PENDING = "control.wal_purge_pending"
MAX_UPDATE_ATTEMPTS = 5  # a chat update that crashed the worker this often is refused
LANES = ("chat", "background")
_USER_ID = re.compile(r"u_[a-z2-7]{26}")


def _check(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


SCHEMA_V1 = f"""
CREATE TABLE IF NOT EXISTS users (
    user_id       TEXT PRIMARY KEY,
    google_email  TEXT NOT NULL UNIQUE,
    status        TEXT NOT NULL CHECK (status IN ({_check(USER_STATUSES)})),
    auth_state    TEXT NOT NULL DEFAULT 'ok' CHECK (auth_state IN ({_check(AUTH_STATES)})),
    created_at    TEXT NOT NULL,
    timezone      TEXT NOT NULL DEFAULT 'America/Los_Angeles',
    daily_usd_cap REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS invites (
    email       TEXT PRIMARY KEY,
    invited_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    accepted_at TEXT
);
CREATE TABLE IF NOT EXISTS google_tokens (
    user_id      TEXT PRIMARY KEY REFERENCES users(user_id),
    ciphertext   BLOB NOT NULL,  -- crypto.encrypt: nonce || ct, AAD = user_id|key_id
    key_id       TEXT NOT NULL,
    issued_at    TEXT NOT NULL,  -- testing-mode refresh tokens die 7 days after this
    refreshed_at TEXT,
    scopes       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS telegram_links (
    user_id    TEXT PRIMARY KEY REFERENCES users(user_id),
    chat_id    TEXT NOT NULL UNIQUE,
    tg_user_id TEXT NOT NULL,
    linked_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS link_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    purpose    TEXT NOT NULL CHECK (purpose IN ({_check(LINK_PURPOSES)})),
    expires_at TEXT NOT NULL,
    used_at    TEXT
);
CREATE TABLE IF NOT EXISTS oauth_states (
    state_hash    TEXT PRIMARY KEY,
    code_verifier TEXT NOT NULL,
    user_hint     TEXT,
    expires_at    TEXT NOT NULL
);
-- The durable webhook inbox. user_id is NULL for an unknown chat; payload is nulled once
-- done, and a "/start <token>" payload is stored with the token hashed.
CREATE TABLE IF NOT EXISTS telegram_updates (
    update_id   INTEGER PRIMARY KEY,
    user_id     TEXT,
    kind        TEXT NOT NULL,
    payload     TEXT,
    status      TEXT NOT NULL DEFAULT 'new' CHECK (status IN ({_check(UPDATE_STATUSES)})),
    received_at TEXT NOT NULL,
    lease_until TEXT,
    attempts    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_updates_user ON telegram_updates (user_id, status, update_id);
CREATE TABLE IF NOT EXISTS spend_ledger (
    user_id TEXT NOT NULL,
    day     TEXT NOT NULL,  -- YYYY-MM-DD, UTC
    usd     REAL NOT NULL DEFAULT 0,
    calls   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
CREATE TABLE IF NOT EXISTS user_schedule (
    user_id          TEXT PRIMARY KEY,
    next_pipeline_at TEXT,
    last_ok_at       TEXT,
    last_error       TEXT  -- an error CODE (class name), never a message: it can carry mail
);
-- One unit of work per user per lane at a time: lane 'chat' (updates, in update_id
-- order) and lane 'background' (pipeline, jobs, notify, watched-thread poll). A delete
-- holds both. A crashed worker's lease simply runs out.
CREATE TABLE IF NOT EXISTS user_leases (
    user_id     TEXT NOT NULL,
    lane        TEXT NOT NULL CHECK (lane IN ('chat', 'background')),
    holder      TEXT NOT NULL,
    lease_until TEXT NOT NULL,
    PRIMARY KEY (user_id, lane)
);
-- Kept on delete (email + timestamps only).
CREATE TABLE IF NOT EXISTS audit (
    id      INTEGER PRIMARY KEY,
    user_id TEXT,
    event   TEXT NOT NULL,
    at      TEXT NOT NULL
);
-- One row per drafts.send / events.insert the send guard lets through; a row whose
-- action has no approved_at in the tenant DB is the unapproved-execution alarm.
CREATE TABLE IF NOT EXISTS guard_audit (
    id            INTEGER PRIMARY KEY,
    user_id       TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    action_id     INTEGER NOT NULL,
    kind          TEXT NOT NULL,
    at            TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS monitor_rollup (
    user_id  TEXT NOT NULL,
    day      TEXT NOT NULL,
    detector TEXT NOT NULL,
    count    INTEGER NOT NULL,
    PRIMARY KEY (user_id, day, detector)
);
"""


# v2: the chat a /delete came from, captured when the button is pressed (the link is gone
# by the time the worker finishes), so "everything is deleted" reaches that chat.
SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS delete_requests (
    user_id      TEXT PRIMARY KEY,
    chat_id      TEXT,
    requested_at TEXT NOT NULL
);
"""


# v3: small worker state that must survive restarts (the alarm's guard_audit watermark).
SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS worker_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


# v4: B's web session epochs (QA-06), a signed cookie is valid only at its user's epoch.
SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS web_session_epochs (
    user_id TEXT PRIMARY KEY,
    epoch   INTEGER NOT NULL
);
"""


# v5: the chat a user had linked when they paused (/stop or the web's Pause), so that chat
# can still ask for /delete (or an account link) without resuming mail reading (QS-03).
SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS stopped_chats (
    chat_id    TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    stopped_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_stopped_user ON stopped_chats (user_id);
"""


def control_path() -> Path:
    return data_root() / "control.db"


def new_user_id() -> str:
    """Opaque ``u_<26 base32>``; never derived from the email."""
    return "u_" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz234567") for _ in range(26))


def valid_user_id(value: object) -> bool:
    return isinstance(value, str) and bool(_USER_ID.fullmatch(value))


def canonical_email(email: str) -> str:
    """The mailbox an address delivers to: lowercased, and for Gmail the dots and any
    ``+tag`` dropped and googlemail.com read as gmail.com (QS-10)."""
    local, _, domain = str(email).strip().lower().rpartition("@")
    if domain in ("gmail.com", "googlemail.com") and local:
        return local.split("+", 1)[0].replace(".", "") + "@gmail.com"
    return f"{local}@{domain}" if local else domain


def secret_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def ts(at: datetime) -> str:
    """Every control.db timestamp: UTC ``isoformat()`` (as B's web code writes them), so
    text order is time order."""
    if at.tzinfo is None:
        raise ValueError("control.db times must be timezone-aware")
    return at.astimezone(UTC).isoformat()


def utc_day(at: datetime) -> str:
    return at.astimezone(UTC).date().isoformat()


def _chat_key(payload: str | None) -> str | None:
    """``chat:<id>`` of a stored update (for serializing unknown chats), or None."""
    import json

    try:
        update = json.loads(payload or "{}")
    except ValueError:
        return None
    cq = update.get("callback_query")
    msg = (cq.get("message") if isinstance(cq, dict) else update.get("message")) or {}
    chat = msg.get("chat") if isinstance(msg, dict) else None
    return f"chat:{chat['id']}" if isinstance(chat, dict) and "id" in chat else None


def _locked(fn):
    @wraps(fn)
    def inner(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)

    return inner


@dataclass(frozen=True)
class User:
    user_id: str
    google_email: str
    status: str
    auth_state: str
    created_at: str
    timezone: str
    daily_usd_cap: float

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> User:
        return cls(r["user_id"], r["google_email"], r["status"], r["auth_state"],
                   r["created_at"], r["timezone"], float(r["daily_usd_cap"]))  # fmt: skip


def connect_control(path: Path | str) -> sqlite3.Connection:
    """Same settings as the tenant DBs (mode 600, WAL, 10 s busy timeout, autocommit)."""
    if str(path) != ":memory:":
        path = Path(path)
        if not path.exists():
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
        path.chmod(0o600)
    # Shared by the worker's threads: ControlDB serializes every call with its own lock.
    conn = sqlite3.connect(str(path), autocommit=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA secure_delete = ON")  # deleted tokens/links are zeroed on disk
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def migrate_control(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS control_schema_version (version INTEGER NOT NULL)")
    version = conn.execute("SELECT max(version) FROM control_schema_version").fetchone()[0] or 0
    if version > CONTROL_SCHEMA_VERSION:
        raise RuntimeError(f"control.db schema v{version} is newer than this JobPilot "
                           f"(v{CONTROL_SCHEMA_VERSION})")  # fmt: skip
    if version < 1:
        with transaction(conn):
            if not conn.execute("SELECT 1 FROM control_schema_version").fetchone():
                for statement in _statements(SCHEMA_V1):  # executescript would COMMIT
                    conn.execute(statement)
                conn.execute("INSERT INTO control_schema_version (version) VALUES (1)")
        version = 1
    if version < 2:
        with transaction(conn):
            for statement in _statements(SCHEMA_V2):
                conn.execute(statement)
            conn.execute("INSERT INTO control_schema_version (version) VALUES (2)")
    if version < 3:
        with transaction(conn):
            for statement in _statements(SCHEMA_V3):
                conn.execute(statement)
            conn.execute("INSERT INTO control_schema_version (version) VALUES (3)")
    if version < 4:
        with transaction(conn):
            for statement in _statements(SCHEMA_V4):
                conn.execute(statement)
            conn.execute("INSERT INTO control_schema_version (version) VALUES (4)")
    if version < 5:
        with transaction(conn):
            for statement in _statements(SCHEMA_V5):
                conn.execute(statement)
            conn.execute("INSERT INTO control_schema_version (version) VALUES (5)")
    return CONTROL_SCHEMA_VERSION


class ControlDB:
    """Thin API over control.db. One instance may be shared by threads: every method runs
    under the instance lock, and multi-statement writes are one ``BEGIN IMMEDIATE``."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._lock = threading.RLock()

    @classmethod
    def open(cls, path: Path | str | None = None) -> ControlDB:
        conn = connect_control(path or control_path())
        migrate_control(conn)
        return cls(conn)

    def close(self) -> None:
        self.conn.close()

    # -- users and invites ----------------------------------------------------------------

    @_locked
    def get_user(self, user_id: str) -> User | None:
        r = self.conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return User.from_row(r) if r else None

    @_locked
    def user_by_email(self, google_email: str) -> User | None:
        r = self.conn.execute("SELECT * FROM users WHERE google_email = ?",
                              (google_email.strip().lower(),)).fetchone()  # fmt: skip
        return User.from_row(r) if r else None

    @_locked
    def active_user_ids(self) -> list[str]:
        rows = self.conn.execute("SELECT user_id FROM users WHERE status = 'active' "
                                 "ORDER BY created_at, user_id")  # fmt: skip
        return [r[0] for r in rows]

    @_locked
    def is_invited(self, email: str) -> bool:
        """Exact match, or the same Gmail mailbox spelled differently (dots, ``+tag``,
        googlemail.com): Google reports the account's own spelling (QS-10)."""
        if self.conn.execute("SELECT 1 FROM invites WHERE email = ?",
                             (email.strip().lower(),)).fetchone() is not None:  # fmt: skip
            return True
        want = canonical_email(email)
        return any(canonical_email(r[0]) == want
                   for r in self.conn.execute("SELECT email FROM invites"))  # fmt: skip

    @_locked
    def add_invite(self, email: str, *, invited_by: str, now: datetime) -> bool:
        """Insert (lower-cased); False when already invited. (B: ``admin.add_invite``.)"""
        from jobpilot.hosted.admin import add_invite

        if "@" not in email:
            raise ValueError("not an email address")
        return add_invite(self, email, invited_by=invited_by, now=now)

    @_locked
    def upsert_user(self, google_email: str, *, timezone: str, daily_usd_cap: float,
                    now: datetime) -> User:  # fmt: skip
        """Create the user (``status=active``, new opaque id) on first sign-in, or return
        the existing row (a paused one is resumed); marks the invite accepted. Callers
        check :meth:`is_invited` first: a non-invitee gets no row and no token. (B's
        ``oauth_web._upsert_user`` does the work; the arguments set a new row's zone and
        cap.)"""
        from jobpilot.hosted.oauth_web import _upsert_user

        with transaction(self.conn):
            user_id, created = _upsert_user(self, google_email.strip().lower(), now=now)
            if created:
                self.conn.execute("UPDATE users SET timezone = ?, daily_usd_cap = ? "
                                  "WHERE user_id = ?",
                                  (timezone, float(daily_usd_cap), user_id))  # fmt: skip
                self.audit(user_id, "signup", now=now)
        return self.get_user(user_id)

    @_locked
    def set_status(self, user_id: str, status: str, *, now: datetime) -> None:
        if status not in USER_STATUSES:
            raise ValueError(f"unknown status {status!r}")
        with transaction(self.conn):
            cur = self.conn.execute("UPDATE users SET status = ? WHERE user_id = ?",
                                    (status, user_id))  # fmt: skip
            if cur.rowcount:
                self.audit(user_id, f"status:{status}", now=now)

    @_locked
    def set_auth_state(self, user_id: str, auth_state: str, *, now: datetime) -> None:
        if auth_state not in AUTH_STATES:
            raise ValueError(f"unknown auth state {auth_state!r}")
        with transaction(self.conn):
            # 'revoked' is sticky here: a unit that saw the disconnect as an auth error must
            # never turn it into 'expired' (the revoke queue would forget the grant). Only
            # a new sign-in (B's OAuth callback) leaves it.
            cur = self.conn.execute(
                "UPDATE users SET auth_state = ? WHERE user_id = ? AND auth_state != ? "
                "AND auth_state != 'revoked'",
                (auth_state, user_id, auth_state),
            )
            if cur.rowcount:
                self.audit(user_id, f"auth:{auth_state}", now=now)

    # -- Telegram links -------------------------------------------------------------------

    @_locked
    def chat_id_for(self, user_id: str) -> str | None:
        """The ONLY source of a user's chat id (never the user DB, never inbound text)."""
        r = self.conn.execute("SELECT chat_id FROM telegram_links WHERE user_id = ?",
                              (user_id,)).fetchone()  # fmt: skip
        return r[0] if r else None

    @_locked
    def user_for_chat(self, chat_id: str) -> str | None:
        r = self.conn.execute("SELECT user_id FROM telegram_links WHERE chat_id = ?",
                              (str(chat_id),)).fetchone()  # fmt: skip
        return r[0] if r else None

    @_locked
    def link_telegram(self, user_id: str, chat_id: str, tg_user_id: str, *, now: datetime
                      ) -> bool:  # fmt: skip
        """False when the chat is linked to another user or the user to another chat, or
        the user is not active. (B: ``linking.link_telegram``.)"""
        from jobpilot.hosted.linking import link_telegram

        user = self.get_user(user_id)
        if user is None or user.status != "active":
            return False
        return link_telegram(self, user_id, chat_id, tg_user_id, now=now) in ("linked", "already")

    @_locked
    def unlink_telegram(self, user_id: str) -> bool:
        from jobpilot.hosted.linking import unlink_telegram

        return unlink_telegram(self, user_id)

    @_locked
    def issue_link_token(self, user_id: str, purpose: str, *, now: datetime) -> str:
        """A fresh 32-char url-safe token, stored hashed, valid :data:`LINK_TOKEN_TTL`.
        (B: ``linking.issue_link_token``.)"""
        from jobpilot.hosted.linking import issue_link_token

        return issue_link_token(self, user_id, purpose, now=now)

    @_locked
    def consume_link_token(self, token: str, purpose: str, *, now: datetime) -> str | None:
        """One compare-and-set; the user_id, or None when unknown/used/expired/wrong
        purpose. Only a POST (or the bot's ``/start``) consumes; a GET never does.
        (B: ``linking.consume_link_token``; ``/start`` goes through
        ``linking.complete_start``.)"""
        from jobpilot.hosted.linking import consume_link_token

        return consume_link_token(self, token, purpose, now=now)

    @_locked
    def put_oauth_state(self, state: str, code_verifier: str, *, user_hint: str | None,
                        now: datetime) -> None:  # fmt: skip
        from jobpilot.hosted.oauth_web import put_state

        put_state(self, state, code_verifier, user_hint=user_hint, now=now)

    @_locked
    def pop_oauth_state(self, state: str, *, now: datetime) -> tuple[str, str | None] | None:
        """``(code_verifier, user_hint)`` exactly once; None when reused or expired.
        (B: ``oauth_web.pop_state``.)"""
        from jobpilot.hosted.oauth_web import pop_state

        return pop_state(self, state, now=now)

    @_locked
    def enqueue_update(self, update_id: int, *, user_id: str | None, kind: str,
                       payload: str, now: datetime) -> bool:  # fmt: skip
        """Insert once per update_id (False on a webhook retry). The webhook returns 200
        only after this commits."""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO telegram_updates (update_id, user_id, kind, payload, "
            "received_at) VALUES (?, ?, ?, ?, ?)",
            (int(update_id), user_id, kind, payload, ts(now)),
        )  # fmt: skip
        return cur.rowcount == 1

    @_locked
    def claim_updates(self, *, now: datetime, limit: int = 50) -> list[sqlite3.Row]:
        """Lease (:data:`UPDATE_LEASE`) the oldest claimable updates, at most one user's
        oldest per user, in update_id order.

        A user whose oldest unfinished update is still leased gets nothing (serial, in
        order). An update claimed :data:`MAX_UPDATE_ATTEMPTS` times without finishing is
        refused (a poison update must not block that user forever). Updates from unknown
        chats (``user_id`` NULL) are serial per CHAT (QA-12): a text sent right after the
        ``/start`` that links the chat waits for it, and is then handled as that user's."""
        claimed: list[int] = []
        with transaction(self.conn):
            rows = self.conn.execute(
                "SELECT update_id, user_id, status, lease_until, attempts, payload FROM "
                "telegram_updates WHERE status IN ('new', 'processing') ORDER BY update_id"
            ).fetchall()  # fmt: skip
            blocked: set[str] = set()
            for r in rows:
                if len(claimed) >= limit:
                    break
                uid = r["user_id"] or _chat_key(r["payload"])
                if uid is not None and uid in blocked:
                    continue
                live = r["status"] == "processing" and (r["lease_until"] or "") > ts(now)
                if live:
                    if uid is not None:
                        blocked.add(uid)
                    continue
                if r["attempts"] >= MAX_UPDATE_ATTEMPTS:
                    self.conn.execute("UPDATE telegram_updates SET status = 'refused', "
                                      "payload = NULL, lease_until = NULL WHERE update_id = ?",
                                      (r["update_id"],))  # fmt: skip
                    self.audit(r["user_id"], "update_poisoned", now=now)
                    continue  # the user's next update may go
                self.conn.execute(
                    "UPDATE telegram_updates SET status = 'processing', lease_until = ?, "
                    "attempts = attempts + 1 WHERE update_id = ?",
                    (ts(now + UPDATE_LEASE), r["update_id"]),
                )  # fmt: skip
                claimed.append(r["update_id"])
                if uid is not None:
                    blocked.add(uid)
            if not claimed:
                return []
            marks = ",".join("?" * len(claimed))
            sql = f"SELECT * FROM telegram_updates WHERE update_id IN ({marks}) ORDER BY update_id"
            return self.conn.execute(sql, claimed).fetchall()

    @_locked
    def finish_update(self, update_id: int, status: str) -> None:
        """``done`` or ``refused``; nulls the payload."""
        if status not in ("done", "refused"):
            raise ValueError("an update finishes as done or refused")
        self.conn.execute(
            "UPDATE telegram_updates SET status = ?, payload = NULL, lease_until = NULL "
            "WHERE update_id = ?", (status, update_id),
        )  # fmt: skip

    @_locked
    def renew_update(self, update_id: int, *, now: datetime) -> bool:
        """Extend a running update's lease (a long chat turn must not be re-claimed and
        burn its attempts while it is still running)."""
        cur = self.conn.execute("UPDATE telegram_updates SET lease_until = ? WHERE "
                                "update_id = ? AND status = 'processing'",
                                (ts(now + UPDATE_LEASE), update_id))  # fmt: skip
        return cur.rowcount == 1

    @_locked
    def inbox_depth(self) -> int:
        return self.conn.execute("SELECT count(*) FROM telegram_updates WHERE status IN "
                                 "('new', 'processing')").fetchone()[0]  # fmt: skip

    # -- spend, schedule, leases ------------------------------------------------------------

    @_locked
    def spend_today(self, user_id: str, day: str) -> float:
        r = self.conn.execute("SELECT usd FROM spend_ledger WHERE user_id = ? AND day = ?",
                              (user_id, day)).fetchone()  # fmt: skip
        return float(r[0]) if r else 0.0

    @_locked
    def global_spend(self, day: str) -> float:
        r = self.conn.execute("SELECT sum(usd) FROM spend_ledger WHERE day = ?", (day,)).fetchone()
        return float(r[0] or 0.0)

    @_locked
    def record_spend(self, user_id: str, day: str, usd: float) -> None:
        self.conn.execute(
            "INSERT INTO spend_ledger (user_id, day, usd, calls) VALUES (?, ?, ?, 1) "
            "ON CONFLICT (user_id, day) DO UPDATE SET usd = usd + excluded.usd, "
            "calls = calls + 1", (user_id, day, max(0.0, float(usd))),
        )  # fmt: skip

    @_locked
    def due_users(self, now: datetime, *, limit: int) -> list[str]:
        """Active, auth ok, under budget, ``next_pipeline_at <= now``; oldest due first.
        A user with no schedule row yet (first sync) is due at once."""
        rows = self.conn.execute(
            """SELECT u.user_id FROM users u
               LEFT JOIN user_schedule s ON s.user_id = u.user_id
               LEFT JOIN spend_ledger l ON l.user_id = u.user_id AND l.day = ?
               WHERE u.status = 'active' AND u.auth_state IN ('ok', 'expiring')
                 AND ifnull(l.usd, 0) < u.daily_usd_cap
                 AND (s.next_pipeline_at IS NULL OR s.next_pipeline_at <= ?)
               ORDER BY s.next_pipeline_at IS NOT NULL, s.next_pipeline_at, u.created_at
               LIMIT ?""",
            (utc_day(now), ts(now), int(limit)),
        )  # fmt: skip
        return [r[0] for r in rows]

    @_locked
    def schedule(self, user_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM user_schedule WHERE user_id = ?",
                                 (user_id,)).fetchone()  # fmt: skip

    @_locked
    def record_pipeline(self, user_id: str, *, now: datetime, next_at: datetime,
                        error_code: str | None = None) -> None:  # fmt: skip
        """After a run: when the next one is due, and ``last_ok_at`` (ok) or
        ``last_error`` (an exception CLASS NAME only: messages can carry mail)."""
        if error_code is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", error_code):
            error_code = "Error"
        self.conn.execute(
            """INSERT INTO user_schedule (user_id, next_pipeline_at, last_ok_at, last_error)
               VALUES (?, ?, ?, ?) ON CONFLICT (user_id) DO UPDATE SET
               next_pipeline_at = excluded.next_pipeline_at,
               last_ok_at = ifnull(excluded.last_ok_at, user_schedule.last_ok_at),
               last_error = excluded.last_error""",
            (user_id, ts(next_at), None if error_code else ts(now), error_code),
        )  # fmt: skip

    @_locked
    def acquire_lease(self, user_id: str, holder: str, *, now: datetime, ttl: timedelta,
                      lane: str = "background") -> bool:  # fmt: skip
        """Take (or renew, for the same holder) the user's lease on ``lane``. False while
        another holder's lease is live; an expired one (a crashed worker) is taken over."""
        if lane not in LANES:
            raise ValueError(f"unknown lane {lane!r}")
        r = self.conn.execute(
            """INSERT INTO user_leases (user_id, lane, holder, lease_until) VALUES (?, ?, ?, ?)
               ON CONFLICT (user_id, lane) DO UPDATE SET holder = excluded.holder,
               lease_until = excluded.lease_until
               WHERE user_leases.holder = excluded.holder OR user_leases.lease_until <= ?
               RETURNING holder""",
            (user_id, lane, holder, ts(now + ttl), ts(now)),
        ).fetchone()  # fmt: skip
        return r is not None

    @_locked
    def release_lease(self, user_id: str, holder: str, *, lane: str = "background") -> None:
        self.conn.execute("DELETE FROM user_leases WHERE user_id = ? AND lane = ? AND holder = ?",
                          (user_id, lane, holder))  # fmt: skip

    # -- Google disconnect / delete: revoke, then forget the token -------------------------

    @_locked
    def revoke_pending(self) -> list[str]:
        """Users whose Google token the worker must revoke at Google and then delete: a
        disconnect was requested (B's ``linking.disconnect_pending``: auth_state 'revoked'
        with the row still there) or the user is being deleted."""
        from jobpilot.hosted.linking import disconnect_pending

        rows = self.conn.execute(
            "SELECT u.user_id FROM users u JOIN google_tokens t ON t.user_id = u.user_id "
            "WHERE u.status = 'deleting'"
        )
        return sorted(set(disconnect_pending(self)) | {r[0] for r in rows})

    @_locked
    def token_row(self, user_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM google_tokens WHERE user_id = ?",
                                 (user_id,)).fetchone()  # fmt: skip

    @_locked
    def finish_revoke(self, user_id: str, *, ciphertext: bytes, now: datetime) -> bool:
        """After Google revoked the grant: drop exactly that token row (compare-and-delete,
        so a reconnect that stored a new token meanwhile keeps it) and set
        ``auth_state=revoked``. False when the row had changed."""
        with transaction(self.conn):
            cur = self.conn.execute("DELETE FROM google_tokens WHERE user_id = ? AND "
                                    "ciphertext = ?", (user_id, ciphertext))  # fmt: skip
            if cur.rowcount != 1:
                return False
            self.conn.execute("UPDATE users SET auth_state = 'revoked' WHERE user_id = ?",
                              (user_id,))  # fmt: skip
            self.audit(user_id, "google_revoked", now=now)
        return True

    # -- audit and delete -------------------------------------------------------------------

    @_locked
    def audit(self, user_id: str | None, event: str, *, now: datetime) -> None:
        """``event`` is a code (``signup``, ``deleted``...), never free text."""
        self.conn.execute("INSERT INTO audit (user_id, event, at) VALUES (?, ?, ?)",
                          (user_id, event, ts(now)))  # fmt: skip

    @_locked
    def guard_audit(self, user_id: str, capability_id: str, action_id: int, kind: str, *,
                    now: datetime) -> None:  # fmt: skip
        self.conn.execute("INSERT INTO guard_audit (user_id, capability_id, action_id, kind, "
                          "at) VALUES (?, ?, ?, ?, ?)",
                          (user_id, capability_id, int(action_id), kind, ts(now)))  # fmt: skip

    @_locked
    def guard_audit_rows(self, *, since: datetime | None = None, after_id: int = 0
                         ) -> list[sqlite3.Row]:  # fmt: skip
        return self.conn.execute("SELECT * FROM guard_audit WHERE at >= ? AND id > ? "
                                 "ORDER BY id", (ts(since) if since else "",
                                                 int(after_id))).fetchall()  # fmt: skip

    @_locked
    def get_state(self, key: str) -> str | None:
        r = self.conn.execute("SELECT value FROM worker_state WHERE key = ?", (key,)).fetchone()
        return r[0] if r else None

    @_locked
    def set_state(self, key: str, value: str) -> None:
        self.conn.execute("INSERT INTO worker_state (key, value) VALUES (?, ?) ON CONFLICT "
                          "(key) DO UPDATE SET value = excluded.value", (key, value))  # fmt: skip

    @_locked
    def note_delete_chat(self, user_id: str, chat_id: str, *, now: datetime) -> None:
        self.conn.execute(
            "INSERT INTO delete_requests (user_id, chat_id, requested_at) VALUES (?, ?, ?) "
            "ON CONFLICT (user_id) DO UPDATE SET chat_id = excluded.chat_id",
            (user_id, str(chat_id), ts(now)),
        )

    @_locked
    def delete_chat(self, user_id: str) -> str | None:
        r = self.conn.execute("SELECT chat_id FROM delete_requests WHERE user_id = ?",
                              (user_id,)).fetchone()  # fmt: skip
        return r[0] if r else None

    @_locked
    def deleting_user_ids(self) -> list[str]:
        rows = self.conn.execute("SELECT user_id FROM users WHERE status = 'deleting' "
                                 "ORDER BY user_id")  # fmt: skip
        return [r[0] for r in rows]

    @_locked
    def delete_user_rows(self, user_id: str) -> None:
        """Token, link, link tokens, updates, spend, schedule and lease rows; ``users``
        row last. Keeps ``invites``, ``audit`` and ``guard_audit`` (ids and codes only).
        Runs under the user's lease."""
        with transaction(self.conn):
            for table in ("google_tokens", "telegram_links", "link_tokens", "telegram_updates",
                          "spend_ledger", "user_schedule", "user_leases", "monitor_rollup",
                          "delete_requests", "web_session_epochs", "stopped_chats"
                          ):  # fmt: skip
                self.conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
            self.conn.execute("DELETE FROM oauth_states WHERE user_hint = ?", (user_id,))
            self.conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        # secure_delete zeroed the pages; truncate the WAL so no old frame keeps a copy.
        # Another connection's open read (the web) makes that busy: retry briefly, then
        # leave a purge for the worker's next sweep (QA-05).
        if not self.checkpoint_truncate(attempts=5):
            self.set_state(WAL_PURGE_PENDING, "1")

    WAL_BACKOFF = 0.05

    @_locked
    def checkpoint_truncate(self, *, attempts: int = 1) -> bool:
        """``PRAGMA wal_checkpoint(TRUNCATE)`` until it is not busy (every frame copied
        and the WAL file truncated to 0 bytes); False if still busy after ``attempts``."""
        import time

        for i in range(attempts):
            busy, _log, _done = self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if not busy:
                return True
            if i + 1 < attempts:
                time.sleep(self.WAL_BACKOFF * 2**i)
        return False

    @_locked
    def purge_wal_if_pending(self) -> bool | None:
        """The follow-up of a delete whose checkpoint was busy: None when none is
        pending, else whether the WAL is now truncated (and the flag cleared)."""
        if self.get_state(WAL_PURGE_PENDING) != "1":
            return None
        if not self.checkpoint_truncate(attempts=1):
            return False
        self.conn.execute("DELETE FROM worker_state WHERE key = ?", (WAL_PURGE_PENDING,))
        self.checkpoint_truncate(attempts=1)  # that DELETE went to the WAL too
        return True


def unapproved_executions(control: ControlDB, approved_at: Callable[[str, int], str | None], *,
                          since: datetime | None = None) -> list[sqlite3.Row]:  # fmt: skip
    """The unapproved-send alarm (review 16b): every ``guard_audit`` row whose action has
    no ``approved_at`` in that tenant's DB. ``approved_at(user_id, action_id)`` reads it
    (the worker opens the tenant); a missing action counts as unapproved."""
    return [r for r in control.guard_audit_rows(since=since)
            if not approved_at(r["user_id"], r["action_id"])]  # fmt: skip


def install_guard_audit(control: ControlDB, clock: Callable[[], datetime] | None = None
                        ) -> Callable[[], None]:  # fmt: skip
    """Worker start-up: every redeem the send guard lets through writes a ``guard_audit``
    row (capability id, action id, kind) for the capability's tenant, before the request
    leaves. Returns the remover."""
    from jobpilot.send_guard import register_redeem_audit

    def audit(cap) -> None:
        now = clock() if clock is not None else datetime.now(UTC)
        control.guard_audit(cap.user_id, cap.id, cap.action_id, cap.kind, now=now)

    return register_redeem_audit(audit)
