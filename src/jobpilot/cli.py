"""Command-line interface: ``jobpilot auth | doctor | mail | cal | tracker | run | seed |
digest | suggestions | trace | apps``."""

from __future__ import annotations

import json
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from jobpilot import google_auth
from jobpilot.calendar.slots import find_free_slots
from jobpilot.config import Config, load_config
from jobpilot.errors import JobPilotError
from jobpilot.retry import map_error
from jobpilot.tracker.repo import Status, Tracker

app = typer.Typer(no_args_is_help=True, help="JobPilot: your job-search chief of staff.")
mail_app = typer.Typer(no_args_is_help=True, help="Read Gmail.")
cal_app = typer.Typer(no_args_is_help=True, help="Read Google Calendar.")
tracker_app = typer.Typer(no_args_is_help=True, help="Application tracker.")
app.add_typer(mail_app, name="mail")
app.add_typer(cal_app, name="cal")
app.add_typer(tracker_app, name="tracker")

console = Console()


def _now() -> datetime:
    """Current time; a separate function so tests can freeze the clock."""
    return datetime.now(UTC)


def _fail(message: str) -> None:
    # Error text can contain mail/DB/path data: never let it be parsed as Rich markup.
    console.print(f"[red]Error:[/red] {escape(message)}")
    raise typer.Exit(1)


@contextmanager
def _user_errors() -> Iterator[None]:
    """Turn our errors and raw network/OS errors into a one-line message + exit 1."""
    try:
        yield
    except JobPilotError as e:
        _fail(str(e))
    except OSError as e:
        mapped = map_error(e, is_write=False)
        _fail(str(mapped) if mapped is not None else local_error_message(e))


def local_error_message(e: OSError) -> str:
    """'Can't read/write <path>: permission denied' style text for local file errors."""
    what = {
        PermissionError: "permission denied",
        FileNotFoundError: "no such file or directory",
        IsADirectoryError: "is a directory",
        NotADirectoryError: "not a directory",
    }.get(type(e), (e.strerror or str(e)).lower())
    if not e.filename:
        return f"Local OS error: {e}"
    return f"Can't read/write {e.filename}: {what}"


def _config() -> Config:
    with _user_errors():
        return load_config()
    raise AssertionError("unreachable")  # pragma: no cover


# Provider factories are module-level so tests can monkeypatch them with fakes.
def make_mail_provider(cfg: Config):
    from jobpilot.mail.gmail import GmailProvider
    from jobpilot.quota import shared_limiter
    from jobpilot.tracker.cache import SqliteMessageCache

    creds = google_auth.load_credentials(cfg)
    cache = SqliteMessageCache.open(cfg.db_path)  # owns its connection; closed below
    try:
        return GmailProvider.from_credentials(
            creds,
            user_email=cfg.user_email,
            limiter=shared_limiter(cfg.user_email, cfg.gmail_quota_units_per_minute),
            cache=cache,
        )
    except BaseException:
        cache.close()
        raise


@contextmanager
def mail_provider(cfg: Config) -> Iterator:
    """A mail provider whose resources (the cache's DB connection) are always closed."""
    provider = make_mail_provider(cfg)
    try:
        yield provider
    finally:
        close = getattr(provider, "close", None)
        if close is not None:
            close()


def make_calendar_provider(cfg: Config):
    from jobpilot.calendar.gcal import GoogleCalendarProvider

    return GoogleCalendarProvider.from_credentials(google_auth.load_credentials(cfg), tz=cfg.tz)


@app.command()
def auth() -> None:
    """Sign in with Google (opens a browser) and cache the token in ~/.jobpilot."""
    cfg = _config()
    with _user_errors():
        google_auth.run_auth_flow(cfg)
        with mail_provider(cfg) as gmail:
            email = gmail.profile().get("emailAddress", "?")
    console.print(
        f"[green]Signed in as {escape(email)}.[/green] Token saved to {escape(str(cfg.token_path))}"
    )
    if cfg.user_email and email.lower() != cfg.user_email:
        console.print(f"[yellow]Warning:[/yellow] config user_email is {escape(cfg.user_email)}")


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail | skip
    detail: str = ""


_MARK = {
    "ok": "[green]✔[/green]",
    "warn": "[yellow]![/yellow]",
    "fail": "[red]✘[/red]",
    "skip": "[dim]-[/dim]",
}


