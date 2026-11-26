"""Deterministic tracker rules: triage label + sender trust -> apply now, or suggest.

The LLM only classifies. Whether anything changes in the tracker is decided here:

* auto-apply only when ALL hold: the sender match is ``assign`` (a person at the
  application's recorded company_domain whose mail Gmail verified with aligned
  DMARC/DKIM), every evidence quote was found in the email, confidence >= threshold,
  the triage's company (if any) agrees with the application, the email does not look
  like a prompt-injection attempt, and the status move is legal;
* otherwise one **suggestion** row records exactly what accepting would do;
* a closed (rejected/withdrawn) application is never reopened automatically: the only
  path is an accepted ``reopen`` suggestion (an explicit, logged ``Tracker.reopen``).

Every applied change writes an ``application_event`` linked to the message and the triage
row, keyed so that re-processing the same message changes nothing (at-least-once safe).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from jobpilot.errors import JobPilotError
from jobpilot.mail.models import Message
from jobpilot.tracker import db
from jobpilot.tracker.companies import (
    canonical_address,
    classify_sender,
    companies_match,
    registrable_domain,
)
from jobpilot.tracker.repo import (
    ACTIVE,
    TERMINAL,
    TRANSITIONS,
    Application,
    SenderMatchResult,
    Status,
    Tracker,
    can_transition,
)

LABEL_STATUS: dict[str, Status | None] = {
    "application_received": Status.APPLIED,
    "rejection": Status.REJECTED,
    "interview_invite": Status.INTERVIEWING,
    "interview_scheduled": Status.INTERVIEWING,
    "interview_rescheduled": Status.INTERVIEWING,
    "assessment": Status.ASSESSMENT,
    "offer": Status.OFFER,
    "recruiter_outreach": Status.INTERESTED,  # only when it creates an application
    "networking_reply": None,
    "application_followup_from_company": None,
}
IGNORED_LABELS = frozenset({"job_alert", "not_job_related"})
AUTO_CREATE_CLASSES = frozenset({"employer", "ats"})
AUTO_CREATED_EVENT = "auto_created"
CONFIRMED_EVENT = "confirmed"
DRAFT_ACTIONS = frozenset({"reply_schedule", "reply_general"})
NEXT_ACTION_TEXT = {
    "reply_schedule": "Reply with availability",
    "reply_general": "Reply",
    "complete_assessment": "Complete assessment",
    "follow_up_later": "Follow up",
}


@dataclass
class Op:
    kind: str  # create | transition | event | next_action | reopen
    application_id: int | None = None
    status: str | None = None
    event_type: str | None = None
    summary: str | None = None
    next_action: str | None = None
    next_action_due: str | None = None
    company: str | None = None
    role: str | None = None
    company_domain: str | None = None
    source: str | None = None
    reason: str | None = None


@dataclass
class Decision:
    decision: str  # applied | suggested | none
    reason: str
    application_id: int | None = None
    ops: list[Op] = field(default_factory=list)
    suggestion_kind: str | None = None  # create | transition | reopen | event | domain
    action_state: str = "none"
    # An auto-created application never gets a domain directly: it is proposed as a
    # separate 'domain' suggestion (accepting needs --confirm-domain). Also proposed when
    # a verified person writes about an application that has no domain yet.
    domain_suggestion: str | None = None
    # A suggestion that would have been applied automatically if the application had
    # this domain recorded (the sender is Gmail-verified at it and no other gate
    # failed). Accepting that domain also accepts this suggestion.
    unlock_domain: str | None = None

    def proposed(self, triage) -> dict:
        out = {
            "label": triage.label,
            "company": triage.company,
            "role": triage.role,
            "ops": [asdict(o) for o in self.ops],
        }
        if self.unlock_domain:
            out["unlock_domain"] = self.unlock_domain
        return out


def _role_key(role: str | None) -> str:
    return " ".join((role or "").lower().split())


def proposed_domain(message: Message, company: str | None) -> str | None:
    """The sender's organizational domain, if it plausibly *is* the company's: an employer
    (not ATS/free-mail) sender whose domain matches the company name. A company written
    as a domain ("acme.com") must be exactly that domain; acme.co is not acme.com."""
    if not company or classify_sender(message.from_email) != "employer":
        return None
    domain = registrable_domain(message.sender_domain)
    if "." in company.strip() and " " not in company.strip():
        return domain if registrable_domain(company.strip().lower()) == domain else None
    return domain if companies_match(company, domain) else None


def lookalike_warning(tracker: Tracker, company: str | None, domain: str | None) -> str | None:
    """A different domain for a company we already have a recorded domain for (acme.co
    when we know acme.com) is never trusted automatically."""
    if not company or not domain:
        return None
    known = {a.company_domain for a in tracker.list_applications(company=company)
             if a.company_domain}  # fmt: skip
    if known and domain not in known:
        return (f"sender domain {domain} is not the recorded domain "
                f"{', '.join(sorted(known))} for {company} (look-alike?)")  # fmt: skip
    return None


_EXITS = frozenset({Status.REJECTED, Status.WITHDRAWN, Status.GHOSTED})


def forward_path(current: Status, target: Status) -> list[Status] | None:
    """Shortest chain of LEGAL moves from ``current`` to ``target`` through active
    statuses (e.g. applied -> interviewing -> offer). None if there is none."""
    current, target = Status(current), Status(target)
    frontier: list[list[Status]] = [[current]]
    seen = {current}
    while frontier:
        path = frontier.pop(0)
        for nxt in sorted(TRANSITIONS[path[-1]], key=lambda s: s.value):
            if nxt in seen:
                continue
            if nxt == target:
                return path[1:] + [nxt]
            if nxt in _EXITS:
                continue
            seen.add(nxt)
            frontier.append(path + [nxt])
    return None


def _company_agrees(triage_company: str | None, app: Application) -> bool:
    if not triage_company:
        return True
    return companies_match(triage_company, app.company) or bool(
        app.company_domain and companies_match(triage_company, app.company_domain)
    )


def newer_status_change(tracker: Tracker, application_id: int, at: datetime) -> bool:
    """Did an email dated after ``at`` already set this application's status?"""
    row = tracker.conn.execute(
        """SELECT 1 FROM application_events WHERE application_id = ?
           AND event_type LIKE 'status:%' AND message_id IS NOT NULL AND occurred_at > ?
           LIMIT 1""",
        (application_id, at.astimezone(UTC).isoformat(timespec="seconds")),
    ).fetchone()
    return row is not None


