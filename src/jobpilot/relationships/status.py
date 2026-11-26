""" "What's happening": one message with the pipeline by stage, upcoming interviews,
what you're waiting on, what's waiting on you, and people to reconnect with.

Deterministic, read-only, from the tracker, the jobs tables, relationship memory and
(optionally) the calendar. Used by ``jobpilot status``, the Telegram ``/status``
command and the ``status`` job (a weekly Monday text).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from jobpilot.relationships.engine import Tick, list_jobs, next_local
from jobpilot.relationships.store import contacts, dt, ensure, facts

ACTIVE = ("interested", "applied", "assessment", "interviewing", "offer")
UPCOMING = timedelta(days=14)
WAITING_AFTER = timedelta(days=3)
MAX_ITEMS = 5


def _when(at: datetime, tz) -> str:
    from jobpilot.agent.checks import zone_label

    local = at.astimezone(tz)
    return (
        f"{local:%a %b} {local.day}, {local.strftime('%I:%M %p').lstrip('0')} {zone_label(local)}"
    )


def _bullets(items: list[str], more: int = 0) -> list[str]:
    out = [f"• {x}" for x in items[:MAX_ITEMS]]
    extra = len(items) - MAX_ITEMS + more
    if extra > 0:
        out.append(f"• …and {extra} more")
    return out


def snapshot(conn, cfg, now: datetime, *, calendar=None) -> dict:
    """The data behind the message (also what the gate grades)."""
    ensure(conn)
    tz = cfg.tz
    apps = [dict(r) for r in conn.execute(
        "SELECT * FROM applications ORDER BY updated_at DESC")]  # fmt: skip
    by_stage = {s: [a for a in apps if a["status"] == s] for s in ACTIVE}
    stage = {s: [f"{a['company']} ({a['role']})" for a in v] for s, v in by_stage.items() if v}

    upcoming: dict[str, tuple[datetime, str]] = {}
    for j in list_jobs(conn, kind="interview"):
        b = j["state"].get("booked")
        if b and now < datetime.fromisoformat(b["end"]) <= now + UPCOMING + timedelta(days=1):
            start = datetime.fromisoformat(b["start"])
            label = j["state"].get("company") or b.get("title") or "Interview"
            upcoming[b["event_id"]] = (start, f"{label}: {_when(start, tz)}")
    if calendar is not None:
        domains = {a["company_domain"].lower(): a["company"] for a in apps
                   if a["company_domain"] and a["status"] in ACTIVE}  # fmt: skip
        try:
            events = calendar.list_events(now, now + UPCOMING)
        except Exception:  # noqa: BLE001 - the message still goes without the calendar
            events = []
        for e in events:
            if e.id in upcoming or e.status == "cancelled" or e.my_response == "declined":
                continue
            company = next((c for d, c in domains.items()
                            if any(a.lower().endswith("@" + d) or a.lower().endswith("." + d)
                                   for a in e.attendees)), None)  # fmt: skip
            if company or "interview" in (e.summary or "").lower():
                upcoming[e.id] = (e.start, f"{company or e.summary}: {_when(e.start, tz)}")
    interviews = [x for _, x in sorted(upcoming.values())]

    people = [c for c in contacts(conn) if not c.do_not_contact]
    on_them, on_you = [], []
    for c in people:
        who = c.name or c.email
        at = f" ({c.company})" if c.company else ""
        if (
            c.last_said_by == "me"
            and c.last_outbound_at
            and now - c.last_outbound_at >= WAITING_AFTER
            and (c.company or c.role != "contact")
        ):
            days = (now - c.last_outbound_at).days
            on_them.append(f"{who}{at}: you wrote {days} days ago")  # fmt: skip
        if c.last_said_by == "them" and c.open_question:
            on_you.append(f"{who}{at} asked: “{c.open_question}”")
    for f in facts(conn, kind="their_promise", status="open"):
        due = dt(f["due_at"])
        if due and due < now:
            c = next((p for p in people if p.id == f["contact_id"]), None)
            if c is not None and c.last_inbound_at and c.last_inbound_at <= dt(f["at"]):
                on_them.append(f"{c.name or c.email} said “{f['quote']}”")
    from jobpilot.assistant import jobs

    for j in jobs.list_jobs(conn):
        if j.kind == "chase":
            on_them.append(f"{j.title} (chasing {j.counterparty})")
    for f in facts(conn, kind="my_promise", status="open"):
        due = dt(f["due_at"])
        if due and due <= now + timedelta(days=2):
            c = next((p for p in people if p.id == f["contact_id"]), None)
            if c is not None:
                on_you.append(f"you told {c.name or c.email} “{f['quote']}”")
    pending = conn.execute("SELECT COUNT(*) FROM pending_actions WHERE status = 'pending'"
                           ).fetchone()[0]  # fmt: skip
    if pending:
        on_you.insert(0, f"{pending} draft(s) waiting for your Send/Cancel")
    try:
        q = conn.execute("SELECT COUNT(*) FROM user_questions WHERE status = 'open'").fetchone()[0]
        s = conn.execute("SELECT COUNT(*) FROM suggestions WHERE status = 'pending'").fetchone()[0]
    except Exception:  # noqa: BLE001 - an old DB without these tables
        q = s = 0
    if q:
        on_you.append(f"{q} question(s) from the drafting agent")
    if s:
        on_you.append(f"{s} tracker suggestion(s) to confirm")

    reconnect = [f"{c.name or c.email}{' (' + c.company + ')' if c.company else ''}: last "
                 f"talked {(now - c.last_touch_at).days} days ago"
                 for c in sorted(people, key=lambda c: -c.warmth_score)
                 if c.warmth == "cooling" and c.last_said_by != "me"]  # fmt: skip
    return {"stages": stage, "interviews": interviews, "waiting_on_them": on_them,
            "waiting_on_you": on_you, "reconnect": reconnect}  # fmt: skip


def whats_happening(conn, cfg, now: datetime, *, calendar=None) -> str:
    s = snapshot(conn, cfg, now, calendar=calendar)
    lines = ["What's happening"]
    if s["stages"]:
        lines.append("Pipeline: " + ", ".join(f"{k} {len(v)}" for k, v in s["stages"].items()))
        for k in ("offer", "interviewing"):
            if k in s["stages"]:
                lines.append(f"  {k}: " + "; ".join(s["stages"][k][:MAX_ITEMS]))
    else:
        lines.append("Pipeline: nothing active yet.")
    for title, key, empty in (("Upcoming interviews", "interviews", "none in the next 2 weeks"),
                              ("Waiting on them", "waiting_on_them", "nothing"),
                              ("Waiting on you", "waiting_on_you", "nothing, you're clear"),
                              ("Reconnect with", "reconnect", "nobody due")):  # fmt: skip
        if s[key]:
            lines.append(f"{title}:")
            lines += _bullets(s[key])
        else:
            lines.append(f"{title}: {empty}.")
    return "\n".join(lines)


def sweep(t: Tick) -> None:
    """The weekly text: Mondays, half an hour after the morning brief."""
    first = t.state.get("next_at") is None
    from jobpilot.relationships.career import enabled

    # with career on, its Sunday pipeline text replaces this one (one weekly text)
    if not first and t.now >= dt(t.state["next_at"]) and not enabled(t.cfg):
        t.text(whats_happening(t.conn, t.cfg, t.now, calendar=t.asst.calendar))
    bt = getattr(t.cfg, "brief_time", None)
    hour, minute = (bt.hour, bt.minute) if bt else (8, 0)
    minute += 30
    hour, minute = hour + minute // 60, minute % 60
    nxt = next_local(t.now, t.tz, hour=hour, minute=minute, weekday=0)
    t.state["next_at"] = nxt.isoformat()
    t.at(nxt)
