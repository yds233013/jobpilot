"""Proactive texts: the morning brief and immediate alerts. Deterministic, no LLM.

Everything is read from the tracker (triage results, events, questions, agent tasks,
suggestions) and A's ``Assistant.pending_actions()``. Each alert has a stable key
(``triage:<id>``, ``question:<id>``) in ``notifications_sent``, so it goes out at most once
(the row is claimed as ``sending`` before the text leaves; a crash mid-way never sends it
twice). During quiet hours alerts are ``queued`` and folded into the next brief; at most
``max_alerts_per_hour`` go out per rolling hour (the rest wait for the next tick, most
important first). The first time the notifier runs it marks everything already in the
DB as ``baseline``, so connecting the bot never replays your whole history.

Email-derived text (company, role, addresses, questions) is untrusted: it is made literal
for the channel's light Markdown and shortened. Alerts carry no buttons; the next step is
offered in words and the user answers in chat (the Assistant handles that).
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from jobpilot.assistant.api import OutMessage
from jobpilot.assistant.channels.telegram import md_literal

log = logging.getLogger("jobpilot.serve.notify")

DDL = """
CREATE TABLE IF NOT EXISTS notifications_sent (
    key        TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    status     TEXT NOT NULL CHECK (status IN
               ('sending', 'sent', 'queued', 'briefed', 'baseline')),
    text       TEXT,
    headline   TEXT,
    created_at TEXT NOT NULL,
    sent_at    TEXT
);
CREATE INDEX IF NOT EXISTS ix_notifications_status ON notifications_sent (status, sent_at);
CREATE TABLE IF NOT EXISTS notify_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
ALERT_LABELS = ("offer", "interview_invite", "interview_rescheduled", "assessment",
                "rejection", "delivery_failure")  # fmt: skip
PRIORITY = {"offer": 0, "interview_invite": 1, "interview_rescheduled": 1, "question": 2,
            "assessment": 3, "delivery_failure": 4, "rejection": 5}  # fmt: skip
FRESH_FOR = timedelta(days=3)  # older mail (backfill, catch-up) never alerts
BRIEF_WINDOW = timedelta(hours=4)  # a laptop that wakes up late still gets its brief
# Signing up this close before the brief time, the onboarding brief stands in for it.
ONBOARDING_COVERS_BEFORE = timedelta(hours=1)
MAX_BRIEF_LINES = 8
REPEAT_WINDOW = timedelta(hours=24)  # same company + same kind of news: texted once


def ensure_tables(conn: sqlite3.Connection) -> None:
    for stmt in DDL.split(";"):
        if stmt.strip():
            conn.execute(stmt)


def has_tables(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'notifications_sent'"
    ).fetchone()
    return row is not None


def ts(at: datetime) -> str:
    from jobpilot.agent.store import now_s

    return now_s(at)


# -- time helpers ---------------------------------------------------------------------------


def in_quiet_hours(local: datetime, quiet: tuple[time, time] | None) -> bool:
    if quiet is None:
        return False
    start, end = quiet
    t = local.time().replace(tzinfo=None)
    return start <= t < end if start < end else (t >= start or t < end)


def clock_text(d: datetime) -> str:
    hour = d.hour % 12 or 12
    return f"{hour}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'}"


def day_text(d: datetime, today: date) -> str:
    if d.date() == today:
        return f"today {clock_text(d)}"
    if d.date() == today + timedelta(days=1):
        return f"tomorrow {clock_text(d)}"
    return f"{d:%a %b} {d.day}, {clock_text(d)}"


def _short(text: object, n: int = 60) -> str:
    s = " ".join(str(text or "").split())
    return md_literal(s if len(s) <= n else s[: n - 1].rstrip() + "…")


# -- alerts ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Alert:
    key: str
    kind: str
    text: str
    headline: str  # a few words for the brief's "while you were away" line

    @property
    def priority(self) -> int:
        return PRIORITY.get(self.kind, 9)


