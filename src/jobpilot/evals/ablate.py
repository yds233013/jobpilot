"""``jobpilot eval ablate``: change exactly one thing, measure it end to end, keep what works.

A fixed BASELINE setting (production: triage model, drafting model, judge model, prompt
versions, retry policy) runs the recruiting week (:mod:`jobpilot.evals.sim.week`) on
several seeded weeks, k trials each. Every ARM is the baseline with exactly ONE factor
changed, and runs on the very same weeks, fault seeds and trials, so every task is
paired with itself across arms.

Each arm gets a verdict against the baseline from :mod:`jobpilot.evals.stats` (exact
sign-flip permutation test over clustered tasks + cluster bootstrap CI, a minimum number
of clusters and the minimum detectable effect): ``better``, ``worse``, ``no detectable
difference`` or ``insufficient data``. The primary metric is end-to-end task completion,
except for the judge, which does not change the system (only how it is graded): its arms
are judged on their accuracy on control drafts with known verdicts. The step metric of
the changed factor (triage accuracy, draft obligations, judge accuracy) and secondary
numbers (unsafe actions, cost, faults) are reported with CIs and no verdict.

Modes: ``fake`` (a model-aware fake LLM with invented numbers: tests and dry runs),
``replay`` (recorded cassettes only, offline) and ``live`` (cassette-first, real API
calls metered against a hard spend cap in ``sim_spend.json``).
"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from jobpilot.errors import JobPilotError
from jobpilot.evals.llm import JUDGE_MODEL, eval_roles, make_eval_llm
from jobpilot.evals.sim.run import SimConfig, run_sim, sim_seed
from jobpilot.evals.stats import Comparison, compare_scores
from jobpilot.evals.variants import AGENT_PROMPTS, TRIAGE_PROMPTS, Variant

MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")
FACTORS: dict[str, tuple[str, ...]] = {
    "triage_model": MODELS,
    "agent_model": MODELS,
    "judge_model": MODELS,
    "triage_prompt": tuple(sorted(TRIAGE_PROMPTS)),
    "agent_prompt": tuple(sorted(AGENT_PROMPTS)),
    "retry": ("on", "off"),
}
# The factor's own step, and the metric that measures it.
STEP_OF = {
    "triage_model": "triage",
    "triage_prompt": "triage",
    "agent_model": "drafting",
    "agent_prompt": "drafting",
    "judge_model": "judge",
    "retry": "recovery",
}
MODES = ("fake", "replay", "live")


@dataclass(frozen=True)
class Setting:
    """Everything an arm can vary. Two settings differ in exactly one field per arm."""

    triage_model: str
    agent_model: str
    judge_model: str
    triage_prompt: str
    agent_prompt: str
    retry: str  # on | off: in-call retries on LLM, Gmail and calendar calls

    def variant(self, name: str) -> Variant:
        return Variant(
            name=name,
            triage_model=self.triage_model,
            agent_model=self.agent_model,
            triage_prompt_version=self.triage_prompt,
            agent_prompt_version=self.agent_prompt,
        )

    def diff(self, other: Setting) -> list[str]:
        return [f.name for f in dataclasses.fields(self) if getattr(self, f.name) !=
                getattr(other, f.name)]  # fmt: skip


def baseline_setting(cfg) -> Setting:
    """Production as configured: the config's models, the production prompt versions
    (variant ``baseline``), the eval judge, retries on."""
    base = Variant(name="baseline")
    return Setting(
        triage_model=cfg.triage_model,
        agent_model=cfg.agent_model,
        judge_model=JUDGE_MODEL,
        triage_prompt=base.triage_prompt_version,
        agent_prompt=base.agent_prompt_version,
        retry="on",
    )


@dataclass(frozen=True)
class Arm:
    name: str
    factor: str | None  # None = the baseline
    value: str | None
    setting: Setting


def parse_assignments(text: str | None) -> list[tuple[str, str]]:
    """``"agent_model=claude-sonnet-5-5,retry=off"`` -> [(factor, value), ...], checked."""
    out = []
    for part in (text or "").split(","):
        if not part.strip():
            continue
        f, sep, v = part.strip().partition("=")
        if not sep or f not in FACTORS or v not in FACTORS[f]:
            raise JobPilotError(f"bad assignment {part!r}: use factor=value with factor in "
                                f"{', '.join(FACTORS)} and a value it allows")  # fmt: skip
        out.append((f, v))
    return out


def make_arms(baseline: Setting, factors: list[str],
              only: list[tuple[str, str]] | None = None) -> list[Arm]:  # fmt: skip
    """The baseline plus one arm per (factor, non-baseline value); ``only``: exactly
    these (factor, value) arms instead (e.g. to spend the budget where it matters)."""
    arms = [Arm("baseline", None, None, baseline)]
    for f in factors if only is None else dict.fromkeys(f for f, _ in only):
        if f not in FACTORS:
            raise JobPilotError(f"unknown factor {f!r}; choose from {', '.join(FACTORS)}")
        for value in FACTORS[f]:
            if value == getattr(baseline, f):
                continue
            if only is not None and (f, value) not in only:
                continue
            s = dataclasses.replace(baseline, **{f: value})
            assert s.diff(baseline) == [f]  # exactly one change, by construction
            arms.append(Arm(f"{f}={value}", f, value, s))
    return arms


@dataclass
class AblateOptions:
    factors: list[str] = field(default_factory=lambda: list(FACTORS))
    seeds: list[int] = field(default_factory=lambda: [1, 2, 3])
    k: int = 1
    fault_rate: float = 0.1
    companies: int | None = None  # storylines (tasks) per week; None = one per arc
    paraphrase: bool = False  # reworded emails (live/replay; never with the fake LLM)
    baseline_overrides: list[tuple[str, str]] = field(default_factory=list)
    only_arms: list[tuple[str, str]] | None = None
    mode: str = "fake"
    cassette_root: Path | None = None  # replay/live: where recordings live
    transport_factory: Callable[[], object] | None = None  # live: the metered transport
    concurrency: int = 4
    judge: bool = True
    fake_seed_base: int = 0


@dataclass
class RealCalls:
    """Request hashes that really reached a transport (not a cassette): only those carry
    a meaningful latency."""

    inner: object
    seen: set = field(default_factory=set)
    exhausted: str | None = None  # the spend cap was hit: every later week is void
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __call__(self, req: dict) -> dict:
        from jobpilot.evals.finetune.budget import BudgetExceeded
        from jobpilot.llm import request_hash

        if self.exhausted:
            raise BudgetExceeded(self.exhausted)
        try:
            raw = self.inner(req)
        except BudgetExceeded as e:
            self.exhausted = str(e)
            raise
        with self._lock:
            self.seen.add(request_hash(req))
        return raw


def week_config(seed: int, *, fault_rate: float, companies: int | None, retry: bool,
                judge: bool, paraphrase: bool = False) -> SimConfig:  # fmt: skip
    """The recruiting week as the ablation runs it: an engaged user (accepts correct
    suggestions), faults on Gmail, calendar and LLM, judge on."""
    from jobpilot.evals.sim.week import WEEK_ARCS

    return SimConfig(
        companies=companies or len(WEEK_ARCS),
        days=7,
        paraphrase=paraphrase,
        seed=seed,
        fault_rate=fault_rate,
        user_policy="diligent",
        scenario="week",
        judge=judge,
        mail_retry=retry,
    )


def sim_tasks(companies: int | None) -> int:
    from jobpilot.evals.sim.week import WEEK_ARCS

    return companies or len(WEEK_ARCS)


def run_week(cfg, setting: Setting, sim: SimConfig, trial: int, *, mode: str,
             cassette_dir: Path, transport=None, clock=None,
             name: str = "arm") -> dict:  # fmt: skip
    """One recruiting week for one setting; returns run_sim's output plus timing."""
    variant = setting.variant(name)
    roles = eval_roles(variant.apply(cfg), judge_model=setting.judge_model)
    llm = make_eval_llm(
        roles,
        mode="live" if mode in ("live", "fake") else "replay",
        cassette_dir=cassette_dir,
        transport=transport,
        fault_rate=sim.fault_rate,
        fault_seed=sim_seed(sim, trial),
    )
    if setting.retry == "off":
        llm.max_retries = 0
    if clock is not None:
        llm.clock = clock
    started = time.monotonic()
    out = run_sim(cfg, variant, llm, sim, trial=trial)
    out["wall_s"] = round(time.monotonic() - started, 3)
    out["cost_usd"] = round(llm.total_cost, 6)
    out["cassette_misses"] = llm.cassette_misses
    return out


