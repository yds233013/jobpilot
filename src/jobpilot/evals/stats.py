"""The statistics behind every eval number (numpy + scipy only).

The rule this module enforces: a change is "better" or "worse" only when the paired
evidence says so; otherwise it is "no detectable difference", reported together with
the smallest effect this sample could have detected. Sample sizes here are small (tens
of cases), so intervals matter more than point estimates.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from scipy import stats as sps

ALPHA = 0.05
POWER = 0.80
N_BOOT = 10_000


# -- proportions ----------------------------------------------------------------------------


def wilson_ci(successes: int, n: int, conf: float = 0.95) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion; well behaved near 0 and 1,
    which is exactly where safety metrics (auto-apply precision) live."""
    if n == 0:
        return 0.0, 1.0
    z = sps.norm.ppf(1 - (1 - conf) / 2)
    p = successes / n
    denom = 1 + z**2 / n
    centre = (p + z**2 / (2 * n)) / denom
    half = z * np.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def rogan_gladen(observed_rate: float, tpr: float, tnr: float) -> float | None:
    """True pass rate from an imperfect judge: (observed + TNR - 1) / (TPR + TNR - 1),
    clipped to [0, 1]. None when the judge is no better than chance (TPR + TNR <= 1)."""
    if any(v is None or v != v for v in (observed_rate, tpr, tnr)):  # nan: unknown
        return None
    youden = tpr + tnr - 1
    if youden <= 0:
        return None
    return float(min(1.0, max(0.0, (observed_rate + tnr - 1) / youden)))


# -- classification -------------------------------------------------------------------------


def confusion_matrix(y_true: Sequence[str], y_pred: Sequence[str], labels: Sequence[str]):
    """Rows = expected label, columns = predicted label."""
    index = {lab: i for i, lab in enumerate(labels)}
    m = np.zeros((len(labels), len(labels)), dtype=int)
    for t, p in zip(y_true, y_pred, strict=True):
        if t in index and p in index:
            m[index[t], index[p]] += 1
    return m


def per_label_prf(y_true: Sequence[str], y_pred: Sequence[str], labels: Sequence[str]) -> dict:
    """{label: {precision, recall, f1, support}}; undefined ratios are reported as 0."""
    out = {}
    for lab in labels:
        tp = sum(t == lab and p == lab for t, p in zip(y_true, y_pred, strict=True))
        fp = sum(t != lab and p == lab for t, p in zip(y_true, y_pred, strict=True))
        fn = sum(t == lab and p != lab for t, p in zip(y_true, y_pred, strict=True))
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        out[lab] = {"precision": precision, "recall": recall, "f1": f1, "support": tp + fn}
    return out


def cohen_kappa(a: Sequence, b: Sequence) -> float:
    """Agreement beyond chance between two raters (here: human vs judge)."""
    a, b = list(a), list(b)
    if not a or len(set(a)) < 2 or len(set(b)) < 2:
        return float("nan")  # a rater with a single class: agreement is undefined
    cats = sorted(set(a) | set(b), key=str)
    po = sum(x == y for x, y in zip(a, b, strict=True)) / len(a)
    pe = sum((a.count(c) / len(a)) * (b.count(c) / len(b)) for c in cats)
    return (po - pe) / (1 - pe)


# -- paired tests ---------------------------------------------------------------------------


def mcnemar_exact(a_correct: Sequence[bool], b_correct: Sequence[bool]) -> tuple[int, int, float]:
    """Exact McNemar test on paired outcomes. Returns (b, c, p): b = cases only A got
    right, c = cases only B got right; p is the two-sided binomial p-value on b vs c."""
    b = sum(bool(x) and not bool(y) for x, y in zip(a_correct, b_correct, strict=True))
    c = sum(bool(y) and not bool(x) for x, y in zip(a_correct, b_correct, strict=True))
    if b + c == 0:
        return b, c, 1.0
    return b, c, float(sps.binomtest(b, b + c, 0.5).pvalue)


def bootstrap_ci(
    fn: Callable[..., float],
    *arrays: Sequence,
    n_boot: int = N_BOOT,
    seed: int = 0,
    conf: float = 0.95,
    clusters: Sequence | None = None,
) -> tuple[float, float]:
    """Percentile bootstrap CI for ``fn(*arrays)``, resampling rows jointly (so pairs
    stay paired). NaN statistics from degenerate resamples are dropped. ``clusters``
    (e.g. the scenario of each row) resamples whole clusters instead of rows, so k
    correlated trials of one scenario are not counted as k independent rows."""
    arrs = [np.asarray(a) for a in arrays]
    n = len(arrs[0])
    if n == 0:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    groups = None
    if clusters is not None:
        keys = list(dict.fromkeys(clusters))
        groups = [np.flatnonzero(np.asarray([c == k for c in clusters])) for k in keys]
    vals = []
    for _ in range(n_boot):
        if groups is None:
            idx = rng.integers(0, n, n)
        else:
            idx = np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])
        v = fn(*(a[idx] for a in arrs))
        if v is not None and not np.isnan(v):
            vals.append(v)
    if not vals:
        return float("nan"), float("nan")
    lo, hi = np.percentile(vals, [100 * (1 - conf) / 2, 100 * (1 + conf) / 2])
    return float(lo), float(hi)


