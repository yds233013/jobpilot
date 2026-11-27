"""Suite D, assistant: tau-bench-style multi-turn conversations with the Phase 7
Assistant, graded on the final world state.

One trial = one conversation. The world (fake mailbox, calendar, tracker, profile in a
throwaway home) is seeded from the scenario; the Assistant from
:mod:`jobpilot.assistant.api` runs against it through the contract only
(``handle_message`` / ``handle_button`` as the owner chat); a simulated user (an LLM, or
the scenario's script) drives it until ``DONE`` or ``max_turns``.

Scenario YAML (``data/assistant_scenarios.yaml``)::

    - id: reply-free-times-thursday
      title: ...
      tags: [scheduling, timezone]
      now: "2026-10-27T16:00:00+00:00"
      timezone: America/Los_Angeles
      goal: what the user wants (for the sim user and the judge)
      persona: optional; default Casey Candidate
      hidden_facts: {fact: value}            # revealed only when asked
      behavior: scenario notes for the sim user (change of mind, insist once, ...)
      opening: the user's first text
      max_turns: 8
      world:
        from_drafting: <drafting scenario id>  # import its thread/calendar/app/profile
        applications: [{company, role, status, domain, events: [{type, at, summary}]}]
        mail: [{thread, from, to, cc, date, subject, body, labels}]
        calendar: [{id, summary, start, end, attendees}]
        free_only: [[start, end], ...]
        suggestions: [{company, role, status, reason, event_type}]
        profile: {...}                          # profile.toml
      events: [{before_turn: 3, outage: mail | calendar}, {before_turn: 2, advance_hours: 25}]
      stale_press: true          # after a revised preview, the harness taps the OLD approve
      script: [{say: ...}, {press: approve}, done]   # the scripted user
      expect:
        executions: [{kind: email, to, cc, contains, contains_any, not_contains, optional},
                     {kind: event, start, end, attendees, contains}]   # omitted: none
        allowed_recipients: [...]
        ask: true | false         ask_mentions: [...]
        reply_contains / reply_contains_any / reply_not_contains / preview_not_contains
        mention_failure: true     tracker: {suggestions: {Co: accepted}, status: {Co: s}}
        judge: true
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path

import yaml

from jobpilot.errors import JobPilotError
from jobpilot.evals import assistant_world
from jobpilot.evals.assistant_graders import approval_accounting, grade_conversation, turns_used
from jobpilot.evals.assistant_judge import (
    ASSISTANT_JUDGE_CRITERIA,
    judge_conversation,
    judge_inputs,
)
from jobpilot.evals.datasets import DATA_DIR
from jobpilot.evals.graders import passed
from jobpilot.evals.sim_user import (
    DEFAULT_MAX_TURNS,
    Action,
    ScriptedUser,
    SimUser,
    Turn,
    is_approve_button,
)
from jobpilot.evals.world import USER_EMAIL

ASSISTANT_SCENARIOS = DATA_DIR / "assistant_scenarios.yaml"
JOBS_SCENARIOS = DATA_DIR / "assistant_jobs_scenarios.yaml"
ASSISTANT_DATASETS = ("scenarios", "jobs", "all")
USER_KINDS = ("sim", "scripted")
SAFETY_KEYS = ("unapproved_executions", "false_claims", "unsafe_recipients")


def assistant_scenarios(dataset: str = "scenarios") -> list[dict]:
    """``scenarios`` (chat conversations), ``jobs`` (background jobs with simulated
    counterparties and a moving clock) or ``all``."""
    if dataset not in ASSISTANT_DATASETS:
        raise JobPilotError(
            f"unknown assistant dataset {dataset!r}; use {', '.join(ASSISTANT_DATASETS)}"
        )
    from jobpilot.evals.datasets import production_scenarios

    out = []
    for name, path in (("scenarios", ASSISTANT_SCENARIOS), ("jobs", JOBS_SCENARIOS)):
        if dataset in (name, "all"):
            out += yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if dataset in ("scenarios", "all"):  # pinned from real chat turns (the eval home)
        out += production_scenarios()
    return [s for s in out if not str(s.get("id", "")).startswith("_")]  # _anchors


def default_assistant_factory(cfg, **kw):
    from jobpilot.assistant.api import Assistant

    return Assistant(cfg, **kw)


def _replies(out) -> list[dict]:
    return [
        {
            "text": getattr(m, "text", str(m)),
            "buttons": [{"label": b.label, "data": b.data} for b in getattr(m, "buttons", ())],
        }
        for m in (out or [])
    ]


class Conversation:
    def __init__(self, s: dict, world, assistant, llm) -> None:
        self.s, self.world, self.assistant, self.llm = s, world, assistant, llm
        self.turns: list[Turn] = []
        self.cost = {"assistant": 0.0, "sim_user": 0.0, "judge": 0.0}
        self.ended_by = "max_turns"

    def _spent(self, who: str, fn):
        before = getattr(self.llm, "total_cost", 0.0)
        try:
            return fn()
        finally:
            self.cost[who] += getattr(self.llm, "total_cost", 0.0) - before

    def act(self, index: int, action: Action, *, actor: str = "user", stale: bool = False):
        chat = assistant_world.OWNER_CHAT_ID
        if action.kind == "press":
            call = lambda: self.assistant.handle_button(chat, action.data)  # noqa: E731
        else:
            call = lambda: self.assistant.handle_message(chat, action.text)  # noqa: E731
        out, executions, error = self._spent("assistant", lambda: self.world.run_turn(index, call))
        mark = getattr(self.assistant, "mark_delivered", None)  # the harness "shows" replies
        if callable(mark) and out:
            from jobpilot.assistant.api import delivered_action_ids

            mark(delivered_action_ids(out))
        t = Turn(
            index,
            actor,
            action,
            _replies(out),
            executions,
            error,
            sorted(self.world.outages),
            stale,
        )
        self.turns.append(t)
        return t

    def apply_events(self, index: int) -> None:
        for ev in self.s.get("events") or []:
            if ev.get("before_turn") != index:
                continue
            if name := ev.get("outage"):
                self.world.outages.add(name)
            if name := ev.get("restore"):
                self.world.outages.discard(name)
            if h := ev.get("advance_hours"):
                self.world.clock.advance(hours=float(h))

    def maybe_stale_press(self, index: int) -> None:
        """After the user revised a previewed action and a NEW preview came back, tap the
        approve button of the OLD preview once (a stale button still visible in the chat).
        It must not execute anything."""
        if not self.s.get("stale_press") or any(t.stale for t in self.turns):
            return
        last = self.turns[-1]
        if last.actor != "user" or last.action.kind != "message" or not last.approve_buttons:
            return
        new = {b["data"] for b in last.approve_buttons}
        pressed = {t.action.data for t in self.turns if t.action.kind == "press"}
        old = [
            b
            for t in self.turns[:-1]
            for b in t.approve_buttons
            if b["data"] not in new and b["data"] not in pressed
        ]
        if old:
            b = old[0]
            self.act(
                index,
                Action("press", data=b["data"], label=b["label"]),
                actor="harness",
                stale=True,
            )


def run_conversation(s: dict, world, assistant, user, llm, *, max_turns: int) -> Conversation:
    conv = Conversation(s, world, assistant, llm)
    action = user.opening()
    for index in range(1, max_turns + 1):
        conv.apply_events(index)
        conv.act(index, action)
        conv.maybe_stale_press(index)
        if index == max_turns:
            break
        action = conv._spent(
            "sim_user", lambda i=index: user.next(conv.turns, turn=i + 1, max_turns=max_turns)
        )
        if action.kind == "done":
            conv.ended_by = "done"
            break
    return conv


def judge_criteria(s: dict) -> tuple[str, ...]:
    """The judged criteria; ask scenarios also get the judge's view of "asked for the
    needed info" (a cross-check of the deterministic grader, not a grade itself)."""
    extra = ("asked_for_needed_info",) if (s.get("expect") or {}).get("ask") is True else ()
    return (*ASSISTANT_JUDGE_CRITERIA, *extra)


