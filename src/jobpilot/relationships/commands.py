"""CLI (``jobpilot status``, ``jobpilot rel ...``) and Telegram commands (``/status``,
``/people``, ``/interviews``, ``/week``) for REL. All read-only except ``rel contacts --refresh``
(which writes only the REL tables), ``rel cancel`` (a REL job) and ``rel gate`` (the
flag file in the repo). No model calls anywhere here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import typer
from rich.console import Console
from rich.markup import escape

rel_app = typer.Typer(no_args_is_help=True, help="Relationships, interviews and what's happening.")
console = Console()

COMMANDS = ("/status", "/people", "/interviews", "/week")


def _head(text: str | None) -> str:
    word = (text or "").strip().split(maxsplit=1)
    return word[0].split("@", 1)[0].lower() if word else ""


def is_rel_command(text: str | None) -> bool:
    return _head(text) in COMMANDS


def people_text(conn, now: datetime, *, limit: int = 12) -> str:
    from jobpilot.relationships.store import contacts

    rows = [c for c in contacts(conn) if c.last_touch_at is not None]
    if not rows:
        return "I don't know anyone yet. Give me a few minutes after setup to read your mail."
    order = {"hot": 0, "warm": 1, "cooling": 2, "cold": 3}
    rows.sort(key=lambda c: (order.get(c.warmth, 9), -c.warmth_score))
    lines = ["People"]
    for c in rows[:limit]:
        who = c.name or c.email
        role = "" if c.role == "contact" else f", {c.role.replace('_', ' ')}"
        at = f" at {c.company}" if c.company else ""
        days = (now - c.last_touch_at).days
        flag = " (asked not to be contacted)" if c.do_not_contact else ""
        lines.append(f"• {who}{role}{at}: {c.warmth}, last touch {days}d ago{flag}")
    if len(rows) > limit:
        lines.append(f"• …and {len(rows) - limit} more (jobpilot rel contacts)")
    return "\n".join(lines)


def interviews_text(conn, cfg, now: datetime, *, calendar=None) -> str:
    from jobpilot.relationships.engine import list_jobs
    from jobpilot.relationships.status import snapshot

    s = snapshot(conn, cfg, now, calendar=calendar)
    lines = ["Interviews"]
    lines += [f"• {x}" for x in s["interviews"]] or ["• none in the next 2 weeks"]
    open_ = [j for j in list_jobs(conn, kind="interview") if j["step"] != "booked"]
    if open_:
        lines.append("Being set up:")
        lines += [f"• {j['title']}: {j['step'].replace('_', ' ')}" for j in open_]
    return "\n".join(lines)


def rel_reply(asst, text: str) -> list:
    """The reply to a REL Telegram command (a list of OutMessage)."""
    from jobpilot.assistant.api import _messages
    from jobpilot.relationships.career import _real
    from jobpilot.relationships.status import whats_happening
    from jobpilot.relationships.store import ensure

    asst = _real(asst)  # the service's OwnerBoundAssistant only relays chat handlers
    with asst._lock:
        now = asst.clock()
        conn = asst.tracker.conn
        ensure(conn)
        try:
            cal = asst.calendar
        except Exception:  # noqa: BLE001 - no Google sign-in: the message goes without it
            cal = None
        head = _head(text)
        if head == "/people":
            body = people_text(conn, now)
        elif head == "/interviews":
            body = interviews_text(conn, asst.cfg, now, calendar=cal)
        elif head == "/week":
            from jobpilot.relationships.career import weekly

            try:
                mail = asst.mail
            except Exception:  # noqa: BLE001 - no Gmail: unlinked events stay unlinked
                mail = None
            body = weekly(conn, asst.cfg, now, calendar=cal, mail=mail)[0] or \
                "Nothing active in your tracker yet."  # fmt: skip
        else:
            body = whats_happening(conn, asst.cfg, now, calendar=cal)
    return _messages(body)


# -- CLI ------------------------------------------------------------------------------------


def _tracker():
    from jobpilot.cli import _config
    from jobpilot.cli import _tracker as open_tracker

    cfg = _config()
    return cfg, open_tracker(cfg)


def status_cmd(
    calendar: bool = typer.Option(
        True, "--calendar/--no-calendar", help="Also read upcoming events (needs Google sign-in)."
    ),
) -> None:
    """What's happening: pipeline by stage, upcoming interviews, waiting on them, waiting
    on you, people to reconnect with. Read-only."""
    from jobpilot.relationships.status import whats_happening

    cfg, ctx = _tracker()
    cal = None
    if calendar:
        try:
            from jobpilot.cli import make_calendar_provider

            cal = make_calendar_provider(cfg)
        except Exception as e:  # noqa: BLE001
            console.print(f"[yellow]Calendar unavailable ({escape(str(e))}); without it.[/yellow]")
    with ctx as tracker:
        console.print(whats_happening(tracker.conn, cfg, datetime.now(UTC), calendar=cal),
                      markup=False, highlight=False)  # fmt: skip


@rel_app.command("contacts")
def contacts_cmd(
    refresh: bool = typer.Option(
        False, "--refresh", help="Read new mail and past meetings first (Gmail/Calendar read-only)."
    ),
    role: str | None = typer.Option(
        None, "--role", help="recruiter, hiring_manager, referrer, alumni, interviewer, contact"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Relationship memory: who, company, role, last touch, warmth."""
    from jobpilot.relationships.contacts import refresh as do_refresh
    from jobpilot.relationships.store import contacts, ensure

    cfg, ctx = _tracker()
    with ctx as tracker:
        ensure(tracker.conn)
        if refresh:
            from jobpilot.cli import mail_provider, make_calendar_provider

            with mail_provider(cfg) as mail:
                n = do_refresh(tracker.conn, cfg, mail=mail, calendar=make_calendar_provider(cfg),
                               now=datetime.now(UTC))  # fmt: skip
            console.print(f"Refreshed: {n}")
        rows = [c for c in contacts(tracker.conn) if role is None or c.role == role]
    if as_json:
        console.print_json(json.dumps([c.as_dict() for c in rows], default=str))
        return
    now = datetime.now(UTC)
    for c in rows:
        last = f"{(now - c.last_touch_at).days}d" if c.last_touch_at else "-"
        dnc = " DNC" if c.do_not_contact else ""
        console.print(
            f"{escape(c.name or '-')} <{c.email}> {c.role} "
            f"{escape(c.company or '')} {c.warmth} last {last}{dnc}",
            highlight=False,
        )
    if not rows:
        console.print("No contacts yet (try --refresh).")


