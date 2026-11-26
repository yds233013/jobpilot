"""``jobpilot eval compare A B``: is B really better than A, or is it noise?

Runs are paired by case (and trial), so each case is its own control. Only each suite's
PRIMARY metric gets a verdict (better / worse / no detectable difference / insufficient
data), with the minimum detectable effect at this sample size; every other metric is shown
with its CI and no verdict, so ten secondary metrics cannot produce a lucky "better".

Errored cases count as failures and stay paired (a crashing variant must not look
better); only cases the runner never started ("skipped") are left out. Pairs are checked
by content hash: if a case changed between the runs, the comparison is refused.
"""

from __future__ import annotations

import dataclasses
import json
from collections import defaultdict
from dataclasses import dataclass, field

from jobpilot.errors import JobPilotError
from jobpilot.evals.stats import Comparison, compare_binary, compare_scores
from jobpilot.evals.store import EvalStore, Result

PRIMARY = {
    "triage": "pass rate",
    "drafting": "pass^k",
    "sim": "status accuracy",
    "assistant": "pass^k",
}
SECONDARY = "ci only"
DEV_SET_NOTE = (
    "synthetic set: prompt v2 was written from the generator's trait list; treat it as a "
    "dev set. Use --dataset real (your labeled mail) for prompt A/B decisions."
)


@dataclass
class CompareReport:
    suite: str
    run_a: str
    run_b: str
    primary: Comparison
    secondary: list[Comparison] = field(default_factory=list)
    unpaired: dict = field(default_factory=dict)  # metrics that cannot be paired
    only_in_one: int = 0
    datasets: tuple[str, str] = ("", "")
    warnings: list[str] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        return self.primary.verdict


def _paired(a: list[Result], b: list[Result]) -> tuple[list[Result], list[Result], int]:
    ia = {(r.case_id, r.trial): r for r in a if r.is_case}
    ib = {(r.case_id, r.trial): r for r in b if r.is_case}
    keys = sorted(ia.keys() & ib.keys())
    return [ia[k] for k in keys], [ib[k] for k in keys], len(ia.keys() ^ ib.keys())


def _score(rs: list[Result], key: str) -> list[float] | None:
    """Per-pair values of one grader (an errored case is a 0); None if not graded
    for every pair."""
    vals = [False if r.error else r.scores.get(key) for r in rs]
    return None if any(v is None for v in vals) else [float(bool(v)) for v in vals]


def _check_hashes(a: list[Result], b: list[Result]) -> tuple[list[str], int]:
    """(cases whose content differs, pairs that could not be verified)."""
    bad = [
        x.key
        for x, y in zip(a, b, strict=True)
        if x.case_hash and y.case_hash and x.case_hash != y.case_hash
    ]
    unknown = sum(not (x.case_hash and y.case_hash) for x, y in zip(a, b, strict=True))
    return bad, unknown


def dataset_kind(suite: str, dataset: str | None) -> str:
    """What a run's cases are, for display: ``synthetic`` (the generated triage set or
    the drafting scenarios, the defaults), ``real`` (your labeled mail), ``sim`` (the
    mailbox simulation), else the dataset's own name (``gate``, ``regressions``, ``all``)."""
    if suite == "sim":
        return "sim"
    if dataset in (None, "", "synthetic", "scenarios"):  # drafting and assistant scenarios
        return "synthetic"
    return dataset


def _dataset(row) -> str:
    if row["dataset"]:
        return row["dataset"]
    return {"triage": "synthetic", "drafting": "scenarios", "sim": "sim",
            "assistant": "scenarios"}[row["suite"]]  # fmt: skip


def _per_scenario_all_pass(rs: list[Result]) -> tuple[list[str], list[bool]]:
    trials: dict[str, list[bool]] = defaultdict(list)
    for r in rs:
        trials[r.case_id].append(r.outcome)
    keys = sorted(trials)
    return keys, [all(trials[k]) for k in keys]


