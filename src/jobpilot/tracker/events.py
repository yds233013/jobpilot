"""Plain-English text for application events and suggested changes.

Event types are internal keys (``status:interviewing``, ``email:interview_invite``,
``agent_note:follow_up:12:<message id>:1``, ``seed:sent`` ...). Front ends (digest,
dashboard, CLI) show :func:`describe_event` instead, e.g. "Interview invite",
"Follow-up drafted", "Seeded from your sent mail". Every type the code records has an
entry; anything else falls back to its words without ids.
"""

from __future__ import annotations

import re
import sqlite3

STATUS_TEXT = {
    "interested": "Marked as interested",
    "applied": "Applied",
    "assessment": "Moved to assessment",
    "interviewing": "Moved to interviewing",
    "offer": "Offer received",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
    "ghosted": "Went quiet",
}
EMAIL_TEXT = {  # email:<triage label>
    "application_received": "Application confirmation",
    "rejection": "Rejection email",
    "interview_invite": "Interview invite",
    "interview_scheduled": "Interview confirmed",
    "interview_rescheduled": "Interview rescheduled",
    "assessment": "Assessment received",
    "offer": "Offer email",
    "recruiter_outreach": "Recruiter reached out",
    "networking_reply": "Networking reply",
    "application_followup_from_company": "Note from the company",
    "job_alert": "Job alert",
    "delivery_failure": "Email bounced",
    "not_job_related": "Other email",
    "merged": "Another email about it",
}
OTHER_TEXT = {
    "auto_created": "Added automatically from email",
    "confirmed": "Confirmed by you",
    "reopened": "Reopened",
    "seed:sent": "Seeded from your sent mail",
}
TASK_TEXT = {  # agent task kind -> what its draft is
    "follow_up": "Follow-up",
    "reply_schedule": "Reply with times",
    "reply_general": "Reply",
    "reply_via_link": "Reply",
}
_ID_LIKE = re.compile(r"^(?:\d+|[0-9a-f]{8,}|[A-Za-z]*\d[\w-]*)$")


def task_kind_of_key(task_key: str) -> str | None:
    """``follow_up:12:<msg>`` -> follow_up; ``triage:<id>`` -> None (a reply, kind unknown)."""
    head = task_key.split(":", 1)[0]
    return head if head in TASK_TEXT else None


def _agent_note(rest: str, tasks: dict[str, tuple[str, bool]] | None) -> str:
    task_key = rest.rsplit(":", 1)[0] if re.search(r":\d+$", rest) else rest
    kind, drafted = (tasks or {}).get(task_key, (task_kind_of_key(task_key), None))
    what = TASK_TEXT.get(kind or "", "Reply")
    if drafted:
        return f"{what} drafted"
    if drafted is False:
        return f"Agent note ({what.lower()})"
    return f"{what} note" if kind else "Agent note"


def _fallback(event_type: str) -> str:
    words = [p for p in event_type.split(":") if p and not _ID_LIKE.match(p)]
    text = " ".join(w.replace("_", " ") for w in words).strip()
    return (text[:1].upper() + text[1:]) if text else "Update"


def describe_event(
    event_type: str | None, *, tasks: dict[str, tuple[str, bool]] | None = None
) -> str:
    """Plain English for one event type. ``tasks``: task_key -> (kind, has a draft),
    so an agent note can say "Follow-up drafted" (see :func:`task_index`)."""
    if not event_type:
        return "No events"
    if event_type in OTHER_TEXT:
        return OTHER_TEXT[event_type]
    prefix, _, rest = event_type.partition(":")
    if prefix == "status" and rest in STATUS_TEXT:
        return STATUS_TEXT[rest]
    if prefix == "email":
        return EMAIL_TEXT.get(rest) or f"Email: {rest.replace('_', ' ')}"
    if prefix == "domain" and rest:
        return f"Company domain confirmed ({rest})"
    if prefix in ("agent_note", "agent note") and rest:
        return _agent_note(rest, tasks)
    return _fallback(event_type)


def task_index(conn: sqlite3.Connection) -> dict[str, tuple[str, bool]]:
    """task_key -> (kind, whether it created a draft), for :func:`describe_event`."""
    try:
        rows = conn.execute("SELECT task_key, kind, draft_id FROM agent_tasks").fetchall()
    except sqlite3.OperationalError:  # no agent tables yet
        return {}
    return {r[0]: (r[1], bool(r[2])) for r in rows}


def describe_ops(ops: list[dict]) -> str:
    """A suggestion's proposed changes, in words ("Moved to interviewing; Interview invite")."""
    out = []
    for o in ops:
        kind = o.get("kind")
        if kind == "create":
            status = STATUS_TEXT.get(o.get("status") or "", o.get("status") or "")
            out.append(f"New application ({status.lower() or 'tracked'})")
        elif kind == "transition":
            out.append(STATUS_TEXT.get(o.get("status") or "", f"Status: {o.get('status')}"))
        elif kind == "reopen":
            out.append(f"Reopen as {o.get('status')}")
        elif kind == "event":
            out.append(describe_event(o.get("event_type")))
        elif kind == "set_domain":
            out.append(f"Record domain {o.get('company_domain')}")
        elif kind == "next_action":
            out.append(f"Next: {o.get('next_action')}")
        elif kind:
            out.append(_fallback(str(kind)))
    return "; ".join(out)