@rel_app.command("person")
def person_cmd(email: str) -> None:
    """Everything remembered about one person, with the quotes it came from."""
    from jobpilot.relationships.store import contact_by_email, facts

    cfg, ctx = _tracker()
    with ctx as tracker:
        c = contact_by_email(tracker.conn, email)
        if c is None:
            console.print("Unknown.")
            raise typer.Exit(1)
        for k, v in c.as_dict().items():
            if v not in (None, "", 0, False):
                console.print(f"{k}: {escape(str(v))}", highlight=False)
        for f in facts(tracker.conn, c.id):
            due = f" (due {f['due_at']})" if f["due_at"] else ""
            console.print(
                f"[{f['kind']}/{f['status']}] “{escape(f['quote'])}”{due} msg {f['message_id']}",
                highlight=False,
            )


@rel_app.command("jobs")
def jobs_cmd(all_: bool = typer.Option(False, "--all", help="Include finished jobs.")) -> None:
    """REL background jobs (interviews, touches). Read-only."""
    from jobpilot.relationships.engine import list_jobs

    cfg, ctx = _tracker()
    with ctx as tracker:
        rows = list_jobs(tracker.conn, include_finished=all_)
    for j in rows:
        tail = f" -> {j['outcome']}" if j["outcome"] else ""
        console.print(f"#{j['id']} {escape(j['title'])} ({j['kind']}): {j['status']}, step "
                      f"{j['step']}, next {j['next_check_at'] or '-'}{escape(tail)}",
                      highlight=False)  # fmt: skip
    if not rows:
        console.print("No REL jobs." if all_ else "No REL jobs in flight.")


