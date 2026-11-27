"""The one LLM client: per-role models, typed retries, tracing, cost, record/replay.

Every call goes through :meth:`LLMClient.complete`. Responses are handled as plain
dicts (the API's own JSON), so live, recorded and replayed responses look identical and
assistant content can be appended to the history exactly as it came back.

Modes:

* ``live``   - call the Anthropic API.
* ``record`` - call the API and store ``<request hash>.json`` in ``cassette_dir``.
* ``replay`` - never touch the network; a request with no recording raises
  :class:`~jobpilot.errors.CassetteMissError`.

Every attempt (including failed ones) is written to ``llm_calls`` when a tracer is given.

Hosted mode (``JOBPILOT_HOSTED=1``): every call passes an :class:`LLMGate` (the budget
gate in :mod:`jobpilot.hosted.budget`: per-user and global daily caps, a global
concurrency limit), installed once with :func:`install_gate`; with none installed, a
hosted call is refused. Record/replay is off in hosted mode (cassettes would hold mail).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from jobpilot.errors import CassetteMissError, LLMError, LLMUnavailableError

log = logging.getLogger(__name__)

# USD per million tokens: (input, output). Cache reads 0.1x input, 5-minute cache
# writes 1.25x input.
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
CACHE_READ_MULTIPLIER = 0.1
CACHE_WRITE_MULTIPLIER = 1.25
EPHEMERAL = {"type": "ephemeral"}
MODES = ("live", "record", "replay")


@dataclass(frozen=True)
class RoleConfig:
    model: str
    effort: str
    max_tokens: int


def default_roles(cfg) -> dict[str, RoleConfig]:
    """Role -> model/effort from config. Thinking is adaptive (always on) for these
    models, so ``max_tokens`` leaves room for it; effort is the depth control."""
    return {
        "triage": RoleConfig(cfg.triage_model, cfg.triage_effort, 8000),
        "seed": RoleConfig(cfg.triage_model, cfg.triage_effort, 8000),
        "agent": RoleConfig(cfg.agent_model, cfg.agent_effort, 16000),
        "judge": RoleConfig(cfg.judge_model, "medium", 8000),  # Phase 3
        # Phase 7: the assistant chat loop, and the writer of its rolling summary memo.
        "assistant": RoleConfig(
            getattr(cfg, "assistant_model", "claude-opus-5-5"),
            getattr(cfg, "assistant_effort", "medium"),
            16000,
        ),
        "assistant_memo": RoleConfig(
            getattr(cfg, "assistant_model", "claude-opus-5-5"), "low", 8000
        ),
    }


def cost_usd(model: str, usage: dict) -> float:
    """Cost of one response from its ``usage`` block. Unknown models cost 0 (logged)."""
    price = PRICES.get(model)
    if price is None:
        # Responses may carry a dated model id; match on the known prefix.
        price = next((p for m, p in PRICES.items() if model.startswith(m)), None)
    if price is None:
        log.warning("no price for model %r; counting its cost as 0", model)
        return 0.0
    inp, out = price
    total = (
        usage.get("input_tokens", 0) * inp
        + (usage.get("cache_creation_input_tokens") or 0) * inp * CACHE_WRITE_MULTIPLIER
        + (usage.get("cache_read_input_tokens") or 0) * inp * CACHE_READ_MULTIPLIER
        + usage.get("output_tokens", 0) * out
    )
    return round(total / 1_000_000, 6)


def request_hash(request: dict) -> str:
    canonical = json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class LLMResponse:
    id: str
    model: str
    content: list[dict]
    stop_reason: str | None
    usage: dict
    stop_details: dict | None = None
    cost_usd: float = 0.0
    call_id: int | None = None  # row in llm_calls
    request_hash: str = ""

    @property
    def text(self) -> str:
        return "".join(b.get("text", "") for b in self.content if b.get("type") == "text")

    @property
    def tool_uses(self) -> list[dict]:
        return [b for b in self.content if b.get("type") == "tool_use"]


Transport = Callable[[dict], dict]


class LLMGate(Protocol):
    """Wraps every attempt: ``before`` may refuse (raise an ``LLMUnavailableError``),
    ``slot()`` holds a concurrency slot around the API call, ``after`` gets the cost."""

    def before(self, role: str, request: dict) -> None: ...

    def slot(self) -> contextlib.AbstractContextManager: ...

    def after(self, role: str, cost_usd: float) -> None: ...

    # optional: ``abort(role)`` when the call failed after ``before`` (nothing to charge)


_gate: dict = {"gate": None}  # process-wide service object (hosted worker start-up)
_gate_lock = threading.Lock()


def install_gate(gate: LLMGate) -> Callable[[], None]:
    """Route every LLMClient call through ``gate``; returns the remover."""
    with _gate_lock:
        _gate["gate"] = gate

    def remove() -> None:
        with _gate_lock:
            if _gate["gate"] is gate:
                _gate["gate"] = None

    return remove


def _hosted() -> bool:
    return os.environ.get("JOBPILOT_HOSTED") == "1"


def anthropic_transport(timeout: float = 120.0) -> Transport:
    """Live transport: the official SDK with its own retries off (we retry, and trace
    every attempt). The API key comes from the environment (ANTHROPIC_API_KEY)."""
    import anthropic

    client = anthropic.Anthropic(max_retries=0, timeout=timeout)

    def call(request: dict) -> dict:
        # JSON mode: server-tool results (web search) carry datetimes, which the trace
        # and the cassettes store as JSON
        return client.messages.create(**request).to_dict(mode="json")

    return call


def _is_billing(exc: Exception) -> bool:
    """Billing / credit problems, however the API happens to report them."""
    if getattr(exc, "type", None) == "billing_error":
        return True
    if (getattr(exc, "status_code", None) or 0) == 402:
        return True
    body = getattr(exc, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        if body["error"].get("type") == "billing_error":
            return True
    text = f"{getattr(exc, 'message', '')} {exc}".lower()
    return "credit balance" in text


def _classify(exc: Exception) -> tuple[str, float | None]:
    """'retry' | 'fatal' (the LLM is unusable) | 'error' (this request failed)."""
    try:
        import anthropic
    except ImportError:  # pragma: no cover - a dependency
        return "error", None

    retry_after = None
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        try:
            retry_after = float(headers.get("retry-after"))
        except (TypeError, ValueError):
            retry_after = None
    if _is_billing(exc):  # no credit: every request will fail the same way
        return "fatal", None
    if isinstance(exc, anthropic.RateLimitError):
        return "retry", retry_after
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "fatal", None
    if isinstance(exc, anthropic.NotFoundError):  # unknown model id
        return "fatal", None
    if isinstance(exc, anthropic.BadRequestError):
        return "error", None
    if isinstance(exc, anthropic.APIStatusError):
        status = getattr(exc, "status_code", 0) or 0
        return ("retry", retry_after) if status >= 500 or status in (408, 409) else ("error", None)
    if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
        return "retry", None
    return "error", None


@dataclass
class LLMClient:
    roles: dict[str, RoleConfig]
    mode: str = "live"
    cassette_dir: Path | None = None
    transport: Transport | None = None
    tracer: object | None = None  # anything with record_llm_call(**fields) -> int
    run_id: str | None = None
    sleep: Callable[[float], None] = time.sleep
    max_retries: int = 4
    max_backoff: float = 60.0
    clock: Callable[[], float] = time.monotonic
    gate: LLMGate | None = None  # None: the installed gate (hosted), else ungated
    total_cost: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if _hosted() and self.mode != "live":
            raise ValueError("hosted mode never records or replays LLM calls")
        if self.mode in ("record", "replay") and self.cassette_dir is None:
            raise ValueError(f"{self.mode} mode needs a cassette_dir")
        if self.cassette_dir is not None:
            self.cassette_dir = Path(self.cassette_dir)

    # -- request building ----------------------------------------------------------------

    def build_request(
        self,
        role: str,
        *,
        system_prompt: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        output_schema: dict | None = None,
        cache_tail: bool = False,
    ) -> dict:
        """The exact request body. Static parts (tools, system prompt) come first and
        carry an explicit cache breakpoint; ``cache_tail`` adds automatic caching of
        the growing conversation (agent loops). No ``thinking`` key: adaptive thinking
        is the default, and a budget or ``disabled`` is a 400 on these models."""
        rc = self.roles[role]
        output_config: dict = {"effort": rc.effort}
        if output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": output_schema}
        req: dict = {
            "model": rc.model,
            "max_tokens": rc.max_tokens,
            "system": [{"type": "text", "text": system_prompt, "cache_control": EPHEMERAL}],
            "messages": messages,
            "output_config": output_config,
        }
        if tools:
            req["tools"] = tools
            req["tool_choice"] = {"type": "auto"}  # forced choice is a 400 on these models
        if cache_tail:
            req["cache_control"] = EPHEMERAL
        return req

    # -- calling -------------------------------------------------------------------------

    def complete(
        self,
        role: str,
        *,
        step: str,
        system_prompt: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        output_schema: dict | None = None,
        cache_tail: bool = False,
    ) -> LLMResponse:
        req = self.build_request(
            role,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            output_schema=output_schema,
            cache_tail=cache_tail,
        )
        digest = request_hash(req)
        gate = self._gate()
        attempt = 0
        while True:
            attempt += 1
            started = self.clock()
            if gate is not None:
                try:
                    gate.before(role, req)  # over budget: refused before any API call
                except LLMUnavailableError as e:
                    self._trace(role, step, req, digest, attempt, started, error=str(e))
                    raise
            try:
                if gate is None:
                    raw = self._raw_call(req, digest)
                else:
                    try:
                        with gate.slot():
                            raw = self._raw_call(req, digest)
                    except BaseException:
                        abort = getattr(gate, "abort", None)
                        if callable(abort):
                            abort(role)  # release what before() reserved
                        raise
            except (CassetteMissError, LLMUnavailableError) as e:
                self._trace(role, step, req, digest, attempt, started, error=str(e))
                raise
            except Exception as e:  # noqa: BLE001 - classified below
                kind, retry_after = _classify(e)
                self._trace(role, step, req, digest, attempt, started,
                            error=f"{type(e).__name__}: {e}")  # fmt: skip
                if kind == "fatal":
                    raise LLMUnavailableError(f"LLM unusable: {type(e).__name__}: {e}") from e
                if kind == "retry" and attempt <= self.max_retries:
                    delay = (
                        retry_after
                        if retry_after is not None
                        else min(self.max_backoff, 2.0**attempt + random.uniform(0, 1))
                    )
                    log.warning("LLM %s failed (%s); retry %d in %.1fs",
                                step, type(e).__name__, attempt, delay)  # fmt: skip
                    self.sleep(min(delay, self.max_backoff))
                    continue
                if kind == "retry":
                    # Rate limits, overload, 5xx or no connection that outlasted our
                    # retries: an outage, not this message's fault.
                    raise LLMUnavailableError(
                        f"LLM unavailable after {attempt} attempts: {type(e).__name__}: {e}",
                        retryable=True,
                    ) from e
                raise LLMError(f"LLM call {step} failed: {type(e).__name__}: {e}") from e
            resp = self._parse(raw, digest)
            if gate is not None:
                gate.after(role, resp.cost_usd)
            call_id = self._trace(role, step, req, digest, attempt, started, response=raw,
                                  cost=resp.cost_usd)  # fmt: skip
            self.total_cost += resp.cost_usd
            from jobpilot.monitor import turns  # the chat turn this call belongs to, if any

            turns.llm(resp.cost_usd if self.mode != "replay" else 0.0)
            return LLMResponse(**{**resp.__dict__, "call_id": call_id})

    def _gate(self) -> LLMGate | None:
        gate = self.gate or _gate["gate"]
        if gate is None and _hosted():
            raise LLMUnavailableError("hosted mode has no LLM budget gate installed")
        return gate

    def _raw_call(self, req: dict, digest: str) -> dict:
        if self.mode == "replay":
            path = self.cassette_dir / f"{digest}.json"
            if not path.exists():
                raise CassetteMissError(f"no recording for request {digest[:12]} in replay mode")
            return json.loads(path.read_text(encoding="utf-8"))["response"]
        if self.transport is None:
            try:
                self.transport = anthropic_transport()
            except Exception as e:  # noqa: BLE001 - e.g. no API key configured
                raise LLMUnavailableError(f"cannot create the Anthropic client: {e}") from e
        raw = self.transport(req)
        if not isinstance(raw, dict):  # an SDK object from a custom transport
            raw = raw.to_dict()
        if self.mode == "record":
            from jobpilot.config import ensure_private_dir, write_private_file

            ensure_private_dir(self.cassette_dir, dedicated=True)
            write_private_file(
                self.cassette_dir / f"{digest}.json",
                json.dumps({"request": req, "response": raw}, indent=1, sort_keys=True),
            )
        return raw

    @staticmethod
    def _parse(raw: dict, digest: str) -> LLMResponse:
        usage = dict(raw.get("usage") or {})
        model = raw.get("model", "")
        return LLMResponse(
            id=raw.get("id", ""),
            model=model,
            content=list(raw.get("content") or []),
            stop_reason=raw.get("stop_reason"),
            stop_details=raw.get("stop_details"),
            usage=usage,
            cost_usd=cost_usd(model, usage),
            request_hash=digest,
        )

    def _trace(self, role, step, req, digest, attempt, started, *, response=None, error=None,
               cost=0.0) -> int | None:  # fmt: skip
        if self.tracer is None:
            return None
        usage = (response or {}).get("usage") or {}
        return self.tracer.record_llm_call(
            run_id=self.run_id,
            step=step,
            role=role,
            model=(response or {}).get("model") or req["model"],
            mode=self.mode,
            request_hash=digest,
            attempt=attempt,
            input_tokens=usage.get("input_tokens", 0) or 0,
            output_tokens=usage.get("output_tokens", 0) or 0,
            cache_read_tokens=usage.get("cache_read_input_tokens", 0) or 0,
            cache_write_tokens=usage.get("cache_creation_input_tokens", 0) or 0,
            cost_usd=cost,
            latency_ms=int((self.clock() - started) * 1000),
            stop_reason=(response or {}).get("stop_reason"),
            error=error,
            response_json=json.dumps(response, sort_keys=True) if response else None,
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
