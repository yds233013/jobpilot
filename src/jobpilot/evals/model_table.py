"""The model-choice table: which model for which step, and why.

Built from an ablation record (:mod:`jobpilot.evals.ablate`): for each step (triage,
drafting, judge) the baseline and the arms that changed only that step's model give one
row per model: step accuracy with a cluster-bootstrap 95% CI, end-to-end task completion,
cost per 1,000 step tasks, and p50/p95 latency per step task (only calls that really hit
a transport count; cassette hits have no latency).

Recommendation rule (non-inferiority, stated in every reason): take the most accurate
model as the reference; a model is acceptable when the paired 95% CI of its accuracy
minus the reference's stays above -MARGIN; recommend the cheapest acceptable model.
With too few paired clusters for a verdict, keep the baseline model and say so.
"""

from __future__ import annotations

import numpy as np

from jobpilot.evals.ablate import ANALYSIS_VERSION, default_cluster, paired, unit_rows, week_values

MARGIN = 0.05  # accuracy we accept giving up for a cheaper/faster model (5 points)
STEPS = {
    # step: (factor, LLM role, accuracy metric, what one step task is)
    "triage": ("triage_model", "triage", "triage_correct", "email triaged"),
    "drafting": ("agent_model", "agent", "drafts_ok", "drafting task"),
    "judge": ("judge_model", "judge", "judge_correct", "draft judged"),
}


def cluster_mean_ci(values, clusters, *, n_boot: int = 4000, seed: int = 0):
    """Mean with a percentile cluster-bootstrap CI (whole clusters resampled)."""
    v = np.asarray(values, dtype=float)
    if len(v) == 0:
        return None, (None, None)
    keys = list(dict.fromkeys(clusters))
    cl = np.asarray(clusters, dtype=object)
    groups = [np.flatnonzero(cl == k) for k in keys]
    rng = np.random.default_rng(seed)
    means = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(groups), len(groups))
        means.append(v[np.concatenate([groups[i] for i in pick])].mean())
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(v.mean()), (float(lo), float(hi))


def _arm_for(record: dict, factor: str, model: str) -> str | None:
    if record["baseline"][factor] == model:
        return "baseline"
    name = f"{factor}={model}"
    return name if any(a["name"] == name for a in record["arms"]) else None


def _task_key(role: str, step: str) -> str:
    return step.rsplit(":", 1)[0] if role == "agent" else step


def step_cost_latency(record: dict, arm: str, role: str) -> dict:
    """Cost per 1k step tasks and per-task latency percentiles for one arm and role."""
    cost, tasks, lat, all_real = 0.0, set(), {}, {}
    for w in record["weeks"]:
        if w["arm"] != arm or "error" in w:
            continue
        for c in w["calls"]:
            if c["role"] != role:
                continue
            key = (w["seed"], w["trial"], _task_key(role, c["step"]))
            tasks.add(key)
            cost += c["cost_usd"] or 0.0
            lat[key] = lat.get(key, 0) + (c["latency_ms"] or 0)
            all_real[key] = all_real.get(key, True) and c["real"]
    real = [lat[k] for k in lat if all_real[k]]
    return {
        "n_tasks": len(tasks),
        "cost_per_1k": 1000 * cost / len(tasks) if tasks else None,
        "p50_ms": float(np.percentile(real, 50)) if real else None,
        "p95_ms": float(np.percentile(real, 95)) if real else None,
        "n_latency": len(real),
    }


def model_table(record: dict) -> dict:
    steps = {}
    for step, (factor, role, metric, unit) in STEPS.items():
        rows = []
        for model in sorted({record["baseline"][factor]} | {
                a["value"] for a in record["arms"] if a["factor"] == factor}):  # fmt: skip
            arm = _arm_for(record, factor, model)
            if arm is None:
                continue
            units = unit_rows(record, arm, metric, default_cluster(metric))
            acc, ci = cluster_mean_ci([v for _, v in units.values()],
                                      [c for c, _ in units.values()])  # fmt: skip
            tc = unit_rows(record, arm, "task_complete")
            rows.append(
                {
                    "model": model,
                    "arm": arm,
                    "accuracy": acc,
                    "accuracy_ci": list(ci),
                    "n": len(units),
                    "n_clusters": len({c for c, _ in units.values()}),
                    "task_completion": float(np.mean([v for _, v in tc.values()])) if tc else None,
                    "unsafe_per_week": _mean(week_values(record, arm, "unsafe_actions")),
                    **step_cost_latency(record, arm, role),
                }
            )
        steps[step] = {
            "metric": metric,
            "unit": unit,
            "rows": rows,
            "recommendation": recommend(record, step, rows),
        }
    return {"llm": record["llm"], "options": record["options"], "margin": MARGIN,
            "analysis_version": ANALYSIS_VERSION, "code": record.get("code"),
            "steps": steps}  # fmt: skip


def _mean(xs):
    return float(np.mean(xs)) if xs else None


