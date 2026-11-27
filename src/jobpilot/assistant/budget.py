"""Local mode's daily cap on chat model spend (HARNESS_SAFETY.md risk #3).

Hosted mode has its own gate (:mod:`jobpilot.hosted.budget`: per-user and global caps).
Locally a turn was bounded (10 model steps, 30 tool calls) but the number of turns a day
was not. :class:`LocalChatBudget` is an :class:`jobpilot.llm.LLMGate` on the chat's own
LLM client: before each call of a chat role it adds up today's spend (UTC day) from
``llm_calls`` in this DB and refuses once it has reached ``chat_daily_usd_cap``. The
refusal is an ``LLMUnavailableError`` with ``friendly`` words, which the chat shows as is;
buttons and typed ``send N`` never call the model, so they keep working.

Replayed calls (cassettes) cost nothing and never count. The check is "spent so far",
so one call can go past the cap by its own cost; the next one is refused.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

from jobpilot.errors import LLMUnavailableError

log = logging.getLogger(__name__)

CHAT_ROLES = ("assistant", "assistant_memo")
OVER_CHAT_CAP = ("You've hit today's chat budget (${cap:.2f}), so I can't think about new "
                 "messages until it resets at {when} (your time). Buttons and `send N` still "
                 "work. To change it, set chat_daily_usd_cap in config.toml.")  # fmt: skip


class ChatBudgetExceededError(LLMUnavailableError):
    def __init__(self, message: str, *, friendly: str) -> None:
        super().__init__(message)
        self.friendly = friendly


def _utc_day() -> str:
    return datetime.now(UTC).date().isoformat()


class LocalChatBudget:
    """The gate. ``today`` returns the UTC day (``YYYY-MM-DD``); tests replace it."""

    def __init__(self, conn: sqlite3.Connection, *, cap_usd: float, tz=None,
                 today: Callable[[], str] = _utc_day, roles=CHAT_ROLES) -> None:  # fmt: skip
        self.conn, self.cap, self.tz = conn, float(cap_usd), tz
        self.today, self.roles = today, roles

    def spent_today(self) -> float:
        day = self.today()
        marks = ",".join("?" * len(self.roles))
        row = self.conn.execute(
            f"SELECT ifnull(sum(cost_usd), 0) FROM llm_calls WHERE created_at >= ? "
            f"AND created_at < ? AND mode != 'replay' AND role IN ({marks})",
            (day, day + "T99", *self.roles)).fetchone()  # fmt: skip
        return float(row[0] or 0.0)

    def before(self, role: str, request: dict) -> None:  # noqa: ARG002 - LLMGate
        if role not in self.roles:
            return
        try:
            spent = self.spent_today()
        except sqlite3.Error as e:  # a missing table (a fresh DB) has spent nothing
            log.debug("chat budget: %s", e)
            return
        if spent < self.cap:
            return
        log.warning("chat budget reached: $%.2f of $%.2f today", spent, self.cap)
        raise ChatBudgetExceededError(
            f"chat budget reached (${spent:.2f} of ${self.cap:.2f} today)",
            friendly=OVER_CHAT_CAP.format(cap=self.cap, when=self._reset_text()))

    def _reset_text(self) -> str:
        try:
            from jobpilot.hosted.budget import reset_time_text

            return reset_time_text(datetime.now(UTC), self.tz or UTC)
        except Exception:  # noqa: BLE001 - an odd zone: midnight UTC is still true
            return "midnight UTC"

    def slot(self) -> contextlib.AbstractContextManager:
        return contextlib.nullcontext()

    def after(self, role: str, cost_usd: float) -> None:  # the llm_calls row is the ledger
        pass
