"""Automatic style-similarity metrics. THESE ARE A PROXY: they measure surface features
the owner's mail happens to have, not whether the owner would say "that sounds like me".
The verdict is the blind A/B (:mod:`.ab`); the proxy is for iterating cheaply between
human sessions, and is reported under its own heading.

Per candidate email (each against the owner's real email for the same item, and the
owner's training mail):

* ``char_cosine``: TF-IDF character 2-4-gram cosine to the owner's real email for this
  item (fitted on the owner's training mail). Mixes content and style.
* ``style_distance``: mean absolute z-score of 9 stylometric features (length, sentence
  length, em dashes, exclamations, questions, contractions, lower-case greeting /
  sign-off, AI-isms) against the owner's training distribution (std floored at
  0.25, each |z| clipped at 5). Lower = closer.
* ``ai_isms``: count of stock AI-register phrases ("I hope this email finds you well").
* ``greeting_match`` / ``signoff_match``: the first / last line has the same *shape*
  (words lower-cased, the name masked) as one of the owner's 3 most common shapes.
"""

from __future__ import annotations

import re
from collections import Counter

import numpy as np

from jobpilot.evals.stats import bootstrap_ci

AI_ISMS = ("hope this email finds you well", "hope this message finds you well",
           "i am writing to", "i am excited", "i would be thrilled", "express my",
           "strong interest", "at your earliest convenience", "do not hesitate",
           "thank you for your time and consideration", "i look forward to",
           "please let me know if", "best regards", "warm regards", "i wanted to follow up",
           "i remain", "aligns closely", "delve", "i truly appreciate")  # fmt: skip
# A feature the owner never varies (e.g. 0 AI-isms) has std 0: floor it and clip |z| so one
# feature cannot dominate the mean (first synthetic run: distances of ~280).
STD_FLOOR = 0.25
Z_CLIP = 5.0
FEATURES = ("words", "sent_len", "em_dash", "exclaim", "question", "contraction",
            "lower_greeting", "lower_signoff", "ai_isms")  # fmt: skip


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.?!])\s+|\n+", text) if s.strip()]


def ai_isms(text: str) -> int:
    t = text.lower()
    return sum(t.count(p) for p in AI_ISMS)


def features(text: str) -> dict[str, float]:
    words = re.findall(r"[\w']+", text)
    n = max(1, len(words))
    lines = [ln.strip() for ln in text.strip().split("\n") if ln.strip()]
    first, last = (lines[0] if lines else ""), (lines[-1] if lines else "")
    return {
        "words": float(len(words)),
        "sent_len": len(words) / max(1, len(_sentences(text))),
        "em_dash": 100 * (text.count("—") + text.count(" - ")) / n,
        "exclaim": 100 * text.count("!") / n,
        "question": 100 * text.count("?") / n,
        "contraction": 100 * len(re.findall(r"\b\w+'(?:m|re|s|d|ll|ve|t)\b", text)) / n,
        "lower_greeting": float(bool(first) and first[0].islower()),
        "lower_signoff": float(bool(last) and last.lstrip("—– -")[:1].islower()),
        "ai_isms": float(ai_isms(text)),
    }


def shape(line: str) -> str:
    """A greeting/sign-off's shape: names masked, words lower-cased; case kept as a flag."""
    s = re.sub(r"\b[A-Z][a-z]+\b", "<name>", line.strip()) if line.strip()[:1].islower() \
        else re.sub(r"(?<=\s)[A-Z][a-z]+\b", "<name>", line.strip())  # fmt: skip
    return ("L:" if line.strip()[:1].islower() else "U:") + s.lower()


class OwnerStyle:
    """The owner's training-mail statistics, fitted once."""

    def __init__(self, owner_train: list[str]) -> None:
        from sklearn.feature_extraction.text import TfidfVectorizer

        if not owner_train:
            raise ValueError("need the owner's training emails")
        self.vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True)
        self.vec.fit(owner_train)
        f = np.array([[features(t)[k] for k in FEATURES] for t in owner_train])
        self.mean, self.std = f.mean(0), np.maximum(f.std(0), STD_FLOOR)
        firsts = Counter(shape(t.strip().split("\n")[0]) for t in owner_train)
        lasts = Counter(shape(t.strip().split("\n")[-1]) for t in owner_train)
        self.greetings = {s for s, _ in firsts.most_common(3)}
        self.signoffs = {s for s, _ in lasts.most_common(3)}

    def score(self, candidate: str, reference: str) -> dict[str, float]:
        a, b = self.vec.transform([candidate, reference])
        cos = float((a.multiply(b)).sum() / ((a.multiply(a).sum() * b.multiply(b).sum()) ** 0.5
                                              or 1.0))  # fmt: skip
        f = np.array([features(candidate)[k] for k in FEATURES])
        lines = [ln for ln in candidate.strip().split("\n") if ln.strip()] or [""]
        return {"char_cosine": round(cos, 4),
                "style_distance": round(float(np.minimum(np.abs((f - self.mean) / self.std),
                                                         Z_CLIP).mean()), 4),
                "ai_isms": float(ai_isms(candidate)),
                "greeting_match": float(shape(lines[0]) in self.greetings),
                "signoff_match": float(shape(lines[-1]) in self.signoffs)}  # fmt: skip


def summarize(scores: dict[str, list[dict]]) -> dict:
    """{system: {metric: {mean, ci95, n}}}, bootstrap CIs over items."""
    out: dict = {}
    for arm, rows in scores.items():
        out[arm] = {}
        for m in ("char_cosine", "style_distance", "ai_isms", "greeting_match", "signoff_match"):
            xs = np.array([r[m] for r in rows], dtype=float)
            lo, hi = bootstrap_ci(np.mean, xs, n_boot=2000) if len(xs) else (float("nan"),) * 2
            out[arm][m] = {"mean": round(float(xs.mean()), 4) if len(xs) else None,
                              "ci95": [round(lo, 4), round(hi, 4)], "n": int(len(xs))}  # fmt: skip
    return out


def paired_diff(a: list[dict], b: list[dict], metric: str) -> dict:
    """mean(a - b) over the same items, with a paired bootstrap 95% CI."""
    from jobpilot.evals.stats import paired_bootstrap_diff

    xa = [r[metric] for r in a]
    xb = [r[metric] for r in b]
    d, lo, hi = paired_bootstrap_diff(xb, xa, n_boot=2000)  # mean(xa) - mean(xb)
    return {"metric": metric, "diff": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)],
            "n": len(xa)}