def run_doctor_checks() -> list[Check]:
    checks: list[Check] = []

    def add(name: str, status: str, detail: str = "") -> bool:
        checks.append(Check(name, status, detail))
        return status in ("ok", "warn")

    try:
        cfg = load_config()
    except JobPilotError as e:
        add("Config", "fail", str(e))
        return checks
    add(
        "Config",
        "ok" if cfg.user_email else "warn",
        str(cfg.config_path) + ("" if cfg.user_email else " (user_email is empty)"),
    )

    mode = stat.S_IMODE(cfg.home.stat().st_mode)
    add("Data dir permissions", "ok" if mode == 0o700 else "fail", f"{cfg.home} {mode:o}")

    try:
        t = Tracker.open(cfg.db_path)
        version = t.conn.execute("SELECT max(version) FROM schema_version").fetchone()[0]
        t.close()
        add("Tracker database", "ok", f"{cfg.db_path} (schema v{version})")
    except Exception as e:  # noqa: BLE001 - doctor reports, never crashes
        add("Tracker database", "fail", str(e))

    creds_ok = False
    if not cfg.credentials_path.exists():
        add("OAuth client (credentials.json)", "fail", google_auth.credentials_help(cfg))
    else:
        try:
            kind = next(iter(json.loads(cfg.credentials_path.read_text())))
            creds_ok = add(
                "OAuth client (credentials.json)",
                "ok" if kind == "installed" else "fail",
                str(cfg.credentials_path)
                if kind == "installed"
                else f"client type is '{kind}'; create a 'Desktop app' client",
            )
        except (ValueError, StopIteration, OSError) as e:
            add("OAuth client (credentials.json)", "fail", f"unreadable: {e}")

    creds = None
    if not creds_ok:
        add("Token", "skip", "needs credentials.json")
    else:
        try:
            creds = google_auth.load_credentials(cfg)
            add("Token", "ok", f"{cfg.token_path} (valid)")
        except JobPilotError as e:
            add("Token", "fail", str(e))

    if creds is None:
        for name in ("Granted scopes", "Gmail read", "Calendar read"):
            add(name, "skip", "needs a valid token")
        return checks

    try:
        granted = google_auth.granted_scopes(creds)
        missing = set(google_auth.SCOPES) - granted
        extra = granted - set(google_auth.SCOPES)
        if missing:
            add("Granted scopes", "fail", "missing: " + ", ".join(sorted(missing))
                + "\nrun `jobpilot auth` again and tick every checkbox on the consent screen")
        else:
            add(
                "Granted scopes",
                "warn" if extra else "ok",
                ("extra: " + ", ".join(sorted(extra))) if extra
                else f"exactly the {len(google_auth.SCOPES)} required",
            )
    except Exception as e:  # noqa: BLE001
        add("Granted scopes", "fail", f"tokeninfo lookup failed: {e}")

    try:
        with mail_provider(cfg) as gmail:
            email = gmail.profile().get("emailAddress", "")
        mismatch = cfg.user_email and email.lower() != cfg.user_email
        add(
            "Gmail read",
            "warn" if mismatch else "ok",
            f"signed in as {email}" + (f" (config says {cfg.user_email})" if mismatch else ""),
        )
    except Exception as e:  # noqa: BLE001
        add("Gmail read", "fail", str(e))

    try:
        now = _now()
        n = len(make_calendar_provider(cfg).list_events(now, now + timedelta(days=1)))
        add("Calendar read", "ok", f"{n} event(s) in the next 24h")
    except Exception as e:  # noqa: BLE001
        add("Calendar read", "fail", str(e))
    return checks


@app.command()
def doctor() -> None:
    """Check config, credentials, token, scopes and API access."""
    checks = run_doctor_checks()
    for c in checks:
        console.print(f"{_MARK[c.status]} [bold]{escape(c.name)}[/bold]")
        if c.detail:
            for line in c.detail.splitlines():
                console.print(f"    {escape(line)}", highlight=False)
    failed = [c for c in checks if c.status == "fail"]
    if failed:
        console.print(f"\n[red]{len(failed)} check(s) failed.[/red]")
        raise typer.Exit(1)
    console.print("\n[green]All checks passed.[/green]")


@mail_app.command("search")
def mail_search(
    query: str = typer.Argument(..., help='Gmail search syntax, e.g. "from:greenhouse.io"'),
    max_results: int = typer.Option(10, "--max", min=1, max=100),
) -> None:
    """Search Gmail (read-only)."""
    cfg = _config()
    with _user_errors(), mail_provider(cfg) as gmail:
        messages = gmail.search(query, max_results)
    table = Table("Date", "From", "Subject", "Preview")
    for m in messages:
        table.add_row(
            m.date.astimezone(cfg.tz).strftime("%a %b %d %H:%M"),
            escape(m.from_name or m.from_email),
            escape(m.subject),
            escape((m.body_text or m.snippet).replace("\n", " ")[:80]),
        )
    console.print(table)
    console.print(f"{len(messages)} message(s)")


