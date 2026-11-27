"""Haiku's stored answers, the frozen-test guard, the comparison table and the ship rule.

Haiku + prompt v2 was already run on all 80 ``syn-`` cases (k=3, 2026-10-29); its
per-case labels are snapshotted in ``evals/data/triage_rl_haiku_reference.json`` so its
test number costs $0 and needs no access to ``~/.jobpilot``. Trial 0 is the primary
answer (one per case, like the local models); the 3-trial mean is shown beside it.

Ship rule (pre-registered in RL_TRIAGE_RESULTS.md before the test run): replace Haiku
only if the candidate's test-accuracy Wilson 95% CI overlaps or beats Haiku's AND its
costly-mistake rate is not worse than Haiku's (count of important emails filed as noise
or unparseable, out of the important emails in test).
"""

from __future__ import annotations

import json
from pathlib import Path

from jobpilot.errors import JobPilotError
from jobpilot.evals.datasets import DATA_DIR
from jobpilot.evals.rl_triage.metrics import ci_overlaps_or_beats, summarize

HAIKU_REF = DATA_DIR / "triage_rl_haiku_reference.json"
CASSETTE_MS = 200  # stored latencies under this were cassette replays, not API calls


def haiku_rows(cases: list[dict], trial: int = 0, path: Path = HAIKU_REF) -> list[dict]:
    ref = json.loads(path.read_text(encoding="utf-8"))["cases"]
    rows = []
    for c in cases:
        r = ref.get(c["id"])
        if r is None:
            raise JobPilotError(f"no stored Haiku answer for {c['id']}")
        if r["true"] != c["expected"]["label"]:
            raise JobPilotError(f"{c['id']}: expected label changed since the Haiku run")
        ms = [m for m in r["latency_ms"] if m >= CASSETTE_MS]
        rows.append({"id": c["id"], "true": r["true"], "pred": r["pred"][trial], "raw": None,
                     "via": "model" if ms else "replay",
                     "latency_ms": sorted(ms)[len(ms) // 2] if ms else 0.0})  # fmt: skip
    return rows


def haiku_summary(cases: list[dict], path: Path = HAIKU_REF) -> dict:
    s = summarize(haiku_rows(cases, 0, path))
    trials = [summarize(haiku_rows(cases, t, path))["accuracy"]["rate"] for t in range(3)]
    s["accuracy_3_trial_mean"] = sum(trials) / 3
    return s


def ship_decision(candidate: dict, haiku: dict) -> dict:
    acc_ok = ci_overlaps_or_beats(candidate["accuracy"], haiku["accuracy"])
    costly_ok = candidate["costly"]["rate"] <= haiku["costly"]["rate"]
    return {"accuracy_ci_overlaps_or_beats": acc_ok, "costly_not_worse": costly_ok,
            "ship": acc_ok and costly_ok}  # fmt: skip


def frozen_test_path(home: Path, tag: str) -> Path:
    return home / "test" / f"{tag}.json"


def guard_test_run(home: Path, tag: str) -> Path:
    """The frozen test runs once per system: a second run of the same tag is refused."""
    p = frozen_test_path(home, tag)
    if p.exists():
        raise JobPilotError(f"the frozen test was already run for {tag!r} ({p}); not rerunning")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _ci(m: dict) -> str:
    lo, hi = m["ci95"]
    return f"{100 * m['rate']:.1f}% ({m['k']}/{m['n']}; {100 * lo:.0f}-{100 * hi:.0f})"


def table(results: dict[str, dict]) -> str:
    """Markdown table, one row per system summary."""
    lines = ["| System | Accuracy (95% CI) | Costly misses (95% CI) | Format errors | "
             "p50 / p95 latency per email |", "|---|---|---|---|---|"]  # fmt: skip
    for name, s in results.items():
        lat = s["latency_ms"]
        latency = (f"{lat['p50'] / 1000:.2f} s / {lat['p95'] / 1000:.2f} s"
                   if lat.get("p50") is not None else "n/a")  # fmt: skip
        lines.append(f"| {name} | {_ci(s['accuracy'])} | {_ci(s['costly'])} | "
                     f"{s['format_errors']['k']} | {latency} |")  # fmt: skip
    return "\n".join(lines)


def recall_table(results: dict[str, dict]) -> str:
    names = list(results)
    labels = sorted({lab for s in results.values() for lab in s["per_class_recall"]})
    lines = ["| Label (n) | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
    for lab in labels:
        n = next(s["per_class_recall"][lab]["n"] for s in results.values()
                 if lab in s["per_class_recall"])  # fmt: skip
        cells = [f"{s['per_class_recall'][lab]['k']}/{n}" if lab in s["per_class_recall"]
                 else "-" for s in results.values()]  # fmt: skip
        lines.append(f"| {lab} ({n}) | " + " | ".join(cells) + " |")
    return "\n".join(lines)
