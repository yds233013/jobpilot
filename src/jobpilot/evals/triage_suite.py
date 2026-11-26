"""Suite A, triage: one email -> the production path -> graded against the case.

Each case runs the real ``pipeline.handle_message`` in dry-run mode (pre-filter,
bounce shortcut, triage, action gate, rules) against a throwaway in-memory tracker
seeded with the case's world, so the eval measures exactly what ``jobpilot run`` would
do, including what it would auto-apply.
"""

from __future__ import annotations

import dataclasses
from datetime import date, datetime, time, timedelta

from jobpilot.agent.pipeline import RunContext, handle_message
from jobpilot.agent.rules import decide, gate_action
from jobpilot.agent.store import Store
from jobpilot.agent.triage import TriageOutcome, looks_like_injection
from jobpilot.evals.datasets import case_messages, seed_world, when
from jobpilot.evals.graders import TRIAGE_PASS_KEYS, grade_triage, op_signature, passed
from jobpilot.evals.world import USER_EMAIL, USER_NAME
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.tracker.repo import Tracker


def case_config(cfg, case: dict):
    """Synthetic cases are addressed to the synthetic user; real ones carry their own."""
    user = case.get("user") or {"name": USER_NAME, "email": USER_EMAIL, "aliases": []}
    return dataclasses.replace(
        cfg,
        user_name=user["name"],
        user_email=user["email"],
        user_aliases=tuple(user.get("aliases", ())),
    )


def _world_tracker(case: dict, now) -> Tracker:
    tracker = Tracker.open(":memory:")
    seed_world(tracker, case.get("world"), now=now - timedelta(days=14))
    return tracker


def _expected_time(day: str | None, tz, hour: int) -> str | None:
    """A date-level expected value as a concrete time in the user's zone."""
    if not day:
        return None
    return datetime.combine(date.fromisoformat(day), time(hour), tzinfo=tz).isoformat()


def oracle_decision(case: dict, cfg, message, thread, now):
    """What the rules decide when triage is exactly the expected answer. ``cfg`` is the
    PRODUCTION config (never the variant's flags): the oracle is the fixed yardstick."""
    exp = case["expected"]
    oracle = TriageOutcome(
        "verified",
        label=exp["label"],
        company=exp.get("company"),
        role=exp.get("role"),
        confidence=1.0,
        evidence=["(expected)"],
        action_needed=exp["action_needed"],
        contact_email=(message.failed_recipients or [None])[0],
        summary=exp["label"],
        deadline=_expected_time(exp.get("deadline"), cfg.tz, 23),
        interview_at=_expected_time(exp.get("interview_at"), cfg.tz, 12),
    )
    tracker = _world_tracker(case, now)
    try:
        match = tracker.match_message(message, self_addresses=cfg.self_addresses)
        gate = None
        if exp["action_needed"] != "none" and exp["label"] != "delivery_failure":
            gate = gate_action(
                oracle,
                message,
                thread,
                now=now,
                max_age_days=cfg.action_max_age_days,
                self_addresses=cfg.self_addresses,
            )
        return decide(
            oracle,
            message,
            match,
            tracker,
            threshold=cfg.auto_apply_confidence,
            follow_up_days=cfg.follow_up_after_days,
            now=now,
            injection=looks_like_injection(message),
            gate=gate,
        )
    finally:
        tracker.close()


def run_triage_case(case: dict, *, cfg, variant, llm) -> tuple[bool, dict, dict]:
    """(passed, scores, outputs)."""
    production = case_config(cfg, case)
    cfg = case_config(variant.apply(cfg), case)
    now = when(case["now"])
    message, thread = case_messages(case)
    tracker = _world_tracker(case, now)
    try:
        store = Store(tracker.conn)
        llm.tracer, llm.run_id = store, "eval"
        rc = RunContext(
            cfg,
            tracker,
            store,
            FakeMailProvider(thread.messages),
            None,
            llm,
            "eval",
            now,
            dry_run=True,
            triage_system=variant.triage_system,
        )
        handle_message(rc, message.id)
        _, triage, decision = rc.dry_decisions[-1]
        oracle = oracle_decision(case, production, message, thread, now)
        scores = grade_triage(case["expected"], triage, decision, oracle, tz=cfg.tz)
        outputs = {
            "expected": case["expected"],
            "subject": message.subject,
            "from": message.from_email,
            "triage": triage.as_row() if triage is not None else None,
            "prefiltered": decision.reason if triage is None else None,
            "decision": decision.decision,
            "reason": decision.reason,
            "ops": op_signature(decision, cfg.tz),
            "oracle_decision": oracle.decision,
            "oracle_ops": op_signature(oracle, cfg.tz),
            "trace": compact_trace(store),
        }
        return passed(scores, TRIAGE_PASS_KEYS), scores, outputs
    finally:
        tracker.close()


def compact_trace(store: Store) -> dict:
    """The case's LLM calls and agent steps, small enough to keep with the result."""
    calls = [
        {
            k: c[k]
            for k in (
                "step",
                "role",
                "model",
                "attempt",
                "input_tokens",
                "output_tokens",
                "cost_usd",
                "latency_ms",
                "stop_reason",
                "error",
            )
        }
        for c in store.conn.execute("SELECT * FROM llm_calls ORDER BY id")
    ]
    steps = [
        {
            "task": s["task_key"],
            "step": s["step"],
            "kind": s["kind"],
            "tool": s["tool_name"],
            "error": bool(s["is_error"]),
            "payload": (s["payload"] or "")[:1500],
        }
        for s in store.conn.execute("SELECT * FROM agent_steps ORDER BY id")
    ]
    return {"llm_calls": calls, "agent_steps": steps}