@cal_app.command("free")
def cal_free(
    days: int = typer.Option(5, min=1, max=30),
    minutes: int = typer.Option(30, min=5, max=480),
    max_slots: int = typer.Option(20, "--max", min=1),
    buffer: int = typer.Option(15, min=0, max=120),
) -> None:
    """List free interview slots within your interview hours."""
    cfg = _config()
    now = _now()
    end = now + timedelta(days=days)
    with _user_errors():
        busy = make_calendar_provider(cfg).busy_intervals(now, end)
    slots = find_free_slots(
        busy,
        now,
        end,
        timedelta(minutes=minutes),
        cfg.interview_hours,
        cfg.tz,
        buffer_minutes=buffer,
        max_slots=max_slots,
        now=now,
    )
    if not slots:
        console.print("No free slots found.")
        return
    current_day = None
    for s in slots:
        start, end = s.start.astimezone(cfg.tz), s.end.astimezone(cfg.tz)
        day = start.strftime("%A %b %d")
        if day != current_day:
            console.print(f"\n[bold]{day}[/bold]")
            current_day = day
        console.print(f"  {start:%I:%M %p} - {end:%I:%M %p} {start.tzname()}")


@tracker_app.command("ls")
def tracker_ls(
    status: list[Status] | None = typer.Option(None, "--status", "-s"),
    active: bool = typer.Option(False, "--active", help="Only active applications"),
) -> None:
    """List tracked applications."""
    cfg = _config()
    with _user_errors():
        tracker = Tracker.open(cfg.db_path)
        try:
            apps = tracker.list_applications(status=status or None, active_only=active)
        finally:
            tracker.close()
    if not apps:
        console.print("No applications tracked yet.")
        return
    table = Table("ID", "Company", "Role", "Status", "Applied", "Last contact", "Next action")
    fmt = lambda d: d.astimezone(cfg.tz).strftime("%b %d") if d else ""  # noqa: E731
    for a in apps:
        nxt = a.next_action or ""
        if a.next_action_due:
            nxt += f" (due {fmt(a.next_action_due)})"
        table.add_row(
            str(a.id),
            escape(a.company),
            escape(a.role),
            a.status.value,
            fmt(a.applied_at),
            fmt(a.last_contact_at),
            escape(nxt),
        )
    console.print(table)


@tracker_app.command("pending")
def tracker_pending(
    dead: bool = typer.Option(False, "--dead", help="List dead-lettered messages"),
    retry: str | None = typer.Option(None, "--retry", help="Requeue a dead message id"),
    retry_all: bool = typer.Option(False, "--retry-all", help="Requeue every dead letter"),
) -> None:
    """Synced messages waiting to be processed (or that gave up)."""
    cfg = _config()
    with _user_errors():
        tracker = Tracker.open(cfg.db_path)
        try:
            if retry_all:
                console.print(f"Requeued {tracker.retry_all_dead()} dead letter(s).")
                return
            if retry:
                if not tracker.retry_dead(retry):
                    _fail(f"{retry} is not a dead-lettered message")
                console.print(f"Requeued {escape(retry)}.")
                return
            if dead:
                rows = tracker.dead_letters()
                if not rows:
                    console.print("No dead letters.")
                    return
                table = Table("Message", "Added", "Attempts", "Last error")
                for r in rows:
                    table.add_row(
                        escape(r["message_id"]),
                        r["added_at"],
                        str(r["attempts"]),
                        escape(r["last_error"] or ""),
                    )
                console.print(table)
                return
            ids = tracker.pending_message_ids()
            console.print(f"{len(ids)} message(s) queued, {len(tracker.dead_letters())} dead.")
        finally:
            tracker.close()


@tracker_app.command("drafts")
def tracker_drafts(
    needs_review: bool = typer.Option(False, "--needs-review", help="Only stuck reservations"),
    reset: int | None = typer.Option(None, "--reset", help="Clear a stuck reservation id"),
) -> None:
    """Draft reservations; clear ones stuck in needs_review."""
    cfg = _config()
    with _user_errors():
        tracker = Tracker.open(cfg.db_path)
        try:
            if reset is not None:
                if not tracker.reset_draft(reset):
                    _fail(f"no pending or failed reservation {reset} (confirmed ones stay)")
                console.print(f"Reservation {reset} cleared; check Gmail drafts for a leftover.")
                return
            records = tracker.draft_records(needs_review=needs_review)
            if not records:
                console.print("No draft reservations." if not needs_review else
                              "Nothing needs review.")  # fmt: skip
                return
            table = Table("ID", "Application", "Kind", "Thread", "State", "Gmail draft")
            for r in records:
                state = "needs_review" if r.failed else ("pending" if r.pending else "confirmed")
                table.add_row(
                    str(r.id),
                    str(r.application_id),
                    escape(r.kind),
                    escape(r.thread_id or ""),
                    state,
                    escape(r.gmail_draft_id or ""),
                )
            console.print(table)
        finally:
            tracker.close()


# -- Phase 2: the agent ------------------------------------------------------------------


class LLMMode(StrEnum):
    live = "live"
    record = "record"
    replay = "replay"


def make_llm_client(cfg: Config, *, mode: str = "live", cassette_dir: Path | None = None):
    """Module-level so tests can monkeypatch it with a scripted client."""
    from jobpilot.llm import LLMClient, default_roles

    return LLMClient(default_roles(cfg), mode=mode, cassette_dir=cassette_dir or cfg.cassettes_path)


