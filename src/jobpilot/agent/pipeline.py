"""``jobpilot run``: sync -> drain queue (pre-filter, triage, rules) -> actions -> digest.

Per message (inside ``Tracker.process_once``, so at-least-once safe):

1. a stored triage with a decision means the message was fully handled: do nothing;
2. fetch, classify the sender (Phase 1), pre-filter (free) or triage (one LLM call,
   stored before anything else so a retry never pays twice);
3. the rules engine decides; its writes (events, status, suggestion, decision) commit in
   ONE transaction and are keyed by message, so a repeat cannot double-apply.

A per-message LLM error is counted by the queue (dead letter after 5). An unusable LLM
(bad key, unknown model) or three LLM failures in a row stop the drain without counting.
``dry_run`` writes nothing to the tracker, queue, suggestions or Gmail; LLM traces are
still recorded (tagged with the run) so the run can be inspected and costed.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from jobpilot.agent.actions import (
    DEFERRED_BUDGET,
    WENT_QUIET,
    AgentContext,
    AgentResult,
    follow_up_candidates,
    resume_state,
    run_agent,
)
from jobpilot.agent.prompts import AGENT_SYSTEM, TRIAGE_SYSTEM
from jobpilot.agent.rules import (
    AUTO_CREATED_EVENT,
    CONFIRMED_EVENT,
    Decision,
    Op,
    apply_ops,
    decide,
    gate_action,
    ops_from_json,
)
from jobpilot.agent.runmail import RunMail
from jobpilot.agent.store import MAX_TASK_ATTEMPTS, AgentTask, Store, new_run_id, now_s
from jobpilot.agent.triage import (
    TriageOutcome,
    bounce_recipient,
    is_bounce,
    looks_like_injection,
    prefilter,
    triage_message,
)
from jobpilot.errors import (
    AuthExpiredError,
    JobPilotError,
    LLMError,
    LLMUnavailableError,
    ProviderError,
)
from jobpilot.llm import LLMClient
from jobpilot.profile import Profile
from jobpilot.sync import HISTORY_KEY, process_pending, sync_mailbox
from jobpilot.tracker import db
from jobpilot.tracker.repo import Application, Claim, Tracker

log = logging.getLogger(__name__)
BREAKER_THRESHOLD = 3  # consecutive LLM failures that stop the drain
MAX_ACTIONS_PER_RUN = 20


@dataclass
class RunContext:
    cfg: object
    tracker: Tracker
    store: Store
    mail: object
    calendar: object
    llm: LLMClient
    run_id: str
    now: datetime
    dry_run: bool = False
    llm_failures_in_a_row: int = 0
    stats: Counter = field(default_factory=Counter)
    dry_decisions: list[tuple[str, object, Decision]] = field(default_factory=list)
    dry_tasks: list[tuple[AgentTask, Application]] = field(default_factory=list)
    # dry run: (application_id, message date, label) for emails linked only in memory
    dry_links: list[tuple[int, datetime, str | None]] = field(default_factory=list)
    task_why: dict[str, str] = field(default_factory=dict)  # task_key -> reason
    went_quiet: list = field(default_factory=list)  # (application, reason)
    agent_results: list[tuple[AgentTask, AgentResult]] = field(default_factory=list)
    follow_ups_skipped: list[tuple[int, str]] = field(default_factory=list)
    would_run: list = field(default_factory=list)  # dry run: agent tasks not started
    errors: list[str] = field(default_factory=list)
    # Phase 3 hook: the system prompts to use (evals A/B prompt versions; default = prod)
    triage_system: str = TRIAGE_SYSTEM
    agent_system: str = AGENT_SYSTEM
    profile: Profile = field(default_factory=Profile)  # the user's facts for drafting
    # triage read ahead for this drain (message id -> (outcome or error, thread)); the
    # results are still applied one by one, in date order, by handle_message
    pretriaged: dict = field(default_factory=dict)


def _is_reply(m) -> bool:
    return bool(m.in_reply_to or m.references or m.subject.lower().startswith(("re:", "aw:")))


def handle_message(rc: RunContext, message_id: str, claim: Claim | None = None) -> str:
    store, tracker, cfg = rc.store, rc.tracker, rc.cfg
    existing = None if rc.dry_run else store.get_triage(message_id)
    if existing is not None and existing.decision is not None:
        if claim is not None:
            claim.label, claim.application_id = existing.label, existing.application_id
        rc.stats["already_handled"] += 1
        return "already_handled"

    msg = rc.mail.get_message(message_id)
    match = tracker.match_message(msg, self_addresses=cfg.self_addresses)
    base = {
        "thread_id": msg.thread_id, "run_id": rc.run_id, "sender_class": match.sender_class,
        "sender_auth": msg.sender_auth, "message_date": now_s(msg.date),
    }  # fmt: skip
    bounce = is_bounce(msg)
    if bounce and existing is None and (rcpt := bounce_recipient(msg, cfg.self_addresses)):
        # Deterministic: no LLM needed to read who a bounce is about.
        out = TriageOutcome(
            "verified",
            label="delivery_failure",
            confidence=1.0,
            contact_email=rcpt,
            summary=f"Your email to {rcpt} could not be delivered.",
        )
        rc.stats["bounces"] += 1
        triage = (
            out if rc.dry_run else store.save_triage(message_id, "inbox", {**base, **out.as_row()})
        )
        return _decide_and_apply(rc, msg, match, triage, claim, None)
    reason = None if bounce else prefilter(msg, match.sender_class)
    if reason is not None:
        rc.stats["prefiltered"] += 1
        if not rc.dry_run:
            rec = store.save_triage(message_id, "inbox", {**base, "status": "skipped",
                                                          "skip_reason": reason})  # fmt: skip
            store.set_decision(rec.id, "skipped", reason, application_id=None,
                               action_state="none")  # fmt: skip
        else:
            rc.dry_decisions.append((message_id, None, Decision("skipped", reason)))
        if claim is not None:
            claim.label = "skipped"
        return "skipped"

    thread = None
    if existing is not None:
        triage = existing  # triaged by an earlier attempt that did not finish applying
    else:
        if rc.llm_failures_in_a_row >= BREAKER_THRESHOLD:
            raise LLMUnavailableError(
                f"{rc.llm_failures_in_a_row} LLM failures in a row; stopping this run"
            )
        thread = rc.mail.get_thread(msg.thread_id) if _is_reply(msg) else None
        try:
            if message_id in rc.pretriaged:  # read ahead in parallel; applied here, in order
                out, _ = rc.pretriaged.pop(message_id)
                if isinstance(out, BaseException):
                    raise out
            else:
                out = _triage(rc, msg, thread)
        except LLMUnavailableError:
            raise
        except LLMError:
            rc.llm_failures_in_a_row += 1
            rc.stats["llm_errors"] += 1
            raise
        rc.llm_failures_in_a_row = 0
        rc.stats["triaged"] += 1
        rc.stats[f"triage_{out.status}"] += 1
        if out.problems:
            log.info("triage %s: %s", message_id, "; ".join(out.problems))
        triage = (
            out if rc.dry_run else store.save_triage(message_id, "inbox", {**base, **out.as_row()})
        )

    return _decide_and_apply(rc, msg, match, triage, claim, thread)


def _decide_and_apply(rc: RunContext, msg, match, triage, claim, thread) -> str:
    store, tracker, cfg = rc.store, rc.tracker, rc.cfg
    gate = None
    if (triage.action_needed or "none") != "none" and triage.label != "delivery_failure":
        if thread is None or all(m.id != msg.id for m in thread.messages):
            thread = rc.mail.get_thread(msg.thread_id)  # did the user already reply?
        gate = gate_action(triage, msg, thread, now=rc.now,
                           max_age_days=cfg.action_max_age_days,
                           self_addresses=cfg.self_addresses)  # fmt: skip
        if gate.reason:
            rc.stats[f"action_gated_{gate.reason.split(':')[0].replace(' ', '_')}"] += 1
    decision = decide(
        triage, msg, match, tracker,
        threshold=cfg.auto_apply_confidence, follow_up_days=cfg.follow_up_after_days,
        now=rc.now, injection=looks_like_injection(msg), gate=gate,
    )  # fmt: skip
    rc.stats[f"decision_{decision.decision}"] += 1
    if rc.dry_run:
        rc.dry_decisions.append((msg.id, triage, decision))
        if decision.decision == "applied" and decision.action_state == "pending":
            task = AgentTask(0, f"dry:{msg.id}", triage.action_needed, None,
                             decision.application_id, msg.thread_id, msg.id, "pending", 0,
                             None, None, rc.run_id, None, now_s(rc.now))  # fmt: skip
            rc.dry_tasks.append((task, tracker.get(decision.application_id)))
            rc.task_why[task.task_key] = _reply_why(
                triage.label, msg.date, triage.action_needed, rc.cfg
            )
        if decision.application_id and decision.decision in ("applied", "suggested"):
            rc.dry_links.append((decision.application_id, msg.date, triage.label))
        return decision.decision

    app_id = decision.application_id
    with db.transaction(tracker.conn):
        if decision.decision == "applied":
            app_id = apply_ops(tracker, decision.ops, message_id=msg.id, thread_id=msg.thread_id,
                               triage_id=triage.id, at=msg.date, now=rc.now)  # fmt: skip
        elif decision.decision == "suggested":
            store.add_suggestion(
                triage_id=triage.id, message_id=msg.id, application_id=decision.application_id,
                kind=decision.suggestion_kind, proposed=decision.proposed(triage),
                reason=decision.reason, run_id=rc.run_id, at=rc.now,
                thread_id=msg.thread_id, occurred_at=msg.date,
            )  # fmt: skip
        dom = decision.domain_suggestion
        if (
            dom
            and app_id
            and decision.decision in ("applied", "suggested")
            and not store.domain_suggested(app_id, dom)
        ):
            store.add_suggestion(
                triage_id=triage.id, message_id=msg.id, application_id=app_id, kind="domain",
                proposed={"label": triage.label, "company": triage.company,
                          "role": triage.role,
                          "ops": [asdict(Op("set_domain", app_id, company_domain=dom))]},
                reason=f"record {dom} as the company's domain: its verified mail would then "
                       "update this application automatically",
                run_id=rc.run_id, at=rc.now,
            )  # fmt: skip
        store.set_decision(triage.id, decision.decision, decision.reason, application_id=app_id,
                           action_state=decision.action_state)  # fmt: skip
    if claim is not None:
        claim.label, claim.application_id = triage.label, app_id
    return decision.decision


# -- actions ------------------------------------------------------------------------------


def _collect_tasks(rc: RunContext) -> list[tuple[AgentTask, Application]]:
    tasks: list[tuple[AgentTask, Application]] = list(rc.dry_tasks)
    if not rc.dry_run:
        for rec in rc.store.pending_actions():
            if rec.action_needed not in ("reply_schedule", "reply_general") or not rec.thread_id:
                rc.store.set_action_state(rec.id, "skipped")
                continue
            task = rc.store.ensure_task(
                f"triage:{rec.id}", kind=rec.action_needed, application_id=rec.application_id,
                thread_id=rec.thread_id, message_id=rec.message_id, triage_id=rec.id, at=rc.now,
            )  # fmt: skip
            tasks.append((task, rc.tracker.get(rec.application_id)))
            when = datetime.fromisoformat(rec.message_date) if rec.message_date else rc.now
            rc.task_why[task.task_key] = _reply_why(rec.label, when, rec.action_needed, rc.cfg)
    try:
        candidates, skipped = follow_up_candidates(
            rc.tracker, rc.mail, rc.cfg, rc.now, calendar=rc.calendar, extra_links=rc.dry_links
        )
    except ProviderError as e:
        rc.errors.append(f"follow-up scan failed: {e}")
        candidates, skipped = [], []
    rc.follow_ups_skipped = skipped
    for app_id, why in skipped:
        if why.startswith(WENT_QUIET):
            _ghost(rc, app_id, why.removeprefix(WENT_QUIET).strip())
    rc.stats["follow_ups_deferred"] += sum(1 for _, why in skipped if why == DEFERRED_BUDGET)
    if not rc.stats["follow_ups_deferred"]:
        del rc.stats["follow_ups_deferred"]
    if not rc.dry_run:  # answered questions: continue those tasks (any kind)
        have = {t.task_key for t, _ in tasks}
        for task in rc.store.resumable_tasks():
            if task.task_key not in have and task.application_id:
                tasks.append((task, rc.tracker.get(task.application_id)))
                rc.task_why[task.task_key] = "you answered JobPilot's question"
                have.add(task.task_key)
    for c in candidates:
        key = f"follow_up:{c.application.id}:{c.last.id}"
        if any(t.task_key == key for t, _ in tasks):
            continue
        if rc.dry_run:
            task = AgentTask(0, key, "follow_up", None, c.application.id, c.thread.id,
                             c.last.id, "pending", 0, None, None, rc.run_id, None,
                             now_s(rc.now))  # fmt: skip
        else:
            task = rc.store.ensure_task(
                key,
                kind="follow_up",
                application_id=c.application.id,
                thread_id=c.thread.id,
                message_id=c.last.id,
                at=rc.now,
            )
        tasks.append((task, c.application))
        rc.task_why[key] = c.why
    return tasks


def _ghost(rc: RunContext, app_id: int, reason: str) -> None:
    """Deterministic, on our own data, and reversible (a reply revives it): mark the
    application ghosted, with an event logging why. Dry run: only list it."""
    app = rc.tracker.get(app_id)
    rc.went_quiet.append((app, reason))
    rc.stats["went_quiet"] += 1
    if rc.dry_run or app.status == "ghosted":
        return
    rc.tracker.transition(app_id, "ghosted", at=rc.now, summary=reason)


def _reply_why(label, at: datetime, action, cfg) -> str:
    return f"{label} email on {at.astimezone(cfg.tz):%Y-%m-%d} needs a reply ({action})"


TERMINAL_TASK_STATES = {"done", "refused", "step_limit", "max_tokens", "no_finish"}


@dataclass(frozen=True)
class WouldRun:
    """An agent task a real run would start (dry run: listed, the agent is not called)."""

    kind: str
    application: Application
    thread_id: str | None
    subject: str
    why: str = ""


def run_actions(rc: RunContext) -> None:
    if not getattr(rc.cfg, "agent_drafting_enabled", True):  # hosted friends: off (change 11)
        rc.stats["drafting_off"] += 1
        return
    from jobpilot.assistant.jobs import owned_thread_ids

    owned = owned_thread_ids(rc.tracker.conn, rc.now)  # one owner per thread: a job's, not ours
    for task, app in _collect_tasks(rc)[:MAX_ACTIONS_PER_RUN]:
        if task.thread_id in owned:  # not marked done: if the job is cancelled, it drafts
            rc.stats["skipped_job_thread"] += 1
            continue
        if rc.dry_run:
            try:
                subject = rc.mail.get_thread(task.thread_id).subject if task.thread_id else ""
            except ProviderError:
                subject = "?"
            rc.would_run.append(
                WouldRun(
                    task.kind, app, task.thread_id, subject, rc.task_why.get(task.task_key, "")
                )
            )
            rc.stats[f"would_run_{task.kind}"] += 1
            continue
        if not rc.store.claim_task(task.task_key, rc.run_id, rc.now):
            continue
        try:
            thread = rc.mail.get_thread(task.thread_id)
            trigger = rc.mail.get_message(task.message_id) if task.message_id else thread.latest
            resume, answers, stale = resume_state(rc.store, task, thread,
                                                  self_addresses=rc.cfg.self_addresses)  # fmt: skip
            ctx = AgentContext(
                task=task, application=app, thread=thread, trigger=trigger, cfg=rc.cfg,
                tracker=rc.tracker, store=rc.store, mail=rc.mail, calendar=rc.calendar,
                run_id=rc.run_id, now=rc.now, dry_run=rc.dry_run, profile=rc.profile,
                answers=answers, resume=resume,
            )  # fmt: skip
            if stale:
                result = AgentResult("done", f"no draft: {stale}")
            else:
                result = run_agent(rc.llm, ctx, system_prompt=rc.agent_system)
        except LLMUnavailableError as e:
            if not rc.dry_run:  # not the task's fault: it keeps all its attempts
                rc.store.release_task(task.task_key, f"LLM unavailable: {e}")
            rc.errors.append(f"actions stopped: {e}")
            break
        except (JobPilotError, KeyError) as e:
            result = AgentResult("failed", f"{type(e).__name__}: {e}")
        rc.agent_results.append((task, result))
        rc.stats[f"agent_{result.state}"] += 1
        if rc.dry_run:
            continue
        if result.state == "waiting_user":  # parked until the user answers
            rc.store.park_task(task.task_key, result.outcome, at=rc.now)
            rc.stats["questions_asked"] += 1
            continue
        rc.store.finish_task(task.task_key, result.state, result.outcome, result.draft_id)
        if task.triage_id and result.state in TERMINAL_TASK_STATES:
            rc.store.set_action_state(task.triage_id, "done")
        elif task.triage_id and rc.store.get_task(task.task_key).attempts >= MAX_TASK_ATTEMPTS:
            rc.store.set_action_state(task.triage_id, "failed")  # abandoned: digest shows it


# -- suggestions --------------------------------------------------------------------------


def accept_suggestion(
    tracker: Tracker,
    store: Store,
    suggestion_id: int,
    *,
    now: datetime,
    company: str | None = None,
    role: str | None = None,
    confirm_domain: str | None = None,
    no_domain: bool = False,
) -> int | None:
    """Apply a pending suggestion exactly as proposed (with optional company/role for a
    new application). Returns the application id.

    A suggestion that records a company_domain grants that domain auto-apply power (its
    verified mail will update the application), so it is applied only when the caller
    repeats the exact domain (``confirm_domain``) or drops it (``no_domain``)."""
    s = store.get_suggestion(suggestion_id)
    if s is None or s.status != "pending":
        raise JobPilotError(f"no pending suggestion {suggestion_id}")
    ops = ops_from_json(s.proposed.get("ops", []))
    for op in ops:
        if op.kind == "create":
            op.company = company or op.company
            op.role = role or op.role
        if op.kind in ("create", "set_domain"):
            if op.kind == "set_domain" and no_domain:
                raise JobPilotError("this suggestion only records a domain; use --reject")
            if op.company_domain and no_domain:
                op.company_domain = None
            elif op.company_domain and (confirm_domain or "").strip().lower() != op.company_domain:
                raise DomainConfirmationRequired(op.company_domain)
    triage = store.triage_by_id(s.triage_id) if s.triage_id else None
    at = datetime.fromisoformat(triage.message_date) if triage and triage.message_date else now
    with db.transaction(tracker.conn):
        app_id = apply_ops(tracker, ops, message_id=s.message_id,
                           thread_id=triage.thread_id if triage else None,
                           triage_id=s.triage_id, at=at, now=now)  # fmt: skip
        if not store.decide_suggestion(suggestion_id, "accepted", at=now):
            raise JobPilotError(f"suggestion {suggestion_id} was decided meanwhile")
        # emails merged into this suggestion (same company/role) become events too
        event_type = next((o.event_type for o in ops if o.kind == "event"), "email:merged")
        for extra in s.proposed.get("also", []) if app_id else []:
            tracker.record_event(
                app_id, event_type, occurred_at=datetime.fromisoformat(extra["at"]),
                message_id=extra.get("message_id"), summary="same application, another email",
                triage_id=extra.get("triage_id"), thread_id=extra.get("thread_id"),
            )  # fmt: skip
            if extra.get("triage_id"):
                store.set_action_state(extra["triage_id"], "none", application_id=app_id)
        if triage is not None:
            state = "pending" if triage.action_state == "waiting_confirmation" else None
            store.set_action_state(triage.id, state or triage.action_state, application_id=app_id)
        recorded = [o.company_domain for o in ops if o.kind in ("set_domain", "create")]
        domain = next((d for d in recorded if d), None)
        if domain and app_id:
            unlock_after_domain(tracker, store, app_id, domain, now=now)
    return app_id


@dataclass
class BulkAccept:
    """What ``accept_all_for_application`` did: the ids it accepted (in order), and
    where it stopped (a suggestion that needs ``--confirm-domain``, or another error)."""

    application_id: int
    accepted: list[int] = field(default_factory=list)
    also_applied: list[int] = field(default_factory=list)  # released by a confirmed domain
    stopped_at: int | None = None
    needs_domain: str | None = None
    error: str | None = None
    remaining: int = 0


def pending_for_application(store: Store, application_id: int) -> list:
    """Pending suggestions for one application, oldest email first."""

    def when(s) -> tuple[str, int]:
        t = store.triage_by_id(s.triage_id) if s.triage_id else None
        return ((t.message_date if t and t.message_date else None) or s.created_at, s.id)

    return sorted(
        (s for s in store.suggestions("pending") if s.application_id == application_id), key=when
    )


def accept_all_for_application(
    tracker: Tracker,
    store: Store,
    application_id: int,
    *,
    now: datetime,
    confirm_domain: str | None = None,
) -> BulkAccept:
    """Accept every pending suggestion for one application in chronological order, each
    through :func:`accept_suggestion` (so every gate still applies). Stops at the first
    one that records a domain other than ``confirm_domain`` (or fails otherwise)."""
    tracker.get(application_id)  # KeyError for an unknown application
    out = BulkAccept(application_id)
    queue = pending_for_application(store, application_id)
    for s in queue:
        current = store.get_suggestion(s.id)
        if current is None or current.status != "pending":
            if current is not None and current.status == "accepted":
                out.also_applied.append(s.id)
            continue
        try:
            accept_suggestion(tracker, store, s.id, now=now, confirm_domain=confirm_domain)
        except DomainConfirmationRequired as e:
            out.stopped_at, out.needs_domain, out.error = s.id, e.domain, str(e)
            break
        except JobPilotError as e:
            out.stopped_at, out.error = s.id, str(e)
            break
        out.accepted.append(s.id)
    out.remaining = len(pending_for_application(store, application_id))
    return out


def unlock_after_domain(tracker: Tracker, store: Store, app_id: int, domain: str, *,
                        now: datetime) -> list[int]:  # fmt: skip
    """The user confirmed ``domain`` for an application: pending suggestions on it that
    were held back ONLY because the domain was not recorded yet (a Gmail-verified sender
    at exactly this domain, every other gate passed) are applied now, as they would have
    been had the domain been known when the email arrived. Returns their ids."""
    if tracker.get(app_id).company_domain != domain:
        return []
    done = []
    for s in store.suggestions("pending"):
        if s.application_id == app_id and s.proposed.get("unlock_domain") == domain:
            if s.kind in ("create", "domain", "reopen"):
                continue  # never: those always need their own explicit accept
            accept_suggestion(tracker, store, s.id, now=now)
            done.append(s.id)
    return done


class DomainConfirmationRequired(JobPilotError):
    def __init__(self, domain: str) -> None:
        super().__init__(
            f"accepting this records {domain} as the company's domain, so verified mail from "
            f"{domain} will update it automatically. Check the spelling, then re-run with "
            f"--confirm-domain {domain} (or --no-domain to skip recording it)"
        )
        self.domain = domain


def proposed_domain_of(proposed: dict) -> str | None:
    return next((o.get("company_domain") for o in proposed.get("ops", [])
                 if o.get("kind") in ("create", "set_domain") and o.get("company_domain")),
                None)  # fmt: skip


def unconfirmed_applications(tracker: Tracker) -> list[Application]:
    """Auto-created applications the user has not confirmed yet."""
    rows = tracker.conn.execute(
        """SELECT DISTINCT application_id FROM application_events e WHERE event_type = ?
           AND NOT EXISTS (SELECT 1 FROM application_events c
                           WHERE c.application_id = e.application_id AND c.event_type = ?)
           ORDER BY application_id""",
        (AUTO_CREATED_EVENT, CONFIRMED_EVENT),
    ).fetchall()
    return [tracker.get(r[0]) for r in rows]


def confirm_application(tracker: Tracker, store: Store, application_id: int, *,
                        now: datetime) -> int:  # fmt: skip
    """Confirm an auto-created application; its waiting replies may now be drafted.
    Returns how many triage items were released to the agent."""
    if application_id not in {a.id for a in unconfirmed_applications(tracker)}:
        raise JobPilotError(f"application {application_id} is not waiting for confirmation")
    with db.transaction(tracker.conn):
        tracker.record_event(application_id, CONFIRMED_EVENT, occurred_at=now,
                             summary="confirmed by user")  # fmt: skip
        cur = tracker.conn.execute(
            """UPDATE triage_results SET action_state = 'pending'
               WHERE application_id = ? AND action_state = 'waiting_confirmation'""",
            (application_id,),
        )
    return cur.rowcount


def reject_suggestion(store: Store, suggestion_id: int, *, now: datetime) -> None:
    s = store.get_suggestion(suggestion_id)
    if s is None or not store.decide_suggestion(suggestion_id, "rejected", at=now):
        raise JobPilotError(f"no pending suggestion {suggestion_id}")
    if s.triage_id and s.kind != "domain":  # declining a domain keeps the application
        t = store.triage_by_id(s.triage_id)
        if t.action_state == "waiting_confirmation":
            store.set_action_state(t.id, "skipped")


# -- the run ------------------------------------------------------------------------------


@dataclass
class RunReport:
    run_id: str
    dry_run: bool
    stats: dict
    cost_usd: float
    errors: list[str]
    drain: object | None = None
    rc: RunContext | None = None
    gmail_usage: str = ""


TRIAGE_CONCURRENCY = 4  # hosted default (review change 7): calls in parallel, writes in order


def newest_batch(ids: list[str], limit: int | None) -> list[str]:
    """The newest ``limit`` queued ids (review change 7: the first brief reads the newest
    mail first). The queue is ordered (added_at, message_id) and Gmail ids grow with
    time, so its tail is the newest mail; nothing is fetched to choose. The rest stays
    queued for later runs."""
    return list(ids) if not limit or len(ids) <= limit else list(ids[-limit:])


class _BufferedTracer:
    """Trace rows from worker threads, written later by the run's own thread (its SQLite
    connection belongs to that thread)."""

    def __init__(self) -> None:
        import threading

        self._local = threading.local()

    def start(self) -> None:
        self._local.rows = []

    def take(self) -> list[dict]:
        rows, self._local.rows = getattr(self._local, "rows", []), []
        return rows

    def record_llm_call(self, **row) -> None:
        self._local.rows.append(row)


def _triage(rc: RunContext, msg, thread):
    """The triage step: the API call (default), or the opt-in local model."""
    if getattr(rc.cfg, "triage_backend", "api") == "local":
        from jobpilot.agent.local_triage import local_triage

        return local_triage(msg, thread, now=rc.now, tz=rc.cfg.tz)
    return triage_message(rc.llm, msg, thread, now=rc.now, tz=rc.cfg.tz,
                          system_prompt=rc.triage_system)  # fmt: skip


def pretriage(rc: RunContext, ids: list[str]) -> None:
    """Read ahead: triage the batch's messages that need the model, ``triage_concurrency``
    at a time (config; hosted default TRIAGE_CONCURRENCY). Mail is fetched first, on this
    thread (the quota limiter and RunMail stay single-threaded). Each model call still
    passes the LLM client's own gates (the hosted budget gate and its global slot), run
    in the tenant's context. Nothing is written here: handle_message applies each result
    in date order, exactly as before."""
    import contextvars
    from concurrent.futures import ThreadPoolExecutor

    todo = []
    for mid in ids:
        if not rc.dry_run and rc.store.get_triage(mid) is not None:
            continue
        try:
            msg = rc.mail.get_message(mid)
        except ProviderError:
            continue  # handle_message reports it
        match = rc.tracker.match_message(msg, self_addresses=rc.cfg.self_addresses)
        if is_bounce(msg) or prefilter(msg, match.sender_class) is not None:
            continue
        try:
            thread = rc.mail.get_thread(msg.thread_id) if _is_reply(msg) else None
        except ProviderError:
            continue
        todo.append((mid, msg, thread))
    workers = int(getattr(rc.cfg, "triage_concurrency", 1) or 1)
    if getattr(rc.cfg, "triage_backend", "api") == "local":
        return  # one local model, one call at a time
    if len(todo) < 2 or workers < 2:
        return  # nothing to overlap: handle_message triages as before
    real, buf = rc.llm.tracer, _BufferedTracer()

    def one(msg, thread):
        buf.start()
        try:
            out = _triage(rc, msg, thread)
        except Exception as e:  # noqa: BLE001 - re-raised by handle_message, in order
            out = e
        return out, buf.take()

    rc.llm.tracer = buf if real is not None else None
    try:
        with ThreadPoolExecutor(max_workers=min(workers, TRIAGE_CONCURRENCY * 2)) as pool:
            futures = [(mid, thread, pool.submit(contextvars.copy_context().run, one, msg, thread))
                       for mid, msg, thread in todo]  # fmt: skip
            results = [(mid, thread, f.result()) for mid, thread, f in futures]
    finally:
        rc.llm.tracer = real
    for mid, thread, (out, rows) in results:  # trace rows written here, in batch order
        call_id = None
        for row in rows:
            call_id = real.record_llm_call(**row) if real is not None else None
        if call_id is not None and not isinstance(out, BaseException):
            out.llm_call_id = call_id
        rc.pretriaged[mid] = (out, thread)


def oldest_first(mail, ids: list[str]) -> list[str]:
    """Order by each message's own date (Gmail internalDate), so replayed old mail moves
    statuses forward in the order it happened. Unreadable ids keep their place at the end
    (processing them reports the real error). Fetches are cached for the triage step."""
    keyed = []
    for i, mid in enumerate(ids):
        try:
            when = mail.get_message(mid).date
        except ProviderError:
            when = None
        keyed.append((when is None, when or datetime.max.replace(tzinfo=UTC), i, mid))
    return [k[-1] for k in sorted(keyed)]


def _drain_order(rc: RunContext, ids: list[str], limit: int | None) -> list[str]:
    """This run's batch: the newest ``limit`` queued, applied oldest first (statuses move
    forward in the order things happened), with their triage read ahead in parallel."""
    batch = oldest_first(rc.mail, newest_batch(ids, limit))
    try:
        pretriage(rc, batch)
    except Exception:  # noqa: BLE001 - read-ahead is an optimization; the drain still runs
        log.exception("triage read-ahead failed; triaging one by one")
        rc.pretriaged.clear()
    return batch


def _dry_run_ids(rc: RunContext, since_days: int, limit: int | None) -> list[str]:
    ids = rc.tracker.pending_message_ids()
    sync = getattr(rc.mail, "sync", None)
    if sync is not None:  # read-only preview of what a real sync would queue
        try:
            result = sync(rc.tracker.get_state(HISTORY_KEY), full_sync_days=since_days,
                          max_full_results=rc.cfg.full_sync_max_messages)  # fmt: skip
            ids += [i for i in result.added if not rc.tracker.is_processed(i)]
        except ProviderError as e:
            rc.errors.append(f"sync preview failed: {e}")
    seen = list(dict.fromkeys(ids))
    return oldest_first(rc.mail, seen[:limit] if limit else seen)


def run(
    cfg,
    tracker: Tracker,
    mail,
    calendar,
    llm: LLMClient,
    *,
    now: datetime,
    dry_run: bool = False,
    limit: int | None = None,
    since_days: int = 30,
    run_id: str | None = None,
    triage_system: str = TRIAGE_SYSTEM,  # Phase 3 hook: prompt versions for evals
    agent_system: str = AGENT_SYSTEM,
    profile: Profile | None = None,  # the user's profile.toml (None: nothing known)
) -> RunReport:
    store = Store(tracker.conn)
    run_id = run_id or new_run_id(now)
    llm.tracer, llm.run_id = store, run_id
    store.start_run(run_id, "run", dry_run=dry_run, at=now)
    sync_provider, mail = mail, RunMail.wrap(mail)  # per-run read cache + Gmail accounting
    rc = RunContext(cfg, tracker, store, mail, calendar, llm, run_id, now, dry_run,
                    triage_system=triage_system, agent_system=agent_system,
                    profile=profile or Profile())  # fmt: skip
    drain = None
    status = "ok"
    try:
        if dry_run:
            for mid in _dry_run_ids(rc, since_days, limit):
                try:
                    handle_message(rc, mid)
                except LLMUnavailableError as e:
                    rc.errors.append(str(e))
                    break
                except (JobPilotError, ValueError) as e:
                    rc.errors.append(f"{mid}: {type(e).__name__}: {e}")
        else:
            try:
                sync_mailbox(sync_provider, tracker, full_sync_days=since_days,
                             max_full_results=cfg.full_sync_max_messages, now=now)  # fmt: skip
            except AuthExpiredError:
                raise
            except ProviderError as e:  # keep going with what is already queued
                rc.errors.append(f"sync failed: {type(e).__name__}: {e}")
            drain = process_pending(
                tracker, lambda claim: handle_message(rc, claim.message_id, claim),
                run_id=run_id, order=lambda ids: _drain_order(rc, ids, limit),
            )  # fmt: skip
            if drain.stopped_by is not None:
                rc.errors.append(f"queue drain stopped: {drain.stopped_by}")
            rc.stats["queue_failed"] += len(drain.failed)
            rc.stats["queue_dead"] += len(drain.dead)
        if not (drain is not None and isinstance(drain.stopped_by, LLMUnavailableError)):
            run_actions(rc)
        if rc.errors:
            status = "partial"
    except BaseException:
        status = "failed"
        raise
    finally:
        stats = dict(rc.stats)
        store.finish_run(run_id, status, {"stats": stats, "errors": rc.errors,
                                          "gmail_units": dict(mail.units)})  # fmt: skip
    return RunReport(run_id, dry_run, dict(rc.stats), store.run_cost(run_id), rc.errors, drain,
                     rc, mail.usage_line())  # fmt: skip
