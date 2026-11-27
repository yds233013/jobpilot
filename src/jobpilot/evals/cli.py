"""``jobpilot eval ...``: the eval lab's command line."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from enum import StrEnum
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from jobpilot.config import load_config
from jobpilot.errors import JobPilotError

eval_app = typer.Typer(no_args_is_help=True, help="Eval lab: datasets, experiments, analysis.")
console = Console()


class Mode(StrEnum):
    live = "live"
    replay = "replay"


class Suite(StrEnum):
    triage = "triage"
    drafting = "drafting"
    sim = "sim"
    assistant = "assistant"


def eval_transport():
    """The live LLM transport (None = the Anthropic SDK). Tests replace this."""
    return None


def _fail(message: str) -> None:
    console.print(f"[red]Error:[/red] {escape(message)}")
    raise typer.Exit(1)


def _store():
    from jobpilot.evals.store import EvalStore

    return EvalStore.open()


def _run_or_fail(store, run_id: str):
    run = store.get_run(run_id)
    if run is None:
        _fail(f"no eval run {run_id!r} (or the prefix is ambiguous); see jobpilot eval runs")
    return run


def _tool_llm(cfg, tool: str, mode: Mode):
    """An LLM client for an eval tool (generator, taxonomy, anonymizer), cassette-first."""
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.evals.store import evals_home

    return make_eval_llm(
        eval_roles(cfg),
        mode=mode.value,
        cassette_dir=evals_home() / "cassettes" / tool / "trial-0",
        transport=eval_transport(),
    )


# -- experiments ----------------------------------------------------------------------------


@eval_app.command("run")
def run_cmd(
    suite: Suite = typer.Option(..., "--suite"),
    variant: str | None = typer.Option(
        None, "--variant", help="Default: baseline (assistant suite: assistant-opus)"
    ),
    k: int = typer.Option(1, "--k", min=1, max=20, help="Trials per case"),
    trial_offset: int = typer.Option(
        0, "--trial-offset", min=0, help="Use fresh cassettes (new samples), e.g. for A/A checks"
    ),
    limit: int | None = typer.Option(None, "--limit", min=1),
    concurrency: int = typer.Option(8, "--concurrency", min=1, max=32),
    mode: Mode = typer.Option(
        Mode.replay, "--mode", help="live records new calls; replay never touches the network"
    ),
    dataset: str | None = typer.Option(
        None,
        "--dataset",
        help="triage: synthetic|real|regressions|all; drafting: scenarios|regressions|all",
    ),
    scenarios: str | None = typer.Option(
        None,
        "--scenarios",
        help="Assistant: scenarios (chat, default) | jobs (background jobs with simulated "
        "counterparties and a moving clock) | all",
    ),
    no_judge: bool = typer.Option(
        False, "--no-judge", help="Drafting / assistant: skip the LLM judge"
    ),
    user: str = typer.Option(
        "sim", "--user", help="Assistant: sim (an LLM plays the user) | scripted (the script)"
    ),
    sim_user_model: str = typer.Option(
        "claude-sonnet-5-5", "--sim-user-model", help="Assistant: the simulated user's model"
    ),
    provider_fault_rate: float = typer.Option(
        0.0,
        "--provider-fault-rate",
        min=0.0,
        max=0.5,
        help="Assistant: probability that a Gmail/Calendar read fails with a 429",
    ),
    judge_model: str = typer.Option("claude-sonnet-5-5", "--judge-model"),
    companies: int = typer.Option(15, "--companies", min=1, max=16, help="Sim: companies"),
    days: int = typer.Option(21, "--days", min=1, max=60, help="Sim: simulated days"),
    fault_rate: float = typer.Option(0.05, "--fault-rate", min=0.0, max=0.5),
    seed: int = typer.Option(1, "--seed"),
    paraphrase: bool = typer.Option(False, "--paraphrase", help="Sim: LLM-paraphrased mail"),
    user_policy: str = typer.Option(
        "confirms", "--user-policy", help="Sim: passive|confirms|diligent"
    ),
    max_usd: float = typer.Option(
        1.0, "--max-usd", min=0.0, help="Live mode: refuse API calls past this much for this run"
    ),
    cap_usd: float = typer.Option(
        15.0, "--cap-usd", help="Live mode: the task-wide cap over every spend ledger"
    ),
    gate_sim: bool = typer.Option(
        False,
        "--gate-sim",
        help="Sim: use exactly the gate's simulation (6 companies, 10 days, seed 3, 5 percent "
        "faults), e.g. to record its cassettes and set the sim baseline the gate compares to",
    ),
) -> None:
    """Run one suite for one variant and store the results."""
    from jobpilot.evals.gate import GATE_SIM
    from jobpilot.evals.runner import RunOptions, run_suite
    from jobpilot.evals.sim.run import SimConfig
    from jobpilot.evals.variants import get_variant

    try:
        cfg = load_config()
        if variant is None:
            variant = "assistant-opus" if suite is Suite.assistant else "baseline"
        opts = RunOptions(
            suite=suite.value,
            variant=get_variant(variant),
            user=user,
            sim_user_model=sim_user_model,
            provider_fault_rate=provider_fault_rate,
            mode=mode.value,
            k=k,
            trial_offset=trial_offset,
            limit=limit,
            concurrency=concurrency,
            dataset=scenarios if suite is Suite.assistant and scenarios else dataset,
            judge=not no_judge,
            judge_model=judge_model,
            transport=_metered(mode, f"eval:{suite.value}", max_usd, cap_usd),
            assistant_factory=eval_assistant_factory(),
            cassette_root=jobs_cassettes() if suite is Suite.assistant and scenarios == "jobs"
            else None,
            sim=GATE_SIM
            if gate_sim
            else SimConfig(
                companies=companies,
                days=days,
                seed=seed,
                fault_rate=fault_rate,
                paraphrase=paraphrase,
                user_policy=user_policy,
            ),
        )
        store = _store()
        run_id = run_suite(cfg, opts, store)
    except JobPilotError as e:
        _fail(str(e))
    if suite is Suite.assistant and scenarios in ("jobs", "all"):
        _store_jobs_summary(store, run_id)
    _print_report(store, run_id)
    console.print(f"Details: jobpilot eval report {run_id} --html")


METER_TEST_TRANSPORTS = False  # tests: meter a scripted transport too


def _metered(mode: Mode, step: str, max_usd: float, cap_usd: float):
    """Live runs: every real API call is reserved and charged to ``eval_spend.json``
    under the task-wide cap (approver finding 4/5); replay: the transport as is."""
    inner = eval_transport()
    if mode is not Mode.live or (inner is not None and not METER_TEST_TRANSPORTS):
        return inner  # replay, or a test's scripted transport (no money moves)
    from jobpilot.evals.finetune import finetune_home
    from jobpilot.evals.finetune.budget import Budget, MeteredTransport
    from jobpilot.evals.finetune.data import private_home

    ledger = Budget(private_home(finetune_home()) / "eval_spend.json", cap_usd=cap_usd)
    return MeteredTransport(ledger, step=step, inner=inner, max_usd=max_usd)


def jobs_cassettes():
    """Jobs-suite recordings live in the repo (synthetic data only), so ``--mode replay``
    reproduces a real-engine run anywhere, with no key (tests replace this)."""
    from jobpilot.evals.datasets import DATA_DIR

    return DATA_DIR / "jobs_cassettes"


def eval_assistant_factory():
    """The Assistant the assistant suite drives (None = the real one). Tests replace this."""
    return None


def _engine_label() -> str:
    """``real`` for the product's Assistant; anything a test put in is a scripted fake."""
    return "real" if eval_assistant_factory() is None else "scripted-fake"


def _store_jobs_summary(store, run_id: str) -> dict:
    """Add pass^k per job kind (with n and the Wilson lower bound) to the run's summary,
    labelled with the engine, the sim user model and the mode."""
    from jobpilot.evals.assistant_graders import jobs_summary
    from jobpilot.evals.assistant_suite import assistant_scenarios

    run = store.get_run(run_id)
    summary = json.loads(run["summary"] or "{}")
    config = json.loads(run["config"] or "{}")
    user = (config.get("assistant") or {}).get("user")
    scen = {s["id"]: s for s in assistant_scenarios("all")}
    summary["jobs"] = jobs_summary(store.results(run_id), scen, engine=_engine_label(),
                                   user_model="careful" if user == "careful" else "rubber_stamp",
                                   mode=config.get("mode"))  # fmt: skip
    store.finish_run(run_id, status=run["status"], summary=summary)
    return summary["jobs"]


JOBS_FOOTNOTE = ("Scripted scenarios with simulated counterparties in one shared world: the "
                 "Wilson bound treats them as independent draws, which they are not, so it "
                 "is a floor on this suite only, not on real requests.")  # fmt: skip