def _status_ops(
    app: Application, label: str, summary: str, *, stale: bool = False
) -> tuple[list[Op], str | None]:
    """Ops for one application + label, and a special kind ('reopen' / 'stale').
    ``stale``: a newer email already set the status, so this older one may only add an
    event, never move the status (old mail is replayed oldest-first after a backfill)."""
    target = LABEL_STATUS.get(label)
    event = Op("event", app.id, event_type=f"email:{label}", summary=summary)
    if target is None or target == app.status:
        return [event], None
    if stale:
        return [event], "stale"
    if label == "recruiter_outreach":  # never moves an existing application
        return [event], None
    if app.status not in TERMINAL and (path := forward_path(app.status, target)):
        # a skipped stage (applied -> offer) is applied as the chain of legal moves
        return [Op("transition", app.id, status=s.value, summary=summary) for s in path], None
    if app.status in TERMINAL and target in ACTIVE:
        reason = f"{label} email for a {app.status} application"
        return [
            Op("reopen", app.id, status=target.value, reason=reason, summary=summary),
        ], "reopen"
    # A backwards or sideways move (e.g. an assessment email while interviewing):
    # record what happened, keep the status.
    return [event], None


def _next_action_op(app_id, triage, action: str, sent_at: datetime,
                    follow_up_days: int) -> Op | None:  # fmt: skip
    text = NEXT_ACTION_TEXT.get(action or "")
    if text is None:
        return None
    due = triage.deadline
    if due is None and action == "follow_up_later":  # counted from the email, not today
        due = (sent_at + timedelta(days=follow_up_days)).isoformat(timespec="seconds")
    return Op("next_action", app_id, next_action=text, next_action_due=due)


@dataclass(frozen=True)
class ActionGate:
    """What may actually be done about a triage's action_needed (decided in code)."""

    action: str  # the action used for tracker next_action ops
    allow_agent: bool = True  # may a drafting task be created?
    reason: str | None = None


