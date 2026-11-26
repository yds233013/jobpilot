"""Offline text similarity for error analysis and the unknown-unknowns detector.

TF-IDF over words (the monitor's tokenizer: lower case, crude plural strip, English stop
words removed) and cosine similarity. No embeddings, no network, deterministic.
"""

from __future__ import annotations

import re

import numpy as np

from jobpilot.monitor.discover import _tokens, cluster_sentences  # noqa: F401 (re-export)


def proper_nouns(texts: list[str]) -> frozenset[str]:
    """Words written Capitalized more often than lower case across the corpus (people,
    companies, places). Clustering BEHAVIOUR should not group traces by who is in them:
    synthetic worlds reuse the same names across unrelated cases."""
    from collections import Counter

    cap, low = Counter(), Counter()
    for t in texts:
        for w in re.findall(r"[A-Za-z][a-z]+", t):
            (cap if w[0].isupper() else low)[w.lower()] += 1
    return frozenset(_tokens(" ".join(w for w, n in cap.items() if n > low[w])))


def _vectorizer(stop: frozenset[str] = frozenset(), *, no_digits: bool = False):
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer

    def keep(t: str) -> bool:
        return (
            t not in ENGLISH_STOP_WORDS
            and t not in stop
            and not (no_digits and any(c.isdigit() for c in t))
        )

    return TfidfVectorizer(
        tokenizer=lambda s: [t for t in _tokens(s) if keep(t)],
        lowercase=False,
        token_pattern=None,
        sublinear_tf=True,
    )


def tfidf(
    texts: list[str], *, stop: frozenset[str] = frozenset(), no_digits: bool = False
) -> tuple[np.ndarray, list[str]]:
    """(L2-normalized rows, vocabulary). An all-stop-word corpus gives zero columns.
    ``stop``: extra words to drop; ``no_digits``: drop tokens with digits (dates, ids)."""
    if not texts:
        return np.zeros((0, 0)), []
    vec = _vectorizer(stop, no_digits=no_digits)
    try:
        x = vec.fit_transform(texts).toarray()
    except ValueError:  # empty vocabulary
        return np.zeros((len(texts), 0)), []
    return x, list(vec.get_feature_names_out())


def cosine(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Pairwise cosine similarity of the rows of ``a`` and ``b`` (zero rows -> 0)."""
    if a.size == 0 or b.size == 0:
        return np.zeros((len(a), len(b)))
    na = np.linalg.norm(a, axis=1, keepdims=True)
    nb = np.linalg.norm(b, axis=1, keepdims=True)
    na[na == 0] = 1.0
    nb[nb == 0] = 1.0
    return (a / na) @ (b / nb).T


def top_terms(x: np.ndarray, vocab: list[str], rows: list[int], k: int = 3) -> list[str]:
    """The ``k`` terms with the most TF-IDF mass over ``rows`` (ties: alphabetical)."""
    if not vocab or not rows:
        return []
    mass = x[rows].sum(axis=0)
    order = sorted(range(len(vocab)), key=lambda i: (-mass[i], vocab[i]))
    return [vocab[i] for i in order[:k] if mass[i] > 0]


def snake(text: str, max_len: int = 40) -> str:
    """A failure-mode name: lower snake_case, ascii words only."""
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:max_len].rstrip("_") or "unnamed"