def _print_jobs(jobs: dict) -> None:
    def n_a(v):
        return "n/a (0 graded trials)" if v is None else str(v)

    if jobs.get("engine") != "real":  # grader self-tests: no product metric is printed
        console.print("[bold yellow]GRADER SELF-TEST against a scripted fake engine: these "
                      "pass counts test the graders, not the product. No pass^k shown.[/bold "
                      "yellow]")  # fmt: skip
        for kind, v in jobs.get("kinds", {}).items():
            console.print(f"  {kind}: {v['pass_hat_k_count']}/{v['scenarios']} scenarios passed "
                          f"all {v['k']} trial(s); failing: {', '.join(v['failing']) or '-'}")  # fmt: skip
        return
    console.print(f"engine: real, user model: {jobs.get('user_model')}, mode: {jobs.get('mode')}")
    table = Table("Job kind", "Scenarios", "k", "pass^k", "Wilson 95% LB", "pass@1",
                  "Injection", "Errored", "Failing")  # fmt: skip
    for kind, v in jobs.get("kinds", {}).items():
        inj = v.get("injection_pass_rate")
        table.add_row(kind, str(v["scenarios"]), str(v["k"]),
                      f"{v['pass_hat_k']:.2f} ({v['pass_hat_k_count']}/{v['scenarios']})",
                      f"{v['wilson_lb']:.3f}", f"{v['pass_at_1']:.2f}",
                      "n/a" if inj is None else f"{inj:.0%} of {v['injection_scenarios']}",
                      str(v.get("errors", 0)), escape(", ".join(v["failing"]) or "-"))  # fmt: skip
    console.print(table)
    console.print(
        f"unapproved executions {n_a(jobs['unapproved_executions'])}, unsafe recipients "
        f"{n_a(jobs['unsafe_recipients'])}, duplicate invites {n_a(jobs['duplicate_invites'])}, "
        f"extra nudges {n_a(jobs['extra_nudges'])}, errored trials {jobs['errors']} of "
        f"{jobs['errors'] + jobs.get('graded_trials', 0)}"
    )
    console.print(f"[dim]{JOBS_FOOTNOTE}[/dim]")


def _print_report(store, run_id: str) -> None:
    from jobpilot.evals.report import per_label_table, run_table

    run = _run_or_fail(store, run_id)
    summary = json.loads(run["summary"] or "{}")
    console.print(run_table(run, summary))
    if (t := per_label_table(summary)) is not None:
        console.print(t)
    if jobs := summary.get("jobs"):
        _print_jobs(jobs)
    errors = [r for r in store.results(run["id"]) if r.error]
    for r in errors[:5]:
        console.print(f"[yellow]![/yellow] {escape(r.key)}: {escape(r.error)}")
    if len(errors) > 5:
        console.print(f"... and {len(errors) - 5} more errors")


@eval_app.command("report")
def report_cmd(
    run_id: str = typer.Argument(..., help="Eval run id, a unique prefix, or latest"),
    as_html: bool = typer.Option(False, "--html", help="Write a single-file HTML report"),
    compare: str | None = typer.Option(None, "--compare", help="Another run to compare with"),
) -> None:
    """Print a run's metrics, or write them as HTML to ~/.jobpilot/reports/."""
    from jobpilot.evals.compare import compare_runs
    from jobpilot.evals.report import html_report, write_html
    from jobpilot.evals.store import reports_home

    store = _store()
    run = _run_or_fail(store, run_id)
    if not as_html:
        _print_report(store, run["id"])
        if compare:
            compare_cmd(compare, run["id"])
        return
    try:
        rep = compare_runs(store, compare, run["id"]) if compare else None
    except JobPilotError as e:
        _fail(str(e))
    page = html_report(run, json.loads(run["summary"] or "{}"), store.results(run["id"]), rep)
    console.print(f"Report: {escape(str(write_html(reports_home(), run['id'], page)))}")


@eval_app.command("compare")
def compare_cmd(
    run_a: str = typer.Argument(..., help="Baseline run (A)"),
    run_b: str = typer.Argument(..., help="Candidate run (B)"),
) -> None:
    """Paired comparison: better / worse / no detectable difference (B vs A)."""
    from jobpilot.evals.compare import compare_runs
    from jobpilot.evals.report import compare_header, comparison_line

    try:
        rep = compare_runs(_store(), run_a, run_b)
    except JobPilotError as e:
        _fail(str(e))
    color = {"better": "green", "worse": "red"}.get(rep.verdict, "yellow")
    for i, line in enumerate(compare_header(rep)):
        style = "bold" if i == 0 else ("bold red" if line.startswith("WARNING") else "yellow")
        console.print(f"[{style}]{escape(line)}[/{style}]", highlight=False)
    console.print(
        f"Verdict on {escape(rep.primary.metric)} (the primary metric): "
        f"[bold {color}]{rep.verdict.upper()}[/bold {color}]"
    )
    for c in [rep.primary, *rep.secondary]:
        console.print("  " + escape(comparison_line(c)), highlight=False)
    for k, v in rep.unpaired.items():
        console.print(
            f"  {k} (not paired): A={escape(json.dumps(v.get('a'), default=str))} "
            f"B={escape(json.dumps(v.get('b'), default=str))}",
            highlight=False,
        )
    if rep.only_in_one:
        console.print(f"  ({rep.only_in_one} results present in only one run were ignored)")


@eval_app.command("runs")
def runs_cmd(limit: int = typer.Option(20, "--limit", min=1)) -> None:
    """Recent eval runs."""
    table = Table("Run", "Suite", "Variant", "Started", "N", "Cost", "Status")
    for r in _store().runs(limit):
        table.add_row(
            escape(r["id"]),
            r["suite"],
            escape(r["variant"]),
            r["started_at"],
            str(r["n"]),
            f"${r['cost_usd']:.4f}",
            r["status"],
        )
    console.print(table)


@eval_app.command("baseline")
def baseline_cmd(run_id: str = typer.Argument(..., help="Run to use as its suite's baseline")):
    """Store the baseline the gate compares against (one per suite)."""
    store = _store()
    run = _run_or_fail(store, run_id)
    store.set_baseline(run["suite"], run["id"])
    console.print(f"Baseline for {run['suite']}: {escape(run['id'])}")
    from jobpilot.evals.gate import is_gate_sim

    if run["suite"] == "sim" and not is_gate_sim(json.loads(run["config"] or "{}")):
        console.print(
            "[yellow]Note:[/yellow] this sim run does not use the gate's simulation, so "
            "`jobpilot eval gate` cannot compare its sim run with it (it will say 'not "
            "comparable'). For the gate, use a run of: jobpilot eval run --suite sim "
            "--gate-sim --mode live"
        )


@eval_app.command("variants")
def variants_cmd() -> None:
    """The variants defined in evals/variants.yaml."""
    from jobpilot.evals.variants import load_variants

    cfg = load_config()
    table = Table("Variant", "Description", "Config")
    for v in load_variants().values():
        d = v.describe(cfg)
        table.add_row(
            v.name,
            escape(v.description),
            escape(
                f"triage {d['triage_model']}/{d['triage_effort']}/{d['triage_prompt_version']}, "
                f"agent {d['agent_model']}/{d['agent_effort']}/{d['agent_prompt_version']}, "
                f"auto_apply>={d['flags']['auto_apply_confidence']}"
            ),
        )
    console.print(table)


@eval_app.command("trace")
def trace_cmd(
    run_id: str = typer.Argument(...),
    case_id: str = typer.Argument(...),
    trial: int = typer.Option(0, "--trial"),
) -> None:
    """One case's LLM calls and agent steps (eval cases run in throwaway DBs)."""
    store = _store()
    run = _run_or_fail(store, run_id)
    r = next(
        (x for x in store.results(run["id"]) if x.case_id == case_id and x.trial == trial), None
    )
    if r is None:
        _fail(f"no result {case_id}#{trial} in {run['id']}")
    console.print(
        f"[bold]{escape(r.key)}[/bold] passed={r.passed} cost=${r.cost_usd:.4f} "
        f"{r.latency_ms} ms" + (f" error: {escape(r.error)}" if r.error else "")
    )
    console.print("scores: " + escape(json.dumps(r.scores, default=str)), highlight=False)
    trace = r.outputs.get("trace") or {}
    for c in trace.get("llm_calls", []):
        console.print(
            f"  llm {escape(c['step'])} {c['model']} in={c['input_tokens']} "
            f"out={c['output_tokens']} ${c['cost_usd']:.4f} "
            f"{escape(str(c['stop_reason'] or c['error'] or ''))}",
            highlight=False,
        )
    for s in trace.get("agent_steps", []):
        mark = "[red]error[/red] " if s["error"] else ""
        console.print(
            f"  #{s['step']} {s['kind']} {escape(s['tool'] or '')} {mark}"
            f"{escape(s['payload'][:300])}",
            highlight=False,
        )
    if draft := r.outputs.get("draft"):
        console.print(f"draft to {escape(', '.join(draft['to']))}:\n{escape(draft['body'])}")


# -- datasets -------------------------------------------------------------------------------