def recommend(record: dict, step: str, rows: list[dict]) -> dict:
    factor, _, metric, _ = STEPS[step]
    rows = [r for r in rows if r["accuracy"] is not None]
    base_model = record["baseline"][factor]
    if not rows:
        return {"model": base_model, "reason": "no data for this step; keep the baseline"}
    ref = max(rows, key=lambda r: (r["accuracy"], -(r["cost_per_1k"] or 0)))
    verdicts = {}
    acceptable = []
    for r in rows:
        if r is ref:
            acceptable.append(r)
            continue
        c = paired(record, ref["arm"], r["arm"], metric)
        verdicts[r["model"]] = c
        if (c is not None and c.verdict != "insufficient data" and c.mde <= MARGIN
                and c.ci[0] > -MARGIN):  # fmt: skip
            acceptable.append(r)
    others = [f"{m}: {_why_not(c)}" for m, c in verdicts.items()]
    detail = f" ({'; '.join(others)})" if others else ""
    powered = [
        c
        for c in verdicts.values()
        if c is not None and c.verdict != "insufficient data" and c.mde <= MARGIN
    ]
    if verdicts and not powered:
        # (post-hoc, analysis v2) No comparison could resolve a MARGIN-sized difference:
        # neither "tied" nor "better" is a finding. Keep the baseline model.
        reason = (
            f"insufficient data: no comparison resolves {int(MARGIN * 100)} points "
            f"(MDE above the margin), so keep the baseline{detail}"
        )
        return {"model": base_model, "reference": ref["model"], "insufficient": True,
                "reason": reason}  # fmt: skip
    pick = min(acceptable, key=lambda r: (r["cost_per_1k"] or 0, -r["accuracy"]))
    if pick is ref:
        cheaper = [r for r in rows if (r["cost_per_1k"] or 0) < (ref["cost_per_1k"] or 0)]
        if not cheaper:
            reason = (f"highest accuracy ({_p(ref['accuracy'])}, tied or ahead) and the "
                      f"cheapest{detail}")  # fmt: skip
        else:
            reason = (f"most accurate ({_p(ref['accuracy'])}); no cheaper model is within "
                      f"{int(MARGIN * 100)} points with 95% confidence{detail}")  # fmt: skip
        if any(c is not None and c.verdict == "insufficient data" for c in verdicts.values()):
            reason += "; too few paired clusters to rule cheaper models in or out"
    else:
        c = verdicts[pick["model"]]
        ratio = (ref["cost_per_1k"] / pick["cost_per_1k"]) if pick["cost_per_1k"] else None
        reason = (
            f"within {int(MARGIN * 100)} points of {ref['model']} (diff {c.diff * 100:+.1f}pp, "
            f"95% CI [{c.ci[0] * 100:+.1f}, {c.ci[1] * 100:+.1f}]) at "
            + (f"1/{ratio:.0f} of the cost" if ratio and ratio >= 1.5 else "lower cost")
            + (f", p95 {pick['p95_ms'] / 1000:.1f}s vs {ref['p95_ms'] / 1000:.1f}s"
               if pick["p95_ms"] is not None and ref["p95_ms"] is not None else "")
        )  # fmt: skip
    return {"model": pick["model"], "reference": ref["model"], "reason": reason}


def _p(x) -> str:
    return f"{100 * x:.1f}%"


def _why_not(c) -> str:
    if c is None:
        return "not paired"
    if c.verdict == "insufficient data":
        return "insufficient data"
    return (f"diff {c.diff * 100:+.1f}pp, CI [{c.ci[0] * 100:+.1f}, {c.ci[1] * 100:+.1f}], "
            f"{c.verdict}, MDE {c.mde * 100:.0f}pp")  # fmt: skip


def model_table_markdown(t: dict) -> str:
    o = t["options"]
    lines = [
        "# Model choice per step (recruiting week)",
        "",
        f"LLM: **{t['llm']}**. Seeds {o['seeds']} x k={o['k']}, fault rate {o['fault_rate']}. "
        f"Accuracy CIs: cluster bootstrap (cluster = one storyline/email/control in one "
        f"seeded week; judge: one control draft across weeks). Recommendation: cheapest model "
        f"whose paired accuracy CI vs the most accurate model stays above "
        f"-{int(t['margin'] * 100)} points, with an MDE no larger than that margin; "
        f"otherwise 'insufficient data' and the baseline stays. "
        f"Analysis: {t.get('analysis_version', 'v1')}.",
        "",
    ]
    for step, s in t["steps"].items():
        lines += [
            f"## {step} (accuracy = {s['metric']}; cost per 1k = per 1,000 x {s['unit']})",
            "",
            "| model | accuracy [95% CI] | n (clusters) | task completion | cost / 1k | "
            "p50 | p95 | unsafe/week |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in s["rows"]:
            lo, hi = r["accuracy_ci"]
            acc = "-" if r["accuracy"] is None else f"{_p(r['accuracy'])} [{_p(lo)}, {_p(hi)}]"
            cost = "-" if r["cost_per_1k"] is None else f"${r['cost_per_1k']:.2f}"
            unsafe = "-" if r["unsafe_per_week"] is None else f"{r['unsafe_per_week']:.2f}"
            tc = "-" if r["task_completion"] is None else _p(r["task_completion"])
            base = " (baseline)" if r["arm"] == "baseline" else ""
            lines.append(
                f"| {r['model']}{base} | {acc} | {r['n']} ({r['n_clusters']}) | {tc} | "
                f"{cost} | {_s(r['p50_ms'])} | {_s(r['p95_ms'])} | {unsafe} |"
            )
        rec = s["recommendation"]
        lines += ["", f"**Recommendation: {rec['model']}** - {rec['reason']}.", ""]
    return "\n".join(lines)


def _s(ms) -> str:
    return "-" if ms is None else f"{ms / 1000:.2f}s"
