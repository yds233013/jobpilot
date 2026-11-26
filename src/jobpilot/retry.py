"""Retry with exponential backoff, and mapping of Google client errors to ours."""

from __future__ import annotations

import json
import logging
import random
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass

import httplib2
from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.errors import HttpError

from jobpilot.errors import (
    AuthExpiredError,
    ClientError,
    NetworkError,
    NotFoundError,
    PermissionDeniedError,
    ProviderError,
    ProviderTimeout,
    RateLimitError,
    ServerError,
)

log = logging.getLogger(__name__)

_RATE_LIMIT_REASONS = {"ratelimitexceeded", "userratelimitexceeded", "quotaexceeded"}


@dataclass(frozen=True)
class RetryPolicy:
    """Server errors/timeouts: ``max_attempts`` with exponential backoff (1s, 2s, 4s...).
    Rate limits (429, 403 rateLimitExceeded): honour Retry-After, else wait
    ``rate_limit_delays`` (with +/-``rate_limit_jitter``), never more than
    ``rate_limit_budget`` seconds of waiting in total."""

    max_attempts: int = 4
    base_delay: float = 1.0
    max_delay: float = 16.0
    rate_limit_delays: tuple[float, ...] = (10.0, 20.0, 40.0, 60.0)
    rate_limit_budget: float = 180.0
    rate_limit_jitter: float = 0.2

    def delay(self, attempt: int, rng: random.Random | None = None) -> float:
        """Backoff before retry number ``attempt`` (1-based): equal jitter in [cap/2, cap]."""
        cap = min(self.max_delay, self.base_delay * 2 ** (attempt - 1))
        return cap / 2 + (rng or random).random() * cap / 2


def _error_reasons(err: HttpError) -> set[str]:
    try:
        data = json.loads(err.content.decode("utf-8"))
        errors = data.get("error", {}).get("errors", []) or []
        reasons = {str(e.get("reason", "")).lower() for e in errors}
        status = str(data.get("error", {}).get("status", "")).lower()
        return reasons | ({status} if status else set())
    except (ValueError, AttributeError, UnicodeDecodeError):
        return set()


def _retry_after(err: HttpError) -> float | None:
    """Seconds from a Retry-After header (delta-seconds or HTTP-date), if any."""
    value = None
    try:
        value = err.resp.get("retry-after")
    except AttributeError:
        return None
    if not value:
        return None
    value = str(value).strip()
    if value.isdigit():
        return float(value)
    try:
        from datetime import UTC, datetime
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(value)
        return max(0.0, (when - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError):
        return None


def map_error(exc: BaseException, *, is_write: bool) -> ProviderError | None:
    """Translate a Google client exception into ours; ``None`` if it's not ours to map."""
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, HttpError):
        status = int(exc.resp.status)
        msg = f"HTTP {status}: {exc.reason if hasattr(exc, 'reason') else exc}"
        reasons = _error_reasons(exc)
        if status == 429 or (status == 403 and reasons & _RATE_LIMIT_REASONS):
            return RateLimitError(msg, status=status, retry_after=_retry_after(exc))
        if status == 401:
            return AuthExpiredError(status=status)
        if status == 403:
            return PermissionDeniedError(msg, status=status)
        if status == 404:
            return NotFoundError(msg, status=status)
        if status in (500, 502, 503, 504):
            # A 500/502/504 on a write is ambiguous: the server may have committed it.
            # 503 means "unavailable", i.e. the request was not processed.
            maybe = is_write and status != 503
            return ServerError(
                msg, status=status, write_may_have_happened=maybe, retryable=not maybe
            )
        return ClientError(msg, status=status)
    if isinstance(exc, RefreshError):
        return AuthExpiredError(
            f"Google rejected the refresh token ({exc}). It expired or was revoked "
            "(apps in 'Testing' mode expire tokens after 7 days). Run `jobpilot auth`."
        )
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return ProviderTimeout(
            f"Request timed out: {exc}", write_may_have_happened=is_write, retryable=not is_write
        )
    # Only genuine network failures. Local OSErrors (FileNotFoundError, PermissionError,
    # ...) are deliberately NOT mapped: they must surface as local problems.
    if isinstance(
        exc,
        (ConnectionError, socket.gaierror, ssl.SSLError, httplib2.HttpLib2Error, TransportError),
    ):
        return NetworkError(
            f"Network error: {exc}", write_may_have_happened=is_write, retryable=not is_write
        )
    return None


def call_with_retry[T](
    fn: Callable[[], T],
    *,
    is_write: bool = False,
    policy: RetryPolicy = RetryPolicy(),
    sleep: Callable[[float], None] = time.sleep,
    rng: random.Random | None = None,
    what: str = "Google API call",
    on_rate_limit: Callable[[], object] | None = None,
) -> T:
    """Run ``fn``; retry retryable errors with backoff. Ambiguous writes are never retried."""
    rng_ = rng or random
    attempt = 0
    rate_limit_waits = 0
    waited = 0.0
    while True:
        attempt += 1
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - re-raised below, mapped when possible
            mapped = map_error(exc, is_write=is_write)
            if mapped is None:
                raise
            if not mapped.retryable:
                _reraise(mapped, exc)
            if isinstance(mapped, RateLimitError):
                if on_rate_limit is not None:
                    on_rate_limit()  # e.g. halve the client-side quota budget
                if rate_limit_waits >= len(policy.rate_limit_delays):
                    log.error("%s: still rate limited after %d waits; giving up", what, attempt)
                    _reraise(mapped, exc)
                if mapped.retry_after is not None:
                    # never earlier than asked; jitter upwards so clients don't sync up
                    jitter = policy.rate_limit_jitter * rng_.random()
                    delay, source = mapped.retry_after * (1 + jitter), "Retry-After"
                else:
                    base = policy.rate_limit_delays[rate_limit_waits]
                    jitter = policy.rate_limit_jitter
                    delay = base * (1 + jitter * (2 * rng_.random() - 1))
                    source = "backoff"
                if waited + delay > policy.rate_limit_budget:
                    log.error(
                        "%s: rate limited; waiting %.0fs more would exceed the %.0fs budget",
                        what, delay, policy.rate_limit_budget,
                    )  # fmt: skip
                    _reraise(mapped, exc)
                rate_limit_waits += 1
                log.warning(
                    "%s: Gmail rate limit (%s). Waiting %.0fs (%s), retry %d of %d; "
                    "%.0fs of %.0fs wait budget used",
                    what, mapped, delay, source, rate_limit_waits,
                    len(policy.rate_limit_delays), waited, policy.rate_limit_budget,
                )  # fmt: skip
            else:
                if attempt >= policy.max_attempts:
                    _reraise(mapped, exc)
                delay = policy.delay(attempt, rng)
                log.warning(
                    "%s: %s (attempt %d/%d); retrying in %.1fs",
                    what, mapped, attempt, policy.max_attempts, delay,
                )  # fmt: skip
            sleep(delay)
            waited += delay


def _reraise(mapped: ProviderError, original: BaseException):
    if mapped is original:
        raise mapped
    raise mapped from original
