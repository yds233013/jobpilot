"""Label accuracy (Wilson 95% CI), per-class recall, costly-mistake rate, latency."""

from __future__ import annotations

from collections import Counter

from jobpilot.agent.prompts import TRIAGE_LABELS
from jobpilot.evals.rl_triage.data import IMPORTANT
from jobpilot.evals.rl_triage.reward import is_costly
from jobpilot.evals.stats import wilson_ci


def _pct(k: int, n: int) -> dict:
    lo, hi = wilson_ci(k, n)
    return {"k": k, "n": n, "rate": k / n if n else 0.0, "ci95": [float(lo), float(hi)]}


def _quantile(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def summarize(rows: list[dict]) -> dict:
    """``rows``: {"id", "true", "pred" (None = format error), "latency_ms", "via"}."""
    n = len(rows)
    correct = sum(r["pred"] == r["true"] for r in rows)
    important = [r for r in rows if r["true"] in IMPORTANT]
    costly = [r for r in important if is_costly(r["true"], r["pred"])]
    support = Counter(r["true"] for r in rows)
    hits = Counter(r["true"] for r in rows if r["pred"] == r["true"])
    model_lat = [r["latency_ms"] for r in rows if r.get("via") == "model"]
    return {
        "n": n,
        "accuracy": _pct(correct, n),
        "costly": _pct(len(costly), len(important)),
        "costly_ids": [r["id"] for r in costly],
        "format_errors": _pct(sum(r["pred"] is None for r in rows), n),
        "per_class_recall": {
            lab: {"recall": hits[lab] / support[lab], "k": hits[lab], "n": support[lab]}
            for lab in TRIAGE_LABELS if support[lab]
        },
        "errors": [{"id": r["id"], "true": r["true"], "pred": r["pred"]}
                   for r in rows if r["pred"] != r["true"]],  # fmt: skip
        "latency_ms": {"n_model_calls": len(model_lat),
                       "mean": sum(model_lat) / len(model_lat) if model_lat else None,
                       "p50": _quantile(model_lat, 0.5), "p95": _quantile(model_lat, 0.95)},
    }  # fmt: skip


def ci_overlaps_or_beats(a: dict, b: dict) -> bool:
    """Ship rule part 1: candidate ``a``'s accuracy CI overlaps or lies above ``b``'s."""
    return bool(a["ci95"][1] >= b["ci95"][0])
