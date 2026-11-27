"""What the recruiting side adds to the check-in tools (tracker_overview, watch_roles list).

Why (horizon intl_sponsorship, 2026-11-26): asked on day 10 for "an update on all my
applications and outreach", the chat read tracker_overview, today_digest,
list_suggestions, list_jobs and watch_roles list. None of them showed the outreach the
daily sweep had drafted (three cards waiting for a tap) or that the sweep ran every day,
so the reply said "none drafted" and "I haven't been checking for new roles". Built in
code from the DB (no model call, nothing outward); empty when there is nothing to say,
so a chat without recruiting sees exactly what it did."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from jobpilot.recruiting import restrictions, store

MADE_BY = {"agent": "the daily role sweep", "chat": "this chat", "cli": "the command line",
           "followup": "a follow-up offer"}  # fmt: skip


def _day(v: str | None, tz) -> str | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(v).astimezone(tz).date().isoformat()
    except ValueError:
        return None


def daily_sweep(conn: sqlite3.Connection, rp, tz) -> dict:
    last = store.get_state(conn, "last_sweep") or {}
    n = conn.execute("SELECT count(*) FROM recruit_sweeps").fetchone()[0]
    out = {
        "runs": f"every day after {rp.sweep_hour}:00 on your target roles "
                f"({', '.join(rp.target_roles) or 'none set'}) at your "
                f"{len(rp.companies)} tracked companies; it runs with or without saved "
                "searches",  # fmt: skip
        "last_ran": _day(last.get("at"), tz),
        "board_searches_so_far": n,
    }
    if last.get("picked"):
        out["last_picked"] = [f"{r['title']} at {r['company']}" for r in last["picked"]]
    if last.get("skipped"):
        out["last_skipped"] = [f"{r['title']} at {r['company']}: {r['why']}"
                               for r in last["skipped"][:6]]  # fmt: skip
    return out


def outreach(conn: sqlite3.Connection, now: datetime, tz) -> dict:
    from jobpilot.recruiting import followup
    from jobpilot.recruiting import outreach as om

    followup.ensure(conn)
    om.expire(conn, now)
    rows = conn.execute(
        """SELECT d.id, d.status, d.error, d.updated_at, p.name, r.company, r.title,
                  b.origin, b.created_at, b.status AS bstatus, f.sent_at, f.status AS fstatus
           FROM recruit_drafts d JOIN recruit_people p ON p.id = d.person_id
           LEFT JOIN recruit_roles r ON r.key = d.role_key
           LEFT JOIN recruit_batches b ON b.id = d.batch_id
           LEFT JOIN recruit_followups f ON f.draft_id = d.id
           ORDER BY d.id DESC LIMIT 40""").fetchall()  # fmt: skip
    waiting, approved, withdrawn = [], [], []
    for r in rows:
        who = {"draft": r["id"], "to": r["name"], "company": r["company"], "role": r["title"],
               "made": _day(r["created_at"], tz),
               "made_by": MADE_BY.get(r["origin"] or "", r["origin"])}  # fmt: skip
        if r["status"] == "proposed" and r["bstatus"] == "pending":
            waiting.append(who)
        elif r["status"] in ("approved", "drafted"):
            approved.append(who | {"in_gmail_drafts": r["status"] == "drafted",
                                   "user_sent_it": _day(r["sent_at"], tz),
                                   "follow_up": r["fstatus"]})  # fmt: skip
        elif r["status"] == "skipped" and r["error"] == restrictions.DNC_ERROR:
            withdrawn.append(who)
    out = {}
    if waiting:
        out["outreach_waiting_for_your_tap"] = waiting
    if approved:
        out["outreach_approved"] = approved
    if withdrawn:
        out["outreach_withdrawn_do_not_contact"] = withdrawn
    return out


NOTE = ("recruiting: outreach JobPilot drafted (waiting for the user's Approve tap, or "
        "approved into Gmail drafts, and whether the user sent it), the daily role sweep "
        "(it runs every day even with no saved search) and the user's standing "
        "restrictions. In a status update, mention the drafts waiting for a tap and what the "
        "sweep did; never say nothing was drafted or that you haven't been looking for roles "
        "when this says otherwise.")


def collect(conn: sqlite3.Connection, cfg, rp, now: datetime) -> dict:
    """{"recruiting": {...}, "recruiting_note": ...} or {} (nothing to say)."""
    store.ensure_schema(conn)
    tz = cfg.tz
    rec = outreach(conn, now, tz)
    if store.get_state(conn, "last_sweep"):
        rec["daily_role_sweep"] = daily_sweep(conn, rp, tz)
    rec |= restrictions.summary(conn, getattr(cfg, "home", None))
    if not rec:
        return {}
    return {"recruiting": json.loads(json.dumps(rec, default=str)), "recruiting_note": NOTE}
