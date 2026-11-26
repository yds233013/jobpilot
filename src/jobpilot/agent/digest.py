"""The daily digest: markdown + a small static HTML page in ``~/.jobpilot/digests/``.

Everything that came from email is untrusted text: markdown control characters are
neutralized and the HTML is fully escaped (no links except the Gmail ones we build).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from jobpilot.agent.store import Store, now_s
from jobpilot.config import ensure_private_dir, write_private_file
from jobpilot.tracker.repo import Tracker

GMAIL_BASE = "https://mail.google.com/mail/"


def gmail_link(cfg, thread_id: str | None = None) -> str:
    """Opens the right account even when several are signed in (authuser)."""
    base = GMAIL_BASE + (f"?authuser={quote(cfg.user_email)}" if cfg.user_email else "u/0/")
    return base + (f"#all/{quote(thread_id)}" if thread_id else "#drafts")


NEEDS_ATTENTION = ("refused", "step_limit", "max_tokens", "no_finish", "failed")


def _md(text) -> str:
    """One-line, markdown-inert version of untrusted text."""
    s = " ".join(str(text or "").split())
    return re.sub(r"([\\`*_{}\[\]<>()#+!|~])", r"\\\1", s)[:300]


@dataclass
class Section:
    title: str
    items: list[tuple[str, str | None]]  # (plain text, optional link)
    empty: str = "Nothing."


@dataclass
class Digest:
    title: str
    sections: list[Section]

    def markdown(self) -> str:
        out = [f"# {self.title}", ""]
        for s in self.sections:
            out += [f"## {s.title}", ""]
            if not s.items:
                out += [f"_{s.empty}_", ""]
                continue
            for text, link in s.items:
                out.append(f"- {_md(text)}" + (f" ([open in Gmail]({link}))" if link else ""))
            out.append("")
        return "\n".join(out)

    def html(self) -> str:
        e = html.escape
        body = [f"<h1>{e(self.title)}</h1>"]
        for s in self.sections:
            body.append(f"<h2>{e(s.title)}</h2>")
            if not s.items:
                body.append(f"<p class=empty>{e(s.empty)}</p>")
                continue
            body.append("<ul>")
            for text, link in s.items:
                a = (f' <a href="{e(link)}" rel="noreferrer noopener">open in Gmail</a>'
                     if link else "")  # fmt: skip
                body.append(f"<li>{e(' '.join(str(text).split()))}{a}</li>")
            body.append("</ul>")
        return (
            "<!doctype html><html lang=en><head><meta charset=utf-8>"
            '<meta name=viewport content="width=device-width, initial-scale=1">'
            "<meta http-equiv=Content-Security-Policy content=\"default-src 'none'; "
            "style-src 'unsafe-inline'\">"
            f"<title>{e(self.title)}</title><style>"
            ":root{color-scheme:light dark}body{font:15px/1.5 system-ui,sans-serif;"
            "max-width:760px;margin:2rem auto;padding:0 16px}h2{margin-top:1.6rem;"
            "font-size:1.1rem}.empty{opacity:.6}li{margin:.3rem 0}</style></head><body>"
            + "".join(body)
            + "</body></html>"
        )


def build_digest(
    tracker: Tracker,
    store: Store,
    cfg,
    *,
    now: datetime,
    run_id: str | None = None,
    since: datetime | None = None,
    follow_ups: list | None = None,
) -> Digest:
    tz = cfg.tz
    since = since or now - timedelta(days=1)
    fmt = lambda d: d.astimezone(tz).strftime("%a %b %d %H:%M")  # noqa: E731
    conn = tracker.conn

    def app_name(app_id) -> str:
        try:
            a = tracker.get(app_id)
        except KeyError:
            return f"application {app_id}"
        return f"{a.company} / {a.role}"

    run_triage_ids = (
        [
            r["id"]
            for r in conn.execute("SELECT id FROM triage_results WHERE run_id = ?", (run_id,))
        ]  # fmt: skip
        if run_id
        else []
    )
    marks = ", ".join("?" * len(run_triage_ids)) or "NULL"
    events = conn.execute(
        f"""SELECT * FROM application_events WHERE occurred_at >= ? OR triage_id IN ({marks})
            ORDER BY occurred_at""",
        (now_s(since), *run_triage_ids),
    ).fetchall()
    from jobpilot.tracker.events import describe_event, task_index

    tasks = task_index(conn)
    event_items = [
        (f"{app_name(e['application_id'])}: {describe_event(e['event_type'], tasks=tasks)}"
         + (f" - {e['summary']}" if e["summary"] else "")
         + f" ({fmt(datetime.fromisoformat(e['occurred_at']))})",
         gmail_link(cfg, e["thread_id"]) if e["thread_id"] else None)
        for e in events
    ]  # fmt: skip

    suggestion_items = []
    for s in store.suggestions("pending"):
        target = (
            app_name(s.application_id)
            if s.application_id
            else (f"new: {s.proposed.get('company') or '?'} / {s.proposed.get('role') or '?'}")
        )
        t = store.triage_by_id(s.triage_id) if s.triage_id else None
        link = gmail_link(cfg, t.thread_id) if t and t.thread_id else None
        suggestion_items.append(
            (f"#{s.id} {s.kind} {target} ({s.proposed.get('label')}): {s.reason}. "
             f"Accept: jobpilot suggestions --accept {s.id}", link)
        )  # fmt: skip

    task_rows = conn.execute(
        """SELECT * FROM agent_tasks WHERE (run_id = ? OR updated_at >= ?) ORDER BY id""",
        (run_id, now_s(since)),
    ).fetchall()
    drafts = [
        (f"{app_name(t['application_id'])}: {t['kind'].replace('_', ' ')} draft ready - "
         f"{t['outcome'] or ''}",
         gmail_link(cfg, t["thread_id"]))
        for t in task_rows if t["draft_id"]
    ]  # fmt: skip
    attention = [
        (f"{app_name(t['application_id'])}: agent {t['state']} - {t['outcome'] or ''}", None)
        for t in task_rows if t["state"] in NEEDS_ATTENTION
    ]  # fmt: skip
    for t in store.triage_needing_eyes(run_id, since):
        who = t.company or t.sender_class or "unknown sender"
        link = gmail_link(cfg, t.thread_id) if t.thread_id else None
        if t.status in ("refused", "invalid"):
            attention.append((f"Could not classify a message ({t.status}) from {who}; "
                              "read it yourself", link))  # fmt: skip
        elif t.action_state == "failed":
            attention.append((f"Gave up preparing a reply for {app_name(t.application_id)} "
                              "after 3 attempts; reply yourself", link))  # fmt: skip
    if run_id:
        for t in store.triage_for_run(run_id):
            if t.status == "unverified_evidence":
                attention.append(
                    (
                        f"Triage of a message from {t.company or 'unknown'} quoted "
                        "text not found in the email; check the suggestion",
                        None,
                    )
                )
    dead = len(tracker.dead_letters())
    if dead:
        attention.append((f"{dead} message(s) failed 5 times: jobpilot tracker pending --dead",
                          None))  # fmt: skip

    upcoming, unconfirmed = [], []
    for t in store.upcoming(now):
        when = t.interview_at or t.deadline
        what = "Interview" if t.interview_at else "Deadline"
        name = app_name(t.application_id) if t.application_id else (t.company or "?")
        (upcoming if t.decision == "applied" else unconfirmed).append(
            (
                f"{what} {fmt(datetime.fromisoformat(when))}: {name}",
                gmail_link(cfg, t.thread_id) if t.thread_id else None,
            )
        )
    horizon = now + timedelta(days=14)
    for a in tracker.list_applications(active_only=True):
        if a.next_action and a.next_action_due and now <= a.next_action_due <= horizon:
            upcoming.append((f"{a.next_action} by {fmt(a.next_action_due)}: {a.company} / "
                             f"{a.role}", None))  # fmt: skip

    if follow_ups is None:
        due = tracker.due_follow_ups(now, cfg.follow_up_after_days)
        follow_items = [(f"{a.company} / {a.role} ({a.status}), last contact "
                         f"{fmt(a.last_contact_at) if a.last_contact_at else 'unknown'}", None)
                        for a in due]  # fmt: skip
    else:
        follow_items = [(f"{c.application.company} / {c.application.role}: no reply since "
                         f"{fmt(c.last.date)}", gmail_link(cfg, c.thread.id))
                        for c in follow_ups]  # fmt: skip

    from jobpilot.agent.pipeline import unconfirmed_applications

    to_confirm = [
        (f"#{a.id} {a.company} / {a.role} ({a.status}), created automatically. Confirm: "
         f"jobpilot apps --confirm {a.id}", None)
        for a in unconfirmed_applications(tracker)
    ]  # fmt: skip
    questions = []
    for q in store.questions("open"):
        choices = f" (options: {' / '.join(q.options)})" if q.options else ""
        name = app_name(q.application_id) if q.application_id else "?"
        questions.append(
            (f"#{q.id} {name}: {q.question}{choices}. Answer: jobpilot answer {q.id} "
             '"<your answer>"', gmail_link(cfg, q.thread_id) if q.thread_id else None)
        )  # fmt: skip
    bounced = [
        (f"Bounced: your email to {t.contact_email or 'someone'} didn't arrive (check the "
         "address)" + (f" - {app_name(t.application_id)}" if t.application_id else ""),
         gmail_link(cfg, t.thread_id) if t.thread_id else None)
        for t in store.bounces(run_id, since)
    ]  # fmt: skip
    past = []
    for t in store.recently_past(now):
        when = t.interview_at if t.interview_at and t.interview_at < now_s(now) else t.deadline
        what = "Interview" if when == t.interview_at else "Deadline"
        name = app_name(t.application_id) if t.application_id else (t.company or "?")
        past.append((f"past: {what} {fmt(datetime.fromisoformat(when))}: {name}", None))
    quiet = [
        (f"{app_name(e['application_id'])}: marked ghosted - {e['summary'] or ''}",
         gmail_link(cfg, e["thread_id"]) if e["thread_id"] else None)
        for e in conn.execute(
            """SELECT * FROM application_events WHERE event_type = 'status:ghosted'
               AND occurred_at >= ? ORDER BY occurred_at""", (now_s(since),))
    ]  # fmt: skip
    cost = store.run_cost(run_id) if run_id else 0.0
    title = f"JobPilot digest {now.astimezone(tz):%a %b %d, %Y}"
    run_items = [(f"Run {run_id}: LLM cost ${cost:.4f}", None)] if run_id else []
    # Phase 5A hook: a short "Health" section, only when monitor findings are open.
    from jobpilot.monitor.report import health_lines

    health = [Section("Health", [(line, None) for line in health_lines(conn)])]
    health = health if health[0].items else []
    return Digest(title, [
        Section("New events", event_items, "No new events."),
        Section("New applications to confirm", to_confirm, "None."),
        Section("Suggestions needing confirmation", suggestion_items, "No pending suggestions."),
        Section("Questions for you (a reply is waiting on your answer)", questions,
                "No questions."),
        Section("Drafts created (review and deliver them yourself)", drafts, "No new drafts."),
        Section("Upcoming interviews and deadlines", upcoming, "Nothing scheduled."),
        Section("Unconfirmed interviews and deadlines (from suggestions, not yet accepted)",
                unconfirmed, "None."),
        Section("Recently past (last 7 days)", past, "None."),
        Section("Follow-ups due", follow_items, "No follow-ups due."),
        Section("Went quiet", quiet, "Nothing went quiet."),
        Section("Bounced", bounced, "No bounces."),
        Section("Needs your eyes", attention, "Nothing."),
        *health,
        Section("Run", run_items, "No run."),
    ])  # fmt: skip


def write_digest(digest: Digest, cfg, *, now: datetime, run_id: str | None) -> tuple[Path, Path]:
    folder = ensure_private_dir(cfg.digests_path, dedicated=True)
    stem = f"{now.astimezone(cfg.tz):%Y-%m-%d}-{run_id or 'manual'}"
    md, page = folder / f"{stem}.md", folder / f"{stem}.html"
    write_private_file(md, digest.markdown())
    write_private_file(page, digest.html())
    return md, page