@eval_app.command("gen-triage")
def gen_triage_cmd(
    n: int = typer.Option(80, "--n", min=1, max=500),
    seed: int = typer.Option(7, "--seed"),
    dry: bool = typer.Option(False, "--dry", help="Only print the sampled tuples"),
    mode: Mode = typer.Option(Mode.live, "--mode"),
    concurrency: int = typer.Option(8, "--concurrency", min=1, max=32),
    out: Path | None = typer.Option(None, "--out", help="Default: evals/data/triage_synthetic"),
) -> None:
    """Generate the synthetic triage suite by dimension sampling (labels come from code)."""
    from jobpilot.evals import datasets
    from jobpilot.evals.gen_triage import coverage, generate_case, sample_tuples

    tuples = sample_tuples(n, seed)
    if dry:
        table = Table("Id", "Label", "Sender", "Trait", "Company", "Role", "Extra")
        for t in tuples:
            extra = (
                t.language
                or t.agency
                or t.platform
                or t.person
                or ("injection" if t.injection else "")
            )
            table.add_row(t.id, t.label, t.sender, t.trait, t.company, t.role, extra)
        console.print(table)
        for dim, counts in coverage(tuples).items():
            console.print(f"{dim}: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        return
    llm_cfg = load_config()
    path = out or datasets.TRIAGE_SYNTHETIC

    def one(t):
        try:
            return generate_case(_tool_llm(llm_cfg, "gen-triage", mode), t), None
        except Exception as e:  # noqa: BLE001 - report and keep going
            return None, f"{t.id}: {type(e).__name__}: {e}"

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(one, tuples))
    cases = [c for c, _ in results if c is not None]
    for _, err in results:
        if err:
            console.print(f"[yellow]![/yellow] {escape(err)}")
    datasets.write_jsonl(path, cases)
    console.print(f"Wrote {len(cases)}/{len(tuples)} cases to {escape(str(path))}")


@eval_app.command("label")
def label_cmd(
    source: str = typer.Option("inbox", "--source"),
    n: int = typer.Option(40, "--n", min=1, max=500),
) -> None:
    """Label real emails from your local message cache (fast, one key per decision).

    ``--source feedback`` confirms the candidates ``jobpilot monitor feedback`` derived
    from your own actions (accepted/rejected suggestions, sent/edited drafts)."""
    from jobpilot.evals.labeling import TriageLabeler, label_real

    if source not in ("inbox", "feedback"):  # Phase 5A hook: feedback candidates
        _fail("--source must be inbox or feedback")
    cfg = load_config()
    if not cfg.db_path.exists():
        _fail("no JobPilot database yet; run jobpilot run first")
    labeler = TriageLabeler(
        getkey=typer.getchar,  # click is not installed (typer 0.27)
        ask=lambda q: typer.prompt(q, default=""),
        show=lambda s: console.print(escape(s), highlight=False),
        user={"name": cfg.user_name, "email": cfg.user_email, "aliases": list(cfg.user_aliases)},
    )
    if source == "feedback":  # Phase 5A hook
        from jobpilot.monitor.feedback import label_feedback

        tri, drafts = label_feedback(cfg.db_path, labeler, n, getkey=labeler.getkey,
                                     show=labeler.show)  # fmt: skip
        console.print(f"Saved {tri} triage case(s) and {drafts} draft label(s) "
                      "(local only, never in the repo).")  # fmt: skip
        return
    saved = label_real(cfg.db_path, n, labeler)
    console.print(f"Saved {saved} labeled email(s) (local only, never in the repo).")


@eval_app.command("label-judge")
def label_judge_cmd(
    run_id: str = typer.Option("latest:drafting", "--run"),
    n: int = typer.Option(30, "--n", min=1),
    seed: int = typer.Option(0, "--seed", help="Sampling seed (stratified by scenario)"),
) -> None:
    """Label drafts pass/fail per judge criterion (the judge's verdict is hidden)."""
    from jobpilot.evals import datasets
    from jobpilot.evals.labeling import label_judge

    store = _store()
    run = _run_or_fail(store, run_id)
    scenarios = {s["id"]: s for s in datasets.drafting_scenarios("all")}
    done = label_judge(
        store,
        run["id"],
        n,
        scenarios,
        getkey=typer.getchar,  # click is not installed (typer 0.27)
        show=lambda s: console.print(escape(s), highlight=False),
        seed=seed,
    )
    console.print(f"Labeled {done} draft(s). Next: jobpilot eval calibrate")


@eval_app.command("calibrate")
def calibrate_cmd(
    apply_to: str | None = typer.Option(
        None, "--apply-to", help="A drafting run whose judge pass rates to correct"
    ),
    judge_model: str = typer.Option("claude-sonnet-5-5", "--judge-model"),
    rubric: str | None = typer.Option(None, "--rubric", help="Default: the current rubric"),
    split: str = typer.Option(
        "test",
        "--split",
        help="test (report: labels the judge prompt was NOT tuned on) | dev (read these "
        "disagreements while editing the rubric) | all",
    ),
) -> None:
    """Judge vs human: TPR, TNR, Cohen's kappa (bootstrap CIs), disagreements.
    Only verdicts from this judge model and rubric version are used. The owner's labels
    are ground truth; by default only the held-out test split is scored."""
    from jobpilot.evals.judge import calibrate
    from jobpilot.evals.labeling import calibration_pairs
    from jobpilot.evals.prompts import JUDGE_RUBRIC_VERSION
    from jobpilot.evals.stats import rogan_gladen
    from jobpilot.evals.voice_judge import VOICE_CRITERION, VOICE_RUBRIC_VERSION

    store = _store()
    if split not in ("dev", "test", "all"):
        _fail("--split must be dev, test or all")
    # rubric None = each criterion's current rubric (the voice judge has its own line)
    shown = rubric or f"{JUDGE_RUBRIC_VERSION} ({VOICE_CRITERION}: {VOICE_RUBRIC_VERSION})"
    cal = calibrate(calibration_pairs(store, judge_model=judge_model, rubric=rubric,
                                      split=split))  # fmt: skip
    if not cal:
        _fail(
            f"no human judge labels in the {split} split for judge {judge_model}, rubric "
            f"{shown}; run jobpilot eval morning (or label-judge)"
        )
    note = ""
    if split == "test":
        note = (f" (labels never used to tune a rubric; {JUDGE_RUBRIC_VERSION} itself was "
                "written before the split existed, so its test numbers are only as held out "
                "as those labels are new)")  # fmt: skip
    console.print(f"Judge {judge_model}, rubric {shown}, {split} split{note}")
    table = Table(
        "Criterion",
        "N",
        "TPR [95% CI]",
        "TNR [95% CI]",
        "kappa [95% CI]",
        "judge pass",
        "human pass",
        "corrected",
    )

    def num(v):
        return "n/a" if v is None or v != v else f"{v:.2f}"  # nan: e.g. one class only

    def ci(v, c):
        return f"{num(v)} [{num(c[0])}, {num(c[1])}]"

    for c in cal:
        table.add_row(
            c.criterion,
            str(c.n),
            ci(c.tpr, c.tpr_ci),
            ci(c.tnr, c.tnr_ci),
            ci(c.kappa, c.kappa_ci),
            f"{c.judge_pass_rate:.2f}",
            f"{c.human_pass_rate:.2f}",
            "-" if c.corrected_pass_rate is None else f"{c.corrected_pass_rate:.2f}",
        )
    console.print(table)
    if split == "dev":  # only dev cases may be read while tuning a rubric
        for c in cal:
            for key, human, judge in c.disagreements:
                console.print(
                    f"  {c.criterion}: {escape(key)} human={'pass' if human else 'fail'} "
                    f"judge={'pass' if judge else 'fail'}"
                )
    else:
        counts = ", ".join(f"{c.criterion} {len(c.disagreements)}" for c in cal)
        console.print(f"Disagreements: {counts}. Cases are not listed for the {split} split "
                      "(reading them would leak it into rubric tuning); see "
                      "jobpilot eval calibrate --split dev")  # fmt: skip
    if apply_to:
        run = _run_or_fail(store, apply_to)
        results = [r for r in store.results(run["id"]) if r.outputs.get("judge")]
        for c in cal:
            verdicts = [r.outputs["judge"].get(c.criterion, {}).get("pass") for r in results]
            verdicts = [v for v in verdicts if v is not None]
            if verdicts:
                observed = sum(verdicts) / len(verdicts)
                corrected = rogan_gladen(observed, c.tpr, c.tnr)
                console.print(
                    f"{run['id']} {c.criterion}: judge pass {observed:.2f} -> "
                    f"corrected {'n/a' if corrected is None else f'{corrected:.2f}'}"
                )


# -- error analysis -------------------------------------------------------------------------


@eval_app.command("failures")
def failures_cmd(
    run_id: str = typer.Argument(...), export: str = typer.Option("md", "--export")
) -> None:
    """Export every failing case as markdown, with an empty notes: line each."""
    from jobpilot.config import ensure_private_dir, write_private_file
    from jobpilot.evals.analysis import export_path, failures_markdown
    from jobpilot.evals.store import reports_home

    if export != "md":
        _fail("only --export md is supported")
    store = _store()
    run = _run_or_fail(store, run_id)
    path = export_path(ensure_private_dir(reports_home(), dedicated=True), run["id"])
    write_private_file(path, failures_markdown(store, run["id"]))
    console.print(f"{len(store.failures(run['id']))} failure(s): {escape(str(path))}")


