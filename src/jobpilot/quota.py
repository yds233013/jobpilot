"""Client-side Gmail quota limiting, in Gmail's own quota units.

Gmail charges each method a number of "quota units" and enforces a per-user,
per-minute limit. The limiter keeps a sliding 60-second window of what this process
has spent and blocks (sleeps) before a call that would exceed the budget, so we stay
under the limit instead of discovering it through 403 rateLimitExceeded errors.

The budget is adaptive: it starts at the configured maximum, is halved (floor 250) on
every rate-limit error Gmail returns, and after 5 minutes without one it grows by 10%
per 5 clean minutes back toward the maximum.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable

log = logging.getLogger(__name__)

# https://developers.google.com/gmail/api/reference/quota
GMAIL_COSTS = {
    "users.getProfile": 1,
    "users.history.list": 2,
    "users.messages.list": 5,
    "users.messages.get": 5,
    "users.messages.attachments.get": 5,
    "users.threads.list": 10,
    "users.threads.get": 10,
    "users.drafts.create": 10,
    "users.drafts.list": 5,
    "users.drafts.get": 5,
    "users.labels.list": 1,
    # Phase 7, only via assistant/executor.py with a one-time capability
    "users.drafts.send": 100,
}
DEFAULT_UNITS_PER_MINUTE = 3000  # conservative; Gmail's documented ceiling is higher
FLOOR_UNITS_PER_MINUTE = 250
RECOVER_AFTER_SECONDS = 300.0
RECOVER_FACTOR = 1.10


class QuotaLimiter:
    def __init__(
        self,
        units_per_minute: int = DEFAULT_UNITS_PER_MINUTE,
        *,
        window: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        floor: int = FLOOR_UNITS_PER_MINUTE,
        recover_after: float = RECOVER_AFTER_SECONDS,
        recover_factor: float = RECOVER_FACTOR,
    ) -> None:
        if units_per_minute <= 0:
            raise ValueError("units_per_minute must be positive")
        self.max_units_per_minute = units_per_minute
        self.units_per_minute = units_per_minute  # current (adaptive) budget
        self.floor = min(floor, units_per_minute)
        self.recover_after = recover_after
        self.recover_factor = recover_factor
        self._last_change: float | None = None  # time of the last rate limit
        self._penalized_to = units_per_minute
        self.window = window
        self._clock = clock
        self._sleep = sleep
        self._spent: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()
        self.total_units = 0
        self.total_wait = 0.0

    def penalize(self) -> None:
        """Gmail said we were too fast: halve the *current* budget (not below the floor)."""
        with self._lock:
            now = self._clock()
            self._maybe_recover(now)
            old = self.units_per_minute
            self.units_per_minute = max(self.floor, old // 2)
            self._penalized_to = self.units_per_minute
            self._last_change = now  # time of the last rate limit
            log.warning(
                "Gmail rate limit: quota budget %d -> %d units/min (max %d)",
                old, self.units_per_minute, self.max_units_per_minute,
            )  # fmt: skip

    def _maybe_recover(self, now: float) -> None:
        """Budget = penalized budget x 1.1 per full 5 clean minutes since the last rate
        limit, capped at the max. Computed from elapsed time, not per call."""
        if self._last_change is None:
            return
        steps = int((now - self._last_change) // self.recover_after)
        target = self._penalized_to
        for _ in range(steps):
            target = max(target + 1, int(target * self.recover_factor))
            if target >= self.max_units_per_minute:
                target = self.max_units_per_minute
                break
        if target != self.units_per_minute:
            log.info(
                "Gmail quota: %d clean min since the last rate limit, budget %d -> %d "
                "units/min (max %d)", int((now - self._last_change) // 60),
                self.units_per_minute, target, self.max_units_per_minute,
            )  # fmt: skip
            self.units_per_minute = target

    def _used(self, now: float) -> int:
        while self._spent and self._spent[0][0] <= now - self.window:
            self._spent.popleft()
        return sum(u for _, u in self._spent)

    def acquire(self, units: int, *, what: str = "") -> float:
        """Block until ``units`` fit in the window, then spend them. Returns seconds waited."""
        if units > self.floor:
            raise ValueError(f"a single call costing {units} exceeds the minimum budget")
        waited = 0.0
        with self._lock:
            while True:
                now = self._clock()
                self._maybe_recover(now)
                used = self._used(now)
                if used + units <= self.units_per_minute:
                    self._spent.append((now, units))
                    self.total_units += units
                    self.total_wait += waited
                    return waited
                # wait until enough of the oldest spending has aged out of the window
                need, freed, wait = used + units - self.units_per_minute, 0, 0.0
                for t, u in self._spent:
                    freed += u
                    if freed >= need:
                        wait = t + self.window - now
                        break
                wait = max(wait, 0.01)
                log.info(
                    "Gmail quota: %d/%d units (current budget) used this minute; "
                    "pausing %.1fs before %s",
                    used, self.units_per_minute, wait, what or "next call",
                )  # fmt: skip
                self._sleep(wait)
                waited += wait


_shared: dict[str, QuotaLimiter] = {}
_shared_lock = threading.Lock()


def limiter_key(user: str) -> str:
    """Inside a hosted tenant scope the key is the tenant's opaque user_id (Google's quota
    is per user, and an email is never a key); otherwise the mailbox address."""
    from jobpilot.hosted.tenancy import current_tenant

    ctx = current_tenant.get()
    if ctx is not None:
        return f"user:{ctx.user_id}"
    return f"email:{(user or 'me').lower()}"


def shared_limiter(user: str, units_per_minute: int = DEFAULT_UNITS_PER_MINUTE) -> QuotaLimiter:
    """One limiter per user per process, shared by every provider instance."""
    key = limiter_key(user)
    with _shared_lock:
        limiter = _shared.get(key)
        if limiter is None:
            limiter = _shared[key] = QuotaLimiter(units_per_minute)
        return limiter


def drop_limiter(user_id: str) -> None:
    """Forget a deleted user's limiter."""
    with _shared_lock:
        _shared.pop(f"user:{user_id}", None)
