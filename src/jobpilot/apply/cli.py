"""``jobpilot apply fill | gate | profile``: auto-fill one form (never submits), run the
fixture gate, show the applicant facts and the apply.toml template."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from jobpilot.errors import JobPilotError

apply_app = typer.Typer(no_args_is_help=True,
                        help="Fill job applications in JobPilot's own browser (never submits).")
console = Console()


def _fail(msg: str) -> None:
    console.print(f"[red]Error:[/red] {escape(msg)}")
    raise typer.Exit(1)


@apply_app.command("fill")
def fill_cmd(
    url: str = typer.Argument(..., help="The job posting or application page"),
    dummy: bool = typer.Option(False, "--dummy",
                               help="Type obvious test values (Test User, test@example.com) "
                                    "instead of your profile; no resume unless --resume"),
    resume: Path | None = typer.Option(None, "--resume", help="Resume file (overrides apply.toml)"),
    out: Path | None = typer.Option(None, "--out", help="Screenshot folder "
                                    "(default ~/.jobpilot/apply/screenshots)"),
    ats: str | None = typer.Option(None, "--ats", help="Force greenhouse|lever|ashby|generic"),
    as_json: bool = typer.Option(False, "--json", help="Print the report as JSON"),
    handoff: bool = typer.Option(
        False, "--handoff",
        help="This Mac only: fill in a VISIBLE window (Playwright's own Chromium, a fresh "
             "profile, never your Chrome), then hand it to you to review and click Submit "
             "yourself. Only your real click on the form's visible Submit button can "
             "submit; a page can still disguise its own Submit button as something else, "
             "as on any website. Not supported: forms whose Submit is a script button "
             "(Greenhouse classic)."),
) -> None:
    """Fill the standard fields, leave open questions empty, screenshot, STOP (no submit)."""
    from dataclasses import replace

    from jobpilot.apply.applicant import Applicant, load_applicant
    from jobpilot.apply.filler import fill_application
    from jobpilot.config import ensure_private_dir, jobpilot_home

    if not url.startswith("https://"):
        _fail("give the https:// link of the posting")
    try:
        from jobpilot.apply.applicant import permission_warning

        applicant = Applicant.dummy() if dummy else load_applicant()
        if not dummy and (warning := permission_warning()):
            console.print(f"[yellow]{escape(warning)}[/yellow]")
        if resume is not None:
            applicant = replace(applicant, resume_path=str(resume.expanduser()))
        out_dir = out or ensure_private_dir(jobpilot_home() / "apply" / "screenshots",
                                            dedicated=True)  # fmt: skip
        if handoff:
            _handoff(url, applicant, out_dir, ats, as_json)
            return
        report = fill_application(url, applicant, out_dir, ats=ats)
    except JobPilotError as e:
        _fail(str(e))
        return
    _show(report, as_json)


HANDOFF_TEXT = "Your form is filled. Review it and click Submit yourself."
BLOCKED_TEXT = "Your submit was blocked on this form; finish it in your own browser: {url}"


def _show(report, as_json: bool) -> None:  # noqa: ANN001
    if as_json:
        console.print_json(json.dumps(report.as_dict()))
    else:
        console.print(escape(report.summary()), highlight=False)


def local_mac() -> bool:
    """--handoff opens a window on the owner's screen: never on a server."""
    import os
    import sys

    return sys.platform == "darwin" and not any(
        os.environ.get(k) for k in ("RAILWAY_ENVIRONMENT", "RAILWAY_PROJECT_ID", "JOBPILOT_HOSTED"))


def hosted_mode() -> bool:
    """config.toml's hosted_mode (the hosted app never opens windows). Fails CLOSED: a
    config that can't be read counts as hosted, so --handoff is refused."""
    from jobpilot.config import load_config

    try:
        return bool(load_config().hosted_mode)
    except Exception:  # noqa: BLE001 - unreadable / invalid config: refuse
        return True


def _handoff(url, applicant, out_dir, ats, as_json: bool) -> None:  # noqa: ANN001
    from jobpilot.apply.filler import AutoFiller

    if not local_mac() or hosted_mode():
        _fail("--handoff opens a window on your Mac; it only runs in the local Mac app, "
              "never in hosted mode (and needs a readable config.toml)")  # fmt: skip
        return
    af = AutoFiller(headless=False)  # Playwright's own Chromium, fresh profile, visible
    try:
        report = af.fill(url, applicant, out_dir, ats=ats, handoff=True)
        _show(report, as_json)
        if not report.handed_off or af.handoff is None:
            console.print("Could not hand the window over safely, so it was closed. "
                          f"Finish at {escape(report.url)} in your own browser.")  # fmt: skip
            return
        page_url = report.url
        af.handoff.on_blocked_submit(lambda _u: console.print(
            escape(BLOCKED_TEXT.format(url=page_url)), highlight=False))
        console.print(f"\n[bold]{HANDOFF_TEXT}[/bold]\nJobPilot is no longer touching the "
                      "page. Close the window when you're done.")  # fmt: skip
        af.handoff.wait_closed()  # only waits; no automation call
    finally:
        af.close()



@apply_app.command("gate")
def gate_cmd(as_json: bool = typer.Option(False, "--json")) -> None:
    """Run the local fixture suite (no network): fill accuracy per ATS, never submitted."""
    from jobpilot.apply.filler import ApplyUnavailable
    from jobpilot.apply.gate import render, run_gate

    try:
        g = run_gate()
    except ApplyUnavailable as e:
        _fail(str(e))
        return
    console.print_json(json.dumps(g.as_dict())) if as_json else console.print(
        escape(render(g)), highlight=False)
    raise typer.Exit(0 if g.passed else 1)


@apply_app.command("profile")
def profile_cmd() -> None:
    """Show what would be typed into forms, and the apply.toml template."""
    from jobpilot.apply.applicant import TEMPLATE, load_applicant

    try:
        a = load_applicant()
    except JobPilotError as e:
        _fail(str(e))
        return
    for k, v in a.as_dict().items():
        console.print(f"{k}: {escape(str(v) or '(empty)')}", highlight=False)
    console.print("\nTemplate for ~/.jobpilot/apply.toml:\n")
    console.print(escape(TEMPLATE), highlight=False, markup=False)
