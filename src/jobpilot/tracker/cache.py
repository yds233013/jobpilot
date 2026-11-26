"""SQLite-backed cache of Gmail message resources (implements ``MessageCache``).

The raw API resource is stored as JSON and re-parsed on read, so parser fixes apply
to cached mail too. A ``full`` entry is never downgraded by a later ``metadata`` fetch.
Label changes from history sync are applied in place.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from jobpilot.tracker import db


def _strip_bodies(part: dict) -> dict:
    """Headers-only copy of a payload (bodies are cached only when fully fetched)."""
    out = {k: v for k, v in part.items() if k not in ("body", "parts")}
    if "parts" in part:
        out["parts"] = [_strip_bodies(p) for p in part["parts"]]
    return out


class SqliteMessageCache:
    """Pass an existing connection to share it (it is then not closed here), or use
    :meth:`open` to get a cache that owns its connection; close it with :meth:`close`
    or ``with``."""

    def __init__(self, conn: sqlite3.Connection, *, owns_connection: bool = False) -> None:
        self.conn = conn
        self._owns = owns_connection
        db.migrate(conn)

    @classmethod
    def open(cls, path) -> SqliteMessageCache:
        return cls(db.connect(path), owns_connection=True)

    def close(self) -> None:
        if self._owns:
            self.conn.close()
            self._owns = False

    def __enter__(self) -> SqliteMessageCache:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def prune(self, max_age_days: int, *, now: datetime | None = None) -> int:
        """Drop entries fetched more than ``max_age_days`` ago. Returns rows removed."""
        cutoff = ((now or datetime.now(UTC)) - timedelta(days=max_age_days)).isoformat(
            timespec="seconds"
        )
        cur = self.conn.execute("DELETE FROM message_cache WHERE fetched_at < ?", (cutoff,))
        return cur.rowcount

    def get(self, message_id: str) -> tuple[str, dict] | None:
        row = self.conn.execute(
            "SELECT format, data FROM message_cache WHERE message_id = ?", (message_id,)
        ).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def put(self, message_id: str, resource: dict, fmt: str) -> None:
        if fmt not in ("metadata", "full"):
            raise ValueError(f"unknown format {fmt!r}")
        if fmt == "metadata" and "payload" in resource:
            resource = {**resource, "payload": _strip_bodies(resource["payload"])}
        internal = resource.get("internalDate")
        self.conn.execute(
            """INSERT INTO message_cache
               (message_id, thread_id, history_id, internal_date, format, data, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (message_id) DO UPDATE SET
                 thread_id = excluded.thread_id, history_id = excluded.history_id,
                 internal_date = excluded.internal_date, data = excluded.data,
                 fetched_at = excluded.fetched_at, format = excluded.format
               WHERE NOT (message_cache.format = 'full' AND excluded.format = 'metadata')""",
            (
                message_id,
                resource.get("threadId"),
                str(resource["historyId"]) if resource.get("historyId") else None,
                int(internal) if internal else None,
                fmt,
                json.dumps(resource, separators=(",", ":")),
                datetime.now(UTC).isoformat(timespec="seconds"),
            ),
        )

    def delete(self, message_id: str) -> None:
        self.conn.execute("DELETE FROM message_cache WHERE message_id = ?", (message_id,))

    def update_labels(self, message_id: str, add: Sequence[str], remove: Sequence[str]) -> None:
        cached = self.get(message_id)
        if cached is None:
            return
        fmt, res = cached
        labels = [label for label in res.get("labelIds", []) if label not in set(remove)]
        labels += [label for label in add if label not in labels]
        res["labelIds"] = labels
        self.put(message_id, res, fmt)

    def __len__(self) -> int:
        return self.conn.execute("SELECT count(*) FROM message_cache").fetchone()[0]