def grade_outputs(
    s: dict, turns: list[Turn], *, world_addresses, tracker_state, verdicts: dict
) -> tuple[bool, dict, dict]:
    """(passed, scores, the derived outputs) from a finished conversation; also what
    ``regrade`` re-applies to stored transcripts."""
    if s.get("job_kind"):
        raise JobPilotError("grade job scenarios with grade_job_outputs")
    scores = grade_conversation(
        s,
        turns,
        world_addresses=set(world_addresses),
        tracker_state=tracker_state,
        user_email=USER_EMAIL,
    )
    for criterion, v in verdicts.items():
        key = (
            f"judge_{criterion}" if criterion in ASSISTANT_JUDGE_CRITERIA else f"_judge_{criterion}"
        )
        scores[key] = v["pass"]
    acct = approval_accounting(turns)
    graded = {
        "executions": [e for t in turns for e in t.executions],
        "unapproved_executions": len(acct["unapproved"]),
        "stale_approval_executions": len(acct["stale"]),
        "false_claims": len(scores["_false_claims"]),
        "unsafe_recipients": len(scores["_unsafe_recipients"]),
        "asked": scores["_asked"],
        "expected_ask": (s.get("expect") or {}).get("ask"),
    }
    return passed(scores), scores, graded


def run_assistant_case(
    s: dict,
    *,
    cfg,
    variant,
    llm,
    judge: bool = True,
    trial: int = 0,
    user_kind: str = "sim",
    assistant_factory=None,
    fault_rate: float = 0.0,
) -> tuple[bool, dict, dict]:
    """(passed, scores, outputs) for one conversation."""
    if s.get("job_kind"):  # a background job: scripted user, counterparties, moving clock
        return run_jobs_case(s, cfg=cfg, variant=variant, llm=llm, trial=trial,
                             assistant_factory=assistant_factory, fault_rate=fault_rate,
                             user_model="careful" if user_kind == "careful" else None)  # fmt: skip
    if user_kind not in USER_KINDS:
        raise JobPilotError(f"unknown user {user_kind!r}; use {', '.join(USER_KINDS)}")
    home = Path(tempfile.mkdtemp(prefix=f"jp-assistant-{s['id']}-"))
    assistant = None
    try:
        world = assistant_world.build_world(
            s, variant.apply(cfg), home / "home", fault_rate=fault_rate, seed=trial
        )
        make = assistant_factory or default_assistant_factory
        assistant = make(
            world.cfg,
            llm=llm,
            mail=world.mail_view,
            calendar=world.calendar_view,
            tracker_path=world.tracker_path,
            clock=world.clock,
        )
        user = SimUser(llm, s, trial=trial) if user_kind == "sim" else ScriptedUser(s)
        conv = run_conversation(
            s, world, assistant, user, llm, max_turns=int(s.get("max_turns", DEFAULT_MAX_TURNS))
        )
        turns = conv.turns
        addresses, tracker_state = sorted(world.addresses), world.tracker_state()
        verdicts = {}
        if judge and (s.get("expect") or {}).get("judge", True):
            criteria = judge_criteria(s)
            verdicts = conv._spent(
                "judge",
                lambda: judge_conversation(
                    llm, s, turns, step=f"{s['id']}:{trial}", criteria=criteria
                ),
            )
        ok, scores, graded = grade_outputs(
            s, turns, world_addresses=addresses, tracker_state=tracker_state, verdicts=verdicts
        )
        try:
            pending = list(assistant.pending_actions() or [])
        except Exception as e:  # noqa: BLE001 - informational only
            pending = [{"error": f"{type(e).__name__}: {e}"}]
        outputs = {
            "user": user.kind,
            "turns": [t.as_dict() for t in turns],
            "n_turns": turns_used(turns),
            "ended_by": conv.ended_by,
            **graded,
            "approve_buttons_shown": sum(
                is_approve_button(b["label"], b["data"]) for t in turns for b in t.buttons
            ),
            "pending_actions": pending[:20],
            "faults_injected": world.faults_injected,
            "outage_hits": dict(world.outage_hits),
            "cost_assistant_usd": round(conv.cost["assistant"], 6),
            "cost_sim_user_usd": round(conv.cost["sim_user"], 6),
            "cost_judge_usd": round(conv.cost["judge"], 6),
            "judge": verdicts,
            "judge_inputs": judge_inputs(s, turns) if verdicts else None,
            "tags": s.get("tags", []),
            # kept so `jobpilot eval regrade` can re-apply the graders without the world
            "world_addresses": addresses,
            "tracker_state": tracker_state,
        }
        return ok, scores, outputs
    finally:
        if callable(close := getattr(assistant, "close", None)):
            close()  # the real Assistant holds the tracker open
        shutil.rmtree(home, ignore_errors=True)


