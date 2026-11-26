"""Normalized edit distance between our draft and what the user actually sent."""

from __future__ import annotations

import re

_WORD = re.compile(r"\w+", re.UNICODE)

# Below SMALL the user sent our draft essentially as written (success); above LARGE they
# rewrote it (a quality signal). In between is ambiguous and left to the human.
SMALL_EDIT = 0.15
LARGE_EDIT = 0.40


def words(text: str) -> list[str]:
    """Lower-cased word tokens: whitespace, punctuation and line wrapping don't count."""
    return _WORD.findall((text or "").casefold())


def levenshtein(a: list[str], b: list[str]) -> int:
    """Word-level Levenshtein distance (insert / delete / substitute = 1)."""
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def edit_distance(ours: str, theirs: str) -> float:
    """0.0 (identical words) .. 1.0 (nothing in common): distance / longer length."""
    a, b = words(ours), words(theirs)
    if not a and not b:
        return 0.0
    return round(levenshtein(a, b) / max(len(a), len(b)), 4)


def edit_band(distance: float | None) -> str:
    """small | medium | large | unknown."""
    if distance is None:
        return "unknown"
    if distance <= SMALL_EDIT:
        return "small"
    return "large" if distance >= LARGE_EDIT else "medium"