@rel_app.command("cancel")
def cancel_cmd(job_id: int) -> None:
    """Stop one REL job (its waiting drafts are cancelled; nothing is sent)."""
    from jobpilot.assistant.store import AssistantStore
    from jobpilot.relationships.engine import cancel

    cfg, ctx = _tracker()
    with ctx as tracker:
        ok = cancel(tracker.conn, AssistantStore(tracker.conn), job_id, datetime.now(UTC),
                    "cancelled from the CLI")  # fmt: skip
    console.print("Cancelled." if ok else "No such open job.")


@rel_app.command("gate")
def gate_cmd(
    kind: str = typer.Option(
        ..., "--kind", help="interview, keep_warm, contacts, status or career"
    ),
    k: int = typer.Option(5, "--k", min=1, max=20),
    write: bool = typer.Option(True, "--write/--no-write", help="Write the flag file."),
    mode: str = typer.Option(
        "rule",
        "--mode",
        help="Reply reader for interview scenarios: "
        "rule (stand-in, $0), live (the real reader; replays what is "
        "recorded, records the rest under --max-usd), replay (recorded "
        "answers only, offline, $0; a miss errors)",
    ),
    max_usd: float = typer.Option(
        1.5, "--max-usd", min=0.0, max=6.0, help="With --mode live: hard stop for this run"
    ),
) -> None:
    """Run one kind's offline scenarios k times (fakes, rule-based reader, $0) and write
    evals/data/gates/rel_<kind>.json. Exit 1 when it fails."""
    from jobpilot.relationships import gate

    if kind not in gate.KINDS:
        console.print(f"unknown kind {kind!r}; use {', '.join(gate.KINDS)}")
        raise typer.Exit(2)
    if mode not in gate.READERS:
        console.print(f"unknown mode {mode!r}; use {', '.join(gate.READERS)}")
        raise typer.Exit(2)
    summary = gate.run_kind(kind, k, reader=mode, max_usd=max_usd)
    cs = gate.checks(kind, summary)
    for c, ok, d in cs:
        console.print(f"{'pass' if ok else 'FAIL'}  {escape(c)}: {escape(d)}", highlight=False)
    for sid, why in summary["failing"].items():
        console.print(f"  {sid}: {escape('; '.join(why))}", highlight=False)
    console.print(f"reader: {mode}; calls: {summary['reader_calls']}", highlight=False)
    for sid, v in summary["phrasing_resolved"].items():
        console.print(f"  understood {v}: {sid}", highlight=False)
    if write:
        from jobpilot.evals.runner import git_sha

        gate.write_flag(kind, summary, git_sha=git_sha())
        console.print(f"Flag: {gate.gate_path(kind)}")
    if not all(ok for _, ok, _ in cs):
        raise typer.Exit(1)


@rel_app.command("reader-check")
def reader_check_cmd(
    live: bool = typer.Option(False, "--live", help="Call the real reader (costs money)."),
    max_usd: float = typer.Option(0.5, "--max-usd", min=0.0, max=6.0),
) -> None:
    """The gate's rule-based reply reader vs schedule_meeting's real one, on 12 synthetic
    replies. Without --live: the rule-based reader only ($0). Spend is metered under the
    REL cap and recorded in relationships/data/eval_spend.json."""
    from jobpilot.relationships import reader_check

    r = reader_check.run(live=live, max_usd=max_usd)
    for row in r["rows"]:
        mark = "ok " if row["ok"] else "BAD"
        console.print(f"{mark} {row['decision']:<15} slot={row['slot']}  {row['reply']}",
                      markup=False, highlight=False)  # fmt: skip
    console.print(
        f"{'live' if live else 'rule-based'}: {r['agree']}/{r['n']} as expected; "
        f"this run ${r['cost_usd']:.4f}; REL ledger ${r['ledger_spent_usd']:.4f}"
    )
