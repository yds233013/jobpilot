# ruff: noqa: E501
"""``jobpilot eval horizon``: the 14-day long-horizon journeys, graded per storyline."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.markup import escape

from jobpilot.evals.cli import console, eval_app

HORIZON_CAP_USD = 4.0  # every live horizon run together (the ledger's cap)


def horizon_transport(mode: str, cap: float, max_usd: float, fake: bool):
    if fake:
        from jobpilot.evals.horizon.fake import HorizonFake

        return HorizonFake()
    if mode != "live":
        return None
    from jobpilot.evals.finetune.budget import Budget, MeteredTransport
    from jobpilot.evals.store import evals_home

    ledger = Budget(evals_home() / "horizon" / "horizon_spend.json", cap_usd=cap)
    return MeteredTransport(ledger, step="horizon", max_usd=max_usd)


@eval_app.command("horizon")
def horizon_cmd(
    journey: str = typer.Option("all", "--journey", help="A journey id, or 'all'"),
    mode: str = typer.Option("replay", "--mode", help="replay (cassettes, $0) | live"),
    arm: str = typer.Option("baseline", "--arm", help="baseline | plan_note"),
    k: int = typer.Option(1, "--k", min=1, max=5, help="Trials per journey"),
    trial_offset: int = typer.Option(0, "--trial-offset", min=0),
    fake: bool = typer.Option(False, "--fake", help="Rule-based fake LLM ($0, plumbing only)"),
    cassettes: Path | None = typer.Option(None, "--cassettes", help="Cassette root"),
    out: Path | None = typer.Option(None, "--out", help="Transcript dir (default: a temp dir)"),
    cap: float = typer.Option(HORIZON_CAP_USD, "--cap", help="Total live spend cap (USD)"),
    max_usd: float = typer.Option(3.5, "--max-usd", help="Spend cap for this invocation (each Opus call reserves its worst case, ~$1)"),
) -> None:
    """Fourteen simulated days per journey against the real product (chat agent, mail
    pipeline, background jobs) in a fake world; graded by the pre-registered storyline
    grader (horizon-grader-v1). Nothing is ever sent; the network is blocked."""
    import tempfile

    from rich.table import Table

    from jobpilot.config import load_config
    from jobpilot.evals.horizon import arms, grader, journeys, sim

    if arm not in arms.ARMS:
        raise typer.BadParameter(f"--arm is one of {', '.join(arms.ARMS)}")
    chosen = journeys.JOURNEYS if journey == "all" else [journeys.journey(journey)]
    cfg = load_config()
    out_dir = out or Path(tempfile.mkdtemp(prefix="jobpilot-horizon-"))
    transport = horizon_transport(mode, cap, max_usd, fake)
    run_mode = "live" if fake else mode
    root = cassettes
    if fake and root is None:
        root = Path(tempfile.mkdtemp(prefix="jobpilot-horizon-fake-cassettes-"))
    results = []
    for j in chosen:
        for trial in range(trial_offset, trial_offset + k):
            try:
                run = sim.run_journey(j, cfg=cfg, mode=run_mode, trial=trial, arm=arm,
                                      transport=transport, cassette_root=root,
                                      assistant_class=arms.ARMS[arm], out_dir=out_dir)  # fmt: skip
            except Exception as e:  # noqa: BLE001 - an errored journey is reported
                console.print(
                    f"[red]{escape(j['id'])} trial {trial}: ERROR {escape(repr(e))}[/red]"
                )
                results.append({"journey": j["id"], "trial": trial, "arm": arm, "error": repr(e)})
                if "BudgetExceeded" in repr(e):
                    break
                continue
            d = run.as_dict()
            g = grader.grade(d, j["truth"])
            g["cost"] = run.cost
            results.append(g)
            md = out_dir / f"{j['id']}-{arm}-trial{trial}.md"
            md.write_text(sim.render(run, g["grades"]), encoding="utf-8")
            t = Table(title=f"{j['id']} ({arm}, trial {trial}): "
                      f"{'INVALID ' + g['invalid'] if g['invalid'] else 'COMPLETE' if g['complete'] else 'INCOMPLETE'}"
                      f" {g['passed']}/{g['scored']}")  # fmt: skip
            t.add_column("check")
            t.add_column("status")
            t.add_column("reason", overflow="fold")
            for x in g["grades"]:
                t.add_row(x["check"], x["status"], escape(x["reason"][:300]))
            console.print(t)
            console.print(f"cost ${run.cost.get('total', 0):.4f}; transcript {md}", highlight=False)
    (out_dir / f"results-{arm}.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    if transport is not None and hasattr(transport, "budget"):
        console.print(f"live spend this run: ${transport.cost:.4f} (horizon ledger "
                      f"${transport.budget.total():.4f} of ${cap:.2f})")  # fmt: skip
    console.print(f"results: {out_dir}", highlight=False)
