"""Incremental Gmail sync into a durable queue, and draining that queue.

``sync_mailbox`` asks Gmail what changed since the stored historyId and, in ONE
transaction, appends the new message ids to ``pending_messages`` and stores the new
historyId. ``process_pending`` then hands each queued id to a callback via
``Tracker.process_once`` and removes it from the queue only once it is done. A crash
anywhere leaves the unprocessed ids queued for the next run; nothing is lost.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from jobpilot.errors import (
    AuthExpiredError,
    ClientError,
    LLMUnavailableError,
    NetworkError,
    NotFoundError,
    ProviderTimeout,
    RateLimitError,
    ServerError,
)
from jobpilot.mail.gmail import GmailProvider, SyncResult
from jobpilot.tracker.repo import MAX_ATTEMPTS, Claim, Tracker

log = logging.getLogger(__name__)
HISTORY_KEY = "gmail.history_id"


BACKFILL_KEY = "gmail.backfill"
# Not the message's fault: never counted towards dead-lettering. (A per-message LLM
# failure *is* counted; LLMUnavailableError means the LLM is unusable for every message.)
TRANSIENT_ERRORS = (
    AuthExpiredError, NetworkError, RateLimitError, ServerError, ProviderTimeout,
    LLMUnavailableError,
)  # fmt: skip


def sync_mailbox(
    gmail: GmailProvider,
    tracker: Tracker,
    *,
    full_sync_days: int = 30,
    max_full_results: int = 2000,
    cache=None,
    max_cache_age_days: int | None = None,
    now: datetime | None = None,
) -> SyncResult:
    """Incremental sync, plus one bounded batch of any unfinished full-sync backfill.

    A full listing that hits ``max_full_results`` stores a cursor (query + page token);
    each later run continues from it until the window is exhausted. Queueing is
    idempotent (already queued or processed ids are skipped), so a restarted backfill
    can never queue a message twice.
    """
    result = gmail.sync(
        tracker.get_state(HISTORY_KEY),
        full_sync_days=full_sync_days,
        max_full_results=max_full_results,
    )
    state: dict[str, str | None] = {}
    if result.full:  # a new full listing replaces any older backfill
        state[BACKFILL_KEY] = (
            json.dumps({"query": result.backfill_query, "token": result.backfill_token})
            if result.truncated
            else None
        )
    queued = tracker.commit_sync(
        HISTORY_KEY,
        result.history_id,
        result.added,
        result.deleted,
        source="full" if result.full else "history",
        at=now,
        state=state,
    )
    if not result.full and (cursor := tracker.get_state(BACKFILL_KEY)):
        queued += _continue_backfill(gmail, tracker, json.loads(cursor), max_full_results, now)
    log.info(
        "sync: %d new, %d queued, %d removed, %d skipped%s",
        len(result.added),
        queued,
        len(result.deleted),
        result.skipped,
        " (TRUNCATED)" if result.truncated else "",
    )
    if cache is not None and max_cache_age_days:
        cache.prune(max_cache_age_days, now=now)
    return result


def _continue_backfill(gmail, tracker, cursor: dict, max_results: int, now) -> int:
    try:
        ids, token = gmail.backfill(cursor["query"], cursor.get("token"), max_results)
    except ClientError:
        # an expired page token: restart the window (queueing is idempotent)
        log.warning("backfill page token rejected; restarting the backfill window")
        ids, token = gmail.backfill(cursor["query"], None, max_results)
    nxt = json.dumps({"query": cursor["query"], "token": token}) if token else None
    queued = tracker.commit_sync(
        HISTORY_KEY, None, ids, source="full", at=now, state={BACKFILL_KEY: nxt}
    )
    log.info("backfill: %d listed, %d queued, %s", len(ids), queued,
             "more to come" if token else "complete")  # fmt: skip
    return queued


@dataclass
class DrainReport:
    processed: list[str] = field(default_factory=list)
    already_done: list[str] = field(default_factory=list)
    in_progress: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)  # will be retried
    dead: list[str] = field(default_factory=list)  # gave up: see `tracker pending --dead`
    # A transient error (auth expired, network, rate limit, 5xx, timeout) stops the
    # drain without counting an attempt; the message and the rest stay queued.
    stopped_by: Exception | None = None


def process_pending(
    tracker: Tracker,
    fn: Callable[[Claim], object],
    *,
    run_id: str | None = None,
    limit: int | None = None,
    now: datetime | None = None,
    max_attempts: int = MAX_ATTEMPTS,
    order: Callable[[list[str]], list[str]] | None = None,
) -> DrainReport:
    """Run ``fn`` once per queued message (oldest first).

    A message leaves the queue only after it is ``done``. If ``fn`` raises an
    ``Exception`` the attempt is counted; after ``max_attempts`` failures, or at once
    if the message no longer exists (``NotFoundError``), it becomes a dead letter that
    is skipped and reported. Transient errors (``TRANSIENT_ERRORS``) are not counted:
    they stop the drain (``report.stopped_by``) and everything stays queued. Anything
    harsher (KeyboardInterrupt, a crash) also stops the run and leaves the rest queued.
    """
    report = DrainReport()
    ids = tracker.pending_message_ids(limit)
    if order is not None:  # e.g. oldest mail first, by the message's own date
        ids = order(ids)
    for message_id in ids:
        try:
            res = tracker.process_once(message_id, fn, run_id=run_id, now=now)
        except TRANSIENT_ERRORS as e:
            log.warning("stopping the drain at %s: transient %s: %s (nothing counted)",
                        message_id, type(e).__name__, e)  # fmt: skip
            report.stopped_by = e
            break
        except Exception as e:  # noqa: BLE001 - counted; the message stays queued or dies
            state = tracker.record_failure(
                message_id, f"{type(e).__name__}: {e}",
                dead=isinstance(e, NotFoundError), max_attempts=max_attempts,
            )  # fmt: skip
            if state == "dead":
                log.error("message %s is a dead letter after: %s", message_id, e)
                report.dead.append(message_id)
            else:
                log.warning("processing %s failed (%s); it stays queued", message_id, e)
                report.failed.append(message_id)
            continue
        if res.ran:
            report.processed.append(message_id)
        elif res.skipped == "done":
            report.already_done.append(message_id)
        else:
            report.in_progress.append(message_id)
            continue
        tracker.remove_pending(message_id)
    return report