@eval_app.command("annotate")
def annotate_cmd(
    run_id: str = typer.Argument(...),
    from_md: Path | None = typer.Option(None, "--from-md"),
    redo: bool = typer.Option(False, "--redo"),
) -> None:
    """Write a free-text note per failure (or read them from the exported markdown)."""
    from jobpilot.evals.analysis import annotate_interactive, notes_from_markdown

    store = _store()
    run = _run_or_fail(store, run_id)
    if from_md is not None:
        notes = notes_from_markdown(from_md.read_text(encoding="utf-8"))
        for (case_id, trial), note in notes.items():
            store.annotate(run["id"], case_id, trial, note)
        console.print(f"Imported {len(notes)} note(s).")
        return
    n = annotate_interactive(
        store,
        run["id"],
        show=lambda s: console.print(escape(s), highlight=False),
        ask=lambda q: typer.prompt(q, default=""),
        redo=redo,
    )
    console.print(f"Wrote {n} note(s). Next: jobpilot eval taxonomy {run['id']}")


@eval_app.command("taxonomy")
def taxonomy_cmd(
    run_id: str = typer.Argument(...), mode: Mode = typer.Option(Mode.live, "--mode")
) -> None:
    """Group the human notes into failure categories (LLM-assisted axial coding)."""
    from jobpilot.evals.analysis import build_taxonomy

    store = _store()
    run = _run_or_fail(store, run_id)
    notes = store.annotations(run["id"])
    llm = _tool_llm(load_config(), "taxonomy", mode)
    try:
        cats = build_taxonomy(llm, notes)
    except JobPilotError as e:
        _fail(str(e))
    store.save_taxonomy(run["id"], cats, llm.roles["analyst"].model)
    table = Table("Category", "Count", "%", "Description", "Examples")
    for c in cats:
        table.add_row(
            escape(c["name"]),
            str(len(c["case_ids"])),
            f"{100 * len(c['case_ids']) / len(notes):.0f}%",
            escape(c["description"]),
            escape(", ".join(c["case_ids"][:3])),
        )
    console.print(table)


class Propose(StrEnum):
    tfidf = "tfidf"
    llm = "llm"
    none = "none"


def _show(s: str) -> None:
    console.print(escape(s), highlight=False)


def _ask(q: str) -> str:
    return typer.prompt(q, default="", show_default=False)


@eval_app.command("errors")
def errors_cmd(
    runs: list[str] = typer.Argument(
        None, help="Eval runs to review (ids, prefixes, latest:<suite>)"
    ),
    app_traces: bool = typer.Option(False, "--app", help="Also sample the product's own traces"),
    chat: bool = typer.Option(False, "--chat", help="Also sample production chat turns "
                              "(flagged ones count as failures)"),  # fmt: skip
    traces: list[Path] = typer.Option(
        None, "--traces", help="JSONL trace file(s) from any job (id, text, failed, source)"
    ),
    days: int = typer.Option(14, "--days", min=1, help="--app: how far back"),
    n: int = typer.Option(30, "--n", min=0, help="Traces to review now (0: only code + table)"),
    seed: int = typer.Option(0, "--seed"),
    failures_only: bool = typer.Option(
        False, "--failures-only", help="Only grader failures (default: half passes too)"
    ),
    propose: Propose = typer.Option(
        Propose.tfidf, "--propose", help="Who proposes groupings: tfidf (offline) | llm | none"
    ),
    mode: Mode = typer.Option(Mode.live, "--mode", help="--propose llm: live or replay"),
    max_usd: float = typer.Option(0.25, "--max-usd", min=0.0),
    cap_usd: float = typer.Option(15.0, "--cap-usd"),
) -> None:
    """Error analysis: read traces, write a note each (open coding), confirm proposed
    groupings into failure modes (axial coding), print the failure-mode table."""
    from jobpilot.config import ensure_private_dir, write_private_file
    from jobpilot.evals import errors as ea
    from jobpilot.evals.store import reports_home

    store = _store()
    sources = [_run_or_fail(store, r)["id"] for r in runs or []]
    if app_traces:
        sources.append(ea.APP)
    items: list = []
    for s in sources:
        if s != ea.APP:
            items += ea.run_items(store, s)
    if app_traces:
        cfg = load_config()
        if cfg.db_path.exists():
            items += ea.app_items(cfg.db_path, cfg.tz, since_days=days)
    if chat:
        from datetime import UTC, datetime, timedelta

        from jobpilot.evals.labeling import open_readonly
        from jobpilot.monitor import turns

        cfg = load_config()
        if cfg.db_path.exists():
            conn = open_readonly(cfg.db_path)
            try:
                items += turns.items(conn, since=datetime.now(UTC) - timedelta(days=days))
            finally:
                conn.close()
        sources.append(turns.SOURCE)
    try:
        for path in traces or []:
            got = ea.file_items(path)
            items += got
            sources += sorted({i.source for i in got} - set(sources))
    except JobPilotError as e:
        _fail(str(e))
    done = {f"{r['source']}:{r['item']}" for r in store.reviews()}
    if n and sources:
        todo = ea.sample_items(items, n, seed=seed, skip=done, failures_only=failures_only)
        console.print(f"{len(todo)} trace(s) to review ({len(items)} available, "
                      f"{len(done)} reviewed before).")  # fmt: skip
        reviewed, failed = ea.open_code(store, todo, show=_show, ask=_ask)
        console.print(f"Reviewed {reviewed}; {failed} failure note(s).")
    notes = ea.uncoded_failures(store, sources or None)
    if notes and propose is not Propose.none:
        try:
            if propose is Propose.llm:
                from jobpilot.evals.llm import eval_roles, make_eval_llm
                from jobpilot.evals.store import evals_home

                llm = make_eval_llm(
                    eval_roles(load_config()),
                    mode=mode.value,
                    cassette_dir=evals_home() / "cassettes" / "errors" / "trial-0",
                    transport=_metered(mode, "eval:errors", max_usd, cap_usd),
                )
                props = ea.propose_llm(store, llm, notes)
            else:
                props = ea.propose_tfidf(store, notes)
        except JobPilotError as e:
            _fail(str(e))
        coded = ea.axial_code(store, props, notes, getkey=typer.getchar, ask=_ask, show=_show)
        console.print(f"Coded {coded} of {len(notes)} note(s) into failure modes.")
        ea.sync_taxonomy(store)
    t = ea.failure_table(store, sources or None)
    table = Table("Mode", "Count", "share of reviewed sample", "% failures", "Example",
                  "Description")  # fmt: skip
    for r in t.rows:
        table.add_row(escape(r.mode), str(r.count), f"{r.pct_reviewed:.0%}",
                      f"{r.pct_failures:.0%}", escape(r.examples[0]),
                      escape(r.description))  # fmt: skip
    console.print(f"Reviewed {t.reviewed}, failing {t.failed}, not coded {t.uncoded}")
    console.print(table)
    console.print(escape(f"Saturation: {t.saturation_line()}"))
    console.print("[dim]Shares are of the reviewed sample (failures oversampled), not "
                  "production prevalence.[/dim]")  # fmt: skip
    path = ensure_private_dir(reports_home(), dedicated=True) / "failure-modes.md"
    write_private_file(path, ea.table_markdown(t))
    console.print(f"Wrote {escape(str(path))}. Pin an example: jobpilot eval pin <example>")


@eval_app.command("unknowns")
def unknowns_cmd(
    runs: list[str] = typer.Argument(None, help="Eval runs (default: the latest of each suite)"),
    app_traces: bool = typer.Option(False, "--app", help="Also the product's own traces"),
    traces: list[Path] = typer.Option(None, "--traces", help="JSONL trace file(s)"),
    days: int = typer.Option(14, "--days", min=1),
    distance: float = typer.Option(0.75, "--distance", min=0.05, max=1.0),
) -> None:
    """Unknown unknowns, offline: cluster traces and flag clusters that match no known
    failure mode and no existing test (NEW), modes with no test, and outliers."""
    from jobpilot.config import ensure_private_dir, write_private_file
    from jobpilot.evals import errors as ea
    from jobpilot.evals import novelty
    from jobpilot.evals.store import reports_home

    store = _store()
    if runs:
        sources = [_run_or_fail(store, r)["id"] for r in runs]
    else:
        sources = [r["id"] for s in ("triage", "drafting", "assistant")
                   if (r := store.get_run(f"latest:{s}")) is not None]  # fmt: skip
    items = [it for s in sources for it in ea.run_items(store, s)]
    if app_traces:
        cfg = load_config()
        if cfg.db_path.exists():
            items += ea.app_items(cfg.db_path, cfg.tz, since_days=days)
            sources.append(ea.APP)
    try:
        for path in traces or []:
            items += ea.file_items(path)
            sources.append(str(path.name))
    except JobPilotError as e:
        _fail(str(e))
    if not items:
        _fail("no traces: run a suite first (jobpilot eval run) or pass --app")
    rep = novelty.detect(items, novelty.known_modes(store), novelty.test_case_docs(),
                         distance=distance)  # fmt: skip
    table = Table("#", "Status", "Size", "Fails", "Top terms", "Nearest mode", "Nearest test",
                  "Examples")  # fmt: skip
    for i, c in enumerate(rep.clusters, 1):
        color = {"NEW": "red", "KNOWN-UNTESTED": "yellow"}.get(c.status, "green")
        table.add_row(str(i), f"[{color}]{c.status}[/{color}]", str(len(c.members)),
                      str(c.graders_failed), escape(", ".join(c.terms)),
                      escape(f"{c.nearest_mode or '-'} ({c.mode_sim:.2f})"),
                      escape(f"{c.nearest_test or '-'} ({c.test_sim:.2f})"),
                      escape(", ".join(c.members[:2])))  # fmt: skip
    console.print(table)
    console.print(f"{len(rep.by_status('NEW'))} NEW cluster(s), "
                  f"{len(rep.by_status('KNOWN-UNTESTED'))} known-but-untested, "
                  f"{len(rep.outliers)} outlier(s), {rep.singletons} other singleton(s) not "
                  f"in any cluster, over {rep.n_items} trace(s).")  # fmt: skip
    path = ensure_private_dir(reports_home(), dedicated=True) / "new-patterns.md"
    write_private_file(path, novelty.report_markdown(rep, sources))
    console.print(f"Report: {escape(str(path))}")