@contextmanager
def _tracker(cfg: Config) -> Iterator[Tracker]:
    with _user_errors():
        tracker = Tracker.open(cfg.db_path)
    try:
        yield tracker
    finally:
        tracker.close()


@app.command("run")
def run_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="No drafts, no tracker writes"),
    limit: int | None = typer.Option(None, "--limit", min=1, help="Process at most N messages"),
    since_days: int = typer.Option(
        30, "--since-days", min=1, max=365, help="Window for a first (full) sync"
    ),
    llm_mode: LLMMode = typer.Option(LLMMode.live, "--llm-mode", hidden=True),
    cassette_dir: Path | None = typer.Option(None, "--cassette-dir", hidden=True),
) -> None:
    """Sync mail, triage it, update the tracker, prepare drafts, write the digest."""
    from jobpilot.agent import pipeline
    from jobpilot.agent.digest import build_digest, write_digest

    cfg = _config()
    now = _now()
    with _tracker(cfg) as tracker, _user_errors(), mail_provider(cfg) as mail:
        calendar = make_calendar_provider(cfg)
        llm = make_llm_client(cfg, mode=llm_mode.value, cassette_dir=cassette_dir)
        from jobpilot.profile import load_profile

        report = pipeline.run(cfg, tracker, mail, calendar, llm, now=now, dry_run=dry_run,
                              limit=limit, since_days=since_days,
                              profile=load_profile(cfg.home))  # fmt: skip
        rc = report.rc
        if dry_run:
            _print_dry_run(rc)
        else:
            digest = build_digest(tracker, rc.store, cfg, now=now, run_id=report.run_id)
            md, page = write_digest(digest, cfg, now=now, run_id=report.run_id)
            console.print(f"Digest: {escape(str(md))}\n        {escape(str(page))}")
    stats = ", ".join(f"{k}={v}" for k, v in sorted(report.stats.items())) or "nothing to do"
    console.print(f"Run [bold]{report.run_id}[/bold]{' (dry run)' if dry_run else ''}: "
                  f"{escape(stats)}. LLM cost ${report.cost_usd:.4f}")  # fmt: skip
    for err in report.errors:
        console.print(f"[yellow]![/yellow] {escape(err)}")
    if report.gmail_usage:
        console.print(escape(report.gmail_usage), highlight=False)
    console.print(f"Details: jobpilot trace {report.run_id}")


def _print_dry_run(rc) -> None:
    table = Table("Message", "Label", "Conf", "Evidence", "Would do", "Why")
    for mid, triage, decision in rc.dry_decisions:
        table.add_row(
            escape(mid),
            escape(getattr(triage, "label", None) or "-"),
            f"{triage.confidence:.2f}" if triage is not None and triage.confidence else "",
            escape(getattr(triage, "status", "") or ""),
            decision.decision,
            escape(decision.reason),
        )
    console.print(table)
    if rc.would_run:
        console.print("\n[bold]Agent tasks a real run would start[/bold] (not run now):")
        tasks = Table("Kind", "Application", "Thread", "Subject", "Why")
        for w in rc.would_run:
            tasks.add_row(w.kind, escape(f"#{w.application.id} {w.application.company} / "
                                         f"{w.application.role}"),
                          escape(w.thread_id or ""), escape(w.subject), escape(w.why))  # fmt: skip
        console.print(tasks)
    else:
        console.print("\nNo agent tasks would be started.")
    for app, reason in rc.went_quiet:
        console.print(
            f"Would mark ghosted: #{app.id} {escape(app.company)} / "
            f"{escape(app.role)} ({escape(reason)})"
        )
    for task, result in rc.agent_results:
        console.print(f"\n[bold]{escape(task.kind)}[/bold] (application {task.application_id}): "
                      f"{result.state} - {escape(result.outcome)}")  # fmt: skip
        if result.dry_run_draft:
            d = result.dry_run_draft
            console.print(f"  To: {escape(', '.join(d['to']))}\n  Subject: {escape(d['subject'])}")
            for line in d["body"].splitlines():
                console.print(f"  | {escape(line)}", highlight=False)


@app.command("seed")
def seed_cmd(
    days: int = typer.Option(60, "--days", min=1, max=365),
    dry_run: bool = typer.Option(False, "--dry-run"),
    llm_mode: LLMMode = typer.Option(LLMMode.live, "--llm-mode", hidden=True),
    cassette_dir: Path | None = typer.Option(None, "--cassette-dir", hidden=True),
) -> None:
    """Create tracker entries from threads you started (scans in:sent, read-only)."""
    from jobpilot.agent.seed import seed

    cfg = _config()
    if cfg.hosted_mode:
        _fail("seed does not run in hosted mode (job-search seeding is founder-only)")
    if not cfg.user_email:
        _fail("set user_email in config.toml first (seed must recognise your own mail)")
    with _tracker(cfg) as tracker, _user_errors(), mail_provider(cfg) as mail:
        llm = make_llm_client(cfg, mode=llm_mode.value, cassette_dir=cassette_dir)
        report = seed(cfg, tracker, mail, llm, days=days, now=_now(), dry_run=dry_run)
    verb = "Would create" if dry_run else "Created"
    for label in report.created:
        console.print(f"{verb}: {escape(label)}")
    for label in report.suggested:
        console.print(f"Suggested (needs your confirmation): {escape(label)}")
    for err in report.errors:
        console.print(f"[yellow]![/yellow] {escape(err)}")
    stats = ", ".join(f"{k}={v}" for k, v in sorted(report.stats.items()))
    console.print(f"Seed {report.run_id}: {escape(stats)}. LLM cost ${report.cost_usd:.4f}")


