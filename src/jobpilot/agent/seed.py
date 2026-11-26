"""``jobpilot seed``: create tracker entries from threads the user started (read-only).

Sent mail is deliberately excluded from the inbox sync; this is a separate, explicit
scan of ``in:sent``. A thread counts only if its FIRST message is the user's. Each such
first message gets one structured LLM call (no tools); entries are created only when
every evidence quote is verbatim in the email and confidence clears the threshold,
otherwise they become suggestions. Re-running is a no-op for threads already seen.

The tracker has no ``networking`` status, so networking contacts are ``interested``
entries with ``source = seed:networking``.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from jobpilot.agent.rules import Op, apply_ops
from jobpilot.agent.store import Store, new_run_id, now_s
from jobpilot.agent.triage import SEED_KEYWORDS, classify_sent
from jobpilot.errors import LLMError, LLMUnavailableError, ProviderError
from jobpilot.llm import LLMClient
from jobpilot.mail.mime import parse_addresses
from jobpilot.tracker import db
from jobpilot.tracker.companies import (
    canonical_address,
    classify_sender,
    is_list_domain,
    registrable_domain,
)
from jobpilot.tracker.repo import Tracker

log = logging.getLogger(__name__)
KIND_STATUS = {"application": "applied", "cold_outreach": "interested", "networking": "interested"}


@dataclass
class SeedReport:
    run_id: str
    stats: Counter = field(default_factory=Counter)
    created: list[str] = field(default_factory=list)
    suggested: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    cost_usd: float = 0.0


def seed_recipient_domain(message, self_addresses) -> str | None:
    """The company domain for a thread the user started. The user chose these To
    recipients in their own SENT mail, so the domain is trusted even when it doesn't
    look like the company name (promptingco.com for "The Prompting Company").
    Only employer-class addresses count (never free-mail, ATS, notification, list or
    the user's own domain). Several domains: the one shared by the most To recipients;
    a tie means no domain."""
    own = {registrable_domain(a.rpartition("@")[2]) for a in self_addresses if "@" in a}
    counts: Counter = Counter()
    for raw in message.to:
        for _, addr in parse_addresses(raw):
            if classify_sender(addr) != "employer" or is_list_domain(addr.rpartition("@")[2]):
                continue
            domain = registrable_domain(addr.rpartition("@")[2])
            if domain not in own:
                counts[domain] += 1
    if not counts:
        return None
    ranked = counts.most_common(2)
    if len(ranked) == 2 and ranked[0][1] == ranked[1][1]:
        return None
    return ranked[0][0]


def seed(
    cfg,
    tracker: Tracker,
    mail,
    llm: LLMClient,
    *,
    days: int,
    now: datetime,
    dry_run: bool = False,
    max_messages: int = 500,
) -> SeedReport:
    store = Store(tracker.conn)
    report = SeedReport(new_run_id(now))
    llm.tracer, llm.run_id = store, report.run_id
    store.start_run(report.run_id, "seed", dry_run=dry_run, at=now)
    mine = {canonical_address(a) for a in cfg.self_addresses}
    cutoff = now - timedelta(days=days)
    status = "ok"
    try:
        sent = mail.search(f"in:sent newer_than:{days}d", max_results=max_messages)
        threads = list(dict.fromkeys(m.thread_id for m in sent if m.date >= cutoff))
        report.stats["threads"] = len(threads)
        failures_in_a_row = 0
        for thread_id in threads:
            try:
                thread = mail.get_thread(thread_id)
            except ProviderError as e:
                report.errors.append(f"thread {thread_id}: {e}")
                continue
            if not thread.messages:
                continue
            first = thread.messages[0]
            if canonical_address(first.from_email) not in mine or "SENT" not in first.labels:
                report.stats["not_started_by_you"] += 1
                continue
            if store.get_triage(first.id, "seed") is not None:
                report.stats["already_seen"] += 1
                continue
            base = {"thread_id": thread_id, "run_id": report.run_id, "sender_class": "self",
                    "message_date": now_s(first.date)}  # fmt: skip
            if not SEED_KEYWORDS.search(f"{first.subject}\n{first.body_text}"):
                report.stats["no_job_keywords"] += 1
                if not dry_run:
                    rec = store.save_triage(first.id, "seed", {**base, "status": "skipped",
                                            "skip_reason": "no job keywords"})  # fmt: skip
                    store.set_decision(
                        rec.id,
                        "skipped",
                        "no job keywords",
                        application_id=None,
                        action_state="none",
                    )
                continue
            try:
                out = classify_sent(llm, first, now=now, tz=cfg.tz)
            except LLMUnavailableError as e:
                report.errors.append(str(e))
                break
            except LLMError as e:
                report.errors.append(f"{first.id}: {e}")
                failures_in_a_row += 1
                if failures_in_a_row >= 3:
                    report.errors.append("3 LLM failures in a row; stopping")
                    break
                continue
            failures_in_a_row = 0
            report.stats[f"kind_{out.kind or out.status}"] += 1
            if out.kind in (None, "not_job_related"):
                if not dry_run:
                    rec = store.save_triage(first.id, "seed", {
                        **base, "status": out.status, "label": out.kind,
                        "summary": out.summary, "llm_call_id": out.llm_call_id})  # fmt: skip
                    store.set_decision(
                        rec.id,
                        "none",
                        "not a job-search contact",
                        application_id=None,
                        action_state="none",
                    )
                continue
            role = out.role or ("Networking" if out.kind == "networking" else "(unspecified role)")
            ops = [
                Op("create", company=out.company, role=role, status=KIND_STATUS[out.kind],
                   company_domain=seed_recipient_domain(first, cfg.self_addresses),
                   source=f"seed:{out.kind}", summary=out.summary),
                Op("event", None, event_type="seed:sent", summary=out.summary),
            ]  # fmt: skip
            gates = []
            if out.status != "verified":
                gates.append("evidence not found in the email")
            if out.confidence < cfg.auto_apply_confidence:
                gates.append(f"confidence {out.confidence:.2f} < {cfg.auto_apply_confidence}")
            if not out.company:
                gates.append("company unknown (accept with --company)")
            label = f"{out.company or '?'} / {role} ({out.kind})"
            if dry_run:
                (report.suggested if gates else report.created).append(label)
                continue
            rec = store.save_triage(first.id, "seed", {
                **base, "status": out.status, "label": out.kind, "company": out.company,
                "role": out.role, "confidence": out.confidence, "evidence": out.evidence,
                "evidence_failures": out.evidence_failures, "summary": out.summary,
                "llm_call_id": out.llm_call_id})  # fmt: skip
            existing = tracker.find_application(out.company, role) if out.company else None
            with db.transaction(tracker.conn):
                if gates and existing is not None:
                    # Already tracked (e.g. a second outreach thread): attach this thread
                    # as an event rather than suggesting the application again.
                    tracker.record_event(existing.id, "seed:sent", occurred_at=first.date,
                                         message_id=first.id, summary=out.summary,
                                         triage_id=rec.id, thread_id=thread_id)  # fmt: skip
                    store.set_decision(
                        rec.id,
                        "applied",
                        "attached to an existing application: " + "; ".join(gates),
                        application_id=existing.id,
                        action_state="none",
                    )
                    report.created.append(label + " (thread attached)")
                elif gates:
                    store.add_suggestion(
                        triage_id=rec.id, message_id=first.id, application_id=None,
                        kind="create",
                        proposed={"label": out.kind, "company": out.company, "role": role,
                                  "ops": [o.__dict__ for o in ops]},
                        reason="; ".join(gates), run_id=report.run_id, at=now,
                        thread_id=thread_id, occurred_at=first.date,
                    )  # fmt: skip
                    store.set_decision(
                        rec.id,
                        "suggested",
                        "; ".join(gates),
                        application_id=None,
                        action_state="none",
                    )
                    report.suggested.append(label)
                else:
                    app_id = apply_ops(tracker, ops, message_id=first.id, thread_id=thread_id,
                                       triage_id=rec.id, at=first.date, now=now)  # fmt: skip
                    latest = max(m.date for m in thread.messages)
                    app = tracker.get(app_id)
                    tracker.upsert_application(app.company, app.role, now=now,
                                               last_contact_at=max(latest, app.last_contact_at
                                                                   or latest))  # fmt: skip
                    store.set_decision(
                        rec.id,
                        "applied",
                        "verified evidence",
                        application_id=app_id,
                        action_state="none",
                    )
                    report.created.append(label)
    except BaseException:
        status = "failed"
        raise
    finally:
        report.cost_usd = store.run_cost(report.run_id)
        if status == "ok" and report.errors:
            status = "partial"
        store.finish_run(report.run_id, status, {"stats": dict(report.stats),
                                                 "errors": report.errors})  # fmt: skip
    return report