def _names(conn, row) -> tuple[str, str]:
    company, role = row["company"], row["role"]
    if row["application_id"]:
        app = conn.execute(
            "SELECT company, role FROM applications WHERE id = ?", (row["application_id"],)
        ).fetchone()
        if app is not None:
            company, role = app["company"], app["role"]
    return _short(company or "a company", 40), _short(role or "", 50)


def _alert_for_triage(conn, row, cfg, now: datetime) -> Alert | None:
    label = row["label"]
    company, role = _names(conn, row)
    for_role = f" for {role}" if role else ""
    tz = cfg.tz
    today = now.astimezone(tz).date()
    hedge = row["decision"] == "suggested"
    # short: on a real inbox most senders are new, and the long version ended almost every
    # alert (live Telegram review, 2026-11-02)
    unsure = " (New sender I couldn't verify: tracker not updated yet.)" if hedge else ""
    key = f"triage:{row['id']}"
    if label == "offer":
        text = (f"Big news: {company} sent you an offer{for_role}. Congratulations! "
                "Want me to pull out the details, or draft a thank-you while you think it "
                "over?" + unsure)  # fmt: skip
        return Alert(key, label, text, f"offer from {company}")
    if label == "interview_invite":
        text = (f"Good news: {company} wants to interview you{for_role}. Want me to reply "
                "with your free times?" + unsure)  # fmt: skip
        return Alert(key, label, text, f"interview invite from {company}")
    if label == "interview_rescheduled":
        # (interview_at may be the old or the proposed time: not shown, to avoid confusion)
        text = (f"{company} asked to move your interview{for_role}. Want me to find new "
                "times that work for you?" + unsure)  # fmt: skip
        return Alert(key, label, text, f"reschedule request from {company}")
    if label == "assessment":
        if not row["deadline"]:
            return None
        due = datetime.fromisoformat(row["deadline"]).astimezone(tz)
        if due <= now:
            return None
        text = (f"{company} sent an assessment{for_role}, due {day_text(due, today)}. Want "
                "me to block some time on your calendar for it?" + unsure)  # fmt: skip
        return Alert(key, label, text, f"assessment from {company}")
    if label == "rejection":
        text = (f"{company} let you know they're not moving forward{for_role}. I'm sorry, "
                "that's disappointing. I've noted it in your tracker. Want me to draft a "
                "short thank-you that keeps the door open?" + unsure)  # fmt: skip
        return Alert(key, label, text, f"a no from {company}")
    if label == "delivery_failure":
        who = _short(row["contact_email"] or "someone", 80)
        about = f" (about {company})" if row["application_id"] else ""
        text = (f"Heads up: your email to {who}{about} bounced, so they never got it. "
                "Want me to help find the right address?")  # fmt: skip
        return Alert(key, label, text, f"a bounce to {who}")
    return None


def _alert_for_question(conn, q) -> Alert:
    company = "your reply"
    if q["application_id"]:
        app = conn.execute(
            "SELECT company FROM applications WHERE id = ?", (q["application_id"],)
        ).fetchone()
        if app is not None:
            company = f"your reply to {_short(app['company'], 40)}"
    question = _short(q["question"], 300)
    text = f"Quick question so I can finish {company}: {question}"
    if q["options"]:
        import json

        try:
            opts = [_short(o, 40) for o in json.loads(q["options"])][:4]
        except (TypeError, ValueError):
            opts = []
        if opts:
            text += f" (e.g. {' / '.join(opts)})"
    text += " Just answer here."
    return Alert(f"question:{q['id']}", "question", text, "a question for you")


def _job_threads(conn: sqlite3.Connection) -> set[str]:
    """Threads an unfinished background job owns (review change 11): the job texts about
    them, so a plain alert would be a second, conflicting message."""
    from jobpilot.assistant import jobs

    owned = getattr(jobs, "owned_thread_ids", None)  # Engineer J (sprint-J); stub on main
    return set(owned(conn)) if callable(owned) else set()


