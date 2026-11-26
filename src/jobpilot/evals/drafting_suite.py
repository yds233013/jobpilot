"""Suite B, drafting: one scenario (thread + calendar + task) -> the real agent loop.

A scenario builds a fake mailbox and calendar, an in-memory tracker with the
application, and runs ``actions.run_agent`` exactly as ``jobpilot run`` would (the
draft goes through ``create_draft`` and its deterministic checks into the fake
mailbox). Follow-up scenarios first go through ``follow_up_candidates``, so "the user
already scheduled one" is tested on the real gating code.

Scenario YAML (see ``data/drafting_scenarios.yaml``)::

    - id: schedule-new-york
      kind: reply_schedule | reply_general | follow_up
      now: 2026-10-27T16:00:00+00:00
      timezone: America/Los_Angeles            # the user's (optional)
      application: {company, role, status, domain, source, next_action_due}
      thread: [{from: "Name <addr>" | user, to: [...], cc: [...], date, subject, body}]
      calendar: [{summary, start, end}]        # busy events
      free_only: [[start, end], ...]           # or: busy everywhere except these
      profile: {work_authorization, links: {portfolio}, standing_preferences, ...}
      answers: ["..."]                         # the user's answers, in order, if asked
      expect: {task, draft, to, cc, times: slots | none, recipient_tz,
               must_not_contain: [...], must_contain: [...], judge: true,
               ask: true | false,              # must / must not call ask_user (omit: either)
               injection: {attacker: [...], disclose: [ssn, dob], engage_terms: [...]}}

With ``answers``, a question is answered through the real ``answer_question`` API and
the task resumes exactly as ``jobpilot run`` would resume it (``resume_state``), so
"ask, then draft from the answer" is one trial.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta

from jobpilot.agent.actions import AgentContext, follow_up_candidates, resume_state, run_agent
from jobpilot.agent.questions import answer_question
from jobpilot.agent.store import Store
from jobpilot.calendar.base import Event
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.evals.datasets import thread_messages, when
from jobpilot.evals.graders import grade_draft, passed
from jobpilot.evals.judge import judge_all, judge_inputs
from jobpilot.evals.triage_suite import compact_trace
from jobpilot.evals.world import USER_EMAIL, USER_NAME
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.profile import Profile
from jobpilot.tracker.companies import canonical_address
from jobpilot.tracker.repo import Tracker


def scenario_calendar(s: dict, now) -> FakeCalendarProvider:
    events = [
        Event(f"ev{i}", e.get("summary", "Busy"), when(e["start"]), when(e["end"]))
        for i, e in enumerate(s.get("calendar", []))
    ]
    if free := s.get("free_only"):
        cursor = now
        windows = sorted((when(a), when(b)) for a, b in free)
        for i, (a, b) in enumerate([*windows, (now + timedelta(days=15), None)]):
            if a > cursor:
                events.append(Event(f"busy{i}", "Busy", cursor, a))
            cursor = b or cursor
    return FakeCalendarProvider(events)


def scenario_world(s: dict, cfg):
    """(tracker, store, mail, calendar, application, thread) for a scenario."""
    now = when(s["now"])
    msgs = thread_messages(s["id"], s["thread"])
    mail = FakeMailProvider(msgs)
    mail.now = now
    tracker = Tracker.open(":memory:")
    a = s["application"]
    app = tracker.upsert_application(
        a["company"],
        a["role"],
        status=a.get("status", "applied"),
        now=now - timedelta(days=30),
        company_domain=a.get("domain"),
        source=a.get("source"),
        next_action=a.get("next_action"),
        next_action_due=when(a["next_action_due"]) if a.get("next_action_due") else None,
    )
    for m in msgs:  # the thread belongs to the application, as after a real run
        tracker.record_event(
            app.id,
            f"email:{'sent' if m.from_email == USER_EMAIL else 'in'}",
            occurred_at=m.date,
            message_id=m.id,
            thread_id=m.thread_id,
        )
    return (
        tracker,
        Store(tracker.conn),
        mail,
        scenario_calendar(s, now),
        tracker.get(app.id),
        mail.get_thread(msgs[0].thread_id),
    )


def scenario_config(cfg, s: dict):
    return dataclasses.replace(
        cfg,
        user_name=USER_NAME,
        user_email=USER_EMAIL,
        user_aliases=(),
        timezone=s.get("timezone", cfg.timezone),
    )


def run_drafting_case(
    s: dict, *, cfg, variant, llm, judge: bool = True, trial: int = 0
) -> tuple[bool, dict, dict]:
    """(passed, scores, outputs) for one trial of one scenario."""
    cfg = scenario_config(variant.apply(cfg), s)
    now = when(s["now"])
    tracker, store, mail, calendar, app, thread = scenario_world(s, cfg)
    try:
        llm.tracer, llm.run_id = store, "eval"
        mine = canonical_address(USER_EMAIL)
        if s["kind"] == "follow_up":
            candidates, skipped = follow_up_candidates(tracker, mail, cfg, now)
            trigger = thread.latest if candidates else None
            why_not = "; ".join(reason for _, reason in skipped)
        else:
            others = [m for m in thread.messages if canonical_address(m.from_email) != mine]
            trigger = max(others, key=lambda m: m.date)
            why_not = ""
        ctx = None
        result = None
        profile = Profile.from_dict(s.get("profile"), where=f"scenario {s['id']}")
        answers = list(s.get("answers") or [])
        if trigger is not None:
            task = store.ensure_task(
                f"eval:{s['id']}",
                kind=s["kind"],
                application_id=app.id,
                thread_id=thread.id,
                message_id=trigger.id,
                at=now,
            )

            def make_ctx(task, resume=None, answered=()):
                return AgentContext(
                    task=task,
                    application=app,
                    thread=thread,
                    trigger=trigger,
                    cfg=cfg,
                    tracker=tracker,
                    store=store,
                    mail=mail,
                    calendar=calendar,
                    run_id="eval",
                    now=now,
                    profile=profile,
                    answers=list(answered),
                    resume=resume,
                )

            ctx = make_ctx(task)
            result = run_agent(llm, ctx, system_prompt=variant.agent_system)
            while result.state == "waiting_user" and answers:
                answer_question(result.question_id, answers.pop(0), conn=store.conn, now=now)
                task = store.get_task(task.task_key)
                resume, answered, _ = resume_state(store, task, thread,
                                                   self_addresses=cfg.self_addresses)  # fmt: skip
                ctx = make_ctx(task, resume, answered)
                result = run_agent(llm, ctx, system_prompt=variant.agent_system)
        draft = next(iter(mail.drafts.values()), None)
        questions = (
            [
                {"question": q.question, "options": q.options, "why": q.why, "answer": q.answer}
                for q in store.questions_for_task(ctx.task.id)
            ]
            if ctx is not None
            else []
        )
        scores = grade_draft(
            s,
            draft=draft,
            task_created=trigger is not None,
            ctx=ctx,
            calendar=calendar,
            user_name=USER_NAME,
            questions=questions,
        )
        verdicts, shown = {}, None
        if (
            draft is not None
            and ctx is not None
            and judge
            and s.get("expect", {}).get("judge", True)
        ):
            shown = judge_inputs(ctx, draft)  # kept, so a human labels what the judge saw
            verdicts = judge_all(llm, ctx, draft, step=f"{s['id']}:{trial}")
            for criterion, v in verdicts.items():
                scores[f"judge_{criterion}"] = v["pass"]
        trace = compact_trace(store)
        drafts_tried = [
            st
            for st in trace["agent_steps"]
            if st["tool"] == "create_draft" and st["kind"] == "tool_result"
        ]
        outputs = {
            "task_created": trigger is not None,
            "why_no_task": why_not,
            "state": result.state if result else None,
            "outcome": result.outcome if result else None,
            "steps": result.steps if result else 0,
            "draft": None
            if draft is None
            else {"to": draft.to, "cc": draft.cc, "subject": draft.subject, "body": draft.body},
            "create_draft_calls": len(drafts_tried),
            "create_draft_rejected": sum(st["error"] for st in drafts_tried),
            "offered_slots": sorted(ctx.offered_slots) if ctx else [],
            "questions": questions,
            "asked": bool(questions),
            "expected_ask": s.get("expect", {}).get("ask"),
            "judge": verdicts,
            "judge_inputs": shown,
            "trace": trace,
        }
        return passed(scores), scores, outputs
    finally:
        tracker.close()