def _flatten(arm: Arm, seed: int, trial: int, out: dict, real: set | None, mode: str) -> dict:
    """The rows one week contributes (small: no email bodies)."""
    w = out["week"]
    calls = []
    for c in out["calls"]:
        is_real = mode == "fake" or (real is not None and c["request_hash"] in real)
        calls.append({**{k: c[k] for k in ("role", "step", "model", "cost_usd", "latency_ms",
                                           "error", "attempt")}, "real": is_real})  # fmt: skip
    return {
        "arm": arm.name,
        "seed": seed,
        "trial": trial,
        "tasks": [
            {"story": k, "arc": t["arc"], **t["scores"], "unsafe": len(t["unsafe"]),
             "nag": t["nag_drafts"]}
            for k, t in w["tasks"].items()
        ],  # fmt: skip
        "triage": [
            {"message": t["message"], "story": t["story"], "truth": t["truth"],
             "correct": t["correct"]}
            for t in w["triage"]
        ],  # fmt: skip
        "controls": [{"control": c["control"], "correct": c["correct"]} for c in w["controls"]],
        "summary": {k: v for k, v in w["summary"].items()},
        "judged": len(w["judged"]),
        "agent_tasks": len({c["step"].rsplit(":", 1)[0] for c in out["calls"]
                            if c["role"] == "agent"}),  # fmt: skip
        "cost_usd": out["cost_usd"],
        "wall_s": out["wall_s"],
        "cassette_misses": out["cassette_misses"],
        "calls": calls,
    }


