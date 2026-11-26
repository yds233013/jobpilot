"""The eval statistics, checked against scipy / scikit-learn and textbook values."""

import numpy as np
import pytest
from scipy import stats as sps
from sklearn.metrics import cohen_kappa_score, confusion_matrix, precision_recall_fscore_support

from jobpilot.evals import stats


def test_wilson_matches_known_values():
    # Newcombe (1998), Table I: 81/263 -> 0.2553-0.3662
    lo, hi = stats.wilson_ci(81, 263)
    assert lo == pytest.approx(0.2553, abs=1e-4) and hi == pytest.approx(0.3662, abs=1e-4)
    lo, hi = stats.wilson_ci(0, 10)  # never a negative or empty interval at 0
    assert lo == 0.0 and hi == pytest.approx(0.2775, abs=1e-4)
    lo, hi = stats.wilson_ci(50, 50)  # 100% observed is still not "certainly 100%"
    assert hi == 1.0 and lo == pytest.approx(0.9287, abs=1e-4)
    assert stats.wilson_ci(0, 0) == (0.0, 1.0)


def test_wilson_matches_scipy_binomtest():
    for k, n in [(3, 17), (40, 41), (12, 30)]:
        ci = sps.binomtest(k, n).proportion_ci(method="wilson")
        assert stats.wilson_ci(k, n) == pytest.approx((ci.low, ci.high), abs=1e-9)


def test_mcnemar_exact_is_binomial_on_discordant_pairs():
    rng = np.random.default_rng(1)
    a = rng.random(60) < 0.7
    b = rng.random(60) < 0.8
    nb, nc, p = stats.mcnemar_exact(a, b)
    assert nb == int(np.sum(a & ~b)) and nc == int(np.sum(~a & b))
    assert p == pytest.approx(sps.binomtest(nb, nb + nc, 0.5).pvalue)
    assert stats.mcnemar_exact([True, False], [True, False]) == (0, 0, 1.0)
    # 10 discordant, all favouring B: p = 2 * 0.5**10
    _, _, p = stats.mcnemar_exact([False] * 10 + [True] * 5, [True] * 15)
    assert p == pytest.approx(2 * 0.5**10)


def test_kappa_matches_sklearn():
    rng = np.random.default_rng(2)
    h = rng.random(40) < 0.6
    j = np.where(rng.random(40) < 0.8, h, ~h)
    assert stats.cohen_kappa(h.tolist(), j.tolist()) == pytest.approx(cohen_kappa_score(h, j))
    # a rater with a single class: agreement is undefined, not 1.0 or 0.0
    assert np.isnan(stats.cohen_kappa([True] * 5, [True] * 5))
    assert np.isnan(stats.cohen_kappa([True, False, True], [True, True, True]))


def test_per_label_and_confusion_match_sklearn():
    labels = ["a", "b", "c"]
    y_true = list("aabbbcca")
    y_pred = list("abbbccca")
    m = stats.confusion_matrix(y_true, y_pred, labels)
    assert (m == confusion_matrix(y_true, y_pred, labels=labels)).all()
    p, r, f, s = precision_recall_fscore_support(y_true, y_pred, labels=labels, zero_division=0)
    ours = stats.per_label_prf(y_true, y_pred, labels)
    for i, lab in enumerate(labels):
        assert ours[lab]["precision"] == pytest.approx(p[i])
        assert ours[lab]["recall"] == pytest.approx(r[i])
        assert ours[lab]["f1"] == pytest.approx(f[i])
        assert ours[lab]["support"] == s[i]


def test_bootstrap_is_deterministic_and_close_to_scipy():
    rng = np.random.default_rng(3)
    x = rng.normal(0.3, 1.0, 80)
    ours = stats.bootstrap_ci(np.mean, x, n_boot=5000, seed=0)
    assert ours == stats.bootstrap_ci(np.mean, x, n_boot=5000, seed=0)
    ref = sps.bootstrap((x,), np.mean, n_resamples=5000, method="percentile", random_state=0)
    assert ours[0] == pytest.approx(ref.confidence_interval.low, abs=0.03)
    assert ours[1] == pytest.approx(ref.confidence_interval.high, abs=0.03)


