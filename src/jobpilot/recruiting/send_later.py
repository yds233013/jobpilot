""""Send it later": a reminder, never an automatic send.

Gmail's API has no scheduled send: ``users.messages.send`` / ``users.drafts.send`` send
right away, and the "Schedule send" button in Gmail's own app is not exposed to API
clients. Faking it by holding the email and calling send at the chosen time would mean
JobPilot sends mail on its own, which it never does (the mail provider has no send
method at all; see :mod:`jobpilot.mail.base` and ``send_guard``).

So "send later" is: the approved Gmail draft already exists (an outreach approval made
it), and at the chosen time the bot texts the user "time to send your email to Rowan -
open the draft" with the link to Gmail's drafts. The user opens it and taps Send (or
Gmail's own Schedule send) themselves. If the draft is gone by then (sent or deleted),
the reminder says so instead (a read-only drafts list)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from jobpilot.recruiting import store

GMAIL_DRAFTS = "https://mail.google.com/mail/u/0/#drafts"
MAX_AHEAD = timedelta(days=30)
MIN_AHEAD = timedelta(minutes=1)

DDL = """
CREATE TABLE IF NOT EXISTS recruit_send_later (
    id             INTEGER PRIMARY KEY,
    draft_id       INTEGER NOT NULL UNIQUE,   -- recruit_drafts.id (one reminder per draft)
    gmail_draft_id TEXT NOT NULL,
    name           TEXT NOT NULL,
    email_to       TEXT NOT NULL,
    subject        TEXT NOT NULL DEFAULT '',
    due_at         TEXT NOT NULL,             -- UTC ISO
    status         TEXT NOT NULL CHECK (status IN ('waiting', 'reminded', 'cancelled')),
    created_at     TEXT NOT NULL,
    reminded_at    TEXT
)"""


class SendLaterError(Exception):
    """A reminder that can't be set (the message says why, for the chat)."""


def ensure(conn: sqlite3.Connection) -> sqlite3.Connection:
    store.ensure_schema(conn)
    conn.execute(DDL)
    return conn


@dataclass(frozen=True)
class Reminder:
    id: int
    draft_id: int
    name: str
    email_to: str
    subject: str
    due_at: datetime
    status: str


def _row(r) -> Reminder:
    return Reminder(r["id"], r["draft_id"], r["name"], r["email_to"], r["subject"],
                    datetime.fromisoformat(r["due_at"]), r["status"])  # fmt: skip


def approved_drafts(conn: sqlite3.Connection) -> list[dict]:
    """Outreach emails the user approved (a Gmail draft exists), newest first."""
    ensure(conn)
    rows = conn.execute(
        "SELECT d.id, d.email_to, d.subject, d.status, d.gmail_draft_id, p.name, "
        "r.company FROM recruit_drafts d JOIN recruit_people p ON p.id = d.person_id "
        "LEFT JOIN recruit_roles r ON r.key = d.role_key "
        "WHERE d.email_to IS NOT NULL ORDER BY d.id DESC LIMIT 50").fetchall()  # fmt: skip
    return [dict(r) for r in rows]


def find_draft(conn: sqlite3.Connection, who: str) -> dict:
    """The outreach email ``who`` names: its number ("12" / "#12") or the person's name
    (first name is enough when only one matches)."""
    from jobpilot.recruiting.people import name_key

    rows = approved_drafts(conn)
    w = (who or "").strip().lstrip("#")
    if w.isdigit():
        got = [r for r in rows if r["id"] == int(w)]
    else:
        k = name_key(w)
        got = [r for r in rows if name_key(r["name"]) == k] or [
            r for r in rows if k and k.split()[0] in name_key(r["name"]).split()]  # fmt: skip
        # one email per person (the newest); two different people: ask which
        # (it silently picked the newest "Rowan" of two, review 2026-11-04)
        newest: dict = {}
        for r in got:
            newest.setdefault((name_key(r["name"]), r["email_to"]), r)
        got = list(newest.values())
    if not got:
        raise SendLaterError(f"I don't have an outreach email for {who!r}. Use the person's "
                             "name or the draft number from the batch.")  # fmt: skip
    if len(got) > 1:
        which = "; ".join(f"#{r['id']} {r['name']} ({r.get('company') or r['email_to']})"
                          for r in got[:5])  # fmt: skip
        raise SendLaterError(f"{who!r} could be more than one person: {which}. Ask the user "
                             "which one (name or draft number).")  # fmt: skip
    r = got[0]
    if r["status"] != "drafted" or not r["gmail_draft_id"]:
        raise SendLaterError(f"The email to {r['name']} isn't in your Gmail drafts yet: tap "
                             "Approve on it first (that makes the draft; nothing is sent).")
    return r