def collect_alerts(conn: sqlite3.Connection, cfg, now: datetime) -> list[Alert]:
    """Every alert-worthy item that is still fresh, most important first. Items in a
    thread a job owns are left to the job."""
    lo = ts(now - FRESH_FOR)
    marks = ", ".join("?" * len(ALERT_LABELS))
    rows = conn.execute(
        f"""SELECT * FROM triage_results
            WHERE source = 'inbox' AND label IN ({marks}) AND created_at >= ?
              AND (message_date IS NULL OR message_date >= ?)
              AND (decision IN ('applied', 'suggested')
                   OR (label = 'delivery_failure' AND decision = 'none'))
            ORDER BY id""",
        (*ALERT_LABELS, lo, lo),
    ).fetchall()
    owned = _job_threads(conn)
    alerts = [a for r in rows if not (r["thread_id"] and r["thread_id"] in owned)
              and (a := _alert_for_triage(conn, r, cfg, now)) is not None]  # fmt: skip
    for q in conn.execute(
        "SELECT * FROM user_questions WHERE status = 'open' AND created_at >= ? ORDER BY id",
        (lo,),
    ):
        if q["thread_id"] and q["thread_id"] in owned:
            continue
        alerts.append(_alert_for_question(conn, q))
    return sorted(alerts, key=lambda a: a.priority)


# -- the morning brief ----------------------------------------------------------------------

STATUS_WORDS = {
    "interviewing": "{c} moved to interviews",
    "offer": "{c} made an offer",
    "rejected": "{c} passed",
    "assessment": "{c} sent an assessment",
    "applied": "{c} confirmed your application",
    "ghosted": "{c} went quiet",
}


