"""Repository API over the tracker DB. All timestamps are stored as UTC ISO-8601."""

from __future__ import annotations

import logging
import sqlite3
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Literal

from jobpilot.errors import DuplicateDraftError, IllegalTransitionError, LeaseLostError
from jobpilot.tracker import db
from jobpilot.tracker.companies import (
    SenderClass,
    classify_message_sender,
    classify_sender,
    company_aliases,
    domain_in,
    is_automated_local,
    normalize_company,
    registrable_domain,
)

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 5  # failures before a queued message becomes a dead letter
DRAFT_REF_VERSION = 2  # drafts carry the reservation uuid in a findable header
MAX_CLOCK_SKEW = timedelta(minutes=5)


def lease_is_live(claimed_at: datetime, now: datetime, lease: timedelta = LEASE) -> bool:
    """A claim is live if it is younger than ``lease``. A claim dated more than
    MAX_CLOCK_SKEW in the future (another machine's clock was wrong) counts as stale."""
    if claimed_at > now + MAX_CLOCK_SKEW:
        return False
    return claimed_at > now - lease


class Status(StrEnum):
    INTERESTED = "interested"
    APPLIED = "applied"
    ASSESSMENT = "assessment"
    INTERVIEWING = "interviewing"
    OFFER = "offer"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    GHOSTED = "ghosted"


ACTIVE = frozenset(
    {Status.INTERESTED, Status.APPLIED, Status.ASSESSMENT, Status.INTERVIEWING, Status.OFFER}
)
TERMINAL = frozenset({Status.REJECTED, Status.WITHDRAWN})
_EXITS = {Status.REJECTED, Status.WITHDRAWN, Status.GHOSTED}
TRANSITIONS: dict[Status, frozenset[Status]] = {
    Status.INTERESTED: frozenset({Status.APPLIED} | _EXITS),
    # Many processes skip the take-home, so applied -> interviewing is allowed.
    Status.APPLIED: frozenset({Status.ASSESSMENT, Status.INTERVIEWING} | _EXITS),
    Status.ASSESSMENT: frozenset({Status.INTERVIEWING} | _EXITS),
    Status.INTERVIEWING: frozenset({Status.OFFER} | _EXITS),
    Status.OFFER: frozenset(_EXITS),
    # "Ghosted" is our inference, not a fact: a reply can revive the application.
    # (An application confirmation after we inferred "ghosted" revives it to applied.)
    Status.GHOSTED: frozenset(
        {
            Status.APPLIED,
            Status.ASSESSMENT,
            Status.INTERVIEWING,
            Status.OFFER,
            Status.REJECTED,
            Status.WITHDRAWN,
        }
    ),  # fmt: skip
    # Terminal. The only way out is an explicit, logged Tracker.reopen().
    Status.REJECTED: frozenset(),
    Status.WITHDRAWN: frozenset(),
}
FOLLOW_UP_STATUSES = (Status.APPLIED, Status.ASSESSMENT, Status.INTERVIEWING)
_DATETIME_FIELDS = ("applied_at", "last_contact_at", "next_action_due")
_UPDATABLE = (
    "company_domain", "applied_at", "last_contact_at", "next_action", "next_action_due",
    "source", "job_url", "notes",
)  # fmt: skip


def can_transition(old: Status | str, new: Status | str) -> bool:
    return Status(new) in TRANSITIONS[Status(old)]


def _ts(dt: datetime | None, name: str = "timestamp") -> str | None:
    """Tz-aware datetime -> canonical UTC string. Naive datetimes and strings are refused."""
    if dt is None:
        return None
    if not isinstance(dt, datetime):
        raise TypeError(f"{name} must be a datetime, got {type(dt).__name__}")
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


@dataclass(frozen=True)
class Application:
    id: int
    company: str
    company_key: str
    company_domain: str | None
    role: str
    status: Status
    applied_at: datetime | None
    last_contact_at: datetime | None
    next_action: str | None
    next_action_due: datetime | None
    source: str | None
    job_url: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Application:
        d = dict(row)
        for k in (*_DATETIME_FIELDS, "created_at", "updated_at"):
            d[k] = _dt(d[k])
        d["status"] = Status(d["status"])
        return cls(**{f.name: d[f.name] for f in fields(cls)})


