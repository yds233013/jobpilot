"""Fault injection for any provider (mail or calendar, real or fake).

    inj = FaultInjector(FakeMailProvider(...), seed=7)
    inj.inject("create_draft", "timeout_after_write", on_calls={1})
    inj.inject("search", "rate_limit", probability=0.2)

Call numbers are 1-based and counted per method. Faults raise the same exception
classes the real providers raise, so callers can be tested against realistic failure.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from jobpilot.errors import (
    AuthExpiredError,
    ProviderError,
    ProviderTimeout,
    RateLimitError,
    ServerError,
)

MODES = ("rate_limit", "server_error", "timeout", "auth_expired", "timeout_after_write")
WRITE_METHODS = frozenset({"create_draft"})


@dataclass(frozen=True)
class FaultRule:
    mode: str
    on_calls: frozenset[int] = frozenset()
    probability: float = 0.0


@dataclass
class InjectedFault:
    method: str
    call_number: int
    mode: str


@dataclass
class FaultInjector:
    inner: object
    seed: int | None = None
    rules: dict[str, list[FaultRule]] = field(default_factory=dict)
    calls: Counter = field(default_factory=Counter)
    injected: list[InjectedFault] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def inject(
        self,
        method: str,
        mode: str,
        *,
        on_calls: Iterable[int] = (),
        probability: float = 0.0,
    ) -> FaultInjector:
        if mode not in MODES:
            raise ValueError(f"unknown fault mode {mode!r}; choose from {MODES}")
        if mode == "timeout_after_write" and method not in WRITE_METHODS:
            raise ValueError("timeout_after_write only applies to write methods")
        if not callable(getattr(self.inner, method, None)):
            raise ValueError(f"{type(self.inner).__name__} has no method {method!r}")
        if not 0.0 <= probability <= 1.0:
            raise ValueError("probability must be in [0, 1]")
        rule = FaultRule(mode, frozenset(on_calls), probability)
        self.rules.setdefault(method, []).append(rule)
        return self

    def _pick(self, method: str, n: int) -> str | None:
        for rule in self.rules.get(method, []):
            # Always draw for probabilistic rules so the sequence is seed-stable.
            hit = n in rule.on_calls
            if rule.probability and self._rng.random() < rule.probability:
                hit = True
            if hit:
                return rule.mode
        return None

    @staticmethod
    def _error(mode: str, method: str, n: int) -> ProviderError:
        is_write = method in WRITE_METHODS
        where = f"injected on {method} call #{n}"
        match mode:
            case "rate_limit":
                return RateLimitError(f"429 {where}", status=429)
            case "server_error":
                return ServerError(f"503 {where}", status=503)
            case "auth_expired":
                return AuthExpiredError(f"401 {where}", status=401)
            case "timeout":
                # From the client's side a timed-out write is indistinguishable from one
                # that landed, so it is flagged exactly like timeout_after_write.
                return ProviderTimeout(
                    f"timeout {where}", write_may_have_happened=is_write, retryable=not is_write
                )
            case "timeout_after_write":
                return ProviderTimeout(
                    f"timeout after write {where}", write_may_have_happened=True, retryable=False
                )
        raise AssertionError(mode)  # pragma: no cover

    def __getattr__(self, name: str):
        if name.startswith("_"):  # never expose the wrapped provider's internals
            raise AttributeError(name)
        target = getattr(self.inner, name)
        if not callable(target):
            return target

        def wrapped(*args, **kwargs):
            self.calls[name] += 1
            n = self.calls[name]
            mode = self._pick(name, n)
            if mode is None:
                return target(*args, **kwargs)
            self.injected.append(InjectedFault(name, n, mode))
            if mode == "timeout_after_write":
                target(*args, **kwargs)  # the write really happens...
            raise self._error(mode, name, n)  # ...but the caller only sees a timeout

        return wrapped