def _join(items: list[str], limit: int = 3) -> str:
    if len(items) > limit:
        items = [*items[:limit], f"{len(items) - limit} more"]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def build_brief(
    conn: sqlite3.Connection,
    cfg,
    now: datetime,
    *,
    since: datetime,
    held: Sequence[Alert] = (),
    pending_actions: int | None = None,
) -> str:
    tz = cfg.tz
    local = now.astimezone(tz)
    today = local.date()
    first = (cfg.user_name or "").split()[0] if (cfg.user_name or "").split() else ""
    lines = [f"Good morning{', ' + md_literal(first) if first else ''}! Here's your day."]
    body: list[str] = []

    changes = []
    for e in conn.execute(
        """SELECT e.event_type, a.company FROM application_events e
           JOIN applications a ON a.id = e.application_id
           WHERE e.event_type LIKE 'status:%' AND e.occurred_at >= ? ORDER BY e.occurred_at""",
        (ts(since),),
    ):
        word = STATUS_WORDS.get(e["event_type"].split(":", 1)[1])
        if word:
            changes.append(word.format(c=_short(e["company"], 40)))
    if changes:
        body.append(f"Since yesterday: {_join(list(dict.fromkeys(changes)))}.")
    if held:
        body.append(f"While you were offline: {_join([a.headline for a in held])}.")

    seen: set = set()
    days: dict[str, list[str]] = {"Today": [], "Tomorrow": []}
    due_soon: list[str] = []
    rows = conn.execute(
        """SELECT t.*, a.company AS app_company FROM triage_results t
           LEFT JOIN applications a ON a.id = t.application_id
           WHERE t.status = 'verified' AND t.decision = 'applied'
             AND (t.interview_at > ? OR t.deadline > ?)
           ORDER BY ifnull(t.interview_at, t.deadline)""",
        (ts(now), ts(now)),
    ).fetchall()
    for r in rows:
        company = _short(r["app_company"] or r["company"] or "?", 40)
        if r["interview_at"] and r["interview_at"] > ts(now):
            at = datetime.fromisoformat(r["interview_at"]).astimezone(tz)
            k = ("i", r["application_id"] or company, at)
            if k in seen:
                continue
            seen.add(k)
            if at.date() == today:
                days["Today"].append(f"interview with {company} at {clock_text(at)}")
            elif at.date() == today + timedelta(days=1):
                days["Tomorrow"].append(f"interview with {company} at {clock_text(at)}")
        elif r["deadline"]:
            at = datetime.fromisoformat(r["deadline"]).astimezone(tz)
            k = ("d", r["application_id"] or company, at)
            if k not in seen and at <= now + timedelta(hours=48):
                seen.add(k)
                what = (r["label"] or "deadline").replace("_", " ")
                due_soon.append(f"{company} {what} ({day_text(at, today)})")
    for a in conn.execute(
        """SELECT company, next_action, next_action_due FROM applications
           WHERE next_action IS NOT NULL AND next_action_due > ? AND next_action_due <= ?
             AND status NOT IN ('rejected', 'withdrawn', 'ghosted')""",
        (ts(now), ts(now + timedelta(hours=48))),
    ):
        at = datetime.fromisoformat(a["next_action_due"]).astimezone(tz)
        due_soon.append(f"{_short(a['company'], 40)}: {_short(a['next_action'], 50)} "
                        f"({day_text(at, today)})")  # fmt: skip
    for label, items in days.items():
        if items:
            body.append(f"{label}: {_join(items)}.")
    if due_soon:
        body.append(f"Due in the next 48h: {_join(list(dict.fromkeys(due_soon)))}.")

    waiting = []
    if pending_actions:
        waiting.append(f"{pending_actions} {'thing' if pending_actions == 1 else 'things'} "
                       "for you to approve")  # fmt: skip
    drafts = conn.execute(
        "SELECT count(*) FROM agent_tasks WHERE draft_id IS NOT NULL AND updated_at >= ?",
        (ts(since),),
    ).fetchone()[0]
    if drafts:
        waiting.append(f"{drafts} new draft{'s' if drafts != 1 else ''} ready in Gmail")
    if waiting:
        body.append(f"Waiting on you: {_join(waiting)}.")
    questions = conn.execute(
        "SELECT * FROM user_questions WHERE status = 'open' ORDER BY id"
    ).fetchall()
    if len(questions) == 1:
        body.append(f"I have a question: {_short(questions[0]['question'], 160)}")
    elif questions:
        body.append(f"I have {len(questions)} questions for you, starting with: "
                    f"{_short(questions[0]['question'], 120)}")  # fmt: skip
    # Hosted friends have no dashboard or CLI to confirm a suggestion on, and the brief
    # carries no button: a count they can't act on is noise (QS-04).
    # Only the new ones: a standing backlog ("95 suggestions to confirm" every morning,
    # 2026-11-02) says nothing new and teaches the user to skip the line.
    suggestions = 0 if getattr(cfg, "hosted_mode", False) else conn.execute(
        "SELECT count(*) FROM suggestions WHERE status = 'pending' AND created_at >= ?",
        (ts(since),),
    ).fetchone()[0]
    if suggestions:
        body.append(f"{suggestions} new tracker update{'s' if suggestions != 1 else ''} to "
                    "confirm (say \"show suggestions\").")  # fmt: skip

    if not body:
        return (
            f"Good morning{', ' + md_literal(first) if first else ''}! Nothing needs you "
            "today. I'll text you if anything comes in."
        )
    lines += body
    if len(lines) < MAX_BRIEF_LINES:
        lines.append("Text me if you want help with any of it.")
    return "\n".join(lines[:MAX_BRIEF_LINES])


# -- the onboarding mini brief (once, right after the first sync) -------------------------

FIRST_BRIEF_KEY = "brief:first"
ONBOARDING_DAYS = 7
_NEEDS_YOU = ("reply_schedule", "reply_general", "complete_assessment")
_LABEL_WORDS = {
    "interview_invite": "wants to interview you", "interview_rescheduled": "moved an interview",
    "interview_scheduled": "confirmed an interview", "offer": "sent an offer",
    "assessment": "sent an assessment", "recruiter_outreach": "reached out",
    "networking_reply": "replied", "application_followup_from_company": "followed up",
}  # fmt: skip


