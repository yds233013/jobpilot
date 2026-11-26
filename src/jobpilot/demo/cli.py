"""``jobpilot demo build``: a fully synthetic JOBPILOT_HOME for demos."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

demo_app = typer.Typer(no_args_is_help=True, help="Demo mode: fictional data for showing JobPilot.")
console = Console()


@demo_app.command("build")
def build_cmd(
    home: Path = typer.Option(
        Path("~/.jobpilot-demo"), "--home", help="Demo home to (re)build (never ~/.jobpilot)"
    ),
    copy_evals_from: Path | None = typer.Option(
        None,
        "--copy-evals-from",
        help="An evals.db to copy eval runs from (synthetic and sim datasets only; read-only)",
    ),
    cassettes_from: Path | None = typer.Option(
        None,
        "--cassettes-from",
        help="A cassette directory to replay recorded LLM responses from (read-only); "
        "requests without a recording use the rule-based fake",
    ),
) -> None:
    """Build a complete, fictional demo home: 3 simulated weeks through the real
    pipeline, monitor findings, a digest; $0 and no network."""
    import logging

    from jobpilot.demo.build import DemoBuildError, build_demo

    llm_log = logging.getLogger("jobpilot.llm")
    level, llm_log.level = llm_log.level, logging.ERROR  # injected 529s are expected noise
    try:
        rep = build_demo(home, copy_evals_from=copy_evals_from, cassettes_from=cassettes_from)
    except DemoBuildError as e:
        console.print(f"[red]Error:[/red] {escape(str(e))}")
        raise typer.Exit(1) from None
    finally:
        llm_log.setLevel(level)
    c = rep.counts
    console.print(
        f"[bold]Demo home ready:[/bold] {escape(str(rep.home))} "
        f"(as of {rep.as_of:%a %b %d %Y %H:%M} UTC)"
    )
    console.print("Applications: " + ", ".join(f"{k} {v}" for k, v in sorted(rep.statuses.items())))
    console.print(
        f"{c['triage_results']} triaged emails, {c['pending_suggestions']} pending suggestions, "
        f"{c['drafts']} drafts, {c['agent_tasks']} agent tasks, {c['open_questions']} open "
        f"question(s), {c['bounces']} bounces, {c['went_quiet']} went quiet, {c['runs']} runs, "
        f"{rep.findings} monitor finding(s)"
    )
    console.print(
        f"LLM: {rep.llm['cassette_hits']} cassette hits, {rep.llm['fake_calls']} rule-based "
        f"answers, {rep.llm['faults_injected']} injected faults; model cost shown "
        f"${rep.llm['model_cost_usd']:.4f} (actual spend $0)"
    )
    if copy_evals_from is not None:
        console.print(f"Eval runs copied: {rep.evals_copied}")
        for s in rep.evals_skipped:
            console.print(f"  [yellow]skipped[/yellow] {escape(s)}")
    for n in rep.notes:
        console.print(f"[dim]note:[/dim] {escape(n)}")
    console.print(f"Serve it: jobpilot dashboard --home {escape(str(home))}")
