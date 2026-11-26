"""Pacing for the recruiting job's own texts (saved-search digests, follow-up offers):
the same rules as the notifier's alerts, in the same ``notifications_sent`` table.

- quiet hours (``cfg.quiet_hours``): nothing goes out; the caller tries again later,
- ``cfg.max_alerts_per_hour``: these texts count toward the same rolling-hour cap as
  alerts (a full hour holds them for a later tick, nothing is dropped),
- one text per headline per local day (e.g. one follow-up offer per company per day).

A text is recorded as ``sent`` when it is handed back from ``run_jobs`` (the service
delivers it right after; if Telegram refuses, it is not retried: never twice)."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta

from jobpilot.assistant import notify

log = logging.getLogger(__name__)


def quiet(cfg, now: datetime) -> bool:
    tz = getattr(cfg, "tz", None)
    local = now.astimezone(tz) if tz is not None else now
    return notify.in_quiet_hours(local, getattr(cfg, "quiet_hours", None))


def room(conn: sqlite3.Connection, cfg, now: datetime) -> int:
    """How many more texts fit in the rolling hour (shared with the notifier's alerts)."""
    notify.ensure_tables(conn)
    cap = int(getattr(cfg, "max_alerts_per_hour", 4) or 0)
    n = conn.execute(
        "SELECT count(*) FROM notifications_sent WHERE status = 'sent' AND kind != 'brief' "
        "AND sent_at > ?",
        (notify.ts(now - timedelta(hours=1)),),
    ).fetchone()[0]
    return max(0, cap - n)


def _day(cfg, now: datetime) -> str:
    tz = getattr(cfg, "tz", None)
    return (now.astimezone(tz) if tz is not None else now).date().isoformat()


def headline_today(conn: sqlite3.Connection, cfg, headline: str, now: datetime) -> bool:
    """A text with this headline already went out today (local)."""
    notify.ensure_tables(conn)
    row = conn.execute(
        "SELECT 1 FROM notifications_sent WHERE key = ?", (f"{headline}:{_day(cfg, now)}",)
    ).fetchone()
    return row is not None


def record(conn: sqlite3.Connection, cfg, kind: str, headline: str, text: str,
           now: datetime) -> bool:  # fmt: skip
    """Claim today's slot for ``headline``; False when it was already taken."""
    notify.ensure_tables(conn)
    cur = conn.execute(
        """INSERT INTO notifications_sent (key, kind, status, text, headline, created_at,
               sent_at) VALUES (?, ?, 'sent', ?, ?, ?, ?) ON CONFLICT (key) DO NOTHING""",
        (f"{headline}:{_day(cfg, now)}", kind, text[:2000], headline, notify.ts(now),
         notify.ts(now)),
    )  # fmt: skip
    return cur.rowcount == 1