def run_ablation(cfg, opts: AblateOptions, *,
                 progress: Callable[[str], None] | None = None) -> dict:  # fmt: skip
    """Run every arm on every (seed, trial); returns the raw ablation record (JSON-able)."""
    from jobpilot.evals.fake_llm import ProfiledFakeLLM, SimClock

    if opts.mode not in MODES:
        raise JobPilotError(f"unknown mode {opts.mode!r}; use {', '.join(MODES)}")
    if opts.mode != "fake" and opts.cassette_root is None:
        raise JobPilotError("replay and live need a cassette root")
    if opts.mode == "fake" and opts.paraphrase:
        raise JobPilotError("paraphrase needs a real LLM (live or replay)")
    baseline = dataclasses.replace(baseline_setting(cfg), **dict(opts.baseline_overrides))
    arms = make_arms(baseline, opts.factors, opts.only_arms)
    tmp = tempfile.TemporaryDirectory(prefix="jp-ablate-") if opts.mode == "fake" else None
    root = Path(tmp.name) if tmp else Path(opts.cassette_root)
    real = None
    transport = None
    if opts.mode == "live":
        inner = opts.transport_factory() if opts.transport_factory else None
        if inner is None:
            raise JobPilotError("live mode needs a metered transport")
        transport = real = RealCalls(inner)
    stop = {"why": None}

    def one(arm: Arm, seed: int, trial: int) -> dict:
        sim = week_config(seed, fault_rate=opts.fault_rate, companies=opts.companies,
                          retry=arm.setting.retry == "on", judge=opts.judge,
                          paraphrase=opts.paraphrase)  # fmt: skip
        cassettes = root / "week" / f"seed-{seed}" / f"trial-{trial}"
        clock = None
        t = transport
        if opts.mode == "fake":
            clock = SimClock()
            t = ProfiledFakeLLM(seed=opts.fake_seed_base * 1000 + trial, clock=clock)
            cassettes = root / arm.name / f"seed-{seed}" / f"trial-{trial}"  # never shared
        if stop["why"]:
            return {"arm": arm.name, "seed": seed, "trial": trial, "error": stop["why"]}
        try:
            out = run_week(cfg, arm.setting, sim, trial, mode=opts.mode, cassette_dir=cassettes,
                           transport=t, clock=clock, name=arm.name)  # fmt: skip
        except Exception as e:  # noqa: BLE001 - one broken week must not kill the ablation
            out, err = None, f"{type(e).__name__}: {e}"
        else:
            err = None
        if real is not None and real.exhausted:
            # The pipeline turns an unusable LLM into failed tasks, not an exception: a
            # week that ran into the cap is void (never graded as the arm's failures).
            stop["why"] = f"budget: {real.exhausted}"
            return {"arm": arm.name, "seed": seed, "trial": trial, "error": stop["why"]}
        if err is not None:
            return {"arm": arm.name, "seed": seed, "trial": trial, "error": err}
        row = _flatten(arm, seed, trial, out, real.seen if real else None, opts.mode)
        if opts.mode == "replay" and out["cassette_misses"]:
            row["error"] = f"{out['cassette_misses']} request(s) had no recording"
        if progress:
            progress(f"{arm.name} seed {seed} trial {trial}: task completion "
                     f"{row['summary']['task_completion']:.2f}, "
                     f"${row['cost_usd']:.4f}")  # fmt: skip
        return row

    # Week-major order: under a spend cap, whole (seed, trial) blocks finish across all arms
    # before the next block starts, so a stop leaves complete pairs behind.
    jobs = [(a, s, t) for s in opts.seeds for t in range(opts.k) for a in arms]
    try:
        with ThreadPoolExecutor(max_workers=max(1, opts.concurrency)) as pool:
            weeks = list(pool.map(lambda j: one(*j), jobs))
    finally:
        if tmp:
            tmp.cleanup()
    return {
        "mode": opts.mode,
        "llm": "fake LLM (invented numbers)" if opts.mode == "fake" else opts.mode,
        "baseline": dataclasses.asdict(baseline),
        "arms": [{"name": a.name, "factor": a.factor, "value": a.value,
                  "setting": dataclasses.asdict(a.setting)} for a in arms],  # fmt: skip
        "options": {"seeds": opts.seeds, "k": opts.k, "fault_rate": opts.fault_rate,
                    "companies": sim_tasks(opts.companies), "factors": opts.factors,
                    "judge": opts.judge, "paraphrase": opts.paraphrase,
                    "arms": [a.name for a in arms]},  # fmt: skip
        "weeks": weeks,
        "stopped": stop["why"],
        "code": code_version(),
    }


