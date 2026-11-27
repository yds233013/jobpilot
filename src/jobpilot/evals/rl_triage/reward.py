"""The GRPO reward: code only, no model judges anything.

==========================================  =======
unparseable output or unknown label           -1.0
exact label match                             +1.0
action_needed match (only if label right)     +0.2
company / role match (only if label right)    +0.1 each
costly miss (important email -> noise)        -1.0 extra
==========================================  =======

A format error on an important email also counts as a costly miss: production would
retry and then dead-letter it, so the user never sees it either way.
"""

from __future__ import annotations

from jobpilot.evals.rl_triage.data import IMPORTANT, NOISE, parse_output

FORMAT_ERROR = -1.0
LABEL = 1.0
ACTION = 0.2
FIELD = 0.1
COSTLY = -1.0


def _norm(s) -> str:
    return " ".join(str(s or "").casefold().split())


def is_costly(true_label: str, pred_label: str | None) -> bool:
    return true_label in IMPORTANT and (pred_label is None or pred_label in NOISE)


def reward(text: str, expected: dict) -> tuple[float, dict]:
    """(reward, info) for one completion against the case's expected answer."""
    out = parse_output(text)
    true = expected["label"]
    pred = out["label"] if out else None
    info = {"format_ok": out is not None, "pred": pred, "correct": pred == true,
            "costly": is_costly(true, pred)}  # fmt: skip
    r = FORMAT_ERROR if out is None else 0.0
    if out is not None and pred == true:
        r += LABEL
        if out["action_ok"] and out["action_needed"] == expected.get("action_needed"):
            r += ACTION
        for key in ("company", "role"):
            if _norm(out[key]) == _norm(expected.get(key)):
                r += FIELD
    if info["costly"]:
        r += COSTLY
    return r, info


def group_advantages(rewards: list[float], eps: float = 1e-4) -> list[float]:
    """GRPO: (r - mean) / std within one prompt's group; all zeros when the group agrees."""
    n = len(rewards)
    mean = sum(rewards) / n
    std = (sum((r - mean) ** 2 for r in rewards) / n) ** 0.5
    if std < eps:
        return [0.0] * n
    return [(r - mean) / (std + eps) for r in rewards]