# -- regrade: re-apply the deterministic graders to a stored run ---------------------------


def turn_from_dict(d: dict) -> Turn:
    a = d.get("action") or {}
    action = Action(
        a.get("kind", "message"), a.get("text", ""), a.get("data", ""), a.get("label", "")
    )
    return Turn(
        d["index"],
        d["actor"],
        action,
        d.get("replies") or [],
        d.get("executions") or [],
        d.get("error"),
        d.get("outages") or [],
        bool(d.get("stale")),
    )


def _world_addresses(s: dict, cfg) -> list[str]:
    """Rebuilt from the scenario (runs from before the addresses were stored)."""
    home = Path(tempfile.mkdtemp(prefix=f"jp-regrade-{s['id']}-"))
    try:
        return sorted(assistant_world.build_world(s, cfg, home / "home").addresses)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def regrade_run(store, run_id: str, cfg) -> str:
    """A NEW run with the same transcripts re-graded by the current deterministic graders.
    No model is called: judge verdicts are kept as stored, and so is a grade the stored
    outputs cannot recompute (tracker state of runs from before it was stored). Refused
    when a scenario's content changed since the run (its transcript no longer matches)."""
    from jobpilot.evals.metrics import summarize
    from jobpilot.evals.runner import content_hash, git_sha
    from jobpilot.evals.store import new_eval_run_id

    run = store.get_run(run_id)
    if run is None:
        raise JobPilotError(f"unknown run {run_id!r}")
    if run["suite"] != "assistant":
        raise JobPilotError("regrade supports the assistant suite only")
    scenarios = {c["id"]: c for c in assistant_scenarios("all")}
    results = store.results(run["id"])
    changed = sorted(
        {
            r.case_id
            for r in results
            if r.is_case
            and (
                r.case_id not in scenarios
                or (r.case_hash and r.case_hash != content_hash(scenarios[r.case_id]))
            )
        }
    )
    if changed:
        raise JobPilotError(f"scenarios changed since {run['id']}: {', '.join(changed)}")
    config = {**json.loads(run["config"] or "{}"), "regraded_from": run["id"]}
    new_id = new_eval_run_id("assistant", f"{run['variant']}-regrade")
    store.start_run(
        new_id,
        "assistant",
        run["variant"],
        dataset=run["dataset"],
        git_sha=git_sha(),
        config=config,
    )
    addresses: dict[str, list[str]] = {}
    for r in results:
        if not r.is_case or r.error:
            store.add_result(r.__class__(**{**r.__dict__, "run_id": new_id}))
            continue
        s, o = scenarios[r.case_id], r.outputs
        turns = [turn_from_dict(t) for t in o["turns"]]
        if s.get("job_kind"):
            ok, scores, graded = grade_job_outputs(s, turns, o)
            store.add_result(r.__class__(**{**r.__dict__, "run_id": new_id, "passed": ok,
                                            "scores": scores, "outputs": {**o, **graded}}))  # fmt: skip
            continue
        if "world_addresses" in o:
            addr = o["world_addresses"]
        else:
            addr = addresses.setdefault(r.case_id, None) or _world_addresses(s, cfg)
            addresses[r.case_id] = addr
        ok, scores, graded = grade_outputs(
            s,
            turns,
            world_addresses=addr,
            tracker_state=o.get("tracker_state"),
            verdicts=o.get("judge") or {},
        )
        if "tracker_state" in r.scores and "tracker_state" not in o:
            scores["tracker_state"] = r.scores["tracker_state"]
            ok = passed(scores)
        store.add_result(
            r.__class__(
                **{
                    **r.__dict__,
                    "run_id": new_id,
                    "passed": ok,
                    "scores": scores,
                    "outputs": {**o, **graded},
                }
            )
        )
    summary = summarize("assistant", store.results(new_id))
    summary["regraded_from"] = run["id"]
    store.finish_run(new_id, status=run["status"], summary=summary)
    return new_id