def first_sync_done(conn: sqlite3.Connection) -> bool:
    """A real (not dry-run) pipeline run has finished: the mail has been read at least
    once, so "nothing needs you" would be true and not just "I haven't looked yet"."""
    return conn.execute(
        "SELECT 1 FROM runs WHERE dry_run = 0 AND finished_at IS NOT NULL "
        "AND status IN ('ok', 'partial') LIMIT 1").fetchone() is not None  # fmt: skip


def onboarding_brief(conn: sqlite3.Connection, cfg, now: datetime) -> OutMessage | None:
    """The one-time mini brief the welcome promises, whatever the time of day. The worker
    calls it after a user's first pipeline run and delivers what it returns. None until
    the first sync has finished, and None after it was handed out once (key
    ``brief:first``, claimed here: at most once, even across a crash). Deterministic, no
    LLM; email-derived names are made literal."""
    ensure_tables(conn)
    if not first_sync_done(conn):
        return None
    lo = ts(now - timedelta(days=ONBOARDING_DAYS))
    owned = _job_threads(conn)
    rows = conn.execute(
        """SELECT * FROM triage_results
           WHERE source = 'inbox' AND status = 'verified' AND ifnull(message_date, created_at) >= ?
             AND (action_needed IN (?, ?, ?) OR label IN ('offer', 'interview_invite',
                                                          'interview_rescheduled', 'assessment'))
           ORDER BY ifnull(message_date, created_at) DESC""",
        (lo, *_NEEDS_YOU),
    ).fetchall()
    items, seen, suggest = [], set(), None
    for r in rows:
        if r["thread_id"] and r["thread_id"] in owned:
            continue
        who = r["contact_name"] or r["company"] or r["contact_email"]
        if not who or (r["thread_id"] or r["id"]) in seen:
            continue
        seen.add(r["thread_id"] or r["id"])
        what = _LABEL_WORDS.get(r["label"] or "", "is waiting on a reply")
        if r["action_needed"] == "reply_schedule" and suggest is None:
            suggest = r["contact_name"] or r["company"]
        if len(items) < 3:
            items.append(f"- {_short(who, 40)} {what}")
    if not conn.execute(
            "INSERT INTO notifications_sent (key, kind, status, text, created_at, sent_at) "
            "VALUES (?, 'brief', 'sent', 'onboarding', ?, ?) ON CONFLICT (key) DO NOTHING",
            (FIRST_BRIEF_KEY, ts(now), ts(now))).rowcount:  # fmt: skip
        return None  # already handed out
    _covers_todays_brief(conn, cfg, now)
    days = ONBOARDING_DAYS
    if not items:
        return OutMessage(f"I read your last {days} days; nothing needs you right now. "
                          "I'll text you when something comes in.")  # fmt: skip
    more = len(seen) - len(items)
    lines = [f"I read your last {days} days. What needs you:", *items]
    if more > 0:
        lines.append(f"…and {more} more.")
    if suggest and "schedule_meeting" in (getattr(cfg, "job_kinds_enabled", ()) or ()):
        lines.append(f"Want me to set up a call with {_short(suggest, 40)}? Just say "
                     f"\"set up a call with {_short(suggest, 40)}\".")  # fmt: skip
    else:
        lines.append("Text me if you want help with any of it.")
    return OutMessage("\n".join(lines))


