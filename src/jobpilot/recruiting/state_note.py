# ruff: noqa: E501
"""The search-state note: what the tracker and the background jobs know, injected into
the chat model's per-turn context note (default OFF: ``[recruiting] state_note = true``).

Why: over a two-week search most of what happens never passes through the chat. The
pipeline moves applications (an invite, a rejection), the jobs book calls, offer
follow-ups and text the user. The chat model only sees its own conversation (plus a
memo), so on day 10 "where do things stand?" is answered from day-1 memory. This note
makes the tracker the source of truth: every turn the model gets a compact, current
summary built in code from the DB (no model call, nothing outward).

It is appended to :meth:`Assistant._context_note` (the per-turn note row that already
carries the clock and the actions waiting for the user's OK), so the system prompt and
the tool list (and everything keyed on them) stay unchanged."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

MAX_CHARS = 1800
RECENT = timedelta(days=4)


def _has(conn: sqlite3.Connection, table: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None
    )


def _day(v: str | None, tz) -> str:
    if not v:
        return "?"
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return "?"
    return f"{d.astimezone(tz):%a %m/%d}" if d.tzinfo else f"{d:%a %m/%d}"


def summarize(conn: sqlite3.Connection, cfg, now: datetime, *, calendar=None) -> str:
    """The note (empty when there is nothing to say). Read-only."""
    tz = cfg.tz
    out: list[str] = []
    apps = conn.execute(
        "SELECT company, role, status, updated_at FROM applications ORDER BY updated_at DESC LIMIT 12"
    ).fetchall() if _has(conn, "applications") else []  # fmt: skip
    if apps:
        out.append("Applications: " + "; ".join(
            f"{r['company']} ({r['role']}): {r['status']} since {_day(r['updated_at'], tz)}"
            for r in apps))  # fmt: skip
    if _has(conn, "recruit_drafts"):
        fol = {}
        if _has(conn, "recruit_followups"):
            fol = {r["draft_id"]: r["status"] for r in conn.execute(
                "SELECT draft_id, status FROM recruit_followups")}  # fmt: skip
        rows = conn.execute(
            """SELECT d.id, d.status, d.email_to, p.name, r.data, b.created_at, b.origin
               FROM recruit_drafts d JOIN recruit_people p ON p.id = d.person_id
               LEFT JOIN recruit_roles r ON r.key = d.role_key
               LEFT JOIN recruit_batches b ON b.id = d.batch_id
               WHERE d.status IN ('approved', 'drafted') ORDER BY d.id DESC LIMIT 10"""
        ).fetchall()
        items = []
        for r in rows:
            role = json.loads(r["data"] or "{}")
            what = "follow-up" if r["origin"] == "followup" else "outreach"
            f = fol.get(r["id"])
            tail = f", follow-up {f}" if f else ""
            items.append(
                f"{what} to {r['name']} ({role.get('company', '?')}, "
                f"{role.get('title', '?')}) approved {_day(r['created_at'], tz)}{tail}"
            )
        if items:
            out.append("Outreach the user approved: " + "; ".join(items))
    if _has(conn, "rel_jobs"):
        rel = conn.execute(
            "SELECT title, step, status, updated_at FROM rel_jobs WHERE key NOT LIKE 'sweep:%' "
            "AND status NOT IN ('done', 'cancelled', 'failed') ORDER BY id LIMIT 8").fetchall()  # fmt: skip
        if rel:
            out.append("Background jobs running: " + "; ".join(
                f"{r['title']} (step {r['step']}, {r['status']})" for r in rel))  # fmt: skip
    if calendar is not None:
        try:
            evs = [e for e in calendar.list_events(now, now + timedelta(days=14))
                   if getattr(e, "attendees", None)]  # fmt: skip
        except Exception:  # noqa: BLE001 - the note never breaks a turn
            evs = []
        if evs:
            out.append("On the calendar: " + "; ".join(
                f"{e.summary} {e.start.astimezone(tz):%a %m/%d %-I:%M %p}" for e in evs[:6]))  # fmt: skip
    if _has(conn, "recruit_watches"):
        w = [r[0] for r in conn.execute("SELECT name FROM recruit_watches WHERE status = 'active'")]
        if w:
            out.append("Saved searches: " + ", ".join(w))
    if _has(conn, "rel_contacts"):
        dnc = [r[0] for r in conn.execute(
            "SELECT COALESCE(name, email) FROM rel_contacts WHERE do_not_contact = 1 LIMIT 10")]  # fmt: skip
        if dnc:
            out.append("Do not contact: " + ", ".join(str(x) for x in dnc))
    if _has(conn, "notifications_sent"):
        since = (now - RECENT).isoformat()
        texts = [r[0] for r in conn.execute(
            "SELECT COALESCE(headline, substr(text, 1, 140)) FROM notifications_sent "
            "WHERE status = 'sent' AND created_at >= ? ORDER BY created_at DESC LIMIT 6", (since,))
            if r[0]]  # fmt: skip
        if texts:
            out.append("You texted the user recently (background): " + " | ".join(texts))
    if not out:
        return ""
    note = " Search state from the tracker (current; trust it over older chat): " + " ".join(
        f"[{x}]" for x in out
    )
    return note[:MAX_CHARS]