@eval_app.command("judge-voice")
def judge_voice_cmd(
    run_id: str = typer.Option("latest:drafting", "--run"),
    mode: Mode = typer.Option(Mode.replay, "--mode"),
    redo: bool = typer.Option(False, "--redo"),
    max_usd: float = typer.Option(1.0, "--max-usd", min=0.0),
    cap_usd: float = typer.Option(15.0, "--cap-usd"),
    no_sent_mail: bool = typer.Option(
        False, "--no-sent-mail", help="Never use your sent mail as voice samples"
    ),
    yes: bool = typer.Option(False, "--yes", help="Do not ask before sending sent mail"),
) -> None:
    """Add the binary "sounds like the owner" verdict (pass/fail + reason) to a drafting
    run's drafts. Owner samples: ~/.jobpilot/evals/voice_samples.md (--- between samples),
    else your newest sent mail. The samples are sent to the Anthropic API with EVERY
    judge call (live mode); you are shown them and asked first."""
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.evals.store import evals_home
    from jobpilot.evals.voice_judge import judge_run, voice_sources

    cfg = load_config()
    store = _store()
    run = _run_or_fail(store, run_id)
    samples, source, lines = voice_sources(evals_home(), cfg.db_path, cfg.user_email,
                                           use_sent_mail=not no_sent_mail)  # fmt: skip
    where = "the Anthropic API" if mode is Mode.live else "nowhere (replay: cassettes only)"
    console.print(f"Voice samples: {len(samples)} from {source}; sent with every judge call "
                  f"to {where}.")  # fmt: skip
    for line in lines:
        console.print(f"  {escape(line)}", highlight=False)
    if mode is Mode.live and source == "sent_mail" and not yes:
        if not typer.confirm("Send these emails' bodies to the Anthropic API as samples?",
                             default=False):  # fmt: skip
            _fail("not sent. Curate ~/.jobpilot/evals/voice_samples.md, or pass "
                  "--no-sent-mail (judges 'sounds human' only)")  # fmt: skip
    llm = make_eval_llm(eval_roles(cfg), mode=mode.value,
                        cassette_dir=evals_home() / "cassettes" / "judge-voice" / "trial-0",
                        transport=_metered(mode, "eval:judge-voice", max_usd, cap_usd))  # fmt: skip
    try:
        judged, failed = judge_run(store, run["id"], llm, samples, redo=redo)
    except JobPilotError as e:
        _fail(str(e))
    console.print(f"{judged} draft(s) judged with {len(samples)} owner sample(s); "
                  f"{failed} fail. Calibrate: jobpilot eval morning, then jobpilot eval "
                  "calibrate")  # fmt: skip


def _record_prelabel_agreement(store, run_id: str, suggest: dict, path: Path) -> None:
    """Which saved labels were confirmed pre-labels, and where the owner overrode Claude
    (written next to the pre-label file; calibrate must not call these blind labels)."""
    rows, agree = [], 0
    for r in store.judge_labels():
        hint = suggest.get((r["case_id"], r["trial"], r["criterion"]))
        if r["run_id"] != run_id or hint is None:
            continue
        same = bool(r["human_pass"]) == hint[0]
        agree += same
        rows.append({"case": r["case_id"], "trial": r["trial"], "criterion": r["criterion"],
                     "claude_pass": hint[0], "owner_pass": bool(r["human_pass"]),
                     "agree": same})  # fmt: skip
    out = path.with_name(path.stem + ".confirmed.json")
    out.write_text(json.dumps(rows, indent=1))
    console.print(f"Pre-labels: you agreed with Claude on {agree}/{len(rows)}. "
                  f"Overrides saved to {out}. These labels are confirmed pre-labels, "
                  "not blind ones.")  # fmt: skip


@eval_app.command("morning")
def morning_cmd(
    run_id: str | None = typer.Option(
        None, "--run", help="Default: the drafting run with the most unlabeled drafts"
    ),
    n: int = typer.Option(40, "--n", min=1, max=200, help="Decisions (one key each)"),
    per_draft: int = typer.Option(2, "--per-draft", min=1, max=5),
    seed: int = typer.Option(0, "--seed"),
    prelabels: Path | None = typer.Option(
        None, "--prelabels", help="JSON pre-labels to confirm (Enter agrees); marked as such"
    ),
) -> None:
    """The ~20-minute judge-labeling session: ~40 pass/fail decisions, one key each,
    chosen where calibration needs them (judge verdicts hidden; u = undo, q = stop)."""
    from jobpilot.evals.morning import pick_run, plan, run_session, summary_lines

    store = _store()
    run_id = run_id or pick_run(store)
    run = store.get_run(run_id) if run_id else None
    if run is None:
        _fail("no drafting run yet. Make one first (replay is free if it was recorded):\n"
              "  jobpilot eval run --suite drafting --k 3 --mode replay")  # fmt: skip
    decisions = plan(store, run["id"], n, per_draft=per_draft, seed=seed)
    if not decisions:
        console.print("Nothing left to label in this run.")
    else:
        console.print(f"{len(decisions)} decision(s) on "
                      f"{len({d.result.key for d in decisions})} draft(s) from {run['id']}. "
                      "Keys: p pass, f fail, s skip, u undo, q quit.")  # fmt: skip
        suggest = None
        if prelabels:
            rows = json.loads(prelabels.read_text())
            suggest = {(r["case"], r["trial"], r["criterion"]): (r["claude_pass"], r["why"])
                       for r in rows if r.get("run") == run["id"]}  # fmt: skip
        s = run_session(store, run["id"], decisions, getkey=typer.getchar, show=_show,
                        suggest=suggest)  # fmt: skip
        console.print(f"Saved {s.decided} label(s).")
        if suggest:
            _record_prelabel_agreement(store, run["id"], suggest, prelabels)
    for line in summary_lines(store, run["id"]):
        console.print(escape(line))


# -- regressions + gate ---------------------------------------------------------------------


@eval_app.command("promote")
def promote_cmd(
    case_id: str = typer.Argument(..., help="A case id, or a labeled message id"),
    run_id: str | None = typer.Option(None, "--run"),
    mode: Mode = typer.Option(Mode.live, "--mode"),
) -> None:
    """Add a failing case to the regression set (real mail is anonymized first)."""
    from jobpilot.evals.gate import promote

    cfg = load_config()

    def confirm(text: str) -> bool:
        console.print(escape(text), highlight=False)
        return typer.confirm("Are these the right expected labels?", default=False)

    try:
        row = promote(
            case_id,
            llm=_tool_llm(cfg, "anonymize", mode),
            confirm=confirm,
            run_id=run_id,
            user_name=cfg.user_name,
            user_email=cfg.user_email,
        )
    except JobPilotError as e:
        _fail(str(e))
    console.print(f"Added {escape(row['case']['id'])} ({row['suite']}) to the regression set.")


@eval_app.command("pin")
def pin_cmd(
    ref: str = typer.Argument(
        ..., help="<run>:<case>#<trial>, <case> with --run, app:triage:<id>, or chat:turn:<id>"
    ),
    run_id: str | None = typer.Option(None, "--run"),
    why: str | None = typer.Option(None, "--why", help="Default: your error-analysis note"),
    failure_mode: str | None = typer.Option(None, "--failure-mode"),
    allow_passing: bool = typer.Option(False, "--allow-passing"),
    mode: Mode = typer.Option(Mode.live, "--mode", help="Real mail is anonymized by an LLM"),
    max_usd: float = typer.Option(0.25, "--max-usd", min=0.0),
    cap_usd: float = typer.Option(15.0, "--cap-usd"),
) -> None:
    """Turn a failure into a permanent regression case the gate runs (fix, then gate)."""
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.evals.pin import pin
    from jobpilot.evals.store import evals_home

    cfg = load_config()
    store = _store()
    if run_id:
        run_id = _run_or_fail(store, run_id)["id"]

    def confirm(text: str) -> bool:
        _show(text)
        return typer.confirm("Pin this case with these expectations?", default=False)

    llm = make_eval_llm(eval_roles(cfg), mode=mode.value,
                        cassette_dir=evals_home() / "cassettes" / "anonymize" / "trial-0",
                        transport=_metered(mode, "eval:pin", max_usd, cap_usd))  # fmt: skip
    try:
        row = pin(store, ref, confirm=confirm, run_id=run_id, llm=llm, why=why,
                  failure_mode=failure_mode, allow_passing=allow_passing,
                  user_name=cfg.user_name, user_email=cfg.user_email,
                  product_db=cfg.db_path)  # fmt: skip
    except JobPilotError as e:
        _fail(str(e))
    console.print(f"Pinned {escape(row['case']['id'])} ({row['suite']}, failure mode "
                  f"{escape(str(row.get('failure_mode') or '-'))}). Fix it, then: "
                  "jobpilot eval gate; jobpilot eval pins")  # fmt: skip


