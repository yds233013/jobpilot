"""What happened to the drafts we created: sent as-is, edited, still waiting, deleted.

For every confirmed draft we look for the user's own message in the same thread dated
after the draft was created (the message Gmail produces when the draft is sent, or the
reply the user wrote instead) and compare it with our draft body.

Two thread sources:

* :class:`CacheThreads` (default, no Gmail calls): the local ``message_cache``. Sent mail
  is never synced into the queue, so the user's reply is only there when JobPilot read
  the thread again later. A missing reply therefore means "unknown", never "not sent".
* :class:`GmailThreads` (``--gmail``): read-only ``threads.get`` per draft thread plus
  ONE ``drafts.list``, through the same guarded provider as ``jobpilot run``. Only this
  source can tell "still in Drafts" (pending) from "deleted without sending".
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from jobpilot.mail.mime import parse_message
from jobpilot.mail.models import Message
from jobpilot.monitor.store import MonitorStore, now_s
from jobpilot.monitor.textdiff import edit_distance
from jobpilot.tracker.companies import canonical_address


class CacheThreads:
    source = "cache"

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def messages(self, thread_id: str) -> list[Message]:
        out = []
        for r in self.conn.execute(
            "SELECT data FROM message_cache WHERE thread_id = ? AND format = 'full'", (thread_id,)
        ):
            try:
                out.append(parse_message(json.loads(r[0])))
            except (ValueError, KeyError, TypeError):
                continue
        return out

    def draft_exists(self, gmail_draft_id: str) -> bool | None:
        return None  # the cache cannot know


class GmailThreads:
    source = "gmail"

    def __init__(self, mail) -> None:
        self.mail = mail
        self._draft_ids: set[str] | None = None

    def messages(self, thread_id: str) -> list[Message]:
        return list(self.mail.get_thread(thread_id).messages)

    def draft_exists(self, gmail_draft_id: str) -> bool | None:
        if self._draft_ids is None:
            self._draft_ids = {d.id for d in self.mail.list_drafts(max_results=None)}
        return gmail_draft_id in self._draft_ids


def draft_bodies(conn: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """gmail_draft_id -> (task_key, body) from the agent's traced ``create_draft`` calls:
    the body of the call whose tool result returned that draft id."""
    out: dict[str, tuple[str, str]] = {}
    keys = [
        r[0] for r in conn.execute("SELECT task_key FROM agent_tasks WHERE draft_id IS NOT NULL")
    ]
    for key in keys:
        pending_body = None
        for st in conn.execute(
            """SELECT kind, payload, is_error FROM agent_steps
               WHERE task_key = ? AND tool_name = 'create_draft' ORDER BY id""",
            (key,),
        ):
            try:
                payload = json.loads(st["payload"]) if st["payload"] else None
            except ValueError:
                payload = None
            if st["kind"] == "tool_call":
                pending_body = (payload or {}).get("body") if isinstance(payload, dict) else None
            elif st["kind"] == "tool_result" and not st["is_error"] and pending_body is not None:
                try:
                    result = json.loads(payload) if isinstance(payload, str) else payload
                except ValueError:
                    result = None
                if isinstance(result, dict) and result.get("draft_id"):
                    out[str(result["draft_id"])] = (key, pending_body)
                pending_body = None
    return out


@dataclass
class Outcome:
    draft_row_id: int
    gmail_draft_id: str
    task_key: str | None
    application_id: int | None
    thread_id: str | None
    created_at: datetime
    outcome: str  # sent | pending | deleted | unknown
    edit_distance: float | None
    sent_message_id: str | None
    draft_body: str | None
    sent_body: str | None
    source: str


def compute_outcomes(
    conn: sqlite3.Connection,
    store: MonitorStore,
    threads,
    *,
    self_addresses,
    since: datetime,
    now: datetime,
) -> list[Outcome]:
    """Classify every confirmed draft created since ``since`` and store the result. A
    stored 'sent' outcome is final (it is reused, the thread is not read again)."""
    mine = {canonical_address(a) for a in self_addresses if a}
    bodies = draft_bodies(conn)
    rows = conn.execute(
        """SELECT * FROM drafts WHERE gmail_draft_id IS NOT NULL
           AND (state IS NULL OR state != 'failed') AND created_at >= ? ORDER BY id""",
        (now_s(since),),
    ).fetchall()
    cache: dict[str, list[Message]] = {}
    out = []
    for d in rows:
        created = datetime.fromisoformat(d["created_at"])
        known = store.outcome_for(d["id"])
        task_key, body = bodies.get(d["gmail_draft_id"], (None, None))
        if known is not None and known["outcome"] == "sent":
            out.append(
                Outcome(
                    d["id"],
                    d["gmail_draft_id"],
                    known["task_key"],
                    known["application_id"],
                    known["thread_id"],
                    created,
                    "sent",
                    known["edit_distance"],
                    known["sent_message_id"],
                    known["draft_body"],
                    known["sent_body"],
                    known["source"],
                )
            )
            continue
        sent = None
        if d["thread_id"] and mine:
            if d["thread_id"] not in cache:
                cache[d["thread_id"]] = threads.messages(d["thread_id"])
            later = [
                m
                for m in cache[d["thread_id"]]
                if canonical_address(m.from_email) in mine
                and m.date > created
                and "DRAFT" not in m.labels
            ]
            sent = min(later, key=lambda m: m.date) if later else None
        if sent is not None:
            outcome = "sent"
            dist = edit_distance(body, sent.body_text) if body is not None else None
        else:
            exists = threads.draft_exists(d["gmail_draft_id"])
            outcome = "unknown" if exists is None else ("pending" if exists else "deleted")
            dist = None
        o = Outcome(
            d["id"],
            d["gmail_draft_id"],
            task_key,
            d["application_id"],
            d["thread_id"],
            created,
            outcome,
            dist,
            sent.id if sent else None,
            body,
            sent.body_text if sent else None,
            threads.source,
        )
        store.save_outcome(
            draft_row_id=o.draft_row_id,
            gmail_draft_id=o.gmail_draft_id,
            task_key=o.task_key,
            application_id=o.application_id,
            thread_id=o.thread_id,
            draft_created_at=d["created_at"],
            outcome=o.outcome,
            edit_distance=o.edit_distance,
            sent_message_id=o.sent_message_id,
            draft_body=o.draft_body,
            sent_body=o.sent_body,
            source=o.source,
            checked_at=now_s(now),
        )
        out.append(o)
    return out
