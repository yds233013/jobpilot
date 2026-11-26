"""Create a Gmail draft at most once per (application, kind, thread).

Order: reserve a row in the DB -> create the draft -> confirm the row. Each reservation
holds a random uuid4 that is written into the draft as an ``X-Correlation-ID`` header
(a common, neutral header name; the older X-Entity-Ref-ID and X-Draft-Ref names
are still read).

Why a header and not the Message-ID (verified on real Gmail): Gmail replaces the
Message-ID of a draft with its own, and ``rfc822msgid:`` never finds drafts. A custom
X- header *is* preserved (visible via drafts.get format=metadata) but is not
searchable. So reconcile narrows with a search Gmail does support
(``to:<first recipient> subject:"<subject>"``, newest first, at most 50) and then
matches strictly on ``X-Correlation-ID == uuid``. Look-alike drafts (same recipient and
subject, different or no ref) are never adopted, even after the DB is deleted.

A reservation also carries the ``run_id`` that made it and a timestamp (a lease):

* confirmed row          -> return the existing draft id ("existing")
* pending, lease live    -> another run is mid-flight; do nothing ("in_progress")
* pending, lease expired -> that run died; take it over, look for the draft it may have
                            created ("reconciled"), else create one ("created")
* ambiguous failure (timeout after the write may have landed) -> look for the draft
  before giving up; the reservation is kept so a later run reconciles, never duplicates.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from jobpilot.errors import ProviderError
from jobpilot.mail.base import MailProvider
from jobpilot.mail.mime import parse_addresses
from jobpilot.mail.models import Draft
from jobpilot.tracker.repo import LEASE, DraftRecord, Tracker, lease_is_live

log = logging.getLogger(__name__)
RECONCILE_LIMIT = 50


@dataclass(frozen=True)
class DraftOutcome:
    status: Literal["created", "existing", "reconciled", "in_progress", "needs_review"]
    draft_id: str | None


def draft_ref(record: DraftRecord) -> str:
    """The reservation's random reference, stored in the draft's X-Correlation-ID header."""
    if not record.message_uuid:
        raise ValueError(f"draft reservation {record.id} has no reference uuid")
    return record.message_uuid


def _first_recipient(to: Sequence[str] | str) -> str | None:
    items = [to] if isinstance(to, str) else list(to)
    return next((a for item in items for _, a in parse_addresses(item)), None)


def reconcile_query(to: Sequence[str] | str, subject: str) -> str:
    """``to:<addr> subject:"<subject>"``. Gmail search has no escape for a double quote
    inside a phrase, so quotes (and backslashes) become spaces; the query only narrows
    the candidates, the X-Correlation-ID match decides."""
    parts = []
    if recipient := _first_recipient(to):
        parts.append(f"to:{recipient}")
    phrase = " ".join(subject.replace('"', " ").replace("\\", " ").split())
    if phrase:
        parts.append(f'subject:"{phrase}"')
    return " ".join(parts)


def _find_existing(
    mail: MailProvider, tracker: Tracker, *, ref: str, to: Sequence[str] | str, subject: str
) -> Draft | None:
    known = tracker.known_draft_ids()
    query = reconcile_query(to, subject)
    candidates = mail.list_drafts(query=query or None, max_results=RECONCILE_LIMIT)
    found = next((d for d in candidates if d.id not in known and d.draft_ref == ref), None)
    if found is None and len(candidates) >= RECONCILE_LIMIT:
        log.warning(
            "reconcile: %d drafts match %r and none carries ref %s; older ones were not "
            "checked", len(candidates), query, ref,
        )  # fmt: skip
    return found


def create_draft_once(
    tracker: Tracker,
    mail: MailProvider,
    *,
    application_id: int,
    kind: str,
    to: Sequence[str] | str,
    subject: str,
    body: str,
    thread_id: str | None = None,
    in_reply_to: str | None = None,
    references: Sequence[str] | None = None,
    cc: Sequence[str] | None = None,
    run_id: str | None = None,
    now: datetime | None = None,
    lease: timedelta = LEASE,
) -> DraftOutcome:
    run_id = run_id or uuid.uuid4().hex
    now = now or datetime.now(UTC)

    existing = tracker.get_draft(application_id, kind, thread_id)
    if existing and existing.failed:
        return DraftOutcome("needs_review", None)
    if existing and not existing.pending:
        return DraftOutcome("existing", existing.gmail_draft_id)
    if existing:
        mine = existing.run_id == run_id
        if not mine and lease_is_live(existing.created_at, now, lease):
            return DraftOutcome("in_progress", None)
        if not mine and not tracker.take_over_reservation(existing, run_id=run_id, at=now):
            return DraftOutcome("in_progress", None)  # another run took it over first
        if existing.legacy:
            # Reserved before ref_version was recorded. Drafts from the X-Draft-Ref era
            # still carry the uuid (any legacy header name is read), so try that first.
            found = _find_existing(mail, tracker, ref=draft_ref(existing), to=to, subject=subject)
            if found:
                tracker.confirm_draft(existing.id, found.id)
                return DraftOutcome("reconciled", found.id)
            # Otherwise its draft (if any) cannot be recognised: never risk a duplicate.
            tracker.fail_draft(existing.id)
            log.warning(
                "draft reservation %s (application %s, %s) predates draft refs; marked "
                "failed for manual review instead of risking a duplicate",
                existing.id, application_id, kind,
            )  # fmt: skip
            return DraftOutcome("needs_review", None)
        record = existing
        ref = draft_ref(record)
        found = _find_existing(mail, tracker, ref=ref, to=to, subject=subject)
        if found:
            tracker.confirm_draft(record.id, found.id)
            return DraftOutcome("reconciled", found.id)
    else:
        rid = tracker.reserve_draft(application_id, kind, thread_id, run_id=run_id, at=now)
        record = tracker.get_draft(application_id, kind, thread_id)
        assert record is not None and record.id == rid
        ref = draft_ref(record)

    try:
        draft_id = mail.create_draft(
            to,
            subject,
            body,
            thread_id=thread_id,
            in_reply_to=in_reply_to,
            cc=cc,
            references=references,
            draft_ref=ref,
        )
    except ProviderError as e:
        if not e.write_may_have_happened:
            tracker.release_draft(record.id)
            raise
        found = _find_existing(mail, tracker, ref=ref, to=to, subject=subject)
        if found:
            tracker.confirm_draft(record.id, found.id)
            return DraftOutcome("reconciled", found.id)
        raise  # keep the reservation: a later run reconciles before creating again
    tracker.confirm_draft(record.id, draft_id)
    return DraftOutcome("created", draft_id)