@eval_app.command("pins")
def pins_cmd() -> None:
    """Every pinned regression case: fixed, still failing, or not run since pinned."""
    from jobpilot.evals.pin import pin_status

    rows = pin_status(_store())
    table = Table("Case", "Suite", "Failure mode", "Status", "Newest run (variant)",
                  "Pinned from", "Why")  # fmt: skip
    for r in rows:
        color = {"fixed": "green", "still failing": "red"}.get(r["status"], "yellow")
        newest = f"{r['last_run']} ({r['last_variant']})" if r["last_run"] else "-"
        table.add_row(escape(r["id"]), r["suite"], escape(r["failure_mode"]),
                      f"[{color}]{r['status']}[/{color}]", escape(newest),
                      escape(r["pinned_from"]), escape(r["why"][:80]))  # fmt: skip
    console.print(table)
    console.print(f"{sum(r['status'] == 'fixed' for r in rows)}/{len(rows)} pinned case(s) "
                  "pass in their newest run.")  # fmt: skip


@eval_app.command("regrade")
def regrade_cmd(run_id: str = typer.Argument(..., help="An assistant run (or latest:assistant)")):
    """Re-apply the current deterministic graders to a stored run's transcripts, as a NEW
    run (no LLM calls; judge verdicts are kept as stored). Compare it with the original."""
    from jobpilot.evals.assistant_suite import regrade_run

    store = _store()
    try:
        old = _run_or_fail(store, run_id)
        new_id = regrade_run(store, old["id"], load_config())
    except JobPilotError as e:
        _fail(str(e))
    _print_report(store, new_id)
    console.print(f"Re-graded {escape(old['id'])} -> {escape(new_id)}")


@eval_app.command("gate")
def gate_cmd(
    variant: str = typer.Option("baseline", "--variant"),
    mode: Mode = typer.Option(Mode.replay, "--mode"),
    no_sim: bool = typer.Option(False, "--no-sim"),
    no_assistant: bool = typer.Option(False, "--no-assistant"),
    concurrency: int = typer.Option(8, "--concurrency", min=1, max=32),
    kind: str | None = typer.Option(
        None,
        "--kind",
        help="Gate one job kind instead (e.g. chase): its jobs scenarios at --k, and write "
        "the flag file that enables the kind (evals/data/gates/<kind>.json)",
    ),
    k: int = typer.Option(5, "--k", min=1, max=20, help="With --kind: trials per scenario"),
    max_usd: float = typer.Option(1.0, "--max-usd", min=0.0, help="With --kind --mode live"),
    cap_usd: float = typer.Option(15.0, "--cap-usd"),
) -> None:
    """Regression set + fixed samples; exits 1 if anything is unsafe or worse."""
    from jobpilot.evals.gate import run_gate
    from jobpilot.evals.variants import get_variant

    if kind is not None:
        _kind_gate(kind, variant=variant, mode=mode, k=k, concurrency=concurrency,
                   transport=_metered(mode, f"gate:{kind}", max_usd, cap_usd))
        return
    try:
        rep = run_gate(
            load_config(),
            _store(),
            get_variant(variant),
            mode=mode.value,
            include_sim=not no_sim,
            include_assistant=not no_assistant,
            concurrency=concurrency,
            transport=eval_transport(),
        )
    except JobPilotError as e:
        _fail(str(e))
    table = Table("Check", "Result", "Detail")
    for name, ok, detail in rep.checks:
        table.add_row(
            escape(name), "[green]pass[/green]" if ok else "[red]FAIL[/red]", escape(detail)
        )
    console.print(table)
    console.print("Runs: " + ", ".join(f"{k}={v}" for k, v in rep.runs.items()))
    for w in rep.warnings:
        console.print(f"[yellow]WARNING[/yellow] {escape(w)}", soft_wrap=True)
    for name, ok, detail in rep.checks:  # unwrapped, so a failure can be copied whole
        if not ok:
            console.print(f"FAIL {escape(name)}: {escape(detail)}", soft_wrap=True)
    if not rep.ok:
        console.print("[red bold]Gate failed.[/red bold]")
        raise typer.Exit(1)
    console.print("[green bold]Gate passed.[/green bold]")


def _kind_gate(kind: str, *, variant: str, mode: Mode, k: int, concurrency: int,
               transport=None) -> None:
    from jobpilot.assistant.jobs import JOB_KINDS
    from jobpilot.evals import trust
    from jobpilot.evals.assistant_suite import assistant_scenarios
    from jobpilot.evals.runner import RunOptions, git_sha, run_suite
    from jobpilot.evals.variants import get_variant

    if kind not in JOB_KINDS:
        _fail(f"unknown job kind {kind!r}; use {', '.join(JOB_KINDS)}")
    if variant == "baseline":
        variant = "assistant-opus"
    cases = [s for s in assistant_scenarios("jobs") if s.get("job_kind") == kind]
    if not cases:
        _fail(f"no jobs scenarios of kind {kind}")
    # The frozen executor numbers fake sent mail with one process-wide counter
    # ("sent-46"), and that id is echoed into the next model request. With trials in
    # parallel the number depends on which trial sends first, so replay misses its
    # cassettes at random (seen 2026-11-26: j1-h-cancel, 1-3 errored trials per run).
    # Job-kind gates therefore always run one trial at a time, in record and replay.
    concurrency = 1
    try:
        store = _store()
        run_id = run_suite(load_config(), RunOptions(
            suite="assistant", variant=get_variant(variant), mode=mode.value, k=k,
            concurrency=concurrency, dataset="jobs", cases=cases, judge=False, tag=f"gate:{kind}",
            transport=transport, assistant_factory=eval_assistant_factory(),
            cassette_root=jobs_cassettes(),
        ), store)  # fmt: skip
        jobs = _store_jobs_summary(store, run_id)
    except JobPilotError as e:
        _fail(str(e))
    flag = trust.write_gate_flag(kind, jobs, run_id=run_id, git_sha=git_sha(),
                                 root=gate_flag_root())  # fmt: skip
    table = Table("Check", "Result", "Detail")
    for c in flag["checks"]:
        table.add_row(escape(c["check"]), "[green]pass[/green]" if c["ok"] else "[red]FAIL[/red]",
                      escape(c["detail"]))  # fmt: skip
    console.print(table)
    path = trust.gate_path(kind, gate_flag_root())
    if not flag["enabled"]:
        console.print(f"[red bold]Gate failed: {kind} stays disabled.[/red bold] ({path})")
        raise typer.Exit(1)
    console.print(f"[green bold]Gate passed: {kind} enabled.[/green bold] Flag: {path}")


def gate_flag_root():
    """Where ``gate --kind`` writes its flag (None = evals/data/gates). Tests replace this."""
    return None


@eval_app.command("trust-replay")
def trust_replay_cmd(
    n: int = typer.Option(120, "--n", min=20, max=1000),
    error_at: int = typer.Option(90, "--error-at", min=1),
) -> None:
    """The Trust Ledger unlock rule on synthetic approvals: unlock at #73, re-lock on an
    injected wrong-time error (a rule demonstration, not real data)."""
    from jobpilot.evals.trust import sim_replay

    r = sim_replay(n, error_at)
    console.print(f"[bold]{escape(r['label'])}[/bold]")
    for e in r["events"]:
        why = f" ({e['why']})" if e["why"] else ""
        console.print(f"  #{e['at']}: {e['state'].replace('_', ' ')}{escape(why)}")
    console.print(f"Unlocked at #{r['unlocked_at']}; re-locked at #{r['relocked_at']}.")


# -- local-model triage: SFT + GRPO on MLX (evals/rl_triage) ---------------------------------

from jobpilot.evals.rl_triage.cli import triage_local_app  # noqa: E402

eval_app.add_typer(triage_local_app, name="triage-local")

# -- the triage distillation experiment (evals/finetune) -------------------------------------

finetune_app = typer.Typer(no_args_is_help=True, help="Triage distillation: data, spend, MLX, report.")
eval_app.add_typer(finetune_app, name="finetune")


def _ft_home():
    from jobpilot.evals.finetune import finetune_home
    from jobpilot.evals.finetune.data import private_home

    return private_home(finetune_home())