@app.command("digest")
def digest_cmd(
    hours: int = typer.Option(24, "--hours", min=1, max=24 * 31, help="Look back this far"),
) -> None:
    """Write a digest of the last day (markdown + HTML in ~/.jobpilot/digests/)."""
    from jobpilot.agent.digest import build_digest, write_digest
    from jobpilot.agent.store import Store

    cfg = _config()
    now = _now()
    with _tracker(cfg) as tracker, _user_errors():
        store = Store(tracker.conn)
        latest = store.latest_run()
        run_id = latest["run_id"] if latest is not None else None
        digest = build_digest(tracker, store, cfg, now=now, run_id=run_id,
                              since=now - timedelta(hours=hours))  # fmt: skip
        md, page = write_digest(digest, cfg, now=now, run_id=run_id)
    console.print(digest.markdown(), markup=False, highlight=False)
    console.print(f"Written to {escape(str(md))} and {escape(str(page))}")


@app.command("suggestions")
def suggestions_cmd(
    accept: int | None = typer.Option(None, "--accept", help="Apply suggestion ID"),
    reject: int | None = typer.Option(None, "--reject", help="Dismiss suggestion ID"),
    company: str | None = typer.Option(None, "--company", help="With --accept: company name"),
    role: str | None = typer.Option(None, "--role", help="With --accept: role"),
    confirm_domain: str | None = typer.Option(
        None, "--confirm-domain", help="With --accept: repeat the proposed company domain"
    ),
    no_domain: bool = typer.Option(False, "--no-domain", help="With --accept: don't record it"),
    accept_company: str | None = typer.Option(
        None,
        "--accept-company",
        help="Accept every pending suggestion for this company's application, oldest first "
        "(stops at one that needs --confirm-domain; --role picks between several roles)",
    ),
) -> None:
    """Tracker changes waiting for your confirmation."""
    from jobpilot.agent.pipeline import (
        accept_suggestion,
        proposed_domain_of,
        reject_suggestion,
    )
    from jobpilot.agent.store import Store

    cfg = _config()
    with _tracker(cfg) as tracker, _user_errors():
        store = Store(tracker.conn)
        if sum(x is not None for x in (accept, reject, accept_company)) > 1:
            _fail("use one of --accept, --reject or --accept-company")
        if accept_company is not None:
            _accept_company(tracker, store, accept_company, role=role,
                            confirm_domain=confirm_domain)  # fmt: skip
            return
        if accept is not None:
            sg = store.get_suggestion(accept)
            if sg is not None and (dom := proposed_domain_of(sg.proposed)):
                console.print(f"Proposed company domain: [bold]{escape(dom)}[/bold]")
            app_id = accept_suggestion(tracker, store, accept, now=_now(), company=company,
                                       role=role, confirm_domain=confirm_domain,
                                       no_domain=no_domain)  # fmt: skip
            a = tracker.get(app_id) if app_id else None
            console.print(
                f"Accepted #{accept}"
                + (f": {escape(a.company)} / {escape(a.role)} is now {a.status}" if a else "")
            )
            if a and a.company_domain:
                console.print(f"  Verified mail from {escape(a.company_domain)} will now update "
                              "this application automatically.")  # fmt: skip
            return
        if reject is not None:
            reject_suggestion(store, reject, now=_now())
            console.print(f"Rejected #{reject}.")
            return
        items = store.suggestions("pending")
        if not items:
            console.print("No pending suggestions.")
            return
        table = Table("ID", "Kind", "Application", "Label", "Change", "Domain", "Why")
        for sg in items:
            target = (
                f"{tracker.get(sg.application_id).company} / {tracker.get(sg.application_id).role}"
                if sg.application_id
                else f"new: {sg.proposed.get('company') or '?'} / {sg.proposed.get('role')}"
            )
            change = "; ".join(
                f"{o['kind']} {o.get('status') or o.get('event_type') or o.get('next_action')}"
                for o in sg.proposed.get("ops", [])
            )
            table.add_row(str(sg.id), sg.kind, escape(target),
                          escape(str(sg.proposed.get("label"))), escape(change),
                          escape(proposed_domain_of(sg.proposed) or ""),
                          escape(sg.reason))  # fmt: skip
        console.print(table)


