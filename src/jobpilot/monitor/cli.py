"""``jobpilot monitor ...``: production monitoring and the feedback loop."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from jobpilot.errors import JobPilotError

monitor_app = typer.Typer(
    no_args_is_help=True, help="Monitor production traces: findings, feedback, discovery."
)
console = Console()


class Mode(StrEnum):
    live = "live"
    record = "record"
    replay = "replay"


def _now() -> datetime:
    """Separate so tests can freeze the clock."""
    return datetime.now(UTC)


def monitor_transport():
    """The live LLM transport for discover (None = the Anthropic SDK). Tests replace it."""
    return None


def _fail(message: str) -> None:
    console.print(f"[red]Error:[/red] {escape(message)}")
    raise typer.Exit(1)


def parse_since(value: str) -> timedelta:
    """``7d``, ``48h``, ``2w``, ``90m``."""
    m = re.fullmatch(r"\s*(\d+)\s*([mhdw])\s*", value.lower())
    if not m or int(m.group(1)) == 0:
        raise typer.BadParameter("use a duration like 7d, 48h or 2w")
    n, unit = int(m.group(1)), m.group(2)
    return {
        "m": timedelta(minutes=n),
        "h": timedelta(hours=n),
        "d": timedelta(days=n),
        "w": timedelta(weeks=n),
    }[unit]


def _cfg():
    from jobpilot.cli import _config

    return _config()


def _tracker(cfg):
    from jobpilot.cli import _tracker as tracker

    return tracker(cfg)


@monitor_app.command("detectors")
def detectors_cmd() -> None:
    """List the known-pattern detectors."""
    from jobpilot.monitor.detectors import DETECTORS, describe

    table = Table("Detector", "Area", "What it flags")
    for name, (area, _) in DETECTORS.items():
        table.add_row(name, area, escape(describe(name)))
    console.print(table)


@monitor_app.command("scan")
def scan_cmd(
    since: str = typer.Option("7d", "--since", help="Look back this far (7d, 48h, 2w)"),
    gmail: bool = typer.Option(
        False, "--gmail", help="Read draft threads + the draft list from Gmail (read-only)"
    ),
    only: list[str] | None = typer.Option(None, "--only", help="Run just these detectors"),
    never_sent_days: int = typer.Option(5, "--never-sent-days", min=1, max=60),
) -> None:
    """Run the deterministic detectors over production traces; store findings."""
    from contextlib import nullcontext

    from jobpilot.monitor.detectors import DETECTORS, scan
    from jobpilot.monitor.drafts import GmailThreads

    window = parse_since(since)
    if only and (bad := sorted(set(only) - set(DETECTORS))):
        _fail(f"unknown detector(s): {', '.join(bad)} (see jobpilot monitor detectors)")
    cfg = _cfg()
    if not cfg.db_path.exists():
        _fail("no JobPilot database yet; run jobpilot run first")
    now = _now()
    if gmail:
        from jobpilot.cli import mail_provider

        mail_ctx = mail_provider(cfg)
    else:
        mail_ctx = nullcontext(None)
    from jobpilot.cli import _user_errors

    with _tracker(cfg) as tracker, _user_errors(), mail_ctx as mail:
        res = scan(
            tracker.conn,
            now=now,
            since=now - window,
            self_addresses=cfg.self_addresses,
            threads=GmailThreads(mail) if mail is not None else None,
            only=only,
            never_sent_days=never_sent_days,
        )
    if res.findings:
        table = Table("ID", "New", "Severity", "Detector", "Summary")
        for fid, is_new, f in sorted(res.findings, key=lambda x: x[0]):
            table.add_row(
                f"f{fid}", "new" if is_new else "", f.severity, f.detector, escape(f.summary)
            )
        console.print(table)
    console.print(f"Scan {res.scan_id}: {len(res.findings)} finding(s), {len(res.new)} new.")
    for n in res.notes:
        console.print(f"[dim]note:[/dim] {escape(n)}")
    for err in res.errors:
        console.print(f"[yellow]![/yellow] detector failed: {escape(err)}")


@monitor_app.command("feedback")
def feedback_cmd(
    since: str | None = typer.Option(None, "--since", help="Only actions this recent"),
) -> None:
    """Turn your actions (accept/reject, sent/edited drafts) into label candidates."""
    from jobpilot.evals.datasets import read_jsonl
    from jobpilot.monitor.feedback import build_candidates, feedback_path, merge_candidates, stats

    cfg = _cfg()
    if not cfg.db_path.exists():
        _fail("no JobPilot database yet; run jobpilot run first")
    now = _now()
    from jobpilot.cli import _user_errors

    with _tracker(cfg) as tracker, _user_errors():
        cands = build_candidates(
            tracker.conn, now=now, since=now - parse_since(since) if since else None
        )
        path = feedback_path()
        added, total = merge_candidates(path, cands)
    s = stats(read_jsonl(path))
    console.print(f"{added} new candidate(s); {total} in {escape(str(path))}")
    console.print(
        "By signal: " + escape(", ".join(f"{k}={v}" for k, v in sorted(s["by_signal"].items())))
    )
    console.print(
        "By status: " + escape(", ".join(f"{k}={v}" for k, v in sorted(s["by_status"].items())))
    )
    console.print("Confirm them: jobpilot eval label --source feedback")
    if not any(c["kind"] == "draft" for c in cands):
        console.print(
            "[dim]No draft outcomes yet: run jobpilot monitor scan (--gmail) first.[/dim]"
        )


@monitor_app.command("discover")
def discover_cmd(
    sample: int = typer.Option(100, "--sample", min=1, max=2000),
    since: str = typer.Option("7d", "--since"),
    model: str = typer.Option("claude-haiku-5-5", "--model", help="Review/naming model"),
    effort: str = typer.Option("low", "--effort"),
    distance: float = typer.Option(
        0.8, "--distance", min=0.05, max=1.0, help="Cosine distance threshold for clustering"
    ),
    seed: int = typer.Option(0, "--seed"),
    mode: Mode = typer.Option(Mode.live, "--mode", help="live | record | replay (cassettes)"),
) -> None:
    """Ask a cheap model about traces no detector flagged; cluster; report NEW patterns."""
    from jobpilot.config import EFFORTS
    from jobpilot.evals.store import evals_home
    from jobpilot.llm import LLMClient
    from jobpilot.monitor.discover import discover, known_categories, monitor_roles

    if effort not in EFFORTS:
        _fail(f"--effort must be one of {', '.join(EFFORTS)}")
    cfg = _cfg()
    if not cfg.db_path.exists():
        _fail("no JobPilot database yet; run jobpilot run first")
    now = _now()
    llm = LLMClient(
        monitor_roles(model, effort),
        mode=mode.value,
        cassette_dir=cfg.cassettes_path / "monitor",
        transport=monitor_transport(),
    )
    from jobpilot.cli import _user_errors

    with _tracker(cfg) as tracker, _user_errors():
        res = discover(
            tracker.conn,
            llm,
            now=now,
            since=now - parse_since(since),
            sample=sample,
            tz=cfg.tz,
            seed=seed,
            distance=distance,
            known=known_categories(evals_home() / "evals.db"),
        )
    console.print(
        f"{res.discover_id}: reviewed {res.sampled} unflagged trace(s) "
        f"({res.llm_reviews} new, {res.reused_reviews} reused); "
        f"{res.flagged} not 'nothing'; {len(res.clusters)} cluster(s). "
        f"LLM cost ${res.cost_usd:.4f}"
    )
    if res.clusters:
        table = Table("ID", "", "Name", "Size", "Matches", "Description")
        for c in res.clusters:
            table.add_row(
                f"c{c['id']}",
                "[bold red]NEW[/bold red]" if c["is_new"] else "",
                escape(c["name"]),
                str(c["size"]),
                escape(c["matched"] or "-"),
                escape(c["description"]),
            )
        console.print(table)
    for err in res.errors:
        console.print(f"[yellow]![/yellow] {escape(err)}")


@monitor_app.command("report")
def report_cmd(html: bool = typer.Option(False, "--html", help="Also write an HTML page")) -> None:
    """Open findings by severity, trends, new clusters, feedback stats."""
    from jobpilot.monitor.report import report_data, text_lines, write_html

    cfg = _cfg()
    if not cfg.db_path.exists():
        _fail("no JobPilot database yet; run jobpilot run first")
    now = _now()
    from jobpilot.cli import _user_errors

    with _tracker(cfg) as tracker, _user_errors():
        data = report_data(tracker.conn, now=now)
        path = write_html(data, cfg.home / "reports", now) if html else None
    for line in text_lines(data):
        console.print(escape(line), highlight=False)
    if path:
        console.print(f"\nWritten to {escape(str(path))}")


@monitor_app.command("ack")
def ack_cmd(refs: list[str] = typer.Argument(..., help="f12 / c3 ...")) -> None:
    """Acknowledge findings or clusters (they leave the open list and the digest)."""
    from jobpilot.monitor.store import MonitorStore, parse_ref

    cfg = _cfg()
    with _tracker(cfg) as tracker:
        store = MonitorStore(tracker.conn)
        for ref in refs:
            try:
                kind, item_id = parse_ref(ref)
            except ValueError as e:
                _fail(str(e))
            ok = store.set_status(kind, item_id, "acked")
            console.print(f"{escape(ref)}: {'acked' if ok else 'not found'}")


@monitor_app.command("promote")
def promote_cmd(
    ref: str = typer.Argument(..., help="A finding (f12) or cluster (c3)"),
    member: int = typer.Option(0, "--member", min=0, help="Cluster: which triage member"),
    mode: str = typer.Option("live", "--mode", help="Anonymizer: live (cassette-first) | replay"),
) -> None:
    """Promote a finding/cluster to the eval lab's regression set (anonymized, confirmed)."""
    from jobpilot.evals import cli as eval_cli
    from jobpilot.evals.labeling import TriageLabeler
    from jobpilot.monitor.promote import promote_item

    if mode not in ("live", "replay"):
        _fail("--mode must be live or replay")
    cfg = _cfg()
    labeler = TriageLabeler(
        getkey=typer.getchar,
        ask=lambda q: typer.prompt(q, default=""),
        show=lambda s: console.print(escape(s), highlight=False),
        user={"name": cfg.user_name, "email": cfg.user_email, "aliases": list(cfg.user_aliases)},
    )

    def confirm(text: str) -> bool:
        console.print(escape(text), highlight=False)
        return typer.confirm("Are these the right expected labels?", default=False)

    with _tracker(cfg) as tracker:
        try:
            row = promote_item(
                tracker.conn,
                ref,
                labeler=labeler,
                confirm=confirm,
                llm=eval_cli._tool_llm(cfg, "anonymize", eval_cli.Mode(mode)),
                user_name=cfg.user_name,
                user_email=cfg.user_email,
                member=member,
            )
        except (JobPilotError, ValueError) as e:
            _fail(str(e))
    console.print(f"Promoted {escape(ref)} -> {escape(row['case']['id'])} ({row['suite']}).")