def schedule(conn: sqlite3.Connection, draft: dict, due: datetime, now: datetime) -> Reminder:
    """Remember to remind (one reminder per draft: a new time replaces the old one)."""
    if due.tzinfo is None:
        raise SendLaterError("the time needs a time zone")
    if due - now < MIN_AHEAD:
        raise SendLaterError("that time has already passed; pick a later one")
    if due - now > MAX_AHEAD:
        raise SendLaterError("I can remind you at most 30 days ahead")
    ensure(conn)
    with store.transaction(conn):
        conn.execute(
            "INSERT INTO recruit_send_later (draft_id, gmail_draft_id, name, email_to, subject, "
            "due_at, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'waiting', ?) "
            "ON CONFLICT(draft_id) DO UPDATE SET due_at = excluded.due_at, status = 'waiting', "
            "reminded_at = NULL",
            (draft["id"], draft["gmail_draft_id"], draft["name"], draft["email_to"],
             draft["subject"] or "", store.now_s(due), store.now_s(now)),
        )  # fmt: skip
        r = conn.execute("SELECT * FROM recruit_send_later WHERE draft_id = ?",
                         (draft["id"],)).fetchone()  # fmt: skip
    return _row(r)


def cancel(conn: sqlite3.Connection, draft_id: int) -> bool:
    ensure(conn)
    with store.transaction(conn):
        n = conn.execute("UPDATE recruit_send_later SET status = 'cancelled' WHERE draft_id = ? "
                         "AND status = 'waiting'", (draft_id,)).rowcount  # fmt: skip
    return bool(n)


def waiting(conn: sqlite3.Connection) -> list[Reminder]:
    ensure(conn)
    return [_row(r) for r in conn.execute(
        "SELECT * FROM recruit_send_later WHERE status = 'waiting' ORDER BY due_at").fetchall()]


def when_text(due: datetime, tz) -> str:
    local = due.astimezone(tz) if tz else due
    return local.strftime("%a %b %-d, %-I:%M %p") + (f" ({local.tzname()})" if local.tzname()
                                                     else "")  # fmt: skip


def _draft_still_there(mail, gmail_draft_id: str, email_to: str) -> bool | None:
    """Read-only: is that one Gmail draft still there? Only the drafts to that address are
    listed (headers only), never the whole drafts folder. None when it can't tell."""
    if mail is None or not hasattr(mail, "list_drafts"):
        return None
    try:
        found = mail.list_drafts(query=f"to:{email_to}", max_results=20)
        return any(d.id == gmail_draft_id for d in found)
    except Exception:  # noqa: BLE001 - can't tell: remind anyway
        return None


def due(conn: sqlite3.Connection, now: datetime, *, mail=None) -> list[str]:
    """The reminder texts that are due now (each marked reminded, so it fires once).
    Nothing is sent to anyone but the user: there is no send call here or below."""
    ensure(conn)
    rows = conn.execute(
        "SELECT * FROM recruit_send_later WHERE status = 'waiting' AND due_at <= ? "
        "ORDER BY due_at", (store.now_s(now),)).fetchall()  # fmt: skip
    out = []
    for r in rows:
        with store.transaction(conn):
            n = conn.execute("UPDATE recruit_send_later SET status = 'reminded', reminded_at = ? "
                             "WHERE id = ? AND status = 'waiting'",
                             (store.now_s(now), r["id"])).rowcount  # fmt: skip
        if not n:
            continue  # another loop got it first
        first = (r["name"].split() or [r["name"]])[0]
        subj = f" (“{r['subject']}”)" if r["subject"] else ""
        there = _draft_still_there(mail, r["gmail_draft_id"], r["email_to"])
        if there is False:
            out.append(f"Reminder: you wanted to send your email to {first}{subj} now, but the "
                       "draft isn't in your Gmail drafts anymore (sent or deleted?). Nothing "
                       "else to do.")  # fmt: skip
            continue
        out.append(f"Time to send your email to {first}{subj}. Open the draft and tap Send "
                   f"yourself: {GMAIL_DRAFTS}\nI never send it for you.")  # fmt: skip
    return out
