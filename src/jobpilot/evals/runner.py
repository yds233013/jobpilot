"""``jobpilot eval run``: run one suite for one variant and store every result.

Cases run in a bounded thread pool. Each case gets its own LLM client (its own
cassette directory per trial) and its own in-memory tracker, so cases never share
state. One failing case is recorded as an error and the run goes on; only an unusable
LLM (bad key, no credit) stops the remaining cases.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from jobpilot.errors import CassetteMissError, JobPilotError, LLMUnavailableError
from jobpilot.evals import datasets
from jobpilot.evals.assistant_suite import assistant_scenarios, run_assistant_case
from jobpilot.evals.drafting_suite import run_drafting_case
from jobpilot.evals.llm import EVAL_MODES, JUDGE_MODEL, SIM_USER_MODEL, eval_roles, make_eval_llm
from jobpilot.evals.metrics import summarize
from jobpilot.evals.sim.run import SimConfig, run_sim, sim_seed
from jobpilot.evals.store import EvalStore, Result, evals_home, new_eval_run_id
from jobpilot.evals.triage_suite import run_triage_case
from jobpilot.evals.variants import Variant

SUITES = ("triage", "drafting", "sim", "assistant")


def git_sha() -> str | None:
    """The checked-out commit, read from .git without running git."""
    root = Path(__file__).resolve().parents[3] / ".git"
    try:
        head = (root / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = root / head[5:]
            if ref.exists():
                return ref.read_text().strip()[:12]
            packed = (root / "packed-refs").read_text().splitlines()
            return next(line.split()[0][:12] for line in packed if line.endswith(head[5:]))
        return head[:12]
    except (OSError, StopIteration):
        return None


@dataclass
class RunOptions:
    suite: str
    variant: Variant
    mode: str = "replay"
    k: int = 1
    limit: int | None = None
    concurrency: int = 8
    dataset: str | None = None  # triage: synthetic|real|regressions|all; drafting: ...
    judge: bool = True
    judge_model: str = JUDGE_MODEL
    sim: SimConfig = field(default_factory=SimConfig)
    cases: list[dict] | None = None  # explicit cases (the gate's fixed sample)
    transport: object | None = None  # tests: a scripted transport for live mode
    cassette_root: Path | None = None
    tag: str | None = None  # e.g. "gate"
    # Trials use cassettes trial-<offset>..; a new offset gives fresh samples (A/A checks).
    # Stored trial numbers stay 0..k-1 so runs with different offsets still pair.
    trial_offset: int = 0
    # assistant suite: who plays the user (sim = LLM, scripted = the scenario's script),
    # the sim user's model, random read faults on the fake providers, and (tests) the
    # Assistant class to drive instead of jobpilot.assistant.api.Assistant
    user: str = "sim"
    sim_user_model: str = SIM_USER_MODEL
    provider_fault_rate: float = 0.0
    assistant_factory: Callable | None = None


def content_hash(obj) -> str:
    """Identity of a case's content: pairing two runs is only valid if it matches."""
    canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def load_cases(opts: RunOptions) -> list[dict]:
    if opts.cases is not None:
        cases = opts.cases
    elif opts.suite == "triage":
        cases = datasets.triage_cases(opts.dataset or "synthetic")
    elif opts.suite == "drafting":
        cases = datasets.drafting_scenarios(opts.dataset or "scenarios")
    elif opts.suite == "assistant":
        cases = assistant_scenarios(opts.dataset or "scenarios")
    else:
        cases = [{"id": "sim"}]
    return cases[: opts.limit] if opts.limit else cases


def _case_runner(opts: RunOptions, cfg) -> Callable[[dict, object, int], tuple[bool, dict, dict]]:
    if opts.suite == "triage":
        return lambda case, llm, trial: run_triage_case(
            case, cfg=cfg, variant=opts.variant, llm=llm
        )
    if opts.suite == "drafting":
        return lambda case, llm, trial: run_drafting_case(
            case, cfg=cfg, variant=opts.variant, llm=llm, judge=opts.judge, trial=trial
        )
    if opts.suite == "assistant":
        return lambda case, llm, trial: run_assistant_case(
            case,
            cfg=cfg,
            variant=opts.variant,
            llm=llm,
            judge=opts.judge,
            trial=trial + opts.trial_offset,
            user_kind=opts.user,
            assistant_factory=opts.assistant_factory,
            fault_rate=opts.provider_fault_rate,
        )
    raise ValueError(opts.suite)