def _accept_company(tracker, store, company: str, *, role, confirm_domain) -> None:
    from jobpilot.agent.pipeline import accept_all_for_application, pending_for_application
    from jobpilot.tracker.companies import companies_match

    apps = [a for a in tracker.list_applications() if companies_match(a.company, company)]
    if role:
        apps = [a for a in apps if a.role.casefold() == role.strip().casefold()]
    with_pending = [a for a in apps if pending_for_application(store, a.id)]
    if not apps:
        _fail(f"no application matches {company!r}" + (f" / {role!r}" if role else ""))
    if not with_pending:
        console.print(f"No pending suggestions for {escape(company)}.")
        return
    if len(with_pending) > 1:
        names = "; ".join(f"#{a.id} {a.company} / {a.role}" for a in with_pending)
        _fail(f"{len(with_pending)} applications match {company!r} ({names}); add --role")
    app_ = with_pending[0]
    res = accept_all_for_application(tracker, store, app_.id, now=_now(),
                                     confirm_domain=confirm_domain)  # fmt: skip
    name = f"{escape(app_.company)} / {escape(app_.role)}"
    if res.accepted:
        ids = ", ".join(f"#{i}" for i in res.accepted)
        console.print(f"Accepted {len(res.accepted)} suggestion(s) for {name}: {ids}")
    if res.also_applied:
        ids = ", ".join(f"#{i}" for i in res.also_applied)
        console.print(f"  also applied when the domain was confirmed: {ids}")
    a = tracker.get(app_.id)
    console.print(f"{name} is now {a.status}.")
    if res.needs_domain:
        console.print(
            f"[yellow]Stopped at #{res.stopped_at}:[/yellow] it records "
            f"[bold]{escape(res.needs_domain)}[/bold] as the company's domain (its verified mail "
            "will then update this application). Check the spelling, then re-run:\n"
            f'  jobpilot suggestions --accept-company "{escape(app_.company)}" '
            f"--confirm-domain {escape(res.needs_domain)}",
            highlight=False,
        )
        raise typer.Exit(1)
    if res.error:
        _fail(f"stopped at #{res.stopped_at}: {res.error}")
    if res.remaining:
        console.print(f"{res.remaining} still pending.")


@app.command("questions")
def questions_cmd(
    all_: bool = typer.Option(False, "--all", help="Also answered and cancelled ones"),
) -> None:
    """Questions JobPilot needs you to answer before it can draft a reply."""
    from jobpilot.agent.questions import list_questions

    cfg = _config()
    with _tracker(cfg) as tracker, _user_errors():
        items = list_questions(None if all_ else "open", conn=tracker.conn)
    if not items:
        console.print("No open questions." if not all_ else "No questions yet.")
        return
    for q in items:
        where = f"{q.company} / {q.role}" if q.company else "?"
        console.print(f"[bold]#{q.id}[/bold] {escape(where)} [{q.status}]\n  "
                      f"{escape(q.question)}", highlight=False)  # fmt: skip
        if q.options:
            console.print(f"  options: {escape(' / '.join(q.options))}", highlight=False)
        if q.why:
            console.print(f"  why: {escape(q.why)}", highlight=False)
        if q.answer:
            console.print(f"  answer: {escape(q.answer)}", highlight=False)
    if not all_:
        console.print('Answer with: jobpilot answer <id> "<text>" [--remember], or --cancel')


@app.command("answer")
def answer_cmd(
    question_id: int = typer.Argument(..., help="Question id (jobpilot questions)"),
    text: str | None = typer.Argument(None, help="Your answer"),
    remember: bool = typer.Option(
        False, "--remember", help="Also save it as a standing preference in profile.toml"
    ),
    cancel: bool = typer.Option(False, "--cancel", help="No draft for this one"),
) -> None:
    """Answer a question; the next `jobpilot run` drafts the reply with your answer."""
    from jobpilot.agent.questions import answer_question, cancel_question

    cfg = _config()
    if cancel == bool(text):
        _fail('give an answer, or --cancel: jobpilot answer <id> "<text>"')
    with _tracker(cfg) as tracker, _user_errors():
        if cancel:
            cancel_question(question_id, conn=tracker.conn, now=_now())
            console.print(f"Cancelled #{question_id}; no draft will be prepared for it.")
            return
        answer_question(question_id, text, conn=tracker.conn, remember=remember,
                        home=cfg.home, now=_now())  # fmt: skip
    console.print(f"Answered #{question_id}. The next `jobpilot run` prepares the draft.")
    if remember:
        console.print("Saved to standing_preferences in profile.toml.")
    else:
        console.print("(If this is a standing preference, answer with --remember next time.)")