def test_paired_bootstrap_diff_and_cluster_bootstrap():
    a = [0, 1, 0, 1, 1, 0, 1, 0] * 5
    b = [1, 1, 1, 1, 1, 0, 1, 1] * 5
    diff, lo, hi = stats.paired_bootstrap_diff(a, b, n_boot=2000)
    assert diff == pytest.approx(0.375) and lo > 0 and hi < 0.6
    # k=3 identical trials per scenario: the cluster CI is wider than pretending the
    # 3 trials are independent cases
    clusters = [i // 3 for i in range(len(a))]
    _, clo, chi = stats.paired_bootstrap_diff(a, b, clusters=clusters, n_boot=2000)
    assert chi - clo >= (hi - lo) * 0.9


def test_rogan_gladen():
    # true prevalence 0.6, judge TPR 0.9, TNR 0.8: observed = 0.6*0.9 + 0.4*0.2 = 0.62
    assert stats.rogan_gladen(0.62, 0.9, 0.8) == pytest.approx(0.6)
    assert stats.rogan_gladen(0.99, 0.9, 0.8) == 1.0  # clipped
    assert stats.rogan_gladen(0.5, 0.5, 0.5) is None  # a coin-flip judge tells nothing


def test_min_detectable_effect():
    d = np.array([0, 1, 0, -1, 0, 0, 1, 0] * 10, dtype=float)
    expected = (sps.norm.ppf(0.975) + sps.norm.ppf(0.8)) * d.std(ddof=1) / np.sqrt(len(d))
    assert stats.min_detectable_effect(d) == pytest.approx(expected)
    # identical runs: fall back to an independence assumption, never 0
    assert stats.min_detectable_effect([0.0] * 40, baseline=0.8) > 0.1
    assert stats.min_detectable_effect([0.0]) == float("inf")


def test_compare_verdicts():
    rng = np.random.default_rng(4)
    a = rng.random(200) < 0.6
    b = a | (rng.random(200) < 0.5)  # B fixes about half of A's failures
    better = stats.compare_binary(a, b)
    assert better.verdict == "better" and better.p_value < 0.05 and better.diff > 0
    assert stats.compare_binary(b, a).verdict == "worse"
    same = stats.compare_binary(a, a)
    assert same.verdict == "no detectable difference" and same.p_value == 1.0
    small = stats.compare_binary([True, False] * 5, [True, True] + [True, False] * 4)
    assert small.verdict == "no detectable difference" and small.mde > 0.2  # n=10 is tiny


def test_pass_at_1_and_pass_hat_k():
    trials = {"s1": [True, True, True], "s2": [True, False, True], "s3": [False, False, False]}
    p1, pk = stats.pass_at_1_and_pass_k(trials)
    assert p1 == pytest.approx((1 + 2 / 3 + 0) / 3) and pk == pytest.approx(1 / 3)


# -- round 1: the permutation test, minimum evidence, directions ----------------------------


def test_sign_flip_exact_matches_a_hand_count():
    # d = [1,1,1,1,1,1,1,1]: only the all-plus and all-minus flips reach |mean| = 1
    assert stats.sign_flip_test([1.0] * 8) == pytest.approx(2 / 256)
    assert stats.sign_flip_test([0.0] * 10) == 1.0
    d = [0.5, -0.2, 0.3, 0.1, 0.0, 0.4, -0.1, 0.2, 0.3]
    exact = stats.sign_flip_test(d)
    big = d * 2  # 18 clusters -> Monte Carlo with a fixed seed: deterministic
    assert stats.sign_flip_test(big) == stats.sign_flip_test(big)
    assert 0 < exact < 1


def test_sign_flip_agrees_with_scipy_permutation_test():
    rng = np.random.default_rng(5)
    d = rng.normal(0.2, 1.0, 12)
    ref = sps.permutation_test((d,), np.mean, permutation_type="samples", n_resamples=np.inf).pvalue
    assert stats.sign_flip_test(d) == pytest.approx(ref)


def test_compare_scores_needs_eight_clusters():
    a, b = [0.0] * 7 * 3, [1.0] * 7 * 3
    c = stats.compare_scores(a, b, clusters=[i // 3 for i in range(21)])
    assert c.verdict == "insufficient data"
    c = stats.compare_scores([0.0] * 24, [1.0] * 24, clusters=[i // 3 for i in range(24)])
    assert c.verdict == "better"


def test_compare_scores_ignores_differences_below_the_mde():
    # paired differences with mean = 2.3 sd / sqrt(n): "significant" at 5% (z > 1.96)
    # but below the 80%-power MDE (2.8 sd / sqrt(n)): too small to call
    rng = np.random.default_rng(6)
    e = rng.normal(0, 1, 40)
    d = (e - e.mean()) / e.std(ddof=1) + 2.3 / np.sqrt(40)
    c = stats.compare_scores(np.zeros(40), d)
    assert c.p_value < 0.05 and abs(c.diff) < c.mde
    assert c.verdict == "no detectable difference"


def test_compare_scores_null_false_positive_rate():
    """B3: 10 scenarios x k=3 trials, A and B from the same distribution. A valid test
    calls "better" or "worse" at most ~5% of the time."""
    rng = np.random.default_rng(7)
    clusters = [i // 3 for i in range(30)]
    hits, sims = 0, 300
    for _ in range(sims):
        p = np.repeat(rng.uniform(0.2, 0.9, 10), 3)  # per-scenario difficulty
        a = (rng.random(30) < p).astype(float)
        b = (rng.random(30) < p).astype(float)
        c = stats.compare_scores(a, b, clusters=clusters, seed=0, n_boot=1000)
        hits += c.verdict in ("better", "worse")
    assert hits / sims <= 0.06, hits / sims


def test_lower_is_better_metrics_read_the_right_way():
    a = np.full(30, 0.010)
    b = a / 17  # 17x cheaper
    c = stats.compare_scores(a + np.linspace(0, 1e-4, 30), b, higher_is_better=False, metric="cost")
    assert c.verdict == "better" and c.improved
    assert (
        stats.compare_scores(b, a + np.linspace(0, 1e-4, 30), higher_is_better=False).verdict
        == "worse"
    )


def test_rogan_gladen_unknown_rates():
    assert stats.rogan_gladen(0.5, float("nan"), 0.9) is None


# -- night-sim review: exact over nonzero clusters, +1-corrected sampling -------------------


def test_sign_flip_is_exact_over_the_nonzero_clusters():
    # 11 discordant clusters among 42 (the run-3 retry arm): exact = 2 / 2^11
    d = [-1.0] * 11 + [0.0] * 31
    p, exact, n = stats.sign_flip_detail(d)
    assert exact and n == 11 and p == pytest.approx(2 / 2**11)
    # zeros never change the p-value
    assert stats.sign_flip_test([0.5, -0.2, 0.3] + [0.0] * 30) == stats.sign_flip_test(
        [0.5, -0.2, 0.3]
    )


def test_sign_flip_samples_with_plus_one_beyond_twenty():
    p, exact, n = stats.sign_flip_detail([1.0] * 25)
    assert not exact and n == 25
    assert p == pytest.approx(1 / (stats.N_PERMUTATIONS + 1))  # never 0
    c = stats.compare_scores([0.0] * 25, [1.0] * 25)
    assert "sampled sign-flip (+1 corrected)" in c.test
