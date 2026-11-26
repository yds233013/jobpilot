"""The recruiting tables, in the tracker DB but created by this package on first use
(like the monitor's ``monitor_*`` tables: not a tracker migration, so the APPLY work and
the tracker schema evolve independently). Every write is a short transaction."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

from jobpilot.tracker.db import transaction  # noqa: F401 - re-exported

DDL = """
CREATE TABLE IF NOT EXISTS recruit_roles (
    key         TEXT PRIMARY KEY,          -- ats:board:posting id
    company     TEXT NOT NULL,
    title       TEXT NOT NULL,
    location    TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL DEFAULT '',
    data        TEXT NOT NULL,             -- the normalized Role, JSON
    score       INTEGER NOT NULL DEFAULT 0,
    reasons     TEXT NOT NULL DEFAULT '[]',
    status      TEXT NOT NULL DEFAULT 'new' CHECK (status IN
                ('new', 'suggested', 'picked', 'dismissed', 'gone')),
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_recruit_roles_status ON recruit_roles (status, score);
CREATE TABLE IF NOT EXISTS recruit_boards (
    company_key TEXT PRIMARY KEY,          -- ats:board as configured (ats may be auto)
    resolved    TEXT,                      -- the ATS that answered, for auto
    last_ok_at  TEXT,
    last_error  TEXT,
    failures    INTEGER NOT NULL DEFAULT 0,
    reported_at TEXT                       -- when the user was last told it is failing
);
CREATE TABLE IF NOT EXISTS recruit_discovered (
    key         TEXT PRIMARY KEY,          -- ats:board found by web search (not tracked)
    ats         TEXT NOT NULL,
    board       TEXT NOT NULL,
    name        TEXT NOT NULL,
    query       TEXT NOT NULL,             -- the search that found it (last one)
    source_url  TEXT NOT NULL,             -- the search result URL that names the board
    evidence    TEXT NOT NULL DEFAULT '[]', -- [[url, text], ...] the results said about it
    status      TEXT NOT NULL DEFAULT 'new' CHECK (status IN
                ('new', 'ok', 'missing', 'error')),
    roles       INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT,
    found_at    TEXT NOT NULL,
    checked_at  TEXT
);
CREATE TABLE IF NOT EXISTS recruit_labels (
    key         TEXT PRIMARY KEY,          -- the role key
    sha         TEXT NOT NULL,             -- hash of the texts that were classified
    result      TEXT NOT NULL,             -- the verified labels, JSON
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recruit_people (
    id           INTEGER PRIMARY KEY,
    role_key     TEXT NOT NULL,
    name         TEXT NOT NULL,
    title        TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL,            -- recruiter | hiring_manager | team | alumni
    email        TEXT,
    email_status TEXT NOT NULL DEFAULT 'none' CHECK (email_status IN
                 ('verified', 'unverified', 'none')),
    linkedin_url TEXT,
    source       TEXT NOT NULL,            -- apollo | web_search | fake
    evidence_url TEXT,
    evidence     TEXT NOT NULL DEFAULT '', -- what the source said about them
    created_at   TEXT NOT NULL,
    UNIQUE (role_key, name)
);
CREATE TABLE IF NOT EXISTS recruit_batches (
    id          INTEGER PRIMARY KEY,
    origin      TEXT NOT NULL,             -- agent | chat | cli
    status      TEXT NOT NULL CHECK (status IN
                ('pending', 'executing', 'done', 'skipped', 'expired')),
    nonce       TEXT NOT NULL,
    summary     TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    decided_at  TEXT
);
CREATE TABLE IF NOT EXISTS recruit_drafts (
    id            INTEGER PRIMARY KEY,
    batch_id      INTEGER NOT NULL REFERENCES recruit_batches(id) ON DELETE CASCADE,
    person_id     INTEGER NOT NULL REFERENCES recruit_people(id) ON DELETE CASCADE,
    role_key      TEXT NOT NULL,
    email_to      TEXT,
    email_status  TEXT NOT NULL DEFAULT 'none',
    subject       TEXT NOT NULL DEFAULT '',
    body          TEXT NOT NULL DEFAULT '',
    note          TEXT NOT NULL DEFAULT '',   -- LinkedIn connection note (<= 300 chars)
    fact          TEXT NOT NULL DEFAULT '',   -- the one real, specific fact it references
    fact_source   TEXT NOT NULL DEFAULT '',
    payload_sha   TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN
                  ('proposed', 'approved', 'drafted', 'skipped', 'failed')),
    draft_ref     TEXT,                    -- X-Correlation-ID of the Gmail draft
    gmail_draft_id TEXT,
    error         TEXT,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_recruit_drafts_batch ON recruit_drafts (batch_id);
CREATE TABLE IF NOT EXISTS recruit_sweeps (
    id           INTEGER PRIMARY KEY,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    report       TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS recruit_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recruit_answers (
    id           INTEGER PRIMARY KEY,
    company      TEXT NOT NULL,
    role         TEXT NOT NULL DEFAULT '',
    question     TEXT NOT NULL,
    context      TEXT NOT NULL DEFAULT '',   -- e.g. the job description, untrusted
    question_ids TEXT NOT NULL DEFAULT '[]', -- user_questions rows asked for it
    status       TEXT NOT NULL CHECK (status IN
                 ('asking', 'drafted', 'needs_more', 'cancelled')),
    answer       TEXT,
    problems     TEXT NOT NULL DEFAULT '[]',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
"""


def now_s(at: datetime | None = None) -> str:
    return (at or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")


def ensure_schema(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.row_factory = sqlite3.Row
    for stmt in DDL.split(";"):
        if stmt.strip():
            conn.execute(stmt)  # each CREATE ... IF NOT EXISTS is atomic on its own
    return conn


def get_state(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM recruit_state WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_state(conn: sqlite3.Connection, key: str, value) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO recruit_state (key, value) VALUES (?, ?) ON CONFLICT(key) "
            "DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )


def _budget_key(name: str, now: datetime) -> str:
    return f"budget:{name}:{now.astimezone(UTC).date().isoformat()}"


def reserve_budget(
    conn: sqlite3.Connection, name: str, now: datetime, usd: float, cap: float
) -> bool:
    """Atomically add ``usd`` to today's (UTC) spend for ``name`` if it stays within
    ``cap``; False (nothing added) when it would not."""
    key = _budget_key(name, now)
    with transaction(conn):
        row = conn.execute("SELECT value FROM recruit_state WHERE key = ?", (key,)).fetchone()
        spent = float(json.loads(row["value"])) if row else 0.0
        if spent + usd > cap + 1e-9:
            return False
        conn.execute(
            "INSERT INTO recruit_state (key, value) VALUES (?, ?) ON CONFLICT(key) "
            "DO UPDATE SET value = excluded.value",
            (key, json.dumps(round(spent + usd, 6))),
        )
    return True


def settle_budget(
    conn: sqlite3.Connection, name: str, now: datetime, reserved: float, actual: float
) -> None:
    """Replace a reservation with what was actually spent (may be more or less)."""
    key = _budget_key(name, now)
    with transaction(conn):
        row = conn.execute("SELECT value FROM recruit_state WHERE key = ?", (key,)).fetchone()
        spent = float(json.loads(row["value"])) if row else 0.0
        conn.execute(
            "INSERT INTO recruit_state (key, value) VALUES (?, ?) ON CONFLICT(key) "
            "DO UPDATE SET value = excluded.value",
            (key, json.dumps(round(max(0.0, spent - reserved + actual), 6))),
        )


def budget_spent(conn: sqlite3.Connection, name: str, now: datetime) -> float:
    return float(get_state(conn, _budget_key(name, now), 0.0))


def claim_lease(
    conn: sqlite3.Connection, name: str, owner: str, now: datetime, seconds: int = 900
) -> bool:
    """A named lease in recruit_state (compare-and-set): one sweep at a time."""
    key = f"lease:{name}"
    until = datetime.fromtimestamp(now.timestamp() + seconds, UTC).isoformat()
    with transaction(conn):
        row = conn.execute("SELECT value FROM recruit_state WHERE key = ?", (key,)).fetchone()
        if row:
            cur = json.loads(row["value"])
            if cur.get("owner") != owner and cur.get("until", "") > now_s(now):
                return False
        conn.execute(
            "INSERT INTO recruit_state (key, value) VALUES (?, ?) ON CONFLICT(key) "
            "DO UPDATE SET value = excluded.value",
            (key, json.dumps({"owner": owner, "until": until})),
        )
    return True


def release_lease(conn: sqlite3.Connection, name: str, owner: str) -> None:
    key = f"lease:{name}"
    row = conn.execute("SELECT value FROM recruit_state WHERE key = ?", (key,)).fetchone()
    if row and json.loads(row["value"]).get("owner") == owner:
        with transaction(conn):
            conn.execute("DELETE FROM recruit_state WHERE key = ?", (key,))