@app.command("trace")
def trace_cmd(run_id: str = typer.Argument(..., help="Run id (or a unique prefix)")) -> None:
    """Step-by-step trace of a run: decisions, LLM calls, agent tool calls."""
    from jobpilot.agent.store import Store

    cfg = _config()
    with _tracker(cfg) as tracker, _user_errors():
        store = Store(tracker.conn)
        run = store.get_run(run_id)
        if run is None:
            _fail(f"no run {run_id!r} (or the prefix is ambiguous)")
        rid = run["run_id"]
        console.print(
            f"[bold]Run {rid}[/bold] ({run['command']}"
            f"{', dry run' if run['dry_run'] else ''}) {run['status']}, "
            f"started {run['started_at']}, finished {run['finished_at'] or '-'}"
        )
        triage = store.triage_for_run(rid)
        if triage:
            table = Table("Message", "Triage", "Label", "Conf", "Decision", "Reason")
            for t in triage:
                table.add_row(
                    escape(t.message_id),
                    t.status,
                    escape(t.label or "-"),
                    f"{t.confidence:.2f}" if t.confidence is not None else "",
                    t.decision or "-",
                    escape(t.skip_reason or t.decision_reason or ""),
                )
            console.print(table)
        calls = store.llm_calls(rid)
        if calls:
            table = Table("#", "Step", "Model", "In", "Out", "Cache r/w", "Cost", "ms", "Stop")
            for c in calls:
                table.add_row(
                    str(c["id"]),
                    escape(c["step"]),
                    c["model"],
                    str(c["input_tokens"]),
                    str(c["output_tokens"]),
                    f"{c['cache_read_tokens']}/{c['cache_write_tokens']}",
                    f"${c['cost_usd']:.4f}",
                    str(c["latency_ms"]),
                    escape(c["stop_reason"] or (c["error"] or "")[:60]),
                )
            console.print(table)
        for st in store.agent_steps(rid):
            mark = "[red]error[/red] " if st["is_error"] else ""
            payload = (st["payload"] or "").replace("\\n", " ")
            console.print(
                f"{escape(st['task_key'])} #{st['step']} {st['kind']} "
                f"{escape(st['tool_name'] or '')} {mark}{escape(payload[:300])}",
                highlight=False,
            )
        console.print(f"Total LLM cost: ${store.run_cost(rid):.4f}")


@app.command("apps")
def apps_cmd(
    active: bool = typer.Option(False, "--active", help="Only active applications"),
    confirm: int | None = typer.Option(
        None, "--confirm", help="Confirm an auto-created application (lets JobPilot draft)"
    ),
) -> None:
    """Applications with their latest event and pending suggestions."""
    from jobpilot.agent.pipeline import confirm_application, unconfirmed_applications
    from jobpilot.agent.store import Store

    cfg = _config()
    with _tracker(cfg) as tracker, _user_errors():
        store = Store(tracker.conn)
        if confirm is not None:
            released = confirm_application(tracker, store, confirm, now=_now())
            a = tracker.get(confirm)
            console.print(
                f"Confirmed #{a.id} {escape(a.company)} / {escape(a.role)}; "
                f"{released} waiting repl(ies) will be drafted on the next run."
            )
            return
        unconfirmed = {a.id for a in unconfirmed_applications(tracker)}
        apps = tracker.list_applications(active_only=active)
        pending: dict[int, int] = {}
        for sg in store.suggestions("pending"):
            if sg.application_id:
                pending[sg.application_id] = pending.get(sg.application_id, 0) + 1
        new_apps = sum(1 for sg in store.suggestions("pending") if not sg.application_id)
        if not apps:
            console.print("No applications tracked yet.")
        else:
            table = Table(
                "ID",
                "Company",
                "Role",
                "Status",
                "Last contact",
                "Next action",
                "Latest event",
                "Pending",
            )
            from jobpilot.tracker.events import describe_event, task_index

            fmt = lambda d: d.astimezone(cfg.tz).strftime("%b %d") if d else ""  # noqa: E731
            tasks = task_index(tracker.conn)
            for a in apps:
                ev = tracker.events(a.id)
                latest = describe_event(ev[-1]["event_type"], tasks=tasks) if ev else ""
                nxt = (a.next_action or "") + (
                    f" (due {fmt(a.next_action_due)})" if a.next_action_due else ""
                )
                table.add_row(
                    str(a.id) + (" (unconfirmed)" if a.id in unconfirmed else ""),
                    escape(a.company),
                    escape(a.role),
                    a.status.value,
                    fmt(a.last_contact_at),
                    escape(nxt),
                    escape(latest),
                    str(pending.get(a.id, "")),
                )
            console.print(table)
        if new_apps:
            console.print(f"{new_apps} suggested new application(s): jobpilot suggestions")


