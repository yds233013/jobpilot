"""``jobpilot eval unknowns``: find what neither the failure taxonomy nor the tests cover.

Offline and deterministic (TF-IDF + agglomerative clustering, no embeddings, no LLM, no
network). Names (words mostly written Capitalized) and tokens with digits are dropped, so
traces cluster by what happened, not by who was in them or when.

Inputs are traces from eval runs and, optionally, the product's own traces (read-only).
References are (a) every known failure mode (name, description, the human's notes) and
(b) every existing test (regression cases, drafting and assistant scenarios, synthetic
triage cases). Everything is vectorized in one space; the traces are clustered and each
cluster is compared with its nearest failure mode and nearest OTHER test (an eval
trace trivially resembles its own case, so that one is left out).

Each cluster gets one status:

* ``NEW``: like no known failure mode and no test. Unknown unknowns: read these first.
* ``KNOWN-UNTESTED``: like a known failure mode, but no test looks like it. Pin one.
* ``TESTED``: a test exists for this kind of trace.

Singleton traces far from every other trace and every reference are reported as
``outliers`` (the long tail). The monitor's ``discover`` does the LLM-reviewed version of
this for production; this one is free and runs anywhere, including in tests.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

from jobpilot.evals.errors import Item, _mode_docs

DEFAULT_DISTANCE = 0.75  # cosine distance, average linkage, between traces in a cluster
MODE_MATCH = 0.25  # cluster centroid vs a failure mode: at or above = "like that mode"
TEST_MATCH = 0.30  # cluster centroid vs a test case: at or above = "a test covers it"
OUTLIER_MAX_SIM = 0.15  # a trace this unlike every other trace and reference is an outlier
MAX_TEXT = 4000


def _strings(x) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return [
            s for k, v in x.items() if k not in ("id", "source", "now", "date") for s in _strings(v)
        ]
    if isinstance(x, list):
        return [s for v in x for s in _strings(v)]
    return []


def test_case_docs() -> dict[str, str]:
    """Every existing test case as one text, keyed ``<set>:<id>``."""
    from jobpilot.evals import datasets
    from jobpilot.evals.assistant_suite import assistant_scenarios

    docs: dict[str, str] = {}
    for row in datasets.read_jsonl(datasets.REGRESSIONS):
        docs[f"regression:{row['case']['id']}"] = " ".join(_strings(row["case"]))[:MAX_TEXT]
    for s in datasets.drafting_scenarios("scenarios"):
        docs[f"drafting:{s['id']}"] = " ".join(_strings(s))[:MAX_TEXT]
    for s in assistant_scenarios("all"):
        docs[f"assistant:{s['id']}"] = " ".join(_strings(s))[:MAX_TEXT]
    for c in datasets.triage_cases("synthetic"):
        docs[f"triage:{c['id']}"] = " ".join(_strings(c.get("email", {})))[:MAX_TEXT]
    return {k: v for k, v in docs.items() if v.strip()}


@dataclass
class Cluster:
    status: str  # NEW | KNOWN-UNTESTED | TESTED
    members: list[str]  # item refs
    terms: list[str]
    nearest_mode: str | None
    mode_sim: float
    nearest_test: str | None
    test_sim: float
    graders_failed: int  # members an eval grader failed (production traces: 0)


@dataclass
class NoveltyReport:
    n_items: int
    n_modes: int
    n_tests: int
    clusters: list[Cluster] = field(default_factory=list)
    outliers: list[tuple[str, float]] = field(default_factory=list)  # (ref, max similarity)
    singletons: int = 0  # one-trace clusters NOT far enough to be outliers (not shown)

    def by_status(self, status: str) -> list[Cluster]:
        return [c for c in self.clusters if c.status == status]


def _cluster(x: np.ndarray, distance: float) -> list[list[int]]:
    if len(x) == 0:
        return []
    if len(x) == 1:
        return [[0]]
    from sklearn.cluster import AgglomerativeClustering

    labels = AgglomerativeClustering(
        n_clusters=None, distance_threshold=distance, metric="cosine", linkage="average"
    ).fit_predict(x + 1e-12)
    groups: dict[int, list[int]] = {}
    for i, lab in enumerate(labels):
        groups.setdefault(int(lab), []).append(i)
    return sorted(groups.values(), key=lambda g: (-len(g), g[0]))


def detect(
    items: list[Item],
    modes: dict[str, str],
    tests: dict[str, str],
    *,
    distance: float = DEFAULT_DISTANCE,
    min_cluster: int = 2,
) -> NoveltyReport:
    from jobpilot.evals.textsim import cosine, proper_nouns, tfidf, top_terms

    rep = NoveltyReport(len(items), len(modes), len(tests))
    if not items:
        return rep
    mode_names, test_names = list(modes), list(tests)
    texts = [i.body[:MAX_TEXT] for i in items]
    corpus = texts + [modes[m] for m in mode_names] + [tests[t] for t in test_names]
    x, vocab = tfidf(corpus, stop=proper_nouns(corpus), no_digits=True)
    xi = x[: len(items)]
    xm = x[len(items) : len(items) + len(mode_names)]
    xt = x[len(items) + len(mode_names) :]
    pair = cosine(xi, xi)
    np.fill_diagonal(pair, 0.0)
    to_refs = np.hstack([cosine(xi, xm), cosine(xi, xt)]) if mode_names or test_names else None

    for g in _cluster(xi, distance):
        if len(g) < min_cluster:
            i = g[0]
            best = max(
                float(pair[i].max()) if len(items) > 1 else 0.0,
                float(to_refs[i].max()) if to_refs is not None and to_refs.size else 0.0,
            )
            if best < OUTLIER_MAX_SIM:
                rep.outliers.append((items[i].ref, round(best, 3)))
            else:
                rep.singletons += 1
            continue
        centroid = xi[g].mean(axis=0, keepdims=True)
        ms = cosine(centroid, xm)[0] if mode_names else np.zeros(0)
        ts = cosine(centroid, xt)[0] if test_names else np.zeros(0)
        # an eval trace is trivially "like" its own case: only OTHER tests count
        own = {items[i].case_id for i in g} - {None}
        if own and ts.size:
            ts = ts * np.array([t.partition(":")[2] not in own for t in test_names])
        m_i = int(ms.argmax()) if ms.size else None
        t_i = int(ts.argmax()) if ts.size else None
        mode_sim = float(ms[m_i]) if m_i is not None else 0.0
        test_sim = float(ts[t_i]) if t_i is not None else 0.0
        status = (
            "TESTED"
            if test_sim >= TEST_MATCH
            else "KNOWN-UNTESTED"
            if mode_sim >= MODE_MATCH
            else "NEW"
        )
        rep.clusters.append(
            Cluster(
                status=status,
                members=[items[i].ref for i in g],
                terms=top_terms(xi, vocab, g, 5),
                nearest_mode=mode_names[m_i] if m_i is not None else None,
                mode_sim=round(mode_sim, 3),
                nearest_test=test_names[t_i] if t_i is not None else None,
                test_sim=round(test_sim, 3),
                graders_failed=sum(1 for i in g if items[i].graders_failed),
            )
        )
    order = {"NEW": 0, "KNOWN-UNTESTED": 1, "TESTED": 2}
    rep.clusters.sort(key=lambda c: (order[c.status], -c.graders_failed, -len(c.members)))
    return rep


def known_modes(store) -> dict[str, str]:
    return _mode_docs(store)


def report_markdown(rep: NoveltyReport, sources: list[str]) -> str:
    out = [
        "# New patterns (unknown unknowns)",
        "",
        f"{rep.n_items} trace(s) from {', '.join(sources) or '-'}; compared with "
        f"{rep.n_modes} known failure mode(s) and {rep.n_tests} test case(s). Offline "
        f"TF-IDF + clustering (distance {DEFAULT_DISTANCE}); a cluster is like a mode at "
        f"cosine >= {MODE_MATCH}, covered by a test at >= {TEST_MATCH}.",
        "",
        f"- NEW (no failure mode, no test): {len(rep.by_status('NEW'))} cluster(s)",
        f"- KNOWN-UNTESTED (a known mode, no test): {len(rep.by_status('KNOWN-UNTESTED'))}",
        f"- TESTED: {len(rep.by_status('TESTED'))}",
        f"- outliers (singletons unlike everything): {len(rep.outliers)}",
        f"- other singleton traces (in no cluster, not listed): {rep.singletons}",
        "",
        "| # | Status | Size | Grader fails | Top terms | Nearest mode (sim) | Nearest test (sim) "
        "| Examples |",
        "|---:|---|---:|---:|---|---|---|---|",
    ]
    for n, c in enumerate(rep.clusters, 1):
        out.append(
            f"| {n} | {c.status} | {len(c.members)} | {c.graders_failed} | "
            f"{', '.join(c.terms)} | {c.nearest_mode or '-'} ({c.mode_sim:.2f}) | "
            f"{c.nearest_test or '-'} ({c.test_sim:.2f}) | "
            + ", ".join(f"`{m}`" for m in c.members[:3])
            + " |"
        )
    if rep.outliers:
        out += ["", "## Outliers", ""]
        out += [f"- `{ref}` (max similarity {sim:.2f})" for ref, sim in rep.outliers]
    out += [
        "",
        "Next: review the NEW clusters and outliers with `jobpilot eval errors <run>` "
        "(they become failure modes or are fine), and pin an example of each "
        "KNOWN-UNTESTED cluster with `jobpilot eval pin <ref>`.",
    ]
    return "\n".join(out) + "\n"


def report_json(rep: NoveltyReport) -> str:
    return json.dumps(
        {
            "n_items": rep.n_items,
            "clusters": [c.__dict__ for c in rep.clusters],
            "outliers": rep.outliers,
        },
        indent=1,
    )