def _covers_todays_brief(conn: sqlite3.Connection, cfg, now: datetime) -> None:
    """The onboarding brief stands in for today's morning brief only when today's would
    come soon after it: signing up inside the brief window, or in the hour before it
    (QS-04, no second "Good morning" right after the first). A friend who signs up in the
    small hours still gets that morning's brief (N1); after the window, tomorrow's brief
    is a new day's key anyway."""
    local = now.astimezone(cfg.tz)
    start = local.replace(hour=cfg.brief_time.hour, minute=cfg.brief_time.minute, second=0,
                          microsecond=0)  # fmt: skip
    if not start - ONBOARDING_COVERS_BEFORE <= local < start + BRIEF_WINDOW:
        return
    conn.execute(
        "INSERT INTO notifications_sent (key, kind, status, text, created_at, sent_at) "
        "VALUES (?, 'brief', 'sent', 'onboarding', ?, ?) ON CONFLICT (key) DO NOTHING",
        (f"brief:{local.date().isoformat()}", ts(now), ts(now)))  # fmt: skip


# -- the notifier ---------------------------------------------------------------------------


@dataclass
class TickResult:
    sent: list[str]
    queued: list[str]
    deferred: list[str]
    brief: bool = False
    baseline: int = 0


class Notifier:
    """Call :meth:`tick` every minute or so (and after each pipeline run)."""

    def __init__(
        self,
        cfg,
        conn: sqlite3.Connection,
        deliver: Callable[[list[OutMessage]], object],
        *,
        owner: Callable[[], str],
        pending_actions: Callable[[], list] | None = None,
    ) -> None:
        self.cfg, self.conn, self.deliver = cfg, conn, deliver
        self.owner, self.pending_actions = owner, pending_actions
        ensure_tables(conn)

    # state
    def _get(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM notify_state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO notify_state (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _status(self, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT status FROM notifications_sent WHERE key = ?", (key,)
        ).fetchone()
        return row[0] if row else None

    def _insert(self, alert_key: str, kind: str, status: str, text: str, now: datetime,
                headline: str | None = None) -> bool:  # fmt: skip
        cur = self.conn.execute(
            """INSERT INTO notifications_sent (key, kind, status, text, headline, created_at)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (key) DO NOTHING""",
            (alert_key, kind, status, text, headline, ts(now)),
        )
        return cur.rowcount == 1

    def sent_last_hour(self, now: datetime) -> int:
        return self.conn.execute(
            """SELECT count(*) FROM notifications_sent WHERE status = 'sent'
               AND kind != 'brief' AND sent_at > ?""",
            (ts(now - timedelta(hours=1)),),
        ).fetchone()[0]

    # brief timing
    def _brief_key(self, local: datetime) -> str:
        return f"brief:{local.date().isoformat()}"

    def _brief_window(self, local: datetime) -> tuple[datetime, datetime]:
        start = local.replace(hour=self.cfg.brief_time.hour, minute=self.cfg.brief_time.minute,
                              second=0, microsecond=0)  # fmt: skip
        return start, start + BRIEF_WINDOW

    def tick(self, now: datetime) -> TickResult:
        res = TickResult([], [], [])
        if not self.owner():
            return res  # nobody to text yet: nothing is recorded, nothing is lost
        alerts = collect_alerts(self.conn, self.cfg, now)
        if self._get("baseline_at") is None:
            for a in alerts:
                res.baseline += int(self._insert(a.key, a.kind, "baseline", a.text, now))
            self._set("baseline_at", ts(now))
            log.info("notifications baseline: %d existing item(s) will not be texted",
                     res.baseline)  # fmt: skip
            return res
        local = now.astimezone(self.cfg.tz)
        quiet = in_quiet_hours(local, self.cfg.quiet_hours)
        start, end = self._brief_window(local)
        brief_key = self._brief_key(local)
        brief_done = self._status(brief_key) is not None
        # hosted: never "nothing needs you today" before the first sync read anything
        unread = bool(getattr(self.cfg, "hosted_mode", False)) and not first_sync_done(self.conn)
        if not brief_done and not unread and start <= local < end:
            res.brief = self._send_brief(now, brief_key)
            brief_done = res.brief

        fresh = self._drop_repeats([a for a in alerts if self._status(a.key) is None], now)
        if quiet:
            for a in fresh:
                if self._insert(a.key, a.kind, "queued", a.text, now, a.headline):
                    res.queued.append(a.key)
            return res
        # Queued items wait for today's brief, unless it already went out or was missed.
        flush_queued = brief_done or local >= end
        held = self._queued() if flush_queued else []
        budget = self.cfg.max_alerts_per_hour - self.sent_last_hour(now)
        headlines = {a.key: a.headline for a in fresh}
        for key, kind, text, is_queued in sorted(
            [(a.key, a.kind, a.text, False) for a in fresh] + held,
            key=lambda t: PRIORITY.get(t[1], 9),
        ):
            if budget <= 0:
                res.deferred.append(key)
                continue
            if is_queued:
                cur = self.conn.execute(
                    "UPDATE notifications_sent SET status = 'sending' WHERE key = ? "
                    "AND status = 'queued'", (key,))  # fmt: skip
                claimed = cur.rowcount == 1
            else:
                claimed = self._insert(key, kind, "sending", text, now, headlines.get(key))
            if not claimed:
                continue
            try:
                self.deliver([OutMessage(text)])
            except Exception:
                log.exception("could not deliver alert %s; will retry", key)
                if is_queued:
                    self.conn.execute(
                        "UPDATE notifications_sent SET status = 'queued' WHERE key = ?", (key,)
                    )
                else:
                    self.conn.execute("DELETE FROM notifications_sent WHERE key = ?", (key,))
                break  # the channel is down: stop this tick
            self.conn.execute(
                "UPDATE notifications_sent SET status = 'sent', sent_at = ? WHERE key = ?",
                (ts(now), key),
            )
            res.sent.append(key)
            budget -= 1
        return res

    def _drop_repeats(self, fresh: list[Alert], now: datetime) -> list[Alert]:
        """One alert per headline ("reschedule request from Larkspur") per REPEAT_WINDOW: a
        company's second and third scheduling emails were each texted (3 identical
        texts, 2026-10-30). Repeats are recorded as briefed, so they are never texted."""
        lo = ts(now - REPEAT_WINDOW)
        seen = {r[0] for r in self.conn.execute(
            "SELECT headline FROM notifications_sent WHERE headline IS NOT NULL "
            "AND status IN ('sending', 'sent', 'queued') AND created_at >= ?", (lo,))}  # fmt: skip
        keep = []
        for a in fresh:
            if a.kind != "question" and a.headline in seen:
                self._insert(a.key, a.kind, "briefed", a.text, now, a.headline)
                continue
            seen.add(a.headline)
            keep.append(a)
        return keep

    def system_alert(self, key: str, text: str, now: datetime) -> bool:
        """A one-off text about JobPilot itself (e.g. Google sign-in expired), once per key.
        Not held by quiet hours or the hourly cap: without it nothing else works."""
        if not self.owner() or not self._insert(key, "system", "sending", text, now):
            return False
        try:
            self.deliver([OutMessage(text)])
        except Exception:
            log.exception("could not deliver system alert %s", key)
            self.conn.execute("DELETE FROM notifications_sent WHERE key = ?", (key,))
            return False
        self.conn.execute(
            "UPDATE notifications_sent SET status = 'sent', sent_at = ? WHERE key = ?",
            (ts(now), key),
        )
        return True

    def _queued(self) -> list[tuple[str, str, str, bool]]:
        return [
            (r["key"], r["kind"], r["text"], True)
            for r in self.conn.execute(
                "SELECT * FROM notifications_sent WHERE status = 'queued' ORDER BY created_at"
            )
        ]

    def _send_brief(self, now: datetime, brief_key: str) -> bool:
        last = self._get("last_brief_at")
        since = datetime.fromisoformat(last) if last else now - timedelta(days=1)
        held_rows = self.conn.execute(
            "SELECT * FROM notifications_sent WHERE status = 'queued' ORDER BY created_at"
        ).fetchall()
        held = [Alert(r["key"], r["kind"], r["text"],
                      r["headline"] or _HEADLINE.get(r["kind"], "an update"))
                for r in held_rows]  # fmt: skip
        pending = None
        if self.pending_actions is not None:
            try:
                pending = len(self.pending_actions())
            except Exception:
                log.exception("pending_actions() failed; the brief leaves it out")
        text = build_brief(self.conn, self.cfg, now, since=since, held=held,
                           pending_actions=pending)  # fmt: skip
        if not self._insert(brief_key, "brief", "sending", text, now):
            return False
        try:
            self.deliver([OutMessage(text)])
        except Exception:
            log.exception("could not deliver the morning brief; will retry")
            self.conn.execute("DELETE FROM notifications_sent WHERE key = ?", (brief_key,))
            return False
        self.conn.execute(
            "UPDATE notifications_sent SET status = 'sent', sent_at = ? WHERE key = ?",
            (ts(now), brief_key),
        )
        if held_rows:
            marks = ", ".join("?" * len(held_rows))
            self.conn.execute(
                f"UPDATE notifications_sent SET status = 'briefed', sent_at = ? "
                f"WHERE key IN ({marks}) AND status = 'queued'",
                (ts(now), *[r["key"] for r in held_rows]),
            )
        self._set("last_brief_at", ts(now))
        return True


_HEADLINE = {
    "offer": "an offer", "interview_invite": "an interview invite",
    "interview_rescheduled": "a reschedule request", "assessment": "an assessment",
    "rejection": "a no", "delivery_failure": "a bounced email", "question": "a question",
}  # fmt: skip


# -- monitor hook ---------------------------------------------------------------------------


def notification_stats(conn: sqlite3.Connection, *, now: datetime) -> dict:
    """For ``jobpilot monitor report``. Read-only; empty when the table doesn't exist."""
    if not has_tables(conn):
        return {}

    def count(sql: str, *params) -> int:
        return conn.execute(sql, params).fetchone()[0]

    day, week = ts(now - timedelta(days=1)), ts(now - timedelta(days=7))
    by_kind = {
        r[0]: r[1]
        for r in conn.execute(
            """SELECT kind, count(*) FROM notifications_sent WHERE status = 'sent'
               AND sent_at >= ? GROUP BY kind ORDER BY 2 DESC""",
            (week,),
        )
    }
    last = conn.execute(
        "SELECT max(sent_at) FROM notifications_sent WHERE status = 'sent'"
    ).fetchone()[0]
    return {
        "sent_24h": count(
            "SELECT count(*) FROM notifications_sent WHERE status = 'sent' "
            "AND kind != 'brief' AND sent_at >= ?",
            day,
        ),  # fmt: skip
        "sent_7d": count(
            "SELECT count(*) FROM notifications_sent WHERE status = 'sent' "
            "AND kind != 'brief' AND sent_at >= ?",
            week,
        ),  # fmt: skip
        "briefs_7d": by_kind.get("brief", 0),
        "queued": count("SELECT count(*) FROM notifications_sent WHERE status = 'queued'"),
        "stuck_sending": count("SELECT count(*) FROM notifications_sent WHERE status = 'sending'"),
        "by_kind_7d": {k: v for k, v in by_kind.items() if k != "brief"},
        "last_sent_at": last,
    }


def notification_lines(stats: dict) -> list[str]:
    if not stats:
        return ["  none yet (jobpilot serve sends them)"]
    kinds = ", ".join(f"{k} {v}" for k, v in stats["by_kind_7d"].items()) or "none"
    lines = [
        f"  alerts sent: {stats['sent_24h']} in 24h, {stats['sent_7d']} in 7 days ({kinds})",
        f"  morning briefs (7 days): {stats['briefs_7d']}; held for the brief: "
        f"{stats['queued']}; last sent {stats['last_sent_at'] or '-'}",
    ]
    if stats["stuck_sending"]:
        lines.append(f"  {stats['stuck_sending']} alert(s) stuck in 'sending' (a crash while "
                     "texting; never resent)")  # fmt: skip
    return lines