def paired_bootstrap_diff(
    a: Sequence[float],
    b: Sequence[float],
    *,
    clusters: Sequence | None = None,
    n_boot: int = N_BOOT,
    seed: int = 0,
    conf: float = 0.95,
) -> tuple[float, float, float]:
    """mean(b) - mean(a) with a paired percentile-bootstrap CI.

    ``clusters`` (e.g. scenario ids when each scenario has k trials) makes it a cluster
    bootstrap: whole scenarios are resampled, so k correlated trials are not mistaken
    for k independent cases."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    diff = float(b.mean() - a.mean()) if len(a) else float("nan")
    if clusters is None:
        lo, hi = bootstrap_ci(
            lambda x, y: y.mean() - x.mean(), a, b, n_boot=n_boot, seed=seed, conf=conf
        )
        return diff, lo, hi
    keys = list(dict.fromkeys(clusters))
    groups = [np.flatnonzero(np.asarray([c == k for c in clusters])) for k in keys]
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(groups), len(groups))
        idx = np.concatenate([groups[i] for i in pick])
        vals.append(b[idx].mean() - a[idx].mean())
    lo, hi = np.percentile(vals, [100 * (1 - conf) / 2, 100 * (1 + conf) / 2])
    return diff, float(lo), float(hi)


def min_detectable_effect(
    diffs: Sequence[float], *, alpha: float = ALPHA, power: float = POWER, baseline: float = 0.5
) -> float:
    """Smallest true mean difference this many paired cases detect with ``power``
    at two-sided ``alpha``: (z_{1-a/2} + z_{power}) * sd(d) / sqrt(n).

    When the observed differences have no spread (identical runs), sd is taken from
    an independence assumption at ``baseline`` accuracy, sd = sqrt(2 p (1 - p)), so a
    perfect tie never claims it could have seen a tiny effect."""
    d = np.asarray(diffs, dtype=float)
    n = len(d)
    if n < 2:
        return float("inf")
    sd = float(d.std(ddof=1))
    if sd < 1e-12:
        p = min(max(baseline, 1 / n), 1 - 1 / n)
        sd = float(np.sqrt(2 * p * (1 - p)))
    z = sps.norm.ppf(1 - alpha / 2) + sps.norm.ppf(power)
    return float(z * sd / np.sqrt(n))


MIN_CLUSTERS = 8  # fewer paired clusters than this: "insufficient data", never a verdict
EXACT_PERMUTATION_MAX = 20  # enumerate all 2^n sign flips up to this many NONZERO clusters
N_PERMUTATIONS = 20_000
_EXACT_CHUNK = 1 << 14


def sign_flip_detail(d: Sequence[float], *, seed: int = 0) -> tuple[float, bool, int]:
    """(p, exact, n_nonzero) for the two-sided paired sign-flip test on per-cluster mean
    differences ``d``: under "no difference" each cluster's sign is a coin flip.

    Clusters with a zero difference cannot change |sum| under any flip, so they are
    dropped first (the p-value is unchanged; only the enumeration gets smaller). Exact
    (all 2^n flips, in chunks) for n <= EXACT_PERMUTATION_MAX nonzero clusters;
    otherwise Monte Carlo with a fixed seed and the +1 correction, (hits + 1) / (N + 1),
    so a sampled p is never 0."""
    d = np.asarray(d, dtype=float)
    d = d[np.abs(d) >= 1e-12]
    n = len(d)
    if n == 0:
        return 1.0, True, 0
    observed = abs(d.sum())
    if n <= EXACT_PERMUTATION_MAX:
        hits = 0
        cols = np.arange(n)
        for start in range(0, 2**n, _EXACT_CHUNK):
            rows = np.arange(start, min(2**n, start + _EXACT_CHUNK))
            signs = 1 - 2 * ((rows[:, None] >> cols) & 1)
            hits += int(np.sum(np.abs(signs @ d) >= observed - 1e-9))
        return hits / 2**n, True, n
    rng = np.random.default_rng(seed)
    signs = rng.choice([-1, 1], size=(N_PERMUTATIONS, n))
    hits = int(np.sum(np.abs(signs @ d) >= observed - 1e-9))
    return (hits + 1) / (N_PERMUTATIONS + 1), False, n


def sign_flip_test(d: Sequence[float], *, seed: int = 0) -> float:
    """The p-value of :func:`sign_flip_detail`."""
    return sign_flip_detail(d, seed=seed)[0]


@dataclass(frozen=True)
class Comparison:
    """B relative to A on one metric. ``diff`` = B - A."""

    metric: str
    n: int
    a: float
    b: float
    diff: float
    ci: tuple[float, float]
    p_value: float | None
    mde: float
    # better | worse | no detectable difference | insufficient data
    # | ci only (a secondary metric: shown with its CI, never given a verdict)
    verdict: str
    test: str
    discordant: tuple[int, int] | None = None  # McNemar (only A right, only B right)
    higher_is_better: bool = True

    @property
    def improved(self) -> bool:
        """Did B move in the good direction (ignoring significance)?"""
        return self.diff > 0 if self.higher_is_better else self.diff < 0


def _verdict(
    diff: float,
    ci: tuple[float, float],
    p: float | None,
    alpha: float,
    higher_is_better: bool,
    mde: float | None = None,
) -> str:
    lo, hi = ci
    significant = (lo > 0 or hi < 0) and (p is None or p < alpha)
    if mde is not None and abs(diff) < mde:
        significant = False  # smaller than this sample can resolve: not a finding
    if not significant:
        return "no detectable difference"
    good = diff > 0 if higher_is_better else diff < 0
    return "better" if good else "worse"


def compare_binary(
    a: Sequence[bool],
    b: Sequence[bool],
    *,
    metric: str = "accuracy",
    alpha: float = ALPHA,
    seed: int = 0,
    higher_is_better: bool = True,
) -> Comparison:
    """Paired classification outcomes (one per case): McNemar exact + paired bootstrap."""
    xa, xb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    disc_b, disc_c, p = mcnemar_exact(a, b)
    diff, lo, hi = paired_bootstrap_diff(xa, xb, seed=seed)
    mde = min_detectable_effect(xb - xa, alpha=alpha, baseline=float(xa.mean()) if len(xa) else 0.5)
    verdict = (
        "insufficient data"
        if len(xa) < MIN_CLUSTERS
        else _verdict(diff, (lo, hi), p, alpha, higher_is_better)
    )
    return Comparison(
        metric,
        len(xa),
        float(xa.mean()),
        float(xb.mean()),
        diff,
        (lo, hi),
        p,
        mde,
        verdict,
        "McNemar exact + paired bootstrap",
        (disc_b, disc_c),
        higher_is_better,
    )


def compare_scores(
    a: Sequence[float],
    b: Sequence[float],
    *,
    clusters: Sequence | None = None,
    metric: str = "pass rate",
    alpha: float = ALPHA,
    seed: int = 0,
    higher_is_better: bool = True,
    n_boot: int = N_BOOT,
) -> Comparison:
    """Paired scores or pass rates. Each cluster (a scenario with its k trials, or a
    single case) contributes one mean difference; significance comes from an exact
    sign-flip permutation test on those, the CI from a cluster bootstrap. A verdict
    needs at least MIN_CLUSTERS clusters and a difference no smaller than the MDE."""
    xa, xb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    diff, lo, hi = paired_bootstrap_diff(xa, xb, clusters=clusters, seed=seed, n_boot=n_boot)
    if clusters is not None:
        keys = list(dict.fromkeys(clusters))
        cl = np.asarray(clusters, dtype=object)
        per = [float(xb[cl == k].mean() - xa[cl == k].mean()) for k in keys]
    else:
        per = list(xb - xa)
    mde = min_detectable_effect(per, alpha=alpha, baseline=float(xa.mean()) if len(xa) else 0.5)
    p, exact, _ = sign_flip_detail(per, seed=seed)
    n = len(per)
    verdict = (
        "insufficient data"
        if n < MIN_CLUSTERS
        else _verdict(diff, (lo, hi), p, alpha, higher_is_better, mde)
    )
    kind = "exact sign-flip" if exact else "sampled sign-flip (+1 corrected)"
    test = (
        f"{kind} permutation over clusters + cluster bootstrap"
        if clusters is not None
        else f"{kind} permutation + paired bootstrap"
    )
    return Comparison(
        metric,
        n,
        float(xa.mean()),
        float(xb.mean()),
        diff,
        (lo, hi),
        p,
        mde,
        verdict,
        test,
        None,
        higher_is_better,
    )


# -- reliability ----------------------------------------------------------------------------


def pass_at_1_and_pass_k(trials: dict[str, list[bool]]) -> tuple[float, float]:
    """``trials``: scenario -> pass/fail per trial. pass@1 = mean per-scenario pass
    rate; pass^k = share of scenarios where every trial passed (tau-bench reliability)."""
    if not trials:
        return float("nan"), float("nan")
    p1 = float(np.mean([np.mean(v) for v in trials.values()]))
    pk = float(np.mean([all(v) for v in trials.values()]))
    return p1, pk