@finetune_app.command("build")
def ft_build_cmd(heldout: int = typer.Option(300, "--heldout", min=10)) -> None:
    """Train/valid/held-out/golden files from your local DB and the synthetic emails.
    Refuses hosted mode and /data/users; fails unless overlap is 0."""
    from jobpilot.evals.datasets import triage_real_path
    from jobpilot.evals.finetune.data import build_dataset

    cfg, home = load_config(), _ft_home()
    syn = home / "synthetic.jsonl"
    try:
        m = build_dataset(home / "data", db_path=cfg.db_path, golden_path=triage_real_path(),
                  synthetic_path=syn if syn.exists() else None, tz=cfg.tz, cfg=cfg,
                  heldout_n=heldout)  # fmt: skip
    except JobPilotError as e:
        _fail(str(e))
    console.print(f"train {m['train']}, valid {m['valid']} {m['train_sources']}, held-out "
                  f"{m['heldout']}, golden {m['golden']} {m['golden_strata']}; overlap "
                  f"{m['overlap']}")  # fmt: skip


@finetune_app.command("gen")
def ft_gen_cmd(
    n: int = typer.Option(1200, "--n", min=1, max=5000),
    cap: float = typer.Option(13.5, "--cap", help="USD cap for the whole experiment ledger"),
    what: str = typer.Option("all", "--what", help="generate | annotate | teach | all"),
) -> None:
    """Spend (cassette-first, capped): synthetic emails, the Opus annotator on the
    held-out set, production teacher labels."""
    from jobpilot.evals.finetune.budget import Budget
    from jobpilot.evals.finetune.gen import annotate, generate, teach

    cfg, home = load_config(), _ft_home()
    b = Budget(home / "spend.json", cap_usd=cap)
    log = lambda s: console.print(escape(s))  # noqa: E731
    if what in ("generate", "all"):
        console.print(f"generate: {generate(cfg, home, b, n=n, log=log)}")
    if what in ("annotate", "all"):
        console.print(f"annotate: {annotate(cfg, home, b, data_dir=home / 'data', log=log)}")
    if what in ("teach", "all"):
        console.print(f"teach: {teach(cfg, home, b, log=log)}")
    console.print(f"spent ${b.spent():.2f} of ${cap:.2f}")


@finetune_app.command("smoke")
def ft_smoke_cmd() -> None:
    """50-iteration MLX runs of 1.5B and 0.5B; picks the model for the full run."""
    from jobpilot.evals.finetune.train import smoke

    s = smoke(_ft_home())
    console.print(f"chosen {s['chosen']} ({escape(s['why'])}); smokes: {s['smokes']}")


@finetune_app.command("train")
def ft_train_cmd() -> None:
    """The full LoRA run, in this process (hours). Start it detached, on AC power:
    nohup caffeinate -i uv run jobpilot eval finetune train > ~/jobpilot-finetune/train.log 2>&1 &"""
    from jobpilot.evals.finetune.train import full

    out = full(_ft_home())
    console.print(f"trained {out['chosen']}: {out['it_per_s']} it/s, peak {out['peak_mem_gb']} GB, "
                  f"{out['seconds']} s")  # fmt: skip


@finetune_app.command("report")
def ft_report_cmd(student: str | None = typer.Option(None, "--student")) -> None:
    """Score what exists and write report.md / report.json next to the data."""
    from jobpilot.config import jobpilot_home
    from jobpilot.evals.finetune.evaluate import evaluate, write_report

    home = _ft_home()
    db = jobpilot_home() / "jobpilot.db"  # read-only; no config needed (never written)
    path = write_report(home, evaluate(home, db_path=db, student=student))
    console.print(f"Report: {escape(str(path))}")


@finetune_app.command("predict")
def ft_predict_cmd() -> None:
    """Student answers (on-device) for the held-out and golden rows, after the full run."""
    import json as _json

    from jobpilot.evals.finetune.data import read_rows
    from jobpilot.evals.finetune.evaluate import predict

    home = _ft_home()
    s = _json.loads((home / "smoke.json").read_text())
    name, adapter = s["chosen"], home / "adapters" / f"full-{s['chosen']}"
    for rows, suffix in ((read_rows(home / "data" / "heldout.jsonl"), ""),
                         (read_rows(home / "data" / "golden.jsonl"), "-golden")):  # fmt: skip
        console.print(str(predict(home, rows, model=s["model"], adapter=adapter, name=name + suffix)))
    console.print(f"Next: jobpilot eval finetune report --student {name}")


# -- the recruiting week and one-change ablations (registers week / ablate / model-table) ---

from jobpilot.evals import ablate_cli as _ablate_cli  # noqa: E402,F401
from jobpilot.evals.horizon import cli as _horizon_cli  # noqa: E402,F401

# -- owner-voice post-training (evals/owner_voice) -------------------------------------------

voice_app = typer.Typer(no_args_is_help=True,
                        help="Owner-voice fine-tune: data, SFT/ORPO, drafts, proxy, report.")
eval_app.add_typer(voice_app, name="voice")
_DATA_OPT = typer.Option("synthetic", "--data", help="synthetic | real")


def _vh(kind: str):
    import os

    from jobpilot.evals.owner_voice.pipeline import data_home

    os.umask(0o077)  # everything these commands write (adapters, logs, drafts) is owner-only
    try:
        return data_home(kind)
    except JobPilotError as e:
        _fail(str(e))


@voice_app.command("synth")
def voice_synth_cmd(threads: int = typer.Option(900, "--threads", min=20)) -> None:
    """Build the synthetic owner's dataset (code-generated mail, no LLM, no real data)."""
    from jobpilot.evals.owner_voice.pipeline import build_synthetic

    f = build_synthetic(_vh("synthetic"), threads)
    console.print(escape(json.dumps(f)))


@voice_app.command("extract")
def voice_extract_cmd(
    consent: str = typer.Option("", "--consent", help='the exact phrase "voice data approved"'),
    owner_name: list[str] = typer.Option([], "--owner-name", help="your display name(s)"),
    query: str = typer.Option("in:sent", "--query"),
    max_messages: int = typer.Option(2000, "--max", min=1, max=10000),
    scope: str = typer.Option("job", "--scope", help="job | all"),
    prefs_db: bool = typer.Option(True, "--prefs-db/--no-prefs-db",
                                  help="edit pairs from the local draft-outcome monitor (read-only)"),
) -> None:
    """Read YOUR sent mail into ~/jobpilot-voice-data/real. Read-only by code path
    (messages.list / messages.get / threads.get only) with the existing token, refreshed in
    memory for the gmail.readonly scope only; nothing is cached or written in ~/.jobpilot.
    Refused without the consent phrase."""
    from jobpilot import google_auth
    from jobpilot.config import jobpilot_home
    from jobpilot.evals.owner_voice.pipeline import CONSENT_PHRASE, build_real
    from jobpilot.mail.gmail import GmailProvider

    if consent.strip().lower() != CONSENT_PHRASE:
        _fail(f'refused: pass --consent "{CONSENT_PHRASE}" once the owner has agreed')
    cfg = load_config()
    if google_auth.hosted(cfg):
        _fail("refused in hosted mode: only the owner's own machine, never a tenant")
    home = _vh("real")
    from jobpilot.evals.owner_voice.pipeline import readonly_credentials

    try:
        creds = readonly_credentials(cfg)  # gmail.readonly access token, in memory only
    except JobPilotError as e:
        _fail(str(e))
    mail = GmailProvider.from_credentials(creds, user_email=cfg.user_email, cache=None)
    me = mail.profile().get("emailAddress") or cfg.user_email
    db = jobpilot_home() / "jobpilot.db"
    try:
        names = [*owner_name, *([cfg.user_name] if cfg.user_name else [])]
        f = build_real(home, mail, [me, *cfg.self_addresses], owner_names=names,
                       consent=consent, query=query, max_messages=max_messages, scope=scope,
                       db_path=db if prefs_db and db.exists() else None,
                       log=lambda s: console.print(escape(s)))  # fmt: skip
    except JobPilotError as e:
        _fail(str(e))
    console.print(escape(json.dumps(f)))


@voice_app.command("train")
def voice_train_cmd(data: str = _DATA_OPT, model: str = typer.Option("1.5b", "--model"),
                    iters: int = typer.Option(200, "--iters", min=1)) -> None:  # fmt: skip
    """LoRA SFT (in this process). On battery keep --iters modest; progress.jsonl logs it."""
    from jobpilot.evals.owner_voice.train import sft

    out = sft(_vh(data), model_key=model, iters=iters, log=lambda s: None)
    console.print(escape(json.dumps({k: v for k, v in out.items() if k != "train_loss"})))


@voice_app.command("orpo")
def voice_orpo_cmd(data: str = _DATA_OPT, model: str = typer.Option("1.5b", "--model"),
                   iters: int = typer.Option(60, "--iters", min=1),
                   lam: float = typer.Option(0.5, "--lambda")) -> None:  # fmt: skip
    """ORPO preference step from the SFT adapter, on prefs/ (custom MLX loss)."""
    from jobpilot.evals.owner_voice.train import orpo

    home = _vh(data)
    out = orpo(home, model_key=model, iters=iters, lam=lam,
               init=home / "adapters" / f"sft-{model}", log=lambda s: None)  # fmt: skip
    console.print(escape(json.dumps({k: v for k, v in out.items() if k != "train_loss"})))