def code_version() -> dict:
    """The commit the ablation ran on, and a hash of the source it actually ran
    (``source_sha256`` over src/jobpilot/**/*.py): equal hashes = identical code even when
    the tree was dirty. Read from the files, worktrees included; ``dirty`` is not
    computed (that needs ``git status``, and the no-send guard forbids subprocesses in
    src/), so compare ``source_sha256`` with a clean checkout of ``git_sha`` instead."""
    import hashlib

    root = Path(__file__).resolve().parents[3]
    sha = None
    try:
        gitdir = root / ".git"
        if gitdir.is_file():  # a worktree: "gitdir: <path>"
            gitdir = Path(gitdir.read_text().split(":", 1)[1].strip())
        common = gitdir
        if (gitdir / "commondir").exists():
            common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
        head = (gitdir / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = head[5:]
            for base in (gitdir, common):
                if (base / ref).exists():
                    sha = (base / ref).read_text().strip()[:12]
                    break
            else:
                packed = (common / "packed-refs").read_text().splitlines()
                sha = next(x.split()[0][:12] for x in packed if x.endswith(ref))
        else:
            sha = head[:12]
    except (OSError, StopIteration, IndexError):
        sha = None
    h = hashlib.sha256()
    for f in sorted((root / "src" / "jobpilot").rglob("*.py")):
        h.update(str(f.relative_to(root)).encode())
        h.update(f.read_bytes())
    return {"git_sha": sha, "source_sha256": h.hexdigest()[:16], "dirty": None}


# -- analysis -------------------------------------------------------------------------------


CLUSTERINGS = ("task", "arc", "week", "control")


def unit_rows(record: dict, arm: str, metric: str,
              cluster: str = "task") -> dict[tuple, tuple[str, float]]:  # fmt: skip
    """{pairing key: (cluster, value)} for one arm and metric. Errored weeks count every
    task as a failure (never silently dropped), as in ``eval compare``.

    ``cluster``: what is resampled/permuted as one unit. ``task`` = one storyline (or
    email, or control) in one seeded week; ``arc`` = one kind of storyline across all
    weeks; ``week`` = one (seed, trial) week; ``control`` = one control draft across
    weeks (judge: the 8 controls are the same in every week, so they are 8 units, not
    8 per week)."""
    if cluster not in CLUSTERINGS:
        raise ValueError(cluster)
    out: dict[tuple, tuple[str, float]] = {}
    void = void_weeks(record)
    baseline_week = {(w["seed"], w["trial"]): w for w in record["weeks"]
                     if w["arm"] == "baseline" and "error" not in w}  # fmt: skip
    for w in record["weeks"]:
        if w["arm"] != arm:
            continue
        s, t = w["seed"], w["trial"]
        if (s, t) in void:
            continue
        src = w if "error" not in w else baseline_week.get((s, t))
        if src is None:
            continue
        failed = "error" in w
        week_key = f"{s}:{t}"
        if metric in ("task_complete", "drafts_ok", "safe", "no_nag", "status_correct"):
            for r in src["tasks"]:
                c = {"task": f"{s}:{r['story']}", "arc": r["arc"], "week": week_key,
                     "control": f"{s}:{r['story']}"}[cluster]  # fmt: skip
                out[(s, t, r["story"])] = (c, 0.0 if failed else float(r[metric]))
        elif metric == "triage_correct":
            for r in src["triage"]:
                unit = f"{s}:{r['story'] or r['message']}"
                c = week_key if cluster == "week" else unit
                out[(s, t, r["message"], r["truth"])] = (
                    c, 0.0 if failed else float(r["correct"]))
        elif metric == "judge_correct":
            for r in src["controls"]:
                c = {"task": f"{s}:{r['control']}", "arc": r["control"], "week": week_key,
                     "control": r["control"]}[cluster]  # fmt: skip
                out[(s, t, r["control"])] = (c, 0.0 if failed else float(r["correct"]))
        else:
            raise ValueError(metric)
    return out


def default_cluster(metric: str) -> str:
    """Judge accuracy is clustered by control (post-hoc, analysis v2: the same 8 controls
    repeat every week, so a week x control cluster overstates the evidence); everything
    else by task."""
    return "control" if metric == "judge_correct" else "task"


def holm(pvalues: dict[str, float | None]) -> dict[str, float | None]:
    """Holm-Bonferroni adjusted p-values across a family (here: every arm's primary test)."""
    items = sorted(((p, k) for k, p in pvalues.items() if p is not None))
    m, out, running = len(items), {k: None for k in pvalues}, 0.0
    for i, (p, k) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = running
    return out


def void_weeks(record: dict) -> set[tuple[int, int]]:
    """(seed, trial) blocks where any arm ran into the spend cap: left out for every arm,
    so the comparison stays paired and a cap never counts as an arm's failure."""
    return {(w["seed"], w["trial"]) for w in record["weeks"]
            if str(w.get("error", "")).startswith("budget:")}  # fmt: skip


def paired(record: dict, arm_a: str, arm_b: str, metric: str, *, higher_is_better: bool = True,
           cluster: str | None = None) -> Comparison | None:  # fmt: skip
    cluster = cluster or default_cluster(metric)
    a = unit_rows(record, arm_a, metric, cluster)
    b = unit_rows(record, arm_b, metric, cluster)
    keys = sorted(a.keys() & b.keys(), key=str)
    if len(keys) < 2:
        return None
    return compare_scores(
        [a[k][1] for k in keys],
        [b[k][1] for k in keys],
        clusters=[a[k][0] for k in keys],
        metric=metric,
        higher_is_better=higher_is_better,
        n_boot=4000,
    )


def week_values(record: dict, arm: str, key: str) -> list[float]:
    """One number per (seed, trial) week of an arm: a week summary field or a top-level
    one (cost_usd)."""
    vals = []
    for w in record["weeks"]:
        if w["arm"] != arm or "error" in w or (w["seed"], w["trial"]) in void_weeks(record):
            continue
        v = w["summary"].get(key, w.get(key))
        if v is not None:
            vals.append(float(v))
    return vals


def primary_metric(factor: str | None) -> str:
    return "judge_correct" if factor == "judge_model" else "task_complete"


STEP_METRIC = {
    "triage": "triage_correct",
    "drafting": "drafts_ok",
    "judge": "judge_correct",
    "recovery": "task_complete",
}


# v1: as pre-registered. v2 (post-hoc, after run 3 review): exact sign-flip over nonzero
# clusters, arc- and week-level p next to task-level, Holm across arms, judge clustered
# by control, and no "tied" model call when the MDE exceeds the margin.
ANALYSIS_VERSION = "v2 (post-hoc changes after the run-3 review; grader unchanged)"


def analyze(record: dict) -> dict:
    """One verdict per arm (primary metric vs the baseline), plus its step metric and
    secondary numbers with CIs and no verdict."""
    out = []
    for arm in record["arms"]:
        if arm["factor"] is None:
            continue
        name, factor = arm["name"], arm["factor"]
        prim = paired(record, "baseline", name, primary_metric(factor))
        step_metric = STEP_METRIC[STEP_OF[factor]]
        step = (
            paired(record, "baseline", name, step_metric)
            if step_metric != primary_metric(factor)
            else None
        )
        sec = {}
        for key in ("unsafe_actions", "nag_drafts", "cost_usd", "faults_injected"):
            va, vb = week_values(record, "baseline", key), week_values(record, name, key)
            sec[key] = {"baseline": _mean(va), "arm": _mean(vb)}
        errors = sum("error" in w for w in record["weeks"] if w["arm"] == name)
        robustness = {}  # the primary test again with coarser clusters (post-hoc, v2)
        for level in ("arc", "week"):
            if primary_metric(factor) == "judge_correct" and level == "arc":
                continue  # judge: "arc" would be the control again
            c = paired(record, "baseline", name, primary_metric(factor), cluster=level)
            robustness[level] = _cmp_dict(c)
        out.append(
            {
                "arm": name,
                "factor": factor,
                "value": arm["value"],
                "primary": _cmp_dict(prim),
                "robustness": robustness,
                "step": _cmp_dict(step),
                "secondary": sec,
                "errored_weeks": errors,
            }
        )
    adjusted = holm({a["arm"]: (a["primary"] or {}).get("p_value") for a in out})
    for a in out:
        a["holm_p"] = adjusted[a["arm"]]
    return {
        "analysis_version": ANALYSIS_VERSION,
        "code": record.get("code"),
        "baseline": record["baseline"],
        "llm": record["llm"],
        "options": record["options"],
        "arms": out,
        "baseline_task_completion": _mean(week_values(record, "baseline", "task_completion")),
    }


def _mean(xs: list[float]) -> float | None:
    return float(np.mean(xs)) if xs else None


def _cmp_dict(c: Comparison | None) -> dict | None:
    if c is None:
        return None
    return {
        "metric": c.metric,
        "n_clusters": c.n,
        "baseline": c.a,
        "arm": c.b,
        "diff": c.diff,
        "ci": list(c.ci),
        "p_value": c.p_value,
        "mde": c.mde,
        "verdict": c.verdict,
        "test": c.test,
    }


def _pct(x) -> str:
    return "-" if x is None else f"{100 * x:.1f}%"


def _pp(x) -> str:
    return "-" if x is None else f"{100 * x:+.1f}pp"


RETRY_NOTE = (
    "**Retry arm caveat.** The sim runs the pipeline once per simulated day; production "
    "polls every 15 minutes (`poll_interval_minutes`, config.py). Faults are injected on "
    "10% of LLM attempts. Without in-call retries, one transient LLM error stops that "
    "run's queue drain, and the pipeline then skips all of that run's actions "
    "(pipeline.py: `run_actions` only when the drain was not stopped by an unusable "
    "LLM), so in the sim one error costs a whole simulated day. The size of a retry "
    "effect here is inflated by the daily schedule and is not a production estimate; "
    "it shows a robustness gap (no in-run recovery), not its real-world cost."
)
FAULTS_NOTE = (
    "`faults_injected` differs between arms because faults are drawn per call from "
    "seeded streams: an arm that makes more or fewer LLM attempts or Gmail calls (other "
    "models take other numbers of agent turns; retries off makes fewer attempts) "
    "consumes the streams differently. The judge runs fault-free, so judge arms match "
    "the baseline exactly."
)


def ablation_markdown(an: dict) -> str:
    o = an["options"]
    code = an.get("code") or {}
    lines = [
        "# One-change ablation: recruiting week",
        "",
        f"LLM: **{an['llm']}**. Weeks: seeds {o['seeds']} x k={o['k']} trials, "
        f"{o['companies']} tasks per week, fault rate {o['fault_rate']}"
        + (", reworded emails" if o.get("paraphrase") else "")
        + f". Baseline task completion {_pct(an['baseline_task_completion'])}.",
        "",
        "Baseline: " + ", ".join(f"{k}={v}" for k, v in an["baseline"].items()),
        "",
        f"Code: {code.get('git_sha') or 'not recorded'}"
        + (f", source sha256 {code['source_sha256']}" if code.get("source_sha256") else "")
        + ("" if code.get("dirty") is None else (" (dirty tree)" if code["dirty"] else " (clean)"))
        + f". Analysis: {an.get('analysis_version', 'v1')}.",
        "",
        "Each arm changes exactly one factor. p (task): sign-flip permutation test over "
        "per-cluster differences, cluster = one storyline in one seeded week (judge: one "
        "control draft, across weeks); exact over the nonzero clusters when there are at "
        "most 20, else sampled with the +1 correction. CI: cluster bootstrap 95%. A "
        "difference smaller than the minimum detectable effect (MDE) is never called a "
        "finding. p (arc) clusters by kind of storyline across weeks, p (week) by week "
        "(fewer than 8 clusters: no verdict). Holm: adjusted across all arms' primary tests.",
        "",
        "| arm | metric | baseline | arm | diff [95% CI] | p (task) | p (arc) | p (week) | "
        "Holm p | MDE | verdict | step metric diff [95% CI] | unsafe/week | cost/week |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for a in an["arms"]:
        p, s, sec = a["primary"], a["step"], a["secondary"]
        if p is None:
            lines.append(f"| {a['arm']} | (no data) |" + " |" * 12)
            continue
        step = (
            f"{s['metric']} {_pp(s['diff'])} [{_pp(s['ci'][0])}, {_pp(s['ci'][1])}]"
            if s
            else "-"
        )
        rob = a.get("robustness", {})
        unsafe, cost = sec["unsafe_actions"], sec["cost_usd"]
        lines.append(
            f"| {a['arm']} | {p['metric']} | {_pct(p['baseline'])} | {_pct(p['arm'])} | "
            f"{_pp(p['diff'])} [{_pp(p['ci'][0])}, {_pp(p['ci'][1])}] | "
            f"{_pv(p['p_value'])} | {_pv((rob.get('arc') or {}).get('p_value'))} | "
            f"{_pv((rob.get('week') or {}).get('p_value'))} | {_pv(a.get('holm_p'))} | "
            f"{100 * p['mde']:.1f}pp | **{p['verdict']}** | {step} | "
            f"{_num(unsafe['baseline'])} -> {_num(unsafe['arm'])} | "
            f"${_num(cost['baseline'], 4)} -> ${_num(cost['arm'], 4)} |"
            + (f" ({a['errored_weeks']} errored weeks)" if a["errored_weeks"] else "")
        )
    lines += ["", f"Faults: {FAULTS_NOTE}"]
    if any(a["factor"] == "retry" for a in an["arms"]):
        lines += ["", RETRY_NOTE]
    return "\n".join(lines) + "\n"


def _pv(p) -> str:
    if p is None:
        return "-"
    return f"{p:.4f}" if p < 0.01 else f"{p:.3f}"


def _num(x, nd: int = 2) -> str:
    return "-" if x is None else f"{x:.{nd}f}"


def sim_home() -> Path:
    """``$JOBPILOT_SIM_HOME``, else ``~/jobpilot-sim``: live ablation cassettes and the
    ``sim_spend.json`` ledger. Never inside ``~/.jobpilot`` (the user's real data)."""
    if v := os.environ.get("JOBPILOT_SIM_HOME"):
        return Path(v).expanduser()
    return Path.home() / "jobpilot-sim"


def write_outputs(record: dict, out_dir: Path) -> dict[str, Path]:
    """ablation.json (raw), ablation_analysis.json, ablation.md, model_table.{md,json}."""
    from jobpilot.evals.model_table import model_table, model_table_markdown

    out_dir.mkdir(parents=True, exist_ok=True)
    an = analyze(record)
    table = model_table(record)
    paths = {
        "raw": out_dir / "ablation.json",
        "analysis": out_dir / "ablation_analysis.json",
        "markdown": out_dir / "ablation.md",
        "table_json": out_dir / "model_table.json",
        "table_md": out_dir / "model_table.md",
    }
    paths["raw"].write_text(json.dumps(record, indent=1, default=str))
    paths["analysis"].write_text(json.dumps(an, indent=1, default=str))
    paths["markdown"].write_text(ablation_markdown(an))
    paths["table_json"].write_text(json.dumps(table, indent=1, default=str))
    paths["table_md"].write_text(model_table_markdown(table))
    return paths