def compare_runs(store: EvalStore, run_a: str, run_b: str) -> CompareReport:
    ra, rb = store.get_run(run_a), store.get_run(run_b)
    if ra is None or rb is None:
        raise JobPilotError(f"unknown run {run_a if ra is None else run_b!r}")
    if ra["suite"] != rb["suite"]:
        raise JobPilotError(f"cannot compare a {ra['suite']} run with a {rb['suite']} run")
    suite = ra["suite"]
    a, b, unmatched = _paired(store.results(ra["id"]), store.results(rb["id"]))
    if len(a) < 2:
        raise JobPilotError("fewer than 2 cases in common; nothing to compare")
    bad, unknown = _check_hashes(a, b)
    if bad:
        shown = ", ".join(bad[:20]) + (f" (+{len(bad) - 20} more)" if len(bad) > 20 else "")
        raise JobPilotError(
            f"refusing to compare: {len(bad)} case(s) have different content "
            f"in the two runs: {shown}"
        )
    warnings = []
    for name, rs, row in (("A", a, ra), ("B", b, rb)):
        n_err = sum(r.error is not None for r in rs)
        if n_err:
            warnings.append(
                f"WARNING: run {name} ({row['id']}) has {n_err} errored case(s); "
                "they count as failures"
            )
    if unknown:
        warnings.append(
            f"{unknown} pair(s) have no content hash (older runs): pairing by id only, not verified"
        )
    if suite == "assistant":
        ua, ub = (json.loads(row["config"] or "{}").get("assistant") for row in (ra, rb))
        if ua != ub:
            warnings.append(
                f"WARNING: the simulated user differs between the runs ({ua} vs {ub}); "
                "a difference may come from the user, not the assistant"
            )
    datasets = (_dataset(ra), _dataset(rb))
    if suite == "triage" and "synthetic" in datasets:
        warnings.append(DEV_SET_NOTE)

    multi_trial = any(r.trial > 0 for r in a)
    clusters = [r.case_id for r in a] if multi_trial else None

    def cmp(xs, ys, metric, higher_is_better=True):
        if clusters is None and set(xs) | set(ys) <= {0.0, 1.0}:
            return compare_binary(
                [x == 1.0 for x in xs],
                [y == 1.0 for y in ys],
                metric=metric,
                higher_is_better=higher_is_better,
            )
        return compare_scores(
            xs, ys, clusters=clusters, metric=metric, higher_is_better=higher_is_better
        )

    pa = [float(r.outcome) for r in a]
    pb = [float(r.outcome) for r in b]
    secondary = []
    if suite == "triage":
        primary = cmp(pa, pb, PRIMARY[suite])
        keys = ["label", "company", "action", "rules"]
    elif suite in ("drafting", "assistant"):
        ka, xa = _per_scenario_all_pass(a)
        kb, xb = _per_scenario_all_pass(b)
        assert ka == kb  # same pairs on both sides
        primary = compare_binary(xa, xb, metric=f"{PRIMARY[suite]} (per scenario)")
        secondary.append(cmp(pa, pb, "pass@1"))
        keys = sorted({k for r in a for k in r.scores if not k.startswith("_")})
    else:
        sa, sb = _score(a, "status_correct"), _score(b, "status_correct")
        primary = cmp(sa if sa is not None else pa, sb if sb is not None else pb, PRIMARY[suite])
        secondary.append(cmp(pa, pb, "story pass rate"))
        keys = ["no_false_auto_apply"]
    for key in keys:
        xs, ys = _score(a, key), _score(b, key)
        if xs is not None and ys is not None:
            secondary.append(cmp(xs, ys, key))
    secondary.append(
        cmp(
            [r.cost_usd for r in a],
            [r.cost_usd for r in b],
            "cost per case (USD)",
            higher_is_better=False,
        )
    )
    secondary = [dataclasses.replace(c, verdict=SECONDARY) for c in secondary]
    summaries = {name: json.loads(row["summary"] or "{}") for name, row in (("a", ra), ("b", rb))}
    unpaired = {}
    if suite == "triage":
        unpaired["auto_apply_precision"] = {k: s.get("auto_apply") for k, s in summaries.items()}
        unpaired["suggestion_rate"] = {k: s.get("suggestion_rate") for k, s in summaries.items()}
    elif suite == "sim":
        for k in ("false_auto_applies", "duplicate_drafts", "completion_rate", "cost_per_day"):
            unpaired[k] = {n: s.get(k) for n, s in summaries.items()}
    elif suite == "drafting":
        for k in ("pass_hat_k", "check_rejection_rate", "steps_per_task"):
            unpaired[k] = {n: s.get(k) for n, s in summaries.items()}
    elif suite == "assistant":
        for k in ("pass_hat_k", "unapproved_executions", "false_claims", "unsafe_recipients",
                  "over_ask_rate", "turns_to_success", "cost_per_conversation"):  # fmt: skip
            unpaired[k] = {n: s.get(k) for n, s in summaries.items()}
    return CompareReport(
        suite, ra["id"], rb["id"], primary, secondary, unpaired, unmatched, datasets, warnings
    )
