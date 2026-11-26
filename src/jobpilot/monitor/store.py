"""Monitor tables in the product DB, and their reads/writes.

The tables are created here with ``CREATE TABLE IF NOT EXISTS`` (idempotent), not by a
tracker migration: the monitor is an observer and must not change the product schema
version. Read-only callers (the digest) check :func:`has_tables` first and never create
anything.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime

SEVERITIES = ("info", "warn", "alert")
SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}
FINDING_STATUSES = ("open", "acked", "promoted")
OUTCOMES = ("sent", "pending", "deleted", "unknown")

SCHEMA = """
CREATE TABLE IF NOT EXISTS monitor_findings (
    id         INTEGER PRIMARY KEY,
    key        TEXT NOT NULL UNIQUE,  -- detector + subject: a re-scan updates, never dupes
    detector   TEXT NOT NULL,
    category   TEXT NOT NULL,         -- triage | rules | agent | system
    severity   TEXT NOT NULL CHECK (severity IN ('info', 'warn', 'alert')),
    run_id     TEXT,
    message_id TEXT,
    task_id    TEXT,                  -- agent_tasks.task_key
    summary    TEXT NOT NULL,
    details    TEXT NOT NULL DEFAULT '{}',
    first_seen TEXT NOT NULL,
    last_seen  TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acked', 'promoted')),
    scan_id    TEXT
);
CREATE INDEX IF NOT EXISTS ix_monitor_findings_status ON monitor_findings (status, severity);
CREATE INDEX IF NOT EXISTS ix_monitor_findings_msg ON monitor_findings (message_id);
CREATE INDEX IF NOT EXISTS ix_monitor_findings_task ON monitor_findings (task_id);
CREATE TABLE IF NOT EXISTS monitor_metrics (
    name  TEXT NOT NULL,
    at    TEXT NOT NULL,
    value REAL NOT NULL,
    PRIMARY KEY (name, at)
);
CREATE TABLE IF NOT EXISTS monitor_draft_outcomes (
    draft_row_id     INTEGER PRIMARY KEY,  -- drafts.id
    gmail_draft_id   TEXT,
    task_key         TEXT,
    application_id   INTEGER,
    thread_id        TEXT,
    draft_created_at TEXT NOT NULL,
    outcome          TEXT NOT NULL CHECK (outcome IN ('sent', 'pending', 'deleted', 'unknown')),
    edit_distance    REAL,
    sent_message_id  TEXT,
    draft_body       TEXT,
    sent_body        TEXT,
    source           TEXT NOT NULL,        -- cache | gmail
    checked_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS monitor_reviews (
    unit           TEXT NOT NULL,          -- triage:<id> | task:<task_key>
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    answer         TEXT NOT NULL,
    is_nothing     INTEGER NOT NULL,
    llm_call_id    INTEGER,
    discover_id    TEXT,
    created_at     TEXT NOT NULL,
    PRIMARY KEY (unit, model, prompt_version)
);
CREATE TABLE IF NOT EXISTS monitor_clusters (
    id          INTEGER PRIMARY KEY,
    discover_id TEXT NOT NULL,
    name        TEXT NOT NULL,
    description TEXT NOT NULL,
    size        INTEGER NOT NULL,
    members     TEXT NOT NULL,             -- JSON [{unit, message_id, task_id, answer}]
    matched     TEXT,                      -- existing detector / taxonomy category, or NULL
    is_new      INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acked', 'promoted')),
    created_at  TEXT NOT NULL
);
"""

TABLES = (
    "monitor_findings",
    "monitor_metrics",
    "monitor_draft_outcomes",
    "monitor_reviews",
    "monitor_clusters",
)


def now_s(at: datetime | None = None) -> str:
    return (at or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")


def ensure_schema(conn: sqlite3.Connection) -> None:
    for statement in SCHEMA.split(";"):
        if statement.strip():
            conn.execute(statement)


def has_tables(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'monitor_%'"
    ).fetchall()
    return {"monitor_findings", "monitor_clusters"} <= {r[0] for r in rows}


@dataclass
class Finding:
    """One detector hit. ``key`` identifies the subject, so re-scans are idempotent."""

    detector: str
    category: str
    severity: str
    key: str
    summary: str
    run_id: str | None = None
    message_id: str | None = None
    task_id: str | None = None
    details: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(f"severity must be one of {SEVERITIES}")


def parse_ref(ref: str) -> tuple[str, int]:
    """``f12`` / ``12`` -> ("finding", 12); ``c3`` -> ("cluster", 3)."""
    r = ref.strip().lower()
    kind = "cluster" if r.startswith("c") else "finding"
    digits = r.lstrip("fc#")
    if not digits.isdigit():
        raise ValueError(f"not a finding (f12) or cluster (c3) reference: {ref!r}")
    return kind, int(digits)


class MonitorStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        ensure_schema(conn)

    # -- findings ------------------------------------------------------------------------

    def upsert_finding(self, f: Finding, *, scan_id: str, at: datetime) -> tuple[int, bool]:
        """(id, is_new). A known key keeps its id, first_seen and status (an acked finding
        stays acked), and gets the latest summary/details/severity."""
        row = self.conn.execute(
            "SELECT id FROM monitor_findings WHERE key = ?", (f.key,)
        ).fetchone()
        details = json.dumps(f.details, sort_keys=True, default=str)
        if row:
            self.conn.execute(
                """UPDATE monitor_findings SET severity = ?, summary = ?, details = ?,
                   last_seen = ?, scan_id = ?, run_id = ifnull(?, run_id) WHERE id = ?""",
                (f.severity, f.summary, details, now_s(at), scan_id, f.run_id, row[0]),
            )
            return row[0], False
        cur = self.conn.execute(
            """INSERT INTO monitor_findings (key, detector, category, severity, run_id,
                   message_id, task_id, summary, details, first_seen, last_seen, scan_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                f.key,
                f.detector,
                f.category,
                f.severity,
                f.run_id,
                f.message_id,
                f.task_id,
                f.summary,
                details,
                now_s(at),
                now_s(at),
                scan_id,
            ),
        )
        return cur.lastrowid, True

    def findings(self, status: str | None = "open") -> list[sqlite3.Row]:
        sql, params = "SELECT * FROM monitor_findings", []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        return self.conn.execute(sql + " ORDER BY id", params).fetchall()

    def get_finding(self, finding_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM monitor_findings WHERE id = ?", (finding_id,)
        ).fetchone()

    def set_status(self, kind: str, item_id: int, status: str) -> bool:
        if status not in FINDING_STATUSES:
            raise ValueError(status)
        table = "monitor_clusters" if kind == "cluster" else "monitor_findings"
        cur = self.conn.execute(f"UPDATE {table} SET status = ? WHERE id = ?", (status, item_id))
        return cur.rowcount == 1

    def flagged_units(self) -> tuple[set[str], set[str]]:
        """(message ids, task keys) that any finding (any status) points at."""
        msgs, tasks = set(), set()
        for r in self.conn.execute("SELECT message_id, task_id FROM monitor_findings"):
            if r["message_id"]:
                msgs.add(r["message_id"])
            if r["task_id"]:
                tasks.add(r["task_id"])
        return msgs, tasks

    # -- metrics -------------------------------------------------------------------------

    def record_metric(self, name: str, value: float, at: datetime) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO monitor_metrics (name, at, value) VALUES (?, ?, ?)",
            (name, now_s(at), float(value)),
        )

    def metric_at_or_before(self, name: str, at: datetime) -> float | None:
        row = self.conn.execute(
            "SELECT value FROM monitor_metrics WHERE name = ? AND at <= ? ORDER BY at DESC LIMIT 1",
            (name, now_s(at)),
        ).fetchone()
        return None if row is None else float(row[0])

    # -- draft outcomes ------------------------------------------------------------------

    def save_outcome(self, **f) -> None:
        cols = ", ".join(f)
        self.conn.execute(
            f"INSERT OR REPLACE INTO monitor_draft_outcomes ({cols}) "
            f"VALUES ({', '.join('?' * len(f))})",
            tuple(f.values()),
        )

    def outcomes(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM monitor_draft_outcomes ORDER BY draft_row_id"
        ).fetchall()

    def outcome_for(self, draft_row_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM monitor_draft_outcomes WHERE draft_row_id = ?", (draft_row_id,)
        ).fetchone()

    # -- discover ------------------------------------------------------------------------

    def review(self, unit: str, model: str, prompt_version: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM monitor_reviews WHERE unit = ? AND model = ? AND prompt_version = ?",
            (unit, model, prompt_version),
        ).fetchone()

    def save_review(
        self,
        *,
        unit,
        model,
        prompt_version,
        answer,
        is_nothing,
        llm_call_id,
        discover_id,
        at: datetime,
    ) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO monitor_reviews (unit, model, prompt_version, answer,
                   is_nothing, llm_call_id, discover_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                unit,
                model,
                prompt_version,
                answer,
                int(is_nothing),
                llm_call_id,
                discover_id,
                now_s(at),
            ),
        )

    def reviewed_units(self, model: str, prompt_version: str) -> set[str]:
        return {
            r[0]
            for r in self.conn.execute(
                "SELECT unit FROM monitor_reviews WHERE model = ? AND prompt_version = ?",
                (model, prompt_version),
            )
        }

    def add_cluster(
        self, *, discover_id, name, description, members, matched, is_new, at: datetime
    ) -> int:
        cur = self.conn.execute(
            """INSERT INTO monitor_clusters (discover_id, name, description, size, members,
                   matched, is_new, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                discover_id,
                name,
                description,
                len(members),
                json.dumps(members, sort_keys=True),
                matched,
                int(is_new),
                now_s(at),
            ),
        )
        return cur.lastrowid

    def clusters(self, discover_id: str | None = None) -> list[sqlite3.Row]:
        if discover_id is None:
            row = self.conn.execute(
                "SELECT discover_id FROM monitor_clusters ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return []
            discover_id = row[0]
        return self.conn.execute(
            "SELECT * FROM monitor_clusters WHERE discover_id = ? ORDER BY size DESC, id",
            (discover_id,),
        ).fetchall()

    def get_cluster(self, cluster_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM monitor_clusters WHERE id = ?", (cluster_id,)
        ).fetchone()
