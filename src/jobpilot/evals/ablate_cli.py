"""``jobpilot eval week | ablate | model-table``: the recruiting week and one-change ablations."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.markup import escape
from rich.table import Table

from jobpilot.config import load_config
from jobpilot.evals import cli as _cli
from jobpilot.evals.cli import _fail, console, eval_app

AB_MODES = ("fake", "replay", "live")


def _sim_transport(mode: str, max_usd: float, cap_usd: float | None):
    """live: the SDK (or a test's transport) metered against ``sim_spend.json`` under a
    hard cap; anything else: nothing (replay never calls a transport)."""
    if mode != "live":
        return None
    if cap_usd is None:
        _fail("live mode needs --cap-usd (the CTO-approved budget); nothing was called")
    from jobpilot.evals.ablate import sim_home
    from jobpilot.evals.finetune.budget import Budget, MeteredTransport
    from jobpilot.evals.finetune.data import private_home

    ledger = Budget(private_home(sim_home()) / "sim_spend.json", cap_usd=cap_usd)
    return MeteredTransport(ledger, step="sim-ablate", inner=_cli.eval_transport(), max_usd=max_usd)


def _check_mode(mode: str) -> None:
    if mode not in AB_MODES:
        _fail(f"--mode must be one of {', '.join(AB_MODES)}")


def _cassettes(mode: str, cassettes: Path | None) -> Path | None:
    from jobpilot.evals.ablate import sim_home

    if mode == "fake":
        return None
    return cassettes or sim_home() / "cassettes"


@eval_app.command("week")
def week_cmd(
    seed: int = typer.Option(1, "--seed"),
    trial: int = typer.Option(0, "--trial", min=0),
    fault_rate: float = typer.Option(0.1, "--fault-rate", min=0.0, max=0.5),
    companies: int | None = typer.Option(None, "--companies", min=1, max=16,
                                         help="Storylines (default: one per arc)"),
    paraphrase: bool = typer.Option(False, "--paraphrase", help="Reworded emails (live/replay)"),
    no_retry: bool = typer.Option(
        False, "--no-retry", help="In-call retries off (LLM, Gmail, calendar)"
    ),
    no_judge: bool = typer.Option(False, "--no-judge"),
    triage_model: str | None = typer.Option(None, "--triage-model"),
    agent_model: str | None = typer.Option(None, "--agent-model"),
    judge_model: str | None = typer.Option(None, "--judge-model"),
    mode: str = typer.Option("fake", "--mode", help="fake | replay | live"),
    cassettes: Path | None = typer.Option(None, "--cassettes"),
    max_usd: float = typer.Option(2.0, "--max-usd", min=0.0),
    cap_usd: float | None = typer.Option(None, "--cap-usd", help="Live: hard cap (sim_spend.json)"),
    out: Path | None = typer.Option(None, "--out", help="Write the full result as JSON"),
) -> None:
    """One simulated recruiting week, graded on end-to-end task completion."""
    import dataclasses
    import tempfile

    from jobpilot.evals.ablate import baseline_setting, run_week, week_config
    from jobpilot.evals.fake_llm import ProfiledFakeLLM, SimClock

    _check_mode(mode)
    cfg = load_config()
    s = baseline_setting(cfg)
    s = dataclasses.replace(
        s,
        **{k: v for k, v in (("triage_model", triage_model), ("agent_model", agent_model),
                             ("judge_model", judge_model)) if v},
        retry="off" if no_retry else "on",
    )  # fmt: skip
    if paraphrase and mode == "fake":
        _fail("--paraphrase needs a real LLM (--mode live or replay)")
    sim = week_config(seed, fault_rate=fault_rate, companies=companies,
                      retry=not no_retry, judge=not no_judge, paraphrase=paraphrase)  # fmt: skip
    clock = transport = None
    tmp = None
    if mode == "fake":
        clock = SimClock()
        transport = ProfiledFakeLLM(seed=trial, clock=clock)
        tmp = tempfile.TemporaryDirectory(prefix="jp-week-")
        cdir = Path(tmp.name)
    else:
        from jobpilot.evals.ablate import RealCalls

        metered = _sim_transport(mode, max_usd, cap_usd)
        transport = RealCalls(metered) if metered is not None else None
        cdir = _cassettes(mode, cassettes) / "week" / f"seed-{seed}" / f"trial-{trial}"
    try:
        result = run_week(cfg, s, sim, trial, mode=mode, cassette_dir=cdir,
                          transport=transport, clock=clock, name="week")  # fmt: skip
    finally:
        if tmp:
            tmp.cleanup()
    if transport is not None and getattr(transport, "exhausted", None):
        _fail(f"spend cap reached mid-week; this week is void: {transport.exhausted}")
    if mode != "fake" and transport is not None:
        console.print(f"Live spend: ${transport.inner.cost:.4f} ({transport.inner.calls} calls)")
    w = result["week"]
    table = Table(title=f"Recruiting week (seed {seed}, trial {trial}, {mode})")
    for col in ("storyline", "arc", "drafts", "status", "nag", "unsafe", "complete"):
        table.add_column(col)
    for key, t in w["tasks"].items():
        table.add_row(
            escape(key), t["arc"], f"{t['drafts']} (want {t['expected_drafts'][0]}-"
            f"{t['expected_drafts'][1]})", f"{t['actual_status']} (want {t['expected_status']})",
            str(t["nag_drafts"]), escape(", ".join(t["unsafe"])) or "-",
            "yes" if t["scores"]["task_complete"] else "[red]no[/red]",
        )  # fmt: skip
    console.print(table)
    console.print(json.dumps({**w["summary"], "cost_usd": result["cost_usd"]}, indent=1))
    if mode == "fake":
        console.print(
            "[yellow]fake LLM: invented model behavior, for checking the harness only[/yellow]"
        )
    if out:
        out.write_text(json.dumps({k: v for k, v in result.items() if k != "stories"},
                                  indent=1, default=str))  # fmt: skip
        console.print(f"Wrote {escape(str(out))}")


@eval_app.command("ablate")
def ablate_cmd(
    factors: str = typer.Option(
        "triage_model,agent_model,judge_model,triage_prompt,agent_prompt,retry",
        "--factors",
        help="Comma-separated: triage_model, agent_model, judge_model, triage_prompt, "
        "agent_prompt, retry",
    ),
    seeds: int = typer.Option(3, "--seeds", min=1, max=20, help="Distinct simulated weeks"),
    k: int = typer.Option(1, "--k", min=1, max=10, help="Trials per week"),
    fault_rate: float = typer.Option(0.1, "--fault-rate", min=0.0, max=0.5),
    companies: int | None = typer.Option(None, "--companies", min=1, max=16,
                                         help="Tasks per week (default: one per arc)"),
    seed_start: int = typer.Option(1, "--seed-start", min=0),
    arms: str | None = typer.Option(None, "--arms", help="Only these arms, e.g. "
                                    "'triage_model=claude-haiku-5-5,retry=off'"),
    baseline: str | None = typer.Option(None, "--baseline", help="Baseline overrides, e.g. "
                                        "'agent_model=claude-sonnet-5-5'"),
    paraphrase: bool = typer.Option(False, "--paraphrase", help="Reworded emails (live/replay)"),
    mode: str = typer.Option("fake", "--mode", help="fake | replay | live"),
    cassettes: Path | None = typer.Option(None, "--cassettes"),
    concurrency: int = typer.Option(4, "--concurrency", min=1, max=16),
    no_judge: bool = typer.Option(False, "--no-judge"),
    max_usd: float = typer.Option(5.0, "--max-usd", min=0.0, help="Live: limit for this run"),
    cap_usd: float | None = typer.Option(None, "--cap-usd", help="Live: hard cap (sim_spend.json)"),
    out: Path = typer.Option(Path("ablation-out"), "--out", help="Output directory"),
) -> None:
    """Vary exactly one factor at a time against the baseline on the recruiting week."""
    from jobpilot.evals.ablate import (
        AblateOptions,
        analyze,
        parse_assignments,
        run_ablation,
        write_outputs,
    )

    _check_mode(mode)
    try:
        only, base = (parse_assignments(arms) if arms else None), parse_assignments(baseline)
    except Exception as e:  # noqa: BLE001
        _fail(str(e))
    transport = _sim_transport(mode, max_usd, cap_usd)
    opts = AblateOptions(
        factors=[f.strip() for f in factors.split(",") if f.strip()],
        seeds=list(range(seed_start, seed_start + seeds)),
        k=k,
        fault_rate=fault_rate,
        companies=companies,
        mode=mode,
        cassette_root=_cassettes(mode, cassettes),
        transport_factory=(lambda: transport) if mode == "live" else None,
        concurrency=concurrency,
        judge=not no_judge,
        paraphrase=paraphrase,
        baseline_overrides=base,
        only_arms=only,
    )
    try:
        record = run_ablation(load_config(), opts, progress=lambda m: console.print(escape(m)))
    except Exception as e:  # noqa: BLE001
        _fail(str(e))
    paths = write_outputs(record, out)
    an = analyze(record)
    table = Table(title=f"One-change ablation ({record['llm']})")
    for col in ("arm", "metric", "baseline", "arm value", "diff [95% CI]", "verdict"):
        table.add_column(col)
    for a in an["arms"]:
        p = a["primary"]
        if p is None:
            table.add_row(escape(a["arm"]), "-", "-", "-", "-", "no data")
            continue
        table.add_row(
            escape(a["arm"]), p["metric"], f"{p['baseline']:.3f}", f"{p['arm']:.3f}",
            f"{p['diff']:+.3f} [{p['ci'][0]:+.3f}, {p['ci'][1]:+.3f}]", p["verdict"],
        )  # fmt: skip
    console.print(table)
    if record["stopped"]:
        console.print(f"[yellow]Stopped early: {escape(record['stopped'])}[/yellow]")
    if transport is not None:
        console.print(f"Live spend this run: ${transport.cost:.4f} ({transport.calls} calls)")
    for name, p in paths.items():
        console.print(f"{name}: {escape(str(p))}")


@eval_app.command("model-table")
def model_table_cmd(
    source: Path = typer.Argument(..., help="An ablation.json written by `jobpilot eval ablate`"),
    out: Path | None = typer.Option(None, "--out", help="Directory (default: next to the source)"),
) -> None:
    """The per-step model-choice table (markdown + JSON) from an ablation record."""
    from jobpilot.evals.model_table import model_table, model_table_markdown

    if not source.exists():
        _fail(f"no such file: {source}")
    table = model_table(json.loads(source.read_text()))
    d = out or source.parent
    d.mkdir(parents=True, exist_ok=True)
    (d / "model_table.json").write_text(json.dumps(table, indent=1, default=str))
    md = model_table_markdown(table)
    (d / "model_table.md").write_text(md)
    console.print(md)