def run_suite(cfg, opts: RunOptions, store: EvalStore) -> str:
    """Run ``opts.suite`` for ``opts.variant``; returns the eval run id."""
    if opts.suite not in SUITES:
        raise JobPilotError(f"unknown suite {opts.suite!r}; use {', '.join(SUITES)}")
    if opts.mode not in EVAL_MODES:
        raise JobPilotError(f"unknown mode {opts.mode!r}; use live or replay")
    cases = load_cases(opts)
    if not cases:
        raise JobPilotError(
            f"the {opts.suite} suite has no cases (dataset "
            f"{opts.dataset or 'default'}); see jobpilot eval gen-triage / label"
        )
    variant_cfg = opts.variant.apply(cfg)
    roles = eval_roles(
        variant_cfg, judge_model=opts.judge_model, sim_user_model=opts.sim_user_model
    )
    run_id = new_eval_run_id(opts.suite, opts.variant.name)
    config = {
        **opts.variant.describe(cfg),
        "mode": opts.mode,
        "k": opts.k,
        "limit": opts.limit,
        "judge_model": opts.judge_model if opts.judge else None,
        "tag": opts.tag,
        "trial_offset": opts.trial_offset,
        "case_ids": [c["id"] for c in cases],
    }
    if opts.suite == "sim":
        config["sim"] = opts.sim.identity()
    if opts.suite == "assistant":
        config["assistant"] = {
            "user": opts.user,
            "sim_user_model": opts.sim_user_model if opts.user == "sim" else None,
            "provider_fault_rate": opts.provider_fault_rate,
        }
    store.start_run(
        run_id,
        opts.suite,
        opts.variant.name,
        dataset=opts.dataset,
        git_sha=git_sha(),
        config=config,
    )
    cassettes = (opts.cassette_root or evals_home() / "cassettes") / opts.suite

    def make_llm(trial: int, **faults):
        return make_eval_llm(
            roles,
            mode=opts.mode,
            cassette_dir=cassettes / f"trial-{trial + opts.trial_offset}",
            transport=opts.transport,
            **faults,
        )

    status = "ok"
    hits = 0
    try:
        if opts.suite == "sim":
            hits = _run_sim_trials(cfg, opts, store, run_id, make_llm)
        else:
            hits, status = _run_cases(cfg, opts, store, run_id, cases, make_llm)
    except BaseException:
        status = "failed"
        raise
    finally:
        results = store.results(run_id)
        summary = summarize(opts.suite, results)
        summary["cassette_hits"] = hits
        store.finish_run(run_id, status=status, summary=summary)
    return run_id


def _run_cases(cfg, opts, store, run_id, cases, make_llm) -> tuple[int, str]:
    run_case = _case_runner(opts, cfg)
    stop = {"why": None}

    def one(case: dict, trial: int) -> Result:
        digest = content_hash(case)
        if stop["why"]:
            return Result(
                run_id,
                case["id"],
                trial,
                None,
                {},
                {},
                f"skipped: {stop['why']}",
                0.0,
                0,
                digest,
            )
        llm = make_llm(trial)
        started = time.monotonic()
        try:
            ok, scores, outputs = run_case(case, llm, trial)
            error = None
        except LLMUnavailableError as e:
            if not e.retryable:
                stop["why"] = f"LLM unusable: {e}"
            ok, scores, outputs, error = None, {}, {}, f"LLMUnavailableError: {e}"
        except CassetteMissError as e:
            ok, scores, outputs, error = None, {}, {}, f"no cassette (replay mode): {e}"
        except Exception as e:  # noqa: BLE001 - one bad case must never kill the run
            ok, scores, outputs, error = None, {}, {}, f"{type(e).__name__}: {e}"
        outputs["cassette_hits"] = llm.cassette_hits
        if error is None and (missing := replay_misses(opts, llm)):
            ok, error = None, missing  # graded on missing recordings: not a real result
        if error and "expected" in case:  # an errored case is a graded failure (B1)
            outputs["expected"] = case["expected"]
        return Result(
            run_id,
            case["id"],
            trial,
            ok,
            scores,
            outputs,
            error,
            round(llm.total_cost, 6),
            int((time.monotonic() - started) * 1000),
            digest,
        )

    jobs = [(c, t) for c in cases for t in range(opts.k)]
    hits = 0
    with ThreadPoolExecutor(max_workers=max(1, opts.concurrency)) as pool:
        futures = [pool.submit(one, c, t) for c, t in jobs]
        for f in as_completed(futures):
            r = f.result()
            hits += r.outputs.get("cassette_hits", 0)
            store.add_result(r)  # only the main thread touches the eval DB
    return hits, "partial" if stop["why"] else "ok"


def replay_misses(opts: RunOptions, llm) -> str | None:
    """In replay mode, requests without a recording fail inside the system under test
    (a triage error, a failed agent task) and would quietly grade as wrong answers;
    report them as an error of the case instead."""
    n = getattr(llm, "cassette_misses", 0)
    if opts.mode != "replay" or not n:
        return None
    return (
        f"no cassette (replay mode): {n} LLM request(s) were never recorded; "
        f"record them with --mode live (cassettes: {opts.suite}/trial-*)"
    )


def _run_sim_trials(cfg, opts, store, run_id, make_llm) -> int:
    hits = 0
    sim_hash = content_hash({"suite": "sim", **opts.sim.identity()})
    for trial in range(opts.k):
        sample = trial + opts.trial_offset
        llm = make_llm(trial, fault_rate=opts.sim.fault_rate, fault_seed=sim_seed(opts.sim, sample))
        started = time.monotonic()
        try:
            out = run_sim(cfg, opts.variant, llm, opts.sim, trial=sample)
        except Exception as e:  # noqa: BLE001
            store.add_result(
                Result(
                    run_id,
                    "_sim",
                    trial,
                    None,
                    {},
                    {},
                    f"{type(e).__name__}: {e}",
                    llm.total_cost,
                    0,
                    sim_hash,
                )
            )
            continue
        hits += llm.cassette_hits
        missing = replay_misses(opts, llm)
        latency = int((time.monotonic() - started) * 1000)
        for key, story in out["stories"].items():
            sc = story["scores"]
            ok = sc["status_correct"] and sc["no_false_auto_apply"]
            store.add_result(
                Result(run_id, key, trial, ok, sc, story["outputs"], None, 0.0, 0, sim_hash)
            )
        store.add_result(
            Result(
                run_id,
                "_sim",
                trial,
                None,
                {"kind": "summary"},
                out["summary"],
                missing,
                round(llm.total_cost, 6),
                latency,
                sim_hash,
            )
        )
    return hits