# -- Phase 5B hook: the local dashboard (Django + React, code in dashboard/) ---------------
@app.command("dashboard")
def dashboard_cmd(
    port: int = typer.Option(8765, "--port", min=1024, max=65535, help="Port on 127.0.0.1"),
    allow_actions: bool = typer.Option(
        False, "--allow-actions", help="Allow accept/reject suggestion and confirm application"
    ),
    home: Path | None = typer.Option(
        None, "--home", help="Serve this JobPilot home instead (e.g. ~/.jobpilot-demo)"
    ),
) -> None:
    """Local web dashboard on http://127.0.0.1:8765 (read-only unless --allow-actions)."""
    import os
    import sys

    if home is not None:
        home = home.expanduser()
        if not home.is_dir():
            _fail(f"no JobPilot home at {home} (build a demo with: jobpilot demo build)")
        os.environ["JOBPILOT_HOME"] = str(home)  # read by the dashboard's data layer

    server_dir = Path(__file__).resolve().parents[2] / "dashboard" / "server"
    if not (server_dir / "jobpilot_dashboard").is_dir():
        _fail(f"dashboard code not found in {server_dir} (run from a JobPilot checkout)")
    try:
        import django  # noqa: F401
    except ImportError:
        _fail("the dashboard needs Django: uv sync --group dashboard")
    if str(server_dir) not in sys.path:
        sys.path.insert(0, str(server_dir))
    from jobpilot_dashboard.serve import run as serve_dashboard

    with _user_errors():
        serve_dashboard(port=port, allow_actions=allow_actions,
                        echo=lambda s: console.print(escape(s), highlight=False))  # fmt: skip


@app.command("chat")
def chat_cmd(
    llm_mode: LLMMode = typer.Option(LLMMode.live, "--llm-mode", hidden=True),
    cassette_dir: Path | None = typer.Option(None, "--cassette-dir", hidden=True),
) -> None:
    """Text the assistant from this terminal (same assistant as Telegram; buttons are
    numbered choices). Nothing is sent unless you press Send or type `send <number>`."""
    from jobpilot.agent.store import Store
    from jobpilot.assistant.chat import run_repl
    from jobpilot.scheduling.assistant import SchedulingAssistant

    cfg = _config()
    with _user_errors():
        llm = make_llm_client(cfg, mode=llm_mode.value, cassette_dir=cassette_dir)
        # + /roles, /outreach, ... and the calendar assistant (scheduling links)
        asst = SchedulingAssistant.for_terminal(cfg, llm=llm)
        llm.tracer, llm.run_id = Store(asst.tracker.conn), "assistant:terminal"
        try:
            run_repl(asst, write=lambda s: console.print(s, markup=False, highlight=False))
        finally:
            asst.close()


@app.command("jobs")
def jobs_cmd(
    all_: bool = typer.Option(False, "--all", help="Include finished jobs."),
) -> None:
    """Background jobs (Phase 8): status, step, next check. Read-only."""
    from jobpilot.assistant import jobs

    cfg = _config()
    with _tracker(cfg) as tracker:
        rows = jobs.list_jobs(tracker.conn, include_finished=all_)
    if not rows:
        console.print("No background jobs." if all_ else "No jobs in flight.")
        return
    for j in rows:
        nxt = j.next_check_at.astimezone(cfg.tz).strftime("%a %b %d %I:%M %p") \
            if j.next_check_at else "-"  # fmt: skip
        tail = f" -> {j.outcome}" if j.outcome else ""
        console.print(f"#{j.id} {escape(j.title)} ({j.kind}, {j.counterparty}): {j.status}, "
                      f"step {j.step}, next check {nxt}{escape(tail)}", highlight=False)


# -- Phase 3 hook: the eval lab (jobpilot eval ...) ---------------------------------------
from jobpilot.evals.cli import eval_app  # noqa: E402

app.add_typer(eval_app, name="eval")

from jobpilot.recruiting.cli import recruit_app  # noqa: E402

app.add_typer(recruit_app, name="recruit")

# -- Phase 5A hook: production monitoring (jobpilot monitor ...) ---------------------------
from jobpilot.monitor.cli import monitor_app  # noqa: E402

app.add_typer(monitor_app, name="monitor")

# -- Demo mode: a fictional JOBPILOT_HOME (jobpilot demo build) ----------------------------
from jobpilot.demo.cli import demo_app  # noqa: E402

app.add_typer(demo_app, name="demo")

# -- Phase 7 hook: Telegram channel, the background service, proactive texts ---------------
from jobpilot.assistant.channels.telegram_setup import telegram_app  # noqa: E402
from jobpilot.assistant.service import serve_cmd, service_app  # noqa: E402

app.add_typer(telegram_app, name="telegram")
app.add_typer(service_app, name="service")
app.command("serve")(serve_cmd)

# -- REL: relationships, interviews end to end, what's happening ----------------------------
from jobpilot.relationships.commands import rel_app, status_cmd  # noqa: E402

app.add_typer(rel_app, name="rel")
app.command("status")(status_cmd)

# -- Auto-fill: job applications in JobPilot's own browser, never submitted ----------------
from jobpilot.apply.cli import apply_app  # noqa: E402

app.add_typer(apply_app, name="apply")

# -- iMessage channel (this Mac only): jobpilot imessage setup | check ----------------------
from jobpilot.assistant.channels.imessage import imessage_app  # noqa: E402

app.add_typer(imessage_app, name="imessage")