def _when(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def gate_action(triage, message: Message, thread, *, now: datetime, max_age_days: int,
                self_addresses) -> ActionGate:  # fmt: skip
    """(a) the user already replied later in the thread -> nothing to do;
    (b) the deadline / interview time has passed -> nothing to do;
    (c) the email is older than ``max_age_days`` -> tracker only, never a draft."""
    action = triage.action_needed or "none"
    if action == "none":
        return ActionGate("none")
    mine = {canonical_address(a) for a in self_addresses}
    if thread is not None and any(
        m.date > message.date and canonical_address(m.from_email) in mine for m in thread.messages
    ):
        return ActionGate("none", False, "already replied")
    for name in ("deadline", "interview_at"):
        when = _when(getattr(triage, name, None))
        if when is not None and when < now:
            return ActionGate("none", False, f"{name.replace('_', ' ')} is in the past")
    if now - message.date > timedelta(days=max_age_days):
        return ActionGate(action, False, f"email older than {max_age_days} days: no draft")
    return ActionGate(action)


def application_for_thread(tracker: Tracker, thread_id: str | None) -> Application | None:
    if not thread_id:
        return None
    row = tracker.conn.execute(
        """SELECT application_id FROM application_events WHERE thread_id = ?
           ORDER BY occurred_at DESC, id DESC LIMIT 1""",
        (thread_id,),
    ).fetchone()
    return tracker.get(row[0]) if row else None


def bounce_decision(tracker: Tracker, message: Message, recipient: str | None) -> Decision:
    """A bounce is linked to the application of the thread it landed in, or of the
    recipient's domain, as an event only: no status change, no draft."""
    app = application_for_thread(tracker, message.thread_id)
    via = "thread"
    if app is None and recipient and "@" in recipient:
        domain = registrable_domain(recipient.rpartition("@")[2])
        app = next((a for a in tracker.list_applications() if a.company_domain == domain), None)
        via = "recipient domain"
    what = f"your email to {recipient or 'someone'} didn't arrive (check the address)"
    if app is None:
        return Decision("none", f"bounce: {what}; no tracked application")
    return Decision("applied", f"bounce linked by {via}", app.id,
                    [Op("event", app.id, event_type="email:delivery_failure",
                        summary=f"Bounced: {what}")])  # fmt: skip


def decide(
    triage,
    message: Message,
    match: SenderMatchResult,
    tracker: Tracker,
    *,
    threshold: float,
    follow_up_days: int,
    now: datetime,
    injection: bool = False,
    gate: ActionGate | None = None,
) -> Decision:
    """Pure: reads the tracker, writes nothing. ``gate`` (from :func:`gate_action`)
    overrides what the triage's action_needed may lead to."""
    if triage.status in ("refused", "invalid"):
        return Decision("none", f"triage {triage.status}")
    label = triage.label
    if label in IGNORED_LABELS:
        return Decision("none", f"label {label}")
    if label == "delivery_failure":
        recipient = triage.contact_email or next(iter(message.failed_recipients), None)
        return bounce_decision(tracker, message, recipient)
    gate = gate or ActionGate(triage.action_needed or "none")
    action = gate.action
    summary = triage.summary or label

    # Which application? Only a verified person at a recorded domain can *assign*.
    assigns = [m.application for m in match if m.kind == "assign"]
    if len(assigns) > 1:
        by_role = [a for a in assigns if _role_key(a.role) == _role_key(triage.role)]
        assigns = by_role if len(by_role) == 1 else assigns
    assigned = assigns[0] if len(assigns) == 1 else None

    candidate = assigned
    if candidate is None and match.best is not None and len(assigns) <= 1:
        candidate = match.best.application
    if candidate is None and triage.company and triage.role:
        candidate = tracker.find_application(triage.company, triage.role)

    sender_gate = None
    if assigned is None:
        if len(assigns) > 1:
            sender_gate = "sender matches several applications"
        elif match.best is not None:
            sender_gate = (f"sender only suggests a match ({match.best.kind}, "
                           f"auth={message.sender_auth})")  # fmt: skip
        else:
            sender_gate = "sender does not match a tracked application"
    gates: list[str] = []
    if triage.status != "verified":
        gates.append("evidence not found in the email: " + "; ".join(
            q[:60] for q in triage.evidence_failures[:3]
        ))  # fmt: skip
    if (triage.confidence or 0.0) < threshold:
        gates.append(f"confidence {triage.confidence or 0.0:.2f} < {threshold:.2f}")
    if injection:
        gates.append("email looks like a prompt-injection attempt")
    if candidate is not None and candidate.company_domain:
        sender_reg = registrable_domain(message.sender_domain)
        if sender_reg != candidate.company_domain and companies_match(
            candidate.company, sender_reg
        ):
            gates.append(f"sender domain {sender_reg} is not the recorded domain "
                         f"{candidate.company_domain} (look-alike?)")  # fmt: skip
    if candidate is not None and not _company_agrees(triage.company, candidate):
        gates.append(f"email names {triage.company!r}, application is {candidate.company!r}")

    wants_draft = action in DRAFT_ACTIONS and gate.allow_agent
    if candidate is None:
        target = LABEL_STATUS.get(label) or Status.INTERESTED
        source = "email:networking" if label == "networking_reply" else f"email:{label}"
        domain = proposed_domain(message, triage.company)
        if (warn := lookalike_warning(tracker, triage.company, domain)) is not None:
            gates.append(warn)
            domain = None
        ops = [
            Op(
                "create",
                company=triage.company,
                role=triage.role or "(unspecified role)",
                status=target.value if target != Status.REJECTED else Status.APPLIED.value,
                company_domain=domain,
                source=source,
                summary=summary,
            ),
            Op("event", None, event_type=f"email:{label}", summary=summary),
        ]
        if target == Status.REJECTED:
            ops.append(Op("transition", None, status=Status.REJECTED.value, summary=summary))
        if na := _next_action_op(None, triage, action, message.date, follow_up_days):
            ops.append(na)
        # Auto-create (no existing application to match): a confirmation from a
        # Gmail-verified employer or known-ATS sender, or outreach from a verified person
        # at an employer domain. Never from list/notification/freemail/unknown/self mail.
        # The new application records NO domain (that is a separate suggestion needing
        # --confirm-domain) and drafts wait until the user confirms it.
        verified = message.sender_auth == "verified"
        may_create = verified and (
            (label == "application_received" and match.sender_class in AUTO_CREATE_CLASSES)
            or (label == "recruiter_outreach" and match.sender_class == "employer")
        )
        if may_create and not gates and triage.company:
            ops[0].company_domain = None
            ops.insert(
                1,
                Op(
                    "event",
                    None,
                    event_type=AUTO_CREATED_EVENT,
                    summary=f"auto-created from a verified {match.sender_class} "
                    "sender; confirm with jobpilot apps --confirm",
                ),
            )
            return Decision(
                "applied", f"new application from a verified {match.sender_class} sender "
                "(needs your confirmation)", None, ops, None,
                "waiting_confirmation" if wants_draft else "none", domain_suggestion=domain,
            )  # fmt: skip
        reason = "; ".join([sender_gate or "new application", *gates])
        if gate.reason:
            reason += f"; action: {gate.reason}"
        if not triage.company:
            reason += "; company unknown (accept with --company)"
        return Decision(
            "suggested", reason, None, ops, "create",
            "waiting_confirmation" if wants_draft and not injection else "none",
        )  # fmt: skip

    stale = newer_status_change(tracker, candidate.id, message.date)
    ops, special = _status_ops(candidate, label, summary, stale=stale)
    if na := _next_action_op(candidate.id, triage, action, message.date, follow_up_days):
        if not stale:  # an older email does not reset a newer next action either
            ops.append(na)
    note = "; ".join(x for x in (
        "a newer email already set the status" if special == "stale" else None,
        f"action: {gate.reason}" if gate.reason else None,
    ) if x)  # fmt: skip
    if special == "stale":
        special = None
    # An application without a recorded domain (e.g. auto-created from ATS mail) never
    # learns one by itself, so its recruiter's verified mail would stay a suggestion
    # forever. Propose the sender's domain (user-confirmed, like any domain) and remember
    # whether this email would have auto-applied with it.
    domain_suggestion = unlock = None
    if (
        assigned is None
        and not assigns
        and candidate.company_domain is None
        and message.sender_auth == "verified"
        and (dom := proposed_domain(message, candidate.company))
        and lookalike_warning(tracker, candidate.company, dom) is None
    ):
        domain_suggestion = dom
        unlock = dom if not gates and special != "reopen" else None
    if sender_gate:
        gates.insert(0, sender_gate)
    if special == "reopen":
        gates.append("reopening a closed application needs your confirmation")
    if not gates:
        return Decision(
            "applied", "; ".join(["verified sender, verified evidence", *([note] if note
                                                                        else [])]),
            candidate.id, ops, None, "pending" if wants_draft else "none",
        )  # fmt: skip
    kind = special or ("transition" if any(o.kind == "transition" for o in ops) else "event")
    return Decision(
        "suggested", "; ".join([*gates, *([note] if note else [])]), candidate.id, ops, kind,
        "waiting_confirmation" if wants_draft and not injection else "none",
        domain_suggestion=domain_suggestion, unlock_domain=unlock,
    )  # fmt: skip


def apply_ops(
    tracker: Tracker,
    ops: list[Op],
    *,
    message_id: str | None,
    thread_id: str | None,
    triage_id: int | None,
    at: datetime,
    now: datetime,
) -> int | None:
    """Apply ops in ONE transaction; returns the application id. Re-applying the same
    ops for the same message is a no-op (same-status transitions do nothing, events are
    unique per application/message/type)."""
    link = {"triage_id": triage_id, "thread_id": thread_id}
    app_id: int | None = None
    with db.transaction(tracker.conn):
        for op in ops:
            target = op.application_id or app_id
            if op.kind == "create":
                if not op.company:
                    raise JobPilotError("this suggestion has no company; pass --company")
                existing = tracker.find_application(op.company, op.role)
                if existing is not None:
                    app_id = existing.id
                    if op.company_domain and not existing.company_domain:
                        # only seed (your own SENT mail) or a --confirm-domain accept
                        # carry a domain on a create op
                        tracker.upsert_application(
                            existing.company,
                            existing.role,
                            now=now,
                            company_domain=op.company_domain,
                        )
                    if (
                        op.status
                        and existing.status != op.status
                        and can_transition(existing.status, op.status)
                    ):
                        tracker.transition(
                            existing.id,
                            op.status,
                            at=at,
                            message_id=message_id,
                            summary=op.summary,
                            **link,
                        )
                    continue  # fmt: skip
                app = tracker.upsert_application(
                    op.company, op.role, status=op.status, now=now,
                    company_domain=op.company_domain, source=op.source,
                    applied_at=at if op.status != "interested" else None,
                )  # fmt: skip
                app_id = app.id
                tracker.record_event(
                    app.id,
                    f"status:{app.status}",
                    occurred_at=at,
                    message_id=message_id,
                    summary=op.summary,
                    **link,
                )
            elif op.kind == "transition":
                tracker.transition(target, op.status, at=at, message_id=message_id,
                                   summary=op.summary, **link)  # fmt: skip
                app_id = target
            elif op.kind == "reopen":
                app = tracker.get(target)
                if app.status in TERMINAL:
                    tracker.reopen(target, op.reason or "confirmed by user", to_status=op.status,
                                   at=at)  # fmt: skip
                tracker.record_event(
                    target,
                    f"status:{op.status}",
                    occurred_at=at,
                    message_id=message_id,
                    summary=op.summary,
                    **link,
                )
                app_id = target
            elif op.kind == "event":
                tracker.record_event(
                    target,
                    op.event_type,
                    occurred_at=at,
                    message_id=message_id,
                    summary=op.summary,
                    **link,
                )
                app_id = target
            elif op.kind == "set_domain":
                app = tracker.get(target)
                tracker.upsert_application(app.company, app.role, now=now,
                                           company_domain=op.company_domain)  # fmt: skip
                tracker.record_event(target, f"domain:{op.company_domain}", occurred_at=now,
                                     summary="company domain confirmed by user")  # fmt: skip
                app_id = target
            elif op.kind == "next_action":
                app = tracker.get(target)
                due = datetime.fromisoformat(op.next_action_due) if op.next_action_due else None
                tracker.upsert_application(
                    app.company, app.role, now=now, next_action=op.next_action, next_action_due=due
                )
                app_id = target
            else:  # pragma: no cover - ops are built in this module
                raise ValueError(f"unknown op {op.kind}")
    return app_id


def ops_from_json(raw: list[dict]) -> list[Op]:
    return [Op(**d) for d in raw]