@dataclass(frozen=True)
class DraftRecord:
    id: int
    gmail_draft_id: str | None
    application_id: int
    kind: str
    thread_id: str | None
    created_at: datetime
    run_id: str | None = None
    message_uuid: str | None = None
    ref_version: int | None = None
    state: str | None = None  # None, or "failed" (needs manual review)

    @property
    def pending(self) -> bool:
        return self.gmail_draft_id is None and self.state != "failed"

    @property
    def failed(self) -> bool:
        return self.state == "failed"

    @property
    def legacy(self) -> bool:
        """Reserved before drafts carried a findable ref header: cannot be reconciled."""
        return self.ref_version is None


@dataclass(frozen=True)
class SenderMatch:
    """``assign``: a person at the application's recorded company_domain.
    ``suggest``: an automated address at that domain, or only the name matched;
    a human (or a later phase) must confirm."""

    application: Application
    kind: Literal["assign", "suggest"]
    confidence: float
    via: str  # the address that matched (From or a Reply-To)


@dataclass(frozen=True)
class SenderMatchResult:
    """``sender_class`` describes the From address, so callers can tell "ATS mail:
    attribute it by content" apart from "unknown sender"."""

    sender_class: SenderClass
    matches: list[SenderMatch]

    def __iter__(self):
        return iter(self.matches)

    def __len__(self) -> int:
        return len(self.matches)

    @property
    def best(self) -> SenderMatch | None:
        return self.matches[0] if self.matches else None


@dataclass
class Claim:
    """Handed to the ``process_once`` callback; set label/application_id as you learn them.

    Long-running work should call :meth:`renew` periodically (well inside the lease);
    it raises :class:`LeaseLostError` if another run has already taken the message over.
    """

    message_id: str
    run_id: str
    label: str | None = None
    application_id: int | None = None
    _renew: Callable[[], bool] | None = field(default=None, repr=False)

    def renew(self) -> None:
        if self._renew is None or not self._renew():
            raise LeaseLostError(f"lost the claim on message {self.message_id}")


@dataclass(frozen=True)
class ProcessResult:
    ran: bool
    result: object = None
    skipped: Literal["done", "in_progress"] | None = None


