"""The hosted LLM budget gate (architecture §5, review change 30).

Installed once at worker start-up with :func:`jobpilot.llm.install_gate`; every
``LLMClient`` attempt in the process then passes through it:

* **before** the call: today's spend (UTC day, ``control.spend_ledger``) plus an upper
  bound for this request (its size as input tokens, ``max_tokens`` as output, at the
  model's price) must stay under the user's ``users.daily_usd_cap``, and the sum over all
  users under ``GLOBAL_DAILY_USD_CAP``. Over either -> :class:`BudgetExceededError` (an
  ``LLMUnavailableError``: the pipeline stops without charging attempts and chat answers
  in plain words). Deterministic paths (buttons, ``send 17``) never call the LLM, so they
  keep working.
* **slot**: at most :data:`GLOBAL_CONCURRENCY` Anthropic calls at once, so an org-level
  429 doesn't fan out across tenants.
* **after**: the actual cost is added to the user's ledger row.

The global breaker writes one ``global_cap`` audit row per day and calls ``on_trip`` (the
worker logs an admin alert). Spend is charged to ``current_tenant``; a call with no
tenant scope is refused.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, tzinfo

from jobpilot.errors import LLMUnavailableError
from jobpilot.hosted.control import ControlDB, utc_day
from jobpilot.hosted.tenancy import require_tenant
from jobpilot.llm import PRICES, cost_usd

log = logging.getLogger(__name__)

GLOBAL_CAP_ENV = "GLOBAL_DAILY_USD_CAP"
DEFAULT_GLOBAL_CAP = 75.0
GLOBAL_CONCURRENCY = 6
CHARS_PER_TOKEN = 3  # deliberately low: the estimate is an upper bound

OVER_CAP_TEXT = ("You've reached today's AI budget, so I can't think about new messages "
                 "until it resets at midnight UTC. Buttons and `send N` still work.")  # fmt: skip
OVER_CAP_AT = ("You've reached today's AI budget, so I can't think about new messages "
               "until it resets at {when} (your time). Buttons and `send N` still work.")


def reset_time_text(now: datetime, tz: tzinfo) -> str:
    """When the budget day (UTC) ends, in the user's zone: "5 PM today", "1 AM tomorrow"
    (QS-13: "until tomorrow" meant 5 PM for a friend in California)."""
    utc = now.astimezone(UTC)
    reset = (utc.replace(hour=0, minute=0, second=0, microsecond=0)
             + timedelta(days=1)).astimezone(tz)  # fmt: skip
    hour = reset.strftime("%I").lstrip("0") or "12"
    clock = f"{hour}{reset.strftime(':%M') if reset.minute else ''} {reset.strftime('%p')}"
    day = "today" if reset.date() == now.astimezone(tz).date() else "tomorrow"
    return f"{clock} {day}"


class BudgetExceededError(LLMUnavailableError):
    """Today's per-user cap or the global cap would be exceeded by this call.
    ``friendly`` is the chat's words for it (with the reset time in the user's zone)."""

    def __init__(self, message: str, *, scope: str, friendly: str | None = None) -> None:
        super().__init__(message)
        self.scope = scope  # "user" | "global"
        self.friendly = friendly or OVER_CAP_TEXT


def _friendly(ctx, now: datetime) -> str:
    try:
        return OVER_CAP_AT.format(when=reset_time_text(now, ctx.cfg.tz))
    except Exception:  # noqa: BLE001 - an odd zone: the UTC wording is still true
        return OVER_CAP_TEXT


WEB_SEARCH_USD = 0.01  # Anthropic's web_search server tool, per search (billed on top)
WEB_SEARCH_DEFAULT_USES = 10  # a web_search tool without max_uses: assume this many


def tool_fees_usd(request: dict) -> float:
    """The most the request's server tools can add on top of tokens: ``max_uses`` web
    searches per ``web_search`` tool (recruiting's board, people and company searches).
    Token cost alone would let a tenant's searches run past their cap."""
    fees = 0.0
    for tool in request.get("tools") or ():
        if isinstance(tool, dict) and str(tool.get("type", "")).startswith("web_search"):
            uses = tool.get("max_uses")
            n = uses if isinstance(uses, int) and uses > 0 else WEB_SEARCH_DEFAULT_USES
            fees += n * WEB_SEARCH_USD
    return fees


def search_fees_usd(usage: dict) -> float:
    """What a response's web searches cost (``usage.server_tool_use``)."""
    n = ((usage or {}).get("server_tool_use") or {}).get("web_search_requests") or 0
    try:
        return round(max(0, int(n)) * WEB_SEARCH_USD, 6)
    except (TypeError, ValueError):
        return 0.0


def estimate_usd(request: dict) -> float:
    """An upper bound for one request: every character of it a third of a token of input
    (uncached), plus ``max_tokens`` of output, plus its server tools' fees (web search).
    Unknown models are priced as the dearest."""
    model = str(request.get("model", ""))
    if not any(model.startswith(m) for m in PRICES):
        model = max(PRICES, key=lambda m: PRICES[m][1])
    size = len(json.dumps(request, separators=(",", ":"), ensure_ascii=False))
    usage = {"input_tokens": size // CHARS_PER_TOKEN + 1,
             "output_tokens": int(request.get("max_tokens") or 0)}  # fmt: skip
    return cost_usd(model, usage) + tool_fees_usd(request)


def global_cap_from_env() -> float:
    raw = os.environ.get(GLOBAL_CAP_ENV, "")
    try:
        value = float(raw) if raw else DEFAULT_GLOBAL_CAP
    except ValueError:
        value = DEFAULT_GLOBAL_CAP
    return value if value > 0 else DEFAULT_GLOBAL_CAP


class BudgetGate:
    """The :class:`jobpilot.llm.LLMGate` for hosted mode (see the module docstring)."""

    def __init__(self, control: ControlDB, *, global_cap: float | None = None,
                 concurrency: int = GLOBAL_CONCURRENCY,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC),
                 on_trip: Callable[[str], None] | None = None) -> None:  # fmt: skip
        self.control = control
        self.global_cap = global_cap if global_cap is not None else global_cap_from_env()
        self.clock = clock
        self.on_trip = on_trip
        self._slots = threading.BoundedSemaphore(concurrency)
        self._tripped_day: str | None = None
        self._lock = threading.Lock()
        # Reserved upper bounds of calls in flight (by opaque user id), so a user's chat
        # and background lanes (or many users at the global edge) can't both pass at once.
        self._reserved: dict[str, float] = {}
        self._mine = threading.local()  # this thread's reservation (calls are synchronous)

    def before(self, role: str, request: dict) -> None:
        ctx = require_tenant()
        now = self.clock()
        day = utc_day(now)
        est = estimate_usd(request)
        user = self.control.get_user(ctx.user_id)
        cap = user.daily_usd_cap if user is not None else 0.0
        with self._lock:
            in_flight = sum(self._reserved.values())
            if self.control.global_spend(day) + in_flight + est > self.global_cap:
                trip = True
            else:
                trip = False
                mine = self._reserved.get(ctx.user_id, 0.0)
                if self.control.spend_today(ctx.user_id, day) + mine + est > cap:
                    raise BudgetExceededError("today's LLM budget for this user is spent",
                                              scope="user", friendly=_friendly(ctx, now))
                self._reserved[ctx.user_id] = mine + est
                self._mine.held = (ctx.user_id, est)
        if trip:
            self._trip(day)
            raise BudgetExceededError("the global daily LLM budget is spent", scope="global",
                                      friendly=_friendly(ctx, now))

    def _unreserve(self) -> None:
        held = getattr(self._mine, "held", None)
        self._mine.held = None
        if held is None:
            return
        uid, est = held
        with self._lock:
            left = self._reserved.get(uid, 0.0) - est
            if left > 1e-12:
                self._reserved[uid] = left
            else:
                self._reserved.pop(uid, None)

    def abort(self, role: str) -> None:
        """The call failed after ``before``: release its reservation (nothing to charge)."""
        self._unreserve()

    @contextmanager
    def slot(self) -> Iterator[None]:
        with self._slots:
            yield

    def after(self, role: str, cost: float) -> None:
        ctx = require_tenant()
        try:
            self.control.record_spend(ctx.user_id, utc_day(self.clock()), cost)
        except Exception as e:  # noqa: BLE001 - the answer already came back; never lose it
            log.error("could not record LLM spend for %s: %s", ctx.user_id, type(e).__name__)
        finally:
            self._unreserve()

    def _trip(self, day: str) -> None:
        with self._lock:
            if self._tripped_day == day:
                return
            self._tripped_day = day
        log.error("ALERT global daily LLM cap $%.2f reached; all LLM work paused until %s ends",
                  self.global_cap, day)  # fmt: skip
        self.control.audit(None, "global_cap", now=self.clock())
        if self.on_trip is not None:
            self.on_trip(day)


class TenantSpend:
    """One tenant's hosted budget as recruiting sees it: today's room under the same
    ``spend_ledger`` row and caps :class:`BudgetGate` checks (recruiting's web-search
    fees reach the ledger through the gate's ``after``, with the tokens). Bound to one
    tenant: used under another tenant's scope it raises."""

    def __init__(self, control: ControlDB, user_id: str,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:  # fmt: skip
        self.control, self.user_id, self.clock = control, user_id, clock

    def _mine(self) -> None:
        from jobpilot.hosted.tenancy import TenantMismatch

        if require_tenant().user_id != self.user_id:
            raise TenantMismatch("spend for another tenant")

    def cap(self) -> float:
        user = self.control.get_user(self.user_id)
        return float(user.daily_usd_cap) if user is not None else 0.0

    def left(self) -> float:
        """Today's room (UTC day) under the tenant's cap and the global cap."""
        self._mine()
        day = utc_day(self.clock())
        mine = self.cap() - self.control.spend_today(self.user_id, day)
        everyone = global_cap_from_env() - self.control.global_spend(day)
        return max(0.0, min(mine, everyone))
