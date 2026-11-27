"""Public JSON fetches with retries. Every request goes through
``send_guard.public_request`` (its own allow-list: three job-board APIs and Apollo's
read endpoints); tests inject a fake ``fetch`` and never touch the network."""

from __future__ import annotations

import json
import logging
import random
import time
from collections.abc import Callable

from jobpilot.errors import JobPilotError, SendBlockedError
from jobpilot.send_guard import ResponseTooLargeError

log = logging.getLogger(__name__)

# (url, method, body, headers) -> (status, headers, body)
Fetch = Callable[[str, str, bytes | None, dict], tuple[int, dict, bytes]]


class FetchError(JobPilotError):
    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status, self.retryable = status, retryable


def guarded_fetch(
    url: str, method: str, body: bytes | None, headers: dict
) -> tuple[int, dict, bytes]:
    from jobpilot.send_guard import public_request

    return public_request(url, method, body=body, headers=headers)


def _retry_after(headers: dict) -> float | None:
    try:
        return max(0.0, float(headers.get("retry-after", "")))
    except ValueError:
        return None


def fetch_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict | None = None,
    fetch: Fetch | None = None,
    attempts: int = 4,
    sleep: Callable[[float], None] = time.sleep,
    max_wait: float = 30.0,
    rng: random.Random | None = None,
):
    """GET/POST JSON. Retries network errors, 429 (Retry-After, capped) and 5xx with
    jittered exponential backoff; a 4xx other than 429 fails at once (not retryable)."""
    fetch = fetch or guarded_fetch
    rng = rng or random.Random()
    hdrs = {
        "Accept": "application/json",
        "User-Agent": "JobPilot/1.0 (personal job search)",
        **(headers or {}),
    }
    body = None
    if payload is not None:
        body = json.dumps(payload).encode()
        hdrs["Content-Type"] = "application/json"
    last: FetchError | None = None
    for attempt in range(1, attempts + 1):
        wait = None
        try:
            status, rh, content = fetch(url, method, body, hdrs)
        except SendBlockedError:
            raise
        except ResponseTooLargeError as e:  # the same answer every time: never retried
            last = FetchError(str(e), retryable=False)
        except Exception as e:  # noqa: BLE001 - network: timeouts, DNS, TLS, resets
            last = FetchError(f"{type(e).__name__}: {e}", retryable=True)
        else:
            if 200 <= status < 300:
                try:
                    return json.loads(content.decode("utf-8", "replace") or "null")
                except ValueError as e:
                    raise FetchError(f"not JSON ({e})", status=status) from e
            retryable = status == 429 or status >= 500
            last = FetchError(f"HTTP {status}", status=status, retryable=retryable)
            if status == 429:
                wait = _retry_after(rh)
        if not last.retryable or attempt == attempts:
            break
        delay = wait if wait is not None else min(max_wait, 0.5 * 2 ** (attempt - 1))
        delay = min(max_wait, delay) * (1 + 0.2 * rng.random())
        log.info("fetch %s: %s; retry %d in %.1fs", url.split("?")[0], last, attempt, delay)
        sleep(delay)
    raise last  # type: ignore[misc]