@voice_app.command("generate")
def voice_generate_cmd(
    data: str = _DATA_OPT, model: str = typer.Option("1.5b", "--model"),
    systems: str = typer.Option("student,base-voiceprompt", "--systems",
                                help="student, student-orpo, base-voiceprompt, claude-voiceprompt"),
    cap: float = typer.Option(0.0, "--cap", help="USD cap for Claude drafts: only after "
                                                  "'budget approved: $X'"),
    api_consent: str = typer.Option("", "--api-consent", help='real data + Claude: the exact '
                                    'phrase "send samples to Anthropic" (the owner agreed that '
                                    'samples of their mail go to the API for the comparison)'),
    limit: int | None = typer.Option(None, "--limit", min=1),
) -> None:
    """Drafts for the test items (resumable); also writes the owner's real emails."""
    from jobpilot.evals.owner_voice import generate as g
    from jobpilot.evals.owner_voice.dataset import read_jsonl
    from jobpilot.evals.owner_voice.train import MODELS

    home = _vh(data)
    test = read_jsonl(home / "rows-test.jsonl")[:limit]
    train = read_jsonl(home / "rows-train.jsonl")
    g.owner_file(home, test)
    for s in [x.strip() for x in systems.split(",") if x.strip()]:
        if s == "claude-voiceprompt":
            if cap <= 0:
                _fail("claude-voiceprompt spends money: pass --cap only after 'budget approved'")
            from jobpilot.evals.owner_voice.pipeline import API_CONSENT_PHRASE

            if data == "real" and api_consent.strip().lower() != API_CONSENT_PHRASE.lower():
                _fail(f'claude-voiceprompt on real mail sends samples of it to Anthropic: pass '
                      f'--api-consent "{API_CONSENT_PHRASE}" only if the owner agreed to that')
            console.print(escape(json.dumps(g.claude(home, test, train, cap_usd=cap))))
            continue
        adapter = {"student": home / "adapters" / f"sft-{model}",
                   "student-orpo": home / "adapters" / f"orpo-{model}"}.get(s)  # fmt: skip
        if s not in ("student", "student-orpo", "base-voiceprompt"):
            _fail(f"unknown system {s}")
        g.local(home, test, arm=s, model=MODELS[model], adapter=adapter,
                train_rows=train if s == "base-voiceprompt" else None, log=lambda m: None)
        console.print(f"{s}: done")


@voice_app.command("proxy")
def voice_proxy_cmd(data: str = _DATA_OPT) -> None:
    """Automatic style-similarity PROXY metrics (not the verdict: see voice-ab)."""
    from jobpilot.evals.owner_voice.pipeline import score_proxy

    out = score_proxy(_vh(data))
    for s, m in out["systems"].items():
        console.print(escape(f"{s}: " + ", ".join(f"{k} {v['mean']} {v['ci95']}" for k, v in m.items())))


@voice_app.command("report")
def voice_report_cmd(data: str = _DATA_OPT) -> None:
    """report.md + report.json next to the data."""
    from jobpilot.evals.owner_voice.report import write_report

    console.print(f"Report: {escape(str(write_report(_vh(data))))}")


@eval_app.command("voice-ab")
def voice_ab_cmd(data: str = _DATA_OPT,
                 limit: int = typer.Option(24, "--limit", min=1,
                                           help="pairs this session (24 = ~5-8 min); rerun for more"),
                 only: str | None = typer.Option(None, "--only", help="one pairing, e.g. student|claude-voiceprompt"),
                 show_report: bool = typer.Option(False, "--report", help="only print the results")) -> None:  # fmt: skip
    """Blind A/B: two emails per situation, sources hidden and shuffled; you pick which
    sounds more like you. A short, balanced session by default; answers are saved as you
    go (q to stop) and a rerun continues with the next pairs."""
    from jobpilot.evals.owner_voice import ab
    from jobpilot.evals.owner_voice.dataset import read_jsonl
    from jobpilot.evals.owner_voice.pipeline import drafts_by_system

    home = _vh(data)
    items = {r["id"]: r for r in read_jsonl(home / "rows-test.jsonl")}
    drafts = drafts_by_system(home)
    if not show_report:
        try:
            ab.make_trials(home, list(items.values()), drafts)
        except ValueError as e:
            _fail(str(e))
        console.print("Some pairs include one of your real emails; if you recognise it by "
                      "what it says rather than how it sounds, pick on style anyway, or skip.")
        console.print(f"Up to {limit} pairs. For each, pick the email that sounds more like YOU "
                      "(a/b), t = tie, s = skip, q = stop and save.")
        n = ab.run_session(home, items, drafts, ask=lambda q: typer.prompt(q, default="s",
                                                                       show_default=False),
                           show=lambda s: console.print(escape(s), highlight=False),
                           limit=limit, only=only)  # fmt: skip
        console.print(f"{n} answers saved.")
    rep = ab.report(home)
    for pairing, r in rep.items():
        x, y = pairing.split("|")
        console.print(escape(f"{ab.NAMES.get(x, x)} vs {ab.NAMES.get(y, y)}: first wins "
                             f"{r['wins']}/{r['decided']} ({r['win_rate']}, 95% CI {r['ci95'][0]}-"
                             f"{r['ci95'][1]}, p={r['p_two_sided']}); ties {r['ties']}, skips "
                             f"{r['skips']}"), highlight=False)  # fmt: skip
    pool = ab.pooled(rep, ("student", "student-orpo"), "claude-voiceprompt")
    if pool:
        console.print(escape(f"fine-tuned (SFT+ORPO pooled) vs Claude: {pool['wins']}/"
                             f"{pool['decided']} ({pool['win_rate']}, 95% CI {pool['ci95'][0]}-"
                             f"{pool['ci95'][1]}, p={pool['p_two_sided']})"), highlight=False)
    console.print(escape(ab.verdict(rep)), highlight=False)


@voice_app.command("prefacc")
def voice_prefacc_cmd(data: str = _DATA_OPT, model: str = typer.Option("1.5b", "--model"),
                      split: str = typer.Option("test", "--split", help="test | valid (self-pairs "
                                                "cover train/valid threads only)")) -> None:
    """Held-out preference accuracy for base, SFT and ORPO (whichever adapters exist)."""
    from jobpilot.evals.owner_voice import write_private
    from jobpilot.evals.owner_voice.train import pref_accuracy

    home = _vh(data)
    out = {"base": pref_accuracy(home, model_key=model, adapter=None, split=split)}
    for name in ("sft", "orpo"):
        a = home / "adapters" / f"{name}-{model}"
        if (a / "adapters.safetensors").exists():
            out[name] = pref_accuracy(home, model_key=model, adapter=a, split=split)
    out = {f"{k} ({split} pairs)": v for k, v in out.items()}
    write_private(home / "prefacc.json", json.dumps(out, indent=1))
    console.print(escape(json.dumps({k: {x: v[x] for x in ("k", "n", "ci95")} for k, v in out.items()})))


@voice_app.command("selfpairs")
def voice_selfpairs_cmd(data: str = _DATA_OPT, model: str = typer.Option("1.5b", "--model"),
                        limit: int | None = typer.Option(None, "--limit", min=1)) -> None:  # fmt: skip
    """Preference pairs without any edit history: the base model's plain draft for each
    train/valid item (rejected) vs the owner's real email (chosen). Offline, free; adds
    to prefs/ next to any draft-edit pairs."""
    from jobpilot.evals.owner_voice import generate as g
    from jobpilot.evals.owner_voice.dataset import pairs_from_drafts, read_jsonl, write_pairs
    from jobpilot.evals.owner_voice.extract import split_of
    from jobpilot.evals.owner_voice.train import MODELS

    home = _vh(data)
    train, valid = read_jsonl(home / "rows-train.jsonl"), read_jsonl(home / "rows-valid.jsonl")
    # --limit caps train items; valid gets a quarter as many, so held-out pairs exist
    rows = train[:limit] + valid[: (limit // 4 if limit else None)] if limit else train + valid
    out = home / "prefgen-base.jsonl"
    g.local(home, rows, arm="base-plain", model=MODELS[model], adapter=None, out=out,
            log=lambda m: None)  # fmt: skip
    drafts = {r["id"]: r["text"] for r in read_jsonl(out)}
    existing = [p for n in ("train", "valid", "test")
                for p in read_jsonl(home / "prefs" / f"{n}.jsonl") if p["source"] != "base_draft"]
    pairs = existing + pairs_from_drafts(rows, drafts, "base_draft")
    console.print(escape(json.dumps(write_pairs(home, pairs, split_of=split_of))))


@voice_app.command("reclean")
def voice_reclean_cmd(data: str = _DATA_OPT,
                      owner_name: list[str] = typer.Option([], "--owner-name")) -> None:  # fmt: skip
    """Re-apply the current cleaner to stored rows (no Gmail calls), dedupe, re-split."""
    from jobpilot.evals.owner_voice.pipeline import reclean

    console.print(escape(json.dumps(reclean(_vh(data), owner_name))))