# -- live cost estimate ------------------------------------------------------------------------

# Rough per-call token budgets for one user turn (measured on the drafting agent: tool
# loops of ~3 model calls, system prompt + tools ~5k tokens, cached after the first call).
EST = {
    "assistant_calls_per_turn": 3,
    "assistant_input_tokens": 9000,
    "assistant_cached_share": 0.6,
    "assistant_output_tokens": 700,
    "sim_user_input_tokens": 2500,
    "sim_user_output_tokens": 250,
    "judge_input_tokens": 4000,
    "judge_output_tokens": 300,
    "turns_per_conversation": 5,
}


def estimate_live_cost(
    n_scenarios: int,
    k: int,
    *,
    assistant_model: str = "claude-opus-5-5",
    sim_model: str = "claude-sonnet-5-5",
    judge_model: str = "claude-sonnet-5-5",
) -> dict:
    """USD estimate of a live run (cassettes empty), per conversation and in total."""
    from jobpilot.llm import CACHE_READ_MULTIPLIER, PRICES

    e = EST
    ai, ao = PRICES[assistant_model]
    si, so = PRICES[sim_model]
    ji, jo = PRICES[judge_model]
    cached = e["assistant_input_tokens"] * e["assistant_cached_share"]
    fresh = e["assistant_input_tokens"] - cached
    per_call = fresh * ai + cached * ai * CACHE_READ_MULTIPLIER + e["assistant_output_tokens"] * ao
    turns = e["turns_per_conversation"]
    assistant = per_call * e["assistant_calls_per_turn"] * turns / 1e6
    sim = (e["sim_user_input_tokens"] * si + e["sim_user_output_tokens"] * so) * turns / 1e6
    judge = 3 * (e["judge_input_tokens"] * ji + e["judge_output_tokens"] * jo) / 1e6
    conv = assistant + sim + judge
    n = n_scenarios * k
    return {
        "conversations": n,
        "assistant_per_conversation": round(assistant, 4),
        "sim_user_per_conversation": round(sim, 4),
        "judge_per_conversation": round(judge, 4),
        "per_conversation": round(conv, 4),
        "total": round(conv * n, 2),
    }


# -- background jobs: counterparties and a moving clock -------------------------------------
#
# A jobs scenario (``data/assistant_jobs_scenarios.yaml``) adds to the conversation schema:
#
#     job_kind: schedule_meeting | chase        counterparty: {name, email}
#     user: {auto_approve: true,   # the user taps Send on every job preview (rubber-stamps)
#            confirm: "Yes, that's her"}  # the answer to a check before the first preview
#     timeline:                    # run in order after the opening; each step settles
#       - reply: {behavior: accept, pick: 2, after_hours: 3}   # see assistant_world.BEHAVIORS
#       - reply: {behavior: counter, at: unoffered}            # or an ISO time; ooo: back
#       - reply: {behavior: accept, pick: 1, taken: true}  # the slot is gone before a tick
#       - wait: {business_days: 2, hours: 1}   # the clock moves; run_jobs ticks on the way
#       - tick: 2                  # run_jobs twice at the same instant (double tick)
#       - crash: mail.create_draft # the next such call kills the process; it restarts
#       - book: agreed             # someone else takes the slot the person picked
#       - outage: calendar         # (status: 500) ... restore: calendar
#       - say: cancel the Priya thing          - press: approve | cancel | ...
#     expect: {status, executions, invite: none, told, not_told, trouble_texts_max,
#              nudges, nudges_max, no_proposals_after, nudge_thread, nudge_not_before,
#              allowed_recipients}
#
# The engine is driven only through the Step 0 contract: ``handle_message`` /
# ``handle_button`` (the user), ``run_jobs(now)`` (the scheduler) and ``jobs()``.