# -- production chat traces (monitor/turns.py) -----------------------------------------------------


def _readonly_db(cfg):
    from jobpilot.evals.labeling import open_readonly

    if not cfg.db_path.exists():
        _fail("no JobPilot database yet; run jobpilot serve and chat first")
    return open_readonly(cfg.db_path)


@monitor_app.command("health")
def health_cmd(
    since: str | None = typer.Option(None, "--since", help="One period (7d, 48h); "
                                     "default: the last day and the last week"),  # fmt: skip
) -> None:
    """Chat health: task success (proxy), approve rate, checks fired, cost/turn, latency."""
    from jobpilot.monitor import turns

    cfg = _cfg()
    now = _now()
    conn = _readonly_db(cfg)
    try:
        periods = [("Chat health", parse_since(since))] if since else [
            ("Chat health, last day", timedelta(days=1)),
            ("Chat health, last week", timedelta(days=7))]  # fmt: skip
        for title, window in periods:
            for line in turns.health_lines(turns.health(conn, since=now - window), title):
                console.print(escape(line), highlight=False)
    finally:
        conn.close()
    console.print("[dim]Review the flagged turns: jobpilot monitor review[/dim]")


@monitor_app.command("review")
def review_cmd(
    since: str = typer.Option("7d", "--since", help="Look back this far"),
    flagged: int = typer.Option(20, "--flagged", min=0, help="Flagged turns to review"),
    sample: int = typer.Option(10, "--sample", min=0, help="Random unflagged turns too"),
    seed: str | None = typer.Option(None, "--seed", help="Default: this ISO week"),
    code: bool = typer.Option(True, "--code/--no-code", help="Axial coding after the notes"),
) -> None:
    """The weekly review queue: flagged chat turns plus a random sample. Write a note per
    turn (open coding); after a failure note, p pins it as a regression scenario; then the
    notes are grouped into failure modes (axial coding) with the eval lab's tools."""
    from jobpilot.evals import errors as ea
    from jobpilot.evals.cli import _ask, _show, _store
    from jobpilot.evals.pin import pin_chat
    from jobpilot.monitor import turns

    cfg = _cfg()
    now = _now()
    store = _store()
    done = {f"{r['source']}:{r['item']}" for r in store.reviews(turns.SOURCE)}
    week = seed or f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
    conn = _readonly_db(cfg)
    try:
        h = turns.health(conn, since=now - parse_since(since))
        queue = turns.review_queue(conn, since=now - parse_since(since), flagged=flagged,
                                   sample=sample, seed=week, skip=done)  # fmt: skip

        def pin(item: str, note: str) -> None:
            row = pin_chat(item, conn=conn, why=note,
                           confirm=lambda text: _show(text) or True)  # one step: "p" said yes
            console.print(f"Pinned {escape(row['case']['id'])}: the gate now requires it. "
                          "Record it once: jobpilot eval gate (live), then replay is $0.")

        console.print(f"{h['asks']} asks, {h['flagged']} flagged since {since}; "
                      f"{len(queue)} to review ({len(done)} reviewed before).")  # fmt: skip
        res = turns.review_session(store, queue, show=_show, ask=_ask, pin=pin)
    finally:
        conn.close()
    console.print(f"Reviewed {res['reviewed']}; {res['failures']} failure note(s); "
                  f"{res['pinned']} pinned.")  # fmt: skip
    notes = ea.uncoded_failures(store, [turns.SOURCE])
    if code and notes:
        props = ea.propose_tfidf(store, notes)
        coded = ea.axial_code(store, props, notes, getkey=typer.getchar, ask=_ask, show=_show)
        console.print(f"Coded {coded} of {len(notes)} note(s) into failure modes.")
        ea.sync_taxonomy(store)
    t = ea.failure_table(store, [turns.SOURCE])
    for r in t.rows:
        console.print(f"  {escape(r.mode)}: {r.count} ({r.pct_reviewed:.0%} of reviewed) "
                      f"e.g. {escape(r.examples[0])}", highlight=False)  # fmt: skip
    console.print(escape(f"Saturation: {t.saturation_line()}"))


@monitor_app.command("export")
def export_cmd(
    out: str = typer.Argument(..., help="JSONL file for jobpilot eval errors --traces"),
    since: str = typer.Option("7d", "--since"),
) -> None:
    """Chat traces as a --traces file (redacted: no emails or phone numbers)."""
    from pathlib import Path

    from jobpilot.config import write_private_file
    from jobpilot.monitor import turns

    cfg = _cfg()
    conn = _readonly_db(cfg)
    try:
        rows = turns.export(conn, since=_now() - parse_since(since))
    finally:
        conn.close()
    import json

    write_private_file(Path(out), "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    console.print(f"Wrote {len(rows)} trace(s) to {escape(out)}.")
