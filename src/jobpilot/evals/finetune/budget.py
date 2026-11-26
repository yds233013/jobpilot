"""A hard cap on Anthropic spend, shared across threads, processes and ledgers.

Spend is metered at the transport (:class:`MeteredTransport`), which is only reached by a
real API call (a cassette hit never gets there). Before each call it *reserves* the
worst case for that request (every input token at the cache-write price plus
``max_tokens`` of output) inside the ledger lock, and refuses when
``spent + reserved + worst_case > cap``; after the call it *settles* the reservation to
the response's real cost (or releases it when the call fails). So parallel calls can
never take the total past the cap (approver finding 4).

Ledgers: ``spend.json`` (the fine-tune experiment) and ``eval_spend.json`` (live eval
runs, e.g. recording jobs-suite cassettes). The cap applies to their sum: one budget
for the whole task. Both are updated under one lock file, and each records its cap
history.
"""

from __future__ import annotations

import fcntl
import json
import os
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from jobpilot.errors import LLMUnavailableError

DEFAULT_CAP_USD = 15.0
LEDGERS = ("spend.json", "eval_spend.json")
_LOCAL = threading.Lock()


class BudgetExceeded(LLMUnavailableError):
    """No money left for this call: the LLM is unusable for the rest of the run (the eval
    runner stops and reports the remaining cases as errored, never as wrong answers)."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _read(path: Path) -> dict:
    d = json.loads(path.read_text()) if path.exists() else {}
    d.setdefault("spent_usd", 0.0)
    d.setdefault("reserved_usd", 0.0)
    d.setdefault("by_step", {})
    d.setdefault("cap_history", [])
    return d


def _write(path: Path, d: dict) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(d, indent=1, sort_keys=True))
    os.replace(tmp, path)


class Budget:
    """One ledger (``path``) under a cap on the sum of every ledger in its directory."""

    def __init__(self, path: Path, cap_usd: float = DEFAULT_CAP_USD) -> None:
        self.path, self.cap = Path(path), float(cap_usd)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock_path = self.path.parent / "spend.lock"

    @contextmanager
    def _locked(self):
        with _LOCAL:
            fd = os.open(self.lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                ledgers = {n: _read(self.path.parent / n) for n in {*LEDGERS, self.path.name}}
                mine = ledgers[self.path.name]
                caps = [c["cap_usd"] for c in mine["cap_history"]]
                if not caps or caps[-1] != self.cap:
                    mine["cap_history"].append({"cap_usd": self.cap, "at": _now()})
                yield ledgers, mine
                _write(self.path, mine)
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)

    def spent(self) -> float:
        with self._locked() as (_, mine):
            return mine["spent_usd"]

    def total(self) -> float:
        """Spent plus reserved, over every ledger."""
        with self._locked() as (ledgers, _):
            return sum(d["spent_usd"] + d["reserved_usd"] for d in ledgers.values())

    def reserve(self, usd: float) -> float:
        with self._locked() as (ledgers, mine):
            committed = sum(d["spent_usd"] + d["reserved_usd"] for d in ledgers.values())
            if committed + usd > self.cap:
                raise BudgetExceeded(f"spend cap ${self.cap:.2f} reached (committed "
                                     f"${committed:.4f}, this call could cost ${usd:.4f})")  # fmt: skip
            mine["reserved_usd"] = round(mine["reserved_usd"] + usd, 6)
        return usd

    def settle(self, reserved: float, actual: float, step: str) -> None:
        with self._locked() as (_, mine):
            mine["reserved_usd"] = round(max(0.0, mine["reserved_usd"] - reserved), 6)
            if actual > 0:
                mine["spent_usd"] = round(mine["spent_usd"] + actual, 6)
                mine["by_step"][step] = round(mine["by_step"].get(step, 0.0) + actual, 6)
            mine["updated_at"] = _now()

    def release(self, reserved: float) -> None:
        self.settle(reserved, 0.0, "")


def worst_case_usd(req: dict) -> float:
    """An upper bound on one request's cost: every input character as a token at the
    cache-write price (a token is >= 1 character), plus ``max_tokens`` of output."""
    from jobpilot.llm import CACHE_WRITE_MULTIPLIER, PRICES

    model = str(req.get("model", ""))
    price = PRICES.get(model) or next((p for m, p in PRICES.items() if model.startswith(m)),
                                      max(PRICES.values()))  # fmt: skip
    chars = len(json.dumps({k: v for k, v in req.items() if k != "max_tokens"}))
    return (chars * price[0] * CACHE_WRITE_MULTIPLIER + int(req.get("max_tokens", 0)) * price[1]
            ) / 1e6  # fmt: skip


def usage_usd(raw: dict) -> float:
    from jobpilot.llm import cost_usd

    return cost_usd(raw.get("model", ""), dict(raw.get("usage") or {}))


class MeteredTransport:
    """An LLM transport that reserves, calls ``inner`` and settles: a real call can only
    happen with room for its worst case under the cap. ``inner`` None = the SDK."""

    def __init__(self, budget: Budget, *, step: str, inner=None,
                 max_usd: float | None = None) -> None:  # fmt: skip
        self.budget, self.step, self.inner, self.max_usd = budget, step, inner, max_usd
        self.calls, self.cost, self._held = 0, 0.0, 0.0
        self._cv = threading.Condition()

    def _acquire(self, worst: float) -> float:
        """Reserve ``worst`` in this run's limit and in the shared ledger. While other
        calls of this run are in flight, wait for them to settle instead of failing;
        refuse only when the money is really gone."""
        with self._cv:
            while True:
                over_run = self.max_usd is not None and \
                    self.cost + self._held + worst > self.max_usd  # fmt: skip
                if not over_run:
                    try:
                        held = self.budget.reserve(worst)
                    except BudgetExceeded:
                        if self._held <= 0:
                            raise
                    else:
                        self._held += worst
                        return held
                elif self._held <= 0:
                    raise BudgetExceeded(f"this run's limit ${self.max_usd:.2f} reached "
                                         f"(spent ${self.cost:.4f})")  # fmt: skip
                self._cv.wait(timeout=5)

    def _done(self, worst: float, actual: float) -> None:
        with self._cv:
            self._held -= worst
            self.cost += actual
            self.calls += actual > 0
            self._cv.notify_all()

    def __call__(self, req: dict) -> dict:
        if self.inner is None:
            from jobpilot.llm import anthropic_transport

            self.inner = anthropic_transport()
        worst = worst_case_usd(req)
        held = self._acquire(worst)
        try:
            raw = self.inner(req)
        except BaseException:
            self.budget.release(held)
            self._done(worst, 0.0)
            raise
        if not isinstance(raw, dict):
            raw = raw.to_dict()
        actual = usage_usd(raw)
        self.budget.settle(held, actual, self.step)
        self._done(worst, actual)
        return raw
