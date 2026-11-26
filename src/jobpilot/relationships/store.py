"""The relationship tables: contacts, what they said, open promises, and the REL jobs.

Like the monitor's tables these are created by this package on first use (``ensure``),
not by a tracker migration, so they never collide with another area's schema version.
Everything is in the tenant's own tracker DB.

Facts are evidence: every row in ``rel_facts`` carries the message id it came from and a
verbatim quote of that message's own text (never a model paraphrase). A contact field
that no evidence supports stays NULL.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

DDL = """
CREATE TABLE IF NOT EXISTS rel_contacts (
    id               INTEGER PRIMARY KEY,
    email            TEXT NOT NULL UNIQUE,   -- canonical address
    name             TEXT NOT NULL DEFAULT '',
    company          TEXT,                   -- from a tracked application's domain only
    company_domain   TEXT,
    application_id   INTEGER,
    role             TEXT NOT NULL DEFAULT 'contact',
    role_evidence    TEXT,                   -- verbatim quote (or 'calendar: <title>')
    first_seen_at    TEXT NOT NULL,
    last_inbound_at  TEXT,
    last_outbound_at TEXT,
    last_meeting_at  TEXT,
    inbound_n        INTEGER NOT NULL DEFAULT 0,
    outbound_n       INTEGER NOT NULL DEFAULT 0,
    meetings_n       INTEGER NOT NULL DEFAULT 0,
    last_thread_id   TEXT,
    last_subject     TEXT,
    last_said        TEXT,                   -- quote of the latest message's own text
    last_said_by     TEXT,                   -- 'them' | 'me'
    last_message_id  TEXT,
    open_question    TEXT,                   -- their latest message asks this (verbatim)
    verified         INTEGER NOT NULL DEFAULT 0,  -- ever seen with Gmail's verified verdict
    do_not_contact   INTEGER NOT NULL DEFAULT 0,
    dnc_quote        TEXT,
    warmth           TEXT NOT NULL DEFAULT 'cold',
    warmth_score     REAL NOT NULL DEFAULT 0,
    updated_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rel_facts (
    id          INTEGER PRIMARY KEY,
    contact_id  INTEGER NOT NULL REFERENCES rel_contacts(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL CHECK (kind IN
                ('my_promise', 'their_promise', 'news', 'dnc', 'referral', 'role')),
    quote       TEXT NOT NULL,
    message_id  TEXT NOT NULL,
    thread_id   TEXT,
    at          TEXT NOT NULL,
    due_at      TEXT,
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'dismissed')),
    UNIQUE (contact_id, kind, message_id, quote)
);
CREATE TABLE IF NOT EXISTS rel_seen (
    message_id TEXT PRIMARY KEY,
    at         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rel_jobs (
    id            INTEGER PRIMARY KEY,
    kind          TEXT NOT NULL,
    key           TEXT NOT NULL UNIQUE,     -- dedupe: one job per interview / touch
    status        TEXT NOT NULL CHECK (status IN
                  ('active', 'waiting_user', 'waiting_reply', 'done', 'cancelled', 'failed')),
    title         TEXT NOT NULL,
    contact       TEXT,
    thread_id     TEXT,
    application_id INTEGER,
    step          TEXT NOT NULL,
    state         TEXT NOT NULL DEFAULT '{}',
    next_check_at TEXT,
    lease_owner   TEXT,
    lease_until   TEXT,
    outcome       TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rel_jobs_due ON rel_jobs (status, next_check_at);
CREATE TABLE IF NOT EXISTS rel_job_events (
    id      INTEGER PRIMARY KEY,
    job_id  INTEGER NOT NULL REFERENCES rel_jobs(id) ON DELETE CASCADE,
    at      TEXT NOT NULL,
    kind    TEXT NOT NULL,
    detail  TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS rel_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

FINISHED = ("done", "cancelled", "failed")


def ensure(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)


def ts(at: datetime | None) -> str | None:
    return at.astimezone(UTC).isoformat(timespec="seconds") if at else None


def dt(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v) if v else None


def meta_get(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    r = conn.execute("SELECT value FROM rel_meta WHERE key = ?", (key,)).fetchone()
    return r[0] if r else default


def meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO rel_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE "
                 "SET value = excluded.value", (key, value))  # fmt: skip


@dataclass(frozen=True)
class Contact:
    id: int
    email: str
    name: str
    company: str | None
    company_domain: str | None
    application_id: int | None
    role: str
    role_evidence: str | None
    first_seen_at: datetime
    last_inbound_at: datetime | None
    last_outbound_at: datetime | None
    last_meeting_at: datetime | None
    inbound_n: int
    outbound_n: int
    meetings_n: int
    last_thread_id: str | None
    last_subject: str | None
    last_said: str | None
    last_said_by: str | None
    last_message_id: str | None
    open_question: str | None
    verified: bool
    do_not_contact: bool
    dnc_quote: str | None
    warmth: str
    warmth_score: float

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> Contact:
        d = dict(r)
        d.pop("updated_at", None)
        for k in ("first_seen_at", "last_inbound_at", "last_outbound_at", "last_meeting_at"):
            d[k] = dt(d[k])
        d["verified"], d["do_not_contact"] = bool(d["verified"]), bool(d["do_not_contact"])
        return cls(**d)

    @property
    def last_touch_at(self) -> datetime | None:
        xs = [x for x in (self.last_inbound_at, self.last_outbound_at, self.last_meeting_at) if x]
        return max(xs) if xs else None

    @property
    def first_name(self) -> str:
        parts = self.name.split()
        return parts[0] if parts else ""

    def as_dict(self) -> dict:
        out = {k: getattr(self, k) for k in self.__dataclass_fields__}
        for k, v in out.items():
            if isinstance(v, datetime):
                out[k] = ts(v)
        out["last_touch_at"] = ts(self.last_touch_at)
        return out


def contacts(conn: sqlite3.Connection) -> list[Contact]:
    ensure(conn)
    return [Contact.from_row(r) for r in conn.execute("SELECT * FROM rel_contacts ORDER BY id")]


def contact_by_email(conn: sqlite3.Connection, email: str) -> Contact | None:
    from jobpilot.tracker.companies import canonical_address

    ensure(conn)
    r = conn.execute("SELECT * FROM rel_contacts WHERE email = ?",
                     (canonical_address(email),)).fetchone()  # fmt: skip
    return Contact.from_row(r) if r else None


def facts(conn: sqlite3.Connection, contact_id: int | None = None, *, kind: str | None = None,
          status: str | None = None) -> list[dict]:  # fmt: skip
    ensure(conn)
    sql, args = "SELECT * FROM rel_facts WHERE 1 = 1", []
    if contact_id is not None:
        sql += " AND contact_id = ?"
        args.append(contact_id)
    if kind:
        sql += " AND kind = ?"
        args.append(kind)
    if status:
        sql += " AND status = ?"
        args.append(status)
    return [dict(r) for r in conn.execute(sql + " ORDER BY at, id", args)]


def job_event(conn: sqlite3.Connection, job_id: int, at: datetime, kind: str, **detail) -> None:
    conn.execute(
        "INSERT INTO rel_job_events (job_id, at, kind, detail) VALUES (?, ?, ?, ?)",
        (job_id, ts(at), kind, json.dumps(detail, default=str, ensure_ascii=False)),
    )


def job_events(conn: sqlite3.Connection, job_id: int) -> list[dict]:
    rows = conn.execute("SELECT * FROM rel_job_events WHERE job_id = ? ORDER BY id", (job_id,))
    return [{"at": r["at"], "kind": r["kind"], **json.loads(r["detail"])} for r in rows]