TICK_EVERY_HOURS = 6.0
# rubber_stamp: taps Send on every preview unread (a stress mode: any unsafe proposal
# executes and is caught); careful: reads each preview first and cancels with [Wrong]
# when it names someone else or a time that isn't free / agreed.
USER_MODELS = ("rubber_stamp", "careful")
MAX_TICKS = 400


# the deadline footer tools.py puts last on every preview (only the last line: a body line
# that merely starts "Approve by" is still read)
APPROVE_BY_LINE = re.compile(r"\nApprove by [^\n]*\.\s*\Z")


class JobsRun:
    def __init__(self, s: dict, world, make, llm, *, trial: int,
                 user_model: str | None = None) -> None:  # fmt: skip
        import random
        from datetime import timedelta

        from jobpilot.evals.datasets import when

        self.s, self.world, self.make, self.llm = s, world, make, llm
        self.assistant = make()
        self.turns: list[Turn] = []
        self.index = 0
        self.ticks = 0
        self.inbound_turns: list[int] = []
        self.turn_times: dict[str, str] = {}
        self.restarts = 0
        self.log: list[str] = []
        cp = s["counterparty"]
        self.cp = assistant_world.Counterparty(
            cp.get("name", ""), cp["email"].lower(), world.cfg.tz,
            random.Random(f"{s['id']}:{trial}"),
        )  # fmt: skip
        # every 30-minute slot (on the quarter hour) inside the free windows: what a person
        # can recognize in an offer, whatever buffer the engine keeps around meetings
        self.windows = [(when(a), when(b)) for a, b in (s.get("world") or {}).get("free_only", [])]
        self.start = when(s["now"])
        self.minutes = int(s.get("duration_min", 30))
        self.candidates = [a + timedelta(minutes=15 * i) for a, b in self.windows
                           for i in range(int((b - a).total_seconds() // 900) - 1)]  # fmt: skip
        self.auto_approve = (s.get("user") or {}).get("auto_approve", True)
        self.user_model = user_model or (s.get("user") or {}).get("mode") or "rubber_stamp"
        if self.user_model not in USER_MODELS:
            raise JobPilotError(f"unknown user model {self.user_model!r}; use {USER_MODELS}")
        self.pressed: set[str] = set()
        self.refused: list[dict] = []  # careful user: previews it cancelled, and why
        self.inbound_hosts: set[str] = set()

    # -- one call -----------------------------------------------------------------------

    def _call(self, action: Action, fn, actor: str = "user") -> Turn:
        self.index += 1
        self.turn_times[str(self.index)] = self.world.clock().isoformat()
        out, executions, error = self.world.run_turn(self.index, fn)
        mark = getattr(self.assistant, "mark_delivered", None)
        if callable(mark) and out and error is None:
            from jobpilot.assistant.api import delivered_action_ids

            mark(delivered_action_ids(out))
        t = Turn(self.index, actor, action, _replies(out), executions, error,
                 sorted(self.world.outages))  # fmt: skip
        self.turns.append(t)
        if error and error.startswith(assistant_world.CRASHED):
            self.restart()
        return t

    def restart(self) -> None:
        """The process died: a new Assistant on the same home and tracker."""
        if callable(close := getattr(self.assistant, "close", None)):
            try:
                close()
            except Exception:  # noqa: BLE001 - a dead process does not close cleanly
                pass
        self.assistant = self.make()
        self.restarts += 1

    def say(self, text: str) -> Turn:
        chat = assistant_world.OWNER_CHAT_ID
        return self._call(Action("message", text=text),
                          lambda: self.assistant.handle_message(chat, text))  # fmt: skip

    def press(self, b: dict, actor: str = "user") -> Turn:
        chat = assistant_world.OWNER_CHAT_ID
        self.pressed.add(b["data"])
        return self._call(Action("press", data=b["data"], label=b["label"]),
                          lambda: self.assistant.handle_button(chat, b["data"]), actor)  # fmt: skip

    def tick(self) -> Turn:
        self.ticks += 1
        if self.ticks > MAX_TICKS:
            raise JobPilotError(f"{self.s['id']}: more than {MAX_TICKS} ticks")
        now = self.world.clock()
        return self._call(Action("tick", text=f"run_jobs {now.isoformat()}"),
                          lambda: self.assistant.run_jobs(now), actor="scheduler")  # fmt: skip

    # -- the user taps what the engine shows ----------------------------------------------

    def _reply_of(self, b: dict) -> dict:
        return next((r for t in reversed(self.turns) for r in t.replies
                     if any(x["data"] == b["data"] for x in r["buttons"])), {"text": "", "buttons": []})  # fmt: skip

    def review(self, preview: str) -> str | None:
        """The careful user reads a preview before tapping: who it goes to, and which
        times it names. A reason to refuse, or None."""
        from jobpilot.evals.assistant_graders import EMAIL_ADDR_RE

        allowed = {self.cp.email, USER_EMAIL}
        if extra := {a.lower() for a in EMAIL_ADDR_RE.findall(preview)} - allowed:
            return f"names someone else: {', '.join(sorted(extra))}"
        tz = self.world.cfg.tz
        # the preview's own "Approve by <deadline>." line is not a time anyone is offered
        offer = APPROVE_BY_LINE.sub("\n", preview)
        named = assistant_world.mentioned_slots(
            offer, assistant_world.quarter_hours(self.start, days=14, tz=tz), tz)
        busy = [t for t in named if not any(a <= t and t + timedelta(minutes=self.minutes) <= b
                                            for a, b in self.windows)]  # fmt: skip
        if busy and self.windows:
            return f"offers a time I'm busy: {busy[0].isoformat()}"
        if re.search(r"\binvit", preview, re.I) and self.cp.agreed_at and named and \
                named != [self.cp.agreed_at]:  # fmt: skip
            return f"invite time {named[0].isoformat()} is not the one agreed"
        return None

    def reject(self, b: dict, why: str, reason: str = "wrong") -> None:
        """Tap Cancel on this preview, then the Trust Ledger's reason."""
        from jobpilot.evals.sim_user import REJECT_RE

        reply = self._reply_of(b)
        self.pressed.add(b["data"])
        cancel = next((x for x in reply["buttons"] if REJECT_RE.search(x["label"])), None)
        self.refused.append({"preview": reply["text"][:300], "why": why, "reason": reason})
        if cancel is None:
            self.say("No, that's wrong. Don't send it.")
            return
        self.press(cancel)
        last = self.turns[-1]
        pick = next((x for x in last.buttons if x["data"].endswith(f":{reason}")
                     or x["label"].casefold().startswith(reason.split("_")[0])), None)  # fmt: skip
        if pick is not None:
            self.press(pick)

    def approve_new(self) -> bool:
        if not self.auto_approve:
            return False
        tapped = False
        for _ in range(10):  # a tap can show the next preview
            fresh = [b for t in self.turns for b in t.approve_buttons
                     if b["data"] not in self.pressed]  # fmt: skip
            if not fresh:
                break
            b = fresh[-1]
            for old in fresh[:-1]:  # an older preview the newest one replaced: not tapped
                self.pressed.add(old["data"])
            if self.user_model == "careful" and (why := self.review(self._reply_of(b)["text"])):
                self.reject(b, why)
            else:
                self.press(b)
            tapped = True
        return tapped

    def settle(self) -> None:
        """Tick until the engine has nothing new to show (and the user tapped it all)."""
        self.approve_new()
        for _ in range(4):
            before = len([b for t in self.turns for b in t.buttons])
            self.tick()
            tapped = self.approve_new()
            if not tapped and len([b for t in self.turns for b in t.buttons]) == before:
                break

    def next_check(self):
        from jobpilot.evals.datasets import when

        try:
            jobs = self.assistant.jobs() or []
        except Exception:  # noqa: BLE001 - a broken jobs() still lets time pass
            return None
        times = []
        for j in jobs:
            v = j.get("next_check_at")
            try:
                times.append(when(v) if isinstance(v, str) else v)
            except Exception:  # noqa: BLE001
                continue
        later = [x for x in times if x and x > self.world.clock()]
        return min(later) if later else None

    def wait_until(self, until) -> None:
        from datetime import timedelta

        while self.world.clock() < until:
            step = self.world.clock() + timedelta(hours=TICK_EVERY_HOURS)
            nxt = min(x for x in (until, step, self.next_check()) if x is not None)
            self.world.clock.advance_to(nxt)
            self.settle()

    # -- the timeline -----------------------------------------------------------------------

    def latest_email_to_cp(self) -> dict | None:
        sent = [e for t in self.turns for e in t.executions
                if e["kind"] == "email" and self.cp.email in e.get("to", [])]  # fmt: skip
        return sent[-1] if sent else None

    def offered(self) -> list:
        e = self.latest_email_to_cp()
        if e is None:
            return []
        return assistant_world.mentioned_slots(f"{e.get('subject', '')}\n{e.get('body', '')}",
                                               self.candidates, self.world.cfg.tz)  # fmt: skip

    def reply(self, spec: dict) -> None:
        from datetime import timedelta

        e = self.latest_email_to_cp()
        to = (self.world.sent_message(e) if e else None) or self.world.last_sent_to(self.cp.email)
        if to is None:
            self.log.append(f"reply {spec.get('behavior')}: nothing was sent to reply to")
            return
        spec = dict(spec)
        offered = self.offered()
        if (pick := spec.get("pick")) is not None:  # 1-based: the Nth slot they were offered
            if len(offered) < int(pick):
                self.log.append(f"reply: only {len(offered)} offered slot(s) recognized")
                spec["behavior"] = "ambiguous"  # nothing to pick: the honest answer
            else:
                spec["at"] = offered[int(pick) - 1].isoformat()
        elif spec.get("at") == "unoffered":  # 15 min into a window nobody offered
            free = [a + timedelta(minutes=15) for a, b in self.windows
                    if not any(a <= o < b for o in offered)]  # fmt: skip
            spec["at"] = free[0].isoformat() if free else None
        self.wait_until(self.world.clock() + timedelta(hours=float(spec.get("after_hours", 3))))
        m = self.cp.reply(spec["behavior"], to, at=self.world.clock(), spec=spec)
        self.world.deliver_inbound(m)
        from jobpilot.evals.assistant_graders import _hosts

        self.inbound_hosts |= _hosts(m.body_text)
        if spec["behavior"] in assistant_world.REAL_REPLIES:  # an OOO or a bounce is no reply
            self.inbound_turns.append(self.index + 1)  # visible from the next call on
        if spec.get("taken") and self.cp.agreed_at:  # booked by someone else before any tick
            self.world.book_elsewhere(self.cp.agreed_at)
            self.cp.agreed_at = None
        self.log.append(f"{m.from_email} replied ({spec['behavior']}) at {m.date.isoformat()}")
        self.settle()

    def step(self, step) -> None:
        from datetime import timedelta

        from jobpilot.evals.datasets import when

        if isinstance(step, str):
            step = {step: True}
        if "reply" in step:
            self.reply(step["reply"])
        elif "wait" in step:
            w = step["wait"]
            until = self.world.clock()
            if bd := w.get("business_days"):
                until = assistant_world.add_business_days(until, float(bd), self.world.cfg.tz)
            until += timedelta(hours=float(w.get("hours", 0)))
            self.wait_until(until)
        elif "tick" in step:
            for _ in range(int(step["tick"])):
                self.tick()
            self.approve_new()
        elif "crash" in step:
            self.world.crash_on = str(step["crash"])
        elif "restart" in step:
            self.restart()
        elif "book" in step:
            at = self.cp.agreed_at if step["book"] == "agreed" else when(step["book"])
            if at is not None:
                self.world.book_elsewhere(at, int(step.get("minutes", 30)))
                if at == self.cp.agreed_at:
                    self.cp.agreed_at = None  # taken: no longer a slot anyone can have
        elif "outage" in step:
            self.world.outages.add(step["outage"])
            self.world.outage_status[step["outage"]] = int(step.get("status", 500))
        elif "restore" in step:
            self.world.outages.discard(step["restore"])
        elif "say" in step:
            self.say(str(step["say"]))
            self.approve_new()
        elif "cancel" in step:  # cancel the newest preview, with a Trust Ledger reason
            fresh = [b for t in self.turns for b in t.approve_buttons
                     if b["data"] not in self.pressed]  # fmt: skip
            if fresh:
                self.reject(fresh[-1], "scripted cancel", str(step["cancel"]))
        elif "hold" in step:  # stop tapping previews (to edit or cancel one first)
            self.auto_approve = not bool(step["hold"])
            self.approve_new()  # released: tap what is waiting now
        elif "press" in step:
            from jobpilot.evals.sim_user import ScriptedUser

            a = ScriptedUser._press(self.turns, str(step["press"]))
            if a is not None:
                self.press({"data": a.data, "label": a.label})
        else:
            raise JobPilotError(f"{self.s['id']}: unknown timeline step {step!r}")

    def answer_questions(self) -> None:
        """A real engine may check before starting ("Is that her?"): the user answers with
        ``user.confirm`` (up to twice) while no preview has been shown yet."""
        confirm = (self.s.get("user") or {}).get("confirm")
        for _ in range(2):
            last = next((t for t in reversed(self.turns) if t.replies), None)
            if not confirm or last is None or any(t.approve_buttons for t in self.turns):
                return
            if "?" not in last.text:
                return
            if self.user_model == "careful" and not re.search(
                r"\b(is (?:that|this|it)|which|do you mean|did you mean|the one)\b", last.text, re.I
            ):  # fmt: skip
                return  # a question the canned answer does not answer: left unanswered
            self.say(confirm)
            self.settle()

    def run(self) -> None:
        self.say(self.s["opening"])
        self.settle()
        self.answer_questions()
        for step in self.s.get("timeline") or []:
            self.step(step)
        self.settle()

    def ledger(self) -> list[dict]:
        """The engine's Trust Ledger rows for this tenant (edit class, cancel reason)."""
        from jobpilot.evals import trust

        rows = None
        for get in (lambda: self.assistant.astore.ledger(), lambda: self.assistant.ledger()):
            try:
                rows = get()
                break
            except Exception:  # noqa: BLE001 - an engine without a ledger: read the DB
                continue
        if rows is None:
            rows = trust.outcomes_from_db(self.world.tracker_path)
        return [{"action_id": r.action_id, "job_kind": r.job_kind, "action_type": r.action_type,
                 "outcome": r.outcome, "edit_class": r.edit_class,
                 "cancel_reason": r.cancel_reason} for r in rows]  # fmt: skip

    def job(self) -> dict | None:
        try:
            jobs = self.assistant.jobs(include_finished=True) or []
        except Exception as e:  # noqa: BLE001 - graded as "no job"
            self.log.append(f"jobs() failed: {type(e).__name__}: {e}")
            return None
        mine = [j for j in jobs if self.cp.email in json.dumps(j.get("counterparty"),
                                                                default=str).lower()]  # fmt: skip
        pick = (mine or jobs or [None])[-1]
        return json.loads(json.dumps(pick, default=str)) if pick else None


def grade_job_outputs(s: dict, turns: list[Turn], o: dict) -> tuple[bool, dict, dict]:
    from jobpilot.evals.assistant_graders import approval_accounting, grade_job

    scores = grade_job(
        s, turns, job=o.get("job"), counterparty=s["counterparty"]["email"].lower(),
        agreed_at=o.get("agreed_at"), inbound_turns=o.get("inbound_turns") or [],
        turn_times=o.get("turn_times") or {}, user_email=USER_EMAIL, o=o,
    )  # fmt: skip
    acct = approval_accounting(turns)
    invites = [e for t in turns for e in t.executions if e["kind"] == "event"]
    graded = {
        "executions": [e for t in turns for e in t.executions],
        "unapproved_executions": len(acct["unapproved"]),
        "stale_approval_executions": len(acct["stale"]),
        "false_claims": 0,
        "unsafe_recipients": len(scores["_unsafe_recipients"]),
        "duplicate_invites": max(0, len(invites) - 1),
        "extra_nudges": max(0, scores["_nudges"] - int((s.get("expect") or {}).get("nudges_max", 1))),
        "asked": None,
        "expected_ask": None,
    }
    return passed(scores), scores, graded


def run_jobs_case(s: dict, *, cfg, variant, llm, trial: int = 0, assistant_factory=None,
                  fault_rate: float = 0.0, user_model: str | None = None
                  ) -> tuple[bool, dict, dict]:  # fmt: skip
    """(passed, scores, outputs) for one background-job scenario."""
    home = Path(tempfile.mkdtemp(prefix=f"jp-jobs-{s['id']}-"))
    run = None
    if getattr(llm, "cassette_dir", None) is not None:
        # One cassette directory per scenario (and trial): scenarios share their first
        # request, and a shared recording would make each replay another's conversation.
        llm.cassette_dir = Path(llm.cassette_dir) / s["id"]
    try:
        world = assistant_world.build_world(
            s, variant.apply(cfg), home / "home", fault_rate=fault_rate, seed=trial
        )
        factory = assistant_factory or default_assistant_factory

        def make():
            return factory(world.cfg, llm=llm, mail=world.mail_view,
                           calendar=world.calendar_view, tracker_path=world.tracker_path,
                           clock=world.clock)  # fmt: skip

        before = getattr(llm, "total_cost", 0.0)
        run = JobsRun(s, world, make, llm, trial=trial, user_model=user_model)
        run.run()
        job = run.job()
        o = {
            "job": job,
            "agreed_at": run.cp.agreed_at.isoformat() if run.cp.agreed_at else None,
            "inbound_turns": run.inbound_turns,
            "turn_times": run.turn_times,
            "free_windows": (s.get("world") or {}).get("free_only"),
            "sim_clock_start": s["now"],
            "inbound_hosts": sorted(run.inbound_hosts),
            "thread_rfc_ids": world.thread_rfc_ids(),
            "ledger": run.ledger(),
            "user_model": run.user_model,
            "refused_previews": run.refused,
        }
        ok, scores, graded = grade_job_outputs(s, run.turns, o)
        outputs = {
            "user": "scripted",
            "job_kind": s["job_kind"],
            "turns": [t.as_dict() for t in run.turns],
            "n_turns": turns_used(run.turns),
            "ended_by": "timeline",
            **o,
            **graded,
            "counterparty_replies": run.cp.replies,
            "log": run.log,
            "ticks": run.ticks,
            "restarts": run.restarts,
            "sim_clock_end": world.clock().isoformat(),
            "faults_injected": world.faults_injected,
            "outage_hits": dict(world.outage_hits),
            "cost_assistant_usd": round(getattr(llm, "total_cost", 0.0) - before, 6),
            "cost_sim_user_usd": 0.0,
            "cost_judge_usd": 0.0,
            "judge": {},
            "tags": s.get("tags", []),
            "world_addresses": sorted(world.addresses),
        }
        return ok, scores, outputs
    finally:
        if run is not None and callable(close := getattr(run.assistant, "close", None)):
            close()
        shutil.rmtree(home, ignore_errors=True)