class Tracker:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        db.migrate(conn)

    @classmethod
    def open(cls, path: Path | str) -> Tracker:
        return cls(db.connect(path))

    def close(self) -> None:
        self.conn.close()

    # -- applications -------------------------------------------------------------------

    def get(self, application_id: int) -> Application:
        row = self.conn.execute(
            "SELECT * FROM applications WHERE id = ?", (application_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"no application {application_id}")
        return Application.from_row(row)

    def _find_exact(self, company: str, role: str) -> Application | None:
        row = self.conn.execute(
            """SELECT * FROM applications
               WHERE (company_key = ? OR lower(company) = lower(?)) AND lower(role) = lower(?)""",
            (normalize_company(company), company, role.strip()),
        ).fetchone()
        return Application.from_row(row) if row else None

    def find_application(self, company: str, role: str) -> Application | None:
        """Exact canonical match first, then alias match (e.g. heynoah.io ~ Noah)."""
        if exact := self._find_exact(company, role):
            return exact
        aliases = company_aliases(company)
        for row in self.conn.execute(
            "SELECT * FROM applications WHERE lower(role) = lower(?) ORDER BY id", (role.strip(),)
        ):
            if company_aliases(row["company"]) & aliases:
                return Application.from_row(row)
        return None

    def upsert_application(
        self,
        company: str,
        role: str,
        *,
        status: Status | str | None = None,
        now: datetime | None = None,
        **values,
    ) -> Application:
        """Insert or update one application atomically (all or nothing)."""
        unknown = set(values) - set(_UPDATABLE)
        if unknown:
            raise TypeError(f"unknown application fields: {sorted(unknown)}")
        company, role = company.strip(), role.strip()
        if not company or not role:
            raise ValueError("company and role are required")
        now = _now(now)
        now_s = _ts(now, "now")
        clean: dict[str, object] = {}
        for k, v in values.items():
            if v is None:
                continue
            if k in _DATETIME_FIELDS:
                v = _ts(v, k)
            elif k == "company_domain":
                v = registrable_domain(str(v))
            elif not isinstance(v, str):
                raise TypeError(f"{k} must be a string")
            clean[k] = v
        new_status = Status(status) if status is not None else None

        with db.transaction(self.conn):
            existing = self.find_application(company, role)
            if existing is None:
                st = new_status or Status.INTERESTED
                if st == Status.APPLIED:
                    clean.setdefault("applied_at", now_s)
                row = [clean.get(k) for k in _UPDATABLE]
                cur = self.conn.execute(
                    f"""INSERT INTO applications
                        (company, company_key, role, status, {", ".join(_UPDATABLE)},
                         created_at, updated_at)
                        VALUES (?, ?, ?, ?, {", ".join("?" * len(_UPDATABLE))}, ?, ?)
                        ON CONFLICT DO NOTHING""",
                    (company, normalize_company(company), role, st.value, *row, now_s, now_s),
                )
                if cur.rowcount == 1:
                    return self.get(cur.lastrowid)
                # Lost a race (or an alias-blind key collision): update the winner instead.
                existing = self._find_exact(company, role)
                if existing is None:  # pragma: no cover - conflict implies a row exists
                    raise sqlite3.IntegrityError("upsert conflict without a matching row")
            if clean:
                cols = ", ".join(f"{k} = ?" for k in clean)
                self.conn.execute(
                    f"UPDATE applications SET {cols}, updated_at = ? WHERE id = ?",
                    (*clean.values(), now_s, existing.id),
                )
            if new_status is not None and new_status != existing.status:
                self._transition(existing.id, new_status, now, None, None)
            return self.get(existing.id)

    def list_applications(
        self,
        *,
        status: Status | str | Iterable[Status | str] | None = None,
        company: str | None = None,
        active_only: bool = False,
    ) -> list[Application]:
        sql, params = "SELECT * FROM applications WHERE 1=1", []
        if status is not None:
            wanted = [status] if isinstance(status, str) else list(status)
            sql += f" AND status IN ({', '.join('?' * len(wanted))})"
            params += [Status(s).value for s in wanted]
        if active_only:
            sql += f" AND status IN ({', '.join('?' * len(ACTIVE))})"
            params += [s.value for s in ACTIVE]
        apps = [Application.from_row(r) for r in self.conn.execute(sql + " ORDER BY id", params)]
        if company:
            aliases = company_aliases(company)
            apps = [a for a in apps if company_aliases(a.company) & aliases]
        return apps

    def match_sender(
        self,
        email: str,
        reply_to: str | Iterable[str] | None = None,
        *,
        auth: str | None = None,
        authenticated: bool = False,
        sender_class: SenderClass | None = None,
    ) -> SenderMatchResult:
        """Applications the sender plausibly belongs to, strongest first.

        Trust rules (From and Reply-To are both set by the sender):

        ``auth`` is the tri-state from ``Message.sender_auth`` (``authenticated=True`` is a
        shorthand for ``auth="verified"``):

        * ``assign`` (1.0) only for a person whose **From** domain is an application's
          recorded ``company_domain`` *and* ``auth == "verified"`` (aligned DMARC or
          DKIM pass in Gmail's own verdict).
        * Same From match, ``weak`` (SPF-only): ``suggest`` 0.8; ``none``: ``suggest`` 0.7.
          Automated From at the recorded domain: 0.8 / 0.7 / 0.6 for verified/weak/none.
        * A **Reply-To** at a recorded ``company_domain``: ``suggest`` 0.7 at most. It
          never assigns on its own; the From address must earn that.
        * Name/alias matches (employer-like or ambiguous senders only): ``suggest`` 0.5.
          ATS, notification and free-mail senders never match by name.
        * ``sender_class`` (from :func:`classify_message_sender`, which also looks at
          List-* headers) overrides the address-only class: ``self`` never matches;
          ``list`` mail never assigns (a recorded-domain From is ``suggest`` 0.6) and
          never matches by name.
        """
        if sender_class == "self":
            return SenderMatchResult("self", [])
        level = auth or ("verified" if authenticated else "none")
        extra = [reply_to] if isinstance(reply_to, str) else list(reply_to or [])
        sender = email.strip().lower()
        addresses = [sender] + [a.strip().lower() for a in extra if a and "@" in a]
        apps = self.list_applications()
        best: dict[int, SenderMatch] = {}

        def offer(app: Application, kind: str, confidence: float, via: str) -> None:
            cur = best.get(app.id)
            if cur is None or confidence > cur.confidence:
                best[app.id] = SenderMatch(app, kind, confidence, via)

        for i, addr in enumerate(addresses):
            if "@" not in addr:
                continue
            is_from = i == 0
            local, _, domain = addr.rpartition("@")
            automated = is_automated_local(local)
            is_list = is_from and sender_class == "list"
            for app in apps:
                if not (app.company_domain and domain_in(domain, frozenset({app.company_domain}))):
                    continue
                if not is_from:
                    offer(app, "suggest", 0.7, addr)
                elif is_list:
                    offer(app, "suggest", 0.6, addr)
                elif automated:
                    offer(app, "suggest", {"verified": 0.8, "weak": 0.7}.get(level, 0.6), addr)
                elif level == "verified":
                    offer(app, "assign", 1.0, addr)
                else:
                    offer(app, "suggest", 0.8 if level == "weak" else 0.7, addr)
            if classify_sender(addr) not in ("employer", "unknown") or automated or is_list:
                continue
            aliases = company_aliases(registrable_domain(domain))
            for app in apps:
                if company_aliases(app.company) & aliases:
                    offer(app, "suggest", 0.5, addr)

        ordered = sorted(
            best.values(),
            key=lambda m: (-m.confidence, m.application.status not in ACTIVE, m.application.id),
        )
        sender_class = sender_class or classify_sender(sender)
        if sender_class == "unknown" and any(
            m.via == sender and m.kind == "assign" for m in ordered
        ):
            sender_class = "employer"  # an authenticated person at a domain we applied to
        return SenderMatchResult(sender_class, ordered)

    def match_message(self, message, *, self_addresses: Iterable[str] = ()) -> SenderMatchResult:
        """:meth:`match_sender` for a parsed :class:`~jobpilot.mail.models.Message`,
        using its authentication verdict and List-*/Precedence headers."""
        domain = message.from_email.rpartition("@")[2].lower()
        trusted_company_sender = message.sender_auth == "verified" and any(
            a.company_domain and domain_in(domain, frozenset({a.company_domain}))
            for a in self.list_applications()
        )
        cls = classify_message_sender(
            message.from_email,
            self_addresses=list(self_addresses),
            list_id=message.list_id,
            list_unsubscribe=message.list_unsubscribe,
            precedence=message.precedence,
            trusted_company_sender=trusted_company_sender,
        )
        return self.match_sender(
            message.from_email, message.reply_to, auth=message.sender_auth, sender_class=cls
        )

    def _transition(
        self, app_id: int, new: Status, at: datetime, message_id, summary, **link
    ) -> None:
        app = self.get(app_id)
        if app.status == new:
            return
        if not can_transition(app.status, new):
            hint = " (use reopen() for a closed application)" if app.status in TERMINAL else ""
            raise IllegalTransitionError(
                f"{app.company} / {app.role}: cannot go {app.status} -> {new}{hint}"
            )
        self._set_status(app_id, new, at)
        self._insert_event(app_id, f"status:{new}", at, message_id, summary, **link)

    def _set_status(self, app_id: int, new: Status, at: datetime) -> None:
        self.conn.execute(
            """UPDATE applications SET status = ?, updated_at = ?,
               applied_at = CASE WHEN ? = 'applied' THEN ifnull(applied_at, ?)
                                 ELSE applied_at END
               WHERE id = ?""",
            (new.value, _ts(at), new.value, _ts(at), app_id),
        )

    def transition(
        self,
        application_id: int,
        new_status: Status | str,
        *,
        at: datetime | None = None,
        message_id: str | None = None,
        summary: str | None = None,
        triage_id: int | None = None,
        thread_id: str | None = None,
    ) -> Application:
        """Move to ``new_status``. Same-status is a no-op; illegal moves raise."""
        with db.transaction(self.conn):
            self._transition(
                application_id, Status(new_status), _now(at), message_id, summary,
                triage_id=triage_id, thread_id=thread_id,
            )  # fmt: skip
        return self.get(application_id)

    def reopen(
        self,
        application_id: int,
        reason: str,
        *,
        to_status: Status | str | None = None,
        at: datetime | None = None,
    ) -> Application:
        """Explicitly reopen a rejected/withdrawn application, logging why.

        Goes back to the last active status before it closed unless ``to_status`` is given.
        """
        if not reason or not reason.strip():
            raise ValueError("reopen() needs a reason")
        at = _now(at)
        with db.transaction(self.conn):
            app = self.get(application_id)
            if app.status not in TERMINAL:
                raise IllegalTransitionError(f"application {application_id} is not closed")
            if to_status is None:
                previous = [
                    Status(e["event_type"].removeprefix("status:"))
                    for e in self.events(application_id)
                    if e["event_type"].startswith("status:")
                    and e["event_type"].removeprefix("status:") in {s.value for s in ACTIVE}
                ]
                target = previous[-1] if previous else Status.APPLIED
            else:
                target = Status(to_status)
            if target not in ACTIVE:
                raise IllegalTransitionError(f"cannot reopen into {target}")
            self._set_status(application_id, target, at)
            self._insert_event(
                application_id, "reopened", at, None, f"{app.status} -> {target}: {reason.strip()}"
            )
        return self.get(application_id)

    # -- events -------------------------------------------------------------------------

    def _insert_event(
        self, app_id, event_type, at, message_id, summary, *, triage_id=None, thread_id=None
    ) -> int | None:
        """Returns the new event id, or None when this (application, message, type) was
        already recorded by an earlier attempt (only for events linked to a triage)."""
        cur = self.conn.execute(
            """INSERT INTO application_events
               (application_id, message_id, event_type, occurred_at, summary, triage_id,
                thread_id)
               VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
            (app_id, message_id, event_type, _ts(at, "occurred_at"), summary, triage_id,
             thread_id),
        )  # fmt: skip
        if cur.rowcount == 0:
            return None
        if message_id:  # an email is contact; keep the latest contact time
            self.conn.execute(
                """UPDATE applications SET last_contact_at =
                   CASE WHEN last_contact_at IS NULL OR last_contact_at < ?
                        THEN ? ELSE last_contact_at END WHERE id = ?""",
                (_ts(at), _ts(at), app_id),
            )
        return cur.lastrowid

    def record_event(
        self,
        application_id: int,
        event_type: str,
        *,
        occurred_at: datetime,
        message_id: str | None = None,
        summary: str | None = None,
        triage_id: int | None = None,
        thread_id: str | None = None,
    ) -> int | None:
        with db.transaction(self.conn):
            return self._insert_event(
                application_id, event_type, occurred_at, message_id, summary,
                triage_id=triage_id, thread_id=thread_id,
            )  # fmt: skip

    def events(self, application_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM application_events WHERE application_id = ? ORDER BY occurred_at, id",
            (application_id,),
        ).fetchall()

    # -- idempotency --------------------------------------------------------------------

    def process_once(
        self,
        message_id: str,
        fn: Callable[[Claim], object],
        *,
        run_id: str | None = None,
        now: datetime | None = None,
        lease: timedelta = LEASE,
        clock: Callable[[], datetime] | None = None,
    ) -> ProcessResult:
        """Run ``fn`` for a message at most once, surviving failures and overlapping runs.

        1. Claim the message as ``processing`` (skip if ``done``, or if another run holds
           a claim younger than ``lease``; a stale claim from a crashed run is taken over).
        2. Run ``fn(claim)``. Its own writes commit independently.
        3. On success mark ``done``; on any exception release the claim and re-raise, so
           the next run retries the message instead of silently skipping it.
        4. If the claim was lost meanwhile (lease expired, another run took over), raise
           :class:`LeaseLostError` instead of marking done: the caller must not assume
           its result was the one recorded.

        ``clock`` (default: ``now`` then wall time) supplies times for renew/done.
        """
        run_id = run_id or uuid.uuid4().hex
        now = _now(now)
        clock = clock or (lambda: datetime.now(UTC))
        with db.transaction(self.conn):
            row = self.conn.execute(
                "SELECT status, processed_at FROM processed_messages WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            if row is not None:
                if row["status"] == "done":
                    return ProcessResult(ran=False, skipped="done")
                if lease_is_live(_dt(row["processed_at"]), now, lease):
                    return ProcessResult(ran=False, skipped="in_progress")
                self.conn.execute(
                    """UPDATE processed_messages SET run_id = ?, processed_at = ?
                       WHERE message_id = ?""",
                    (run_id, _ts(now), message_id),
                )
            else:
                self.conn.execute(
                    """INSERT INTO processed_messages
                       (message_id, status, processed_at, run_id) VALUES (?, 'processing', ?, ?)""",
                    (message_id, _ts(now), run_id),
                )

        def renew() -> bool:
            cur = self.conn.execute(
                """UPDATE processed_messages SET processed_at = ?
                   WHERE message_id = ? AND run_id = ? AND status = 'processing'""",
                (_ts(clock(), "clock()"), message_id, run_id),
            )
            return cur.rowcount == 1

        claim = Claim(message_id, run_id, _renew=renew)
        try:
            result = fn(claim)
        except BaseException:
            self.conn.execute(
                """DELETE FROM processed_messages
                   WHERE message_id = ? AND run_id = ? AND status = 'processing'""",
                (message_id, run_id),
            )
            raise
        cur = self.conn.execute(
            """UPDATE processed_messages
               SET status = 'done', label = ?, application_id = ?, processed_at = ?
               WHERE message_id = ? AND run_id = ? AND status = 'processing'""",
            (claim.label, claim.application_id, _ts(clock(), "clock()"), message_id, run_id),
        )
        if cur.rowcount != 1:
            raise LeaseLostError(
                f"message {message_id}: claim expired and was taken over by another run; "
                "this run's result was not recorded"
            )
        return ProcessResult(ran=True, result=result)

    def mark_processed(
        self,
        message_id: str,
        *,
        label: str | None = None,
        application_id: int | None = None,
        run_id: str | None = None,
        at: datetime | None = None,
    ) -> bool:
        """Record a message as done without running anything (e.g. manual triage).

        Prefer :meth:`process_once` for real work. Returns False if already recorded.
        """
        cur = self.conn.execute(
            """INSERT INTO processed_messages
               (message_id, label, application_id, processed_at, run_id, status)
               VALUES (?, ?, ?, ?, ?, 'done') ON CONFLICT (message_id) DO NOTHING""",
            (message_id, label, application_id, _ts(_now(at)), run_id),
        )
        return cur.rowcount == 1

    def is_processed(self, message_id: str) -> bool:
        return (
            self.conn.execute(
                "SELECT 1 FROM processed_messages WHERE message_id = ? AND status = 'done'",
                (message_id,),
            ).fetchone()
            is not None
        )

    # -- drafts -------------------------------------------------------------------------

    def get_draft(
        self, application_id: int, kind: str, thread_id: str | None
    ) -> DraftRecord | None:
        row = self.conn.execute(
            """SELECT * FROM drafts WHERE application_id = ? AND kind = ?
               AND ifnull(thread_id, '') = ifnull(?, '')""",
            (application_id, kind, thread_id),
        ).fetchone()
        return DraftRecord(**{**dict(row), "created_at": _dt(row["created_at"])}) if row else None

    def known_draft_ids(self) -> set[str]:
        rows = self.conn.execute("SELECT gmail_draft_id FROM drafts WHERE gmail_draft_id NOT NULL")
        return {r[0] for r in rows}

    def reserve_draft(
        self,
        application_id: int,
        kind: str,
        thread_id: str | None,
        *,
        run_id: str | None = None,
        at: datetime | None = None,
    ) -> int:
        """Claim the (application, kind, thread) slot *before* calling Gmail."""
        try:
            cur = self.conn.execute(
                """INSERT INTO drafts (gmail_draft_id, application_id, kind, thread_id,
                                       created_at, run_id, message_uuid, ref_version)
                   VALUES (NULL, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    application_id,
                    kind,
                    thread_id,
                    _ts(_now(at)),
                    run_id,
                    uuid.uuid4().hex,
                    DRAFT_REF_VERSION,
                ),
            )
        except sqlite3.IntegrityError as e:
            if "FOREIGN KEY" in str(e):
                raise
            raise DuplicateDraftError(
                f"a {kind!r} draft already exists for application {application_id}"
                f" thread {thread_id}"
            ) from e
        return cur.lastrowid

    def take_over_reservation(
        self, record: DraftRecord, *, run_id: str, at: datetime | None = None
    ) -> bool:
        """Atomically steal a stale pending reservation. False if someone else changed it."""
        cur = self.conn.execute(
            """UPDATE drafts SET run_id = ?, created_at = ?
               WHERE id = ? AND gmail_draft_id IS NULL
                 AND ifnull(run_id, '') = ifnull(?, '') AND created_at = ?""",
            (run_id, _ts(_now(at)), record.id, record.run_id, _ts(record.created_at)),
        )
        return cur.rowcount == 1

    def draft_records(self, *, needs_review: bool = False) -> list[DraftRecord]:
        sql = "SELECT * FROM drafts"
        if needs_review:
            sql += " WHERE state = 'failed'"
        rows = self.conn.execute(sql + " ORDER BY id").fetchall()
        return [DraftRecord(**{**dict(r), "created_at": _dt(r["created_at"])}) for r in rows]

    def reset_draft(self, reservation_id: int) -> bool:
        """Clear a stuck (failed or pending) reservation so the slot can be used again.
        Confirmed drafts are never touched. Logged, because it may allow a duplicate if
        the old draft still exists in Gmail."""
        row = self.conn.execute(
            "SELECT * FROM drafts WHERE id = ? AND gmail_draft_id IS NULL", (reservation_id,)
        ).fetchone()
        if row is None:
            return False
        log.warning(
            "resetting draft reservation %s (application %s, kind %s, thread %s, state %s)",
            row["id"], row["application_id"], row["kind"], row["thread_id"], row["state"],
        )  # fmt: skip
        self.conn.execute("DELETE FROM drafts WHERE id = ?", (reservation_id,))
        return True

    def fail_draft(self, reservation_id: int) -> None:
        """Mark a reservation as needing manual review (it keeps its slot, so nothing
        is ever silently duplicated)."""
        self.conn.execute(
            "UPDATE drafts SET state = 'failed' WHERE id = ? AND gmail_draft_id IS NULL",
            (reservation_id,),
        )

    def confirm_draft(self, reservation_id: int, gmail_draft_id: str) -> None:
        self.conn.execute(
            "UPDATE drafts SET gmail_draft_id = ? WHERE id = ?", (gmail_draft_id, reservation_id)
        )

    def release_draft(self, reservation_id: int) -> None:
        self.conn.execute(
            "DELETE FROM drafts WHERE id = ? AND gmail_draft_id IS NULL", (reservation_id,)
        )

    def record_draft(
        self,
        gmail_draft_id: str,
        application_id: int,
        kind: str,
        thread_id: str | None,
        *,
        at: datetime | None = None,
    ) -> int:
        """Record an already-created draft. Raises DuplicateDraftError on a repeat."""
        with db.transaction(self.conn):
            rid = self.reserve_draft(application_id, kind, thread_id, at=at)
            self.confirm_draft(rid, gmail_draft_id)
        return rid

    # -- pending (synced, not yet processed) messages -----------------------------------

    def commit_sync(
        self,
        key: str,
        history_id: str | None,
        added: Iterable[str],
        removed: Iterable[str] = (),
        *,
        source: str = "history",
        at: datetime | None = None,
        state: dict[str, str | None] | None = None,
    ) -> int:
        """Queue ``added`` message ids and store the new historyId (plus any other
        ``state`` keys; ``None`` deletes one) in ONE transaction, so a crash can never
        advance the historyId past mail nobody processed. Ids already processed are
        not queued again. Returns how many ids were newly queued."""
        at_s = _ts(_now(at))
        with db.transaction(self.conn):
            queued = 0
            for mid in added:
                cur = self.conn.execute(
                    """INSERT INTO pending_messages (message_id, added_at, source)
                       SELECT ?, ?, ? WHERE NOT EXISTS (
                           SELECT 1 FROM processed_messages
                           WHERE message_id = ? AND status = 'done')
                       ON CONFLICT (message_id) DO NOTHING""",
                    (mid, at_s, source, mid),
                )
                queued += cur.rowcount
            for mid in removed:
                self.conn.execute("DELETE FROM pending_messages WHERE message_id = ?", (mid,))
            if history_id:
                self.set_state(key, history_id, at=at)
            for k, v in (state or {}).items():
                if v is None:
                    self.conn.execute("DELETE FROM sync_state WHERE key = ?", (k,))
                else:
                    self.set_state(k, v, at=at)
        return queued

    def pending_message_ids(self, limit: int | None = None) -> list[str]:
        """Queued (not dead-lettered) ids, oldest first."""
        sql = ("SELECT message_id FROM pending_messages WHERE state = 'queued' "
               "ORDER BY added_at, message_id")  # fmt: skip
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return [r[0] for r in self.conn.execute(sql)]

    def record_failure(
        self, message_id: str, error: str, *, dead: bool = False, max_attempts: int = MAX_ATTEMPTS
    ) -> str:
        """Count a failed attempt; dead-letter after ``max_attempts`` (or at once if
        ``dead``). Returns the message's new state ('queued' or 'dead')."""
        self.conn.execute(
            """UPDATE pending_messages
               SET attempts = attempts + 1, last_error = ?,
                   state = CASE WHEN ? OR attempts + 1 >= ? THEN 'dead' ELSE state END
               WHERE message_id = ?""",
            (error[:500], int(dead), max_attempts, message_id),
        )
        row = self.conn.execute(
            "SELECT state FROM pending_messages WHERE message_id = ?", (message_id,)
        ).fetchone()
        return row[0] if row else "dead"

    def dead_letters(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT message_id, added_at, source, attempts, last_error FROM pending_messages
               WHERE state = 'dead' ORDER BY added_at, message_id"""
        ).fetchall()

    def retry_all_dead(self) -> int:
        cur = self.conn.execute(
            "UPDATE pending_messages SET state = 'queued', attempts = 0 WHERE state = 'dead'"
        )
        return cur.rowcount

    def retry_dead(self, message_id: str) -> bool:
        cur = self.conn.execute(
            """UPDATE pending_messages SET state = 'queued', attempts = 0
               WHERE message_id = ? AND state = 'dead'""",
            (message_id,),
        )
        return cur.rowcount == 1

    def remove_pending(self, message_id: str) -> None:
        self.conn.execute("DELETE FROM pending_messages WHERE message_id = ?", (message_id,))

    # -- sync state ---------------------------------------------------------------------

    def get_state(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_state(self, key: str, value: str, *, at: datetime | None = None) -> None:
        self.conn.execute(
            """INSERT INTO sync_state (key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT (key) DO UPDATE SET value = excluded.value,
                                               updated_at = excluded.updated_at""",
            (key, value, _ts(_now(at))),
        )

    # -- follow-ups ---------------------------------------------------------------------

    def due_follow_ups(self, now: datetime, after_days: int = 7) -> list[Application]:
        """Active applications whose explicit due date passed, or (with no due date)
        whose last contact (or application date) is older than ``after_days``."""
        cutoff = _ts(now - timedelta(days=after_days), "now")
        placeholders = ", ".join("?" * len(FOLLOW_UP_STATUSES))
        rows = self.conn.execute(
            f"""SELECT * FROM applications
                WHERE status IN ({placeholders})
                  AND ((next_action_due IS NOT NULL AND next_action_due <= ?)
                    OR (next_action_due IS NULL
                        AND ifnull(last_contact_at, applied_at) <= ?))
                ORDER BY ifnull(next_action_due, ifnull(last_contact_at, applied_at))""",
            (*[s.value for s in FOLLOW_UP_STATUSES], _ts(now), cutoff),
        )
        return [Application.from_row(r) for r in rows]
