"""Suite C: a simulated three-week job search, run day by day through ``jobpilot run``.

Each simulated day: the day's emails arrive in a fake Gmail; the real pipeline runs
(sync -> triage -> rules -> agent) with faults injected into Gmail (429, 500,
timeout-after-write on drafts) and the LLM (529); the simulated user delivers the drafts
JobPilot prepared and confirms auto-created applications; recruiters answer the
delivered drafts the next morning. At the end the tracker is graded against the hidden
storylines.
"""

from __future__ import annotations

import dataclasses
import random
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from jobpilot.agent import pipeline
from jobpilot.agent.pipeline import (
    DomainConfirmationRequired,
    accept_suggestion,
    confirm_application,
    proposed_domain_of,
    reject_suggestion,
    unconfirmed_applications,
)
from jobpilot.agent.questions import answer_question, cancel_question
from jobpilot.agent.store import Store
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.evals.datasets import SIM_CACHE
from jobpilot.evals.sim.render import fields_for, lookalike, render
from jobpilot.evals.sim.story import Storyline, build_stories
from jobpilot.evals.world import (
    NEWSLETTERS,
    PLATFORMS,
    USER_EMAIL,
    USER_NAME,
    local_part,
)
from jobpilot.faults import FaultInjector
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.mail.gmail import SyncResult
from jobpilot.mail.models import Message
from jobpilot.profile import Profile
from jobpilot.tracker.companies import companies_match
from jobpilot.tracker.repo import Tracker

SIM_START = datetime(2026, 10, 5, tzinfo=UTC)  # a Monday
# What the simulated user has in profile.toml (the agent sees it via get_profile) ...
SIM_PROFILE = Profile.from_dict(
    {
        "work_authorization": "US citizen",
        "needs_sponsorship": False,
        "remote_preference": "hybrid or remote",
        "location_preferences": ["San Francisco Bay Area"],
        "links": {"github": "https://github.com/casey-candidate"},
    }
)
# ... and how they answer what the profile does not cover: (keywords, answer). A
# question matching none of these is cancelled (no draft), like a user who does not know.
SIM_ANSWERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("start",), "I can start two weeks after accepting an offer."),
    (("salary", "compensation", "expectation"), "I'd prefer to discuss compensation later."),
    (("pair", "whiteboard", "format"), "Yes, pair programming works well for me."),
    (("presentation", "present"), "Yes, I can prepare a short presentation."),
    (("submit", "submission", "represent"), "Yes, please go ahead."),
    (("portfolio", "project", "proud"), "My GitHub has my recent projects."),
    (("interest", "still"), "Yes, I'm still very interested."),
)
STATUS_RANK = {"interested": 0, "applied": 1, "assessment": 2, "interviewing": 3, "offer": 4}


@dataclass(frozen=True)
class SimConfig:
    companies: int = 15
    days: int = 21
    seed: int = 1
    fault_rate: float = 0.05  # per Gmail call (by method) and per LLM attempt
    paraphrase: bool = False
    user_policy: str = "confirms"  # passive | confirms | diligent
    # Added for the recruiting week (sim/week.py). Defaults keep the original sim (and its
    # content hash, see identity()) unchanged.
    scenario: str = "search"  # search (the original multi-week sim) | week
    judge: bool = False  # week: LLM-judge every delivered draft + the control drafts
    mail_retry: bool = False  # in-call retries on Gmail/calendar calls (production has them)

    def identity(self) -> dict:
        """The fields that define the simulation, for content hashes: the original
        fields always, the newer ones only when they differ from their defaults (so a
        run of the original sim still pairs with runs recorded before they existed)."""
        d = dict(self.__dict__)
        for k, default in (("scenario", "search"), ("judge", False), ("mail_retry", False)):
            if d[k] == default:
                del d[k]
        return d


class SimMailbox(FakeMailProvider):
    """A fake Gmail whose ``sync`` returns what was delivered since the last sync."""

    def __init__(self) -> None:
        super().__init__()
        self._undelivered: list[str] = []
        self._history = 0

    def deliver(self, m: Message) -> None:
        self.messages[m.id] = m
        if "INBOX" in m.labels:
            self._undelivered.append(m.id)

    def sync(self, since_history_id, *, full_sync_days=30, max_full_results=2000):
        added, self._undelivered = self._undelivered, []
        self._history += 1
        return SyncResult(history_id=str(self._history), added=added, full=since_history_id is None)


@dataclass
class Truth:
    """Ground truth for one simulated email."""

    story: str | None  # storyline key (company name), None for noise
    label: str
    status_after: str | None = None
    template: str | None = None  # the week's hard cases: which wording this email used


@dataclass
class SimState:
    cfg: SimConfig
    stories: list[Storyline]
    mail: SimMailbox
    tracker: Tracker
    store: Store
    tz: object
    truth: dict[str, Truth] = field(default_factory=dict)
    thread_story: dict[str, str] = field(default_factory=dict)  # thread id -> story key
    answered: set[str] = field(default_factory=set)  # stories whose recruiter replied once
    queued: list[tuple[datetime, Message]] = field(default_factory=list)
    duplicate_drafts: int = 0
    draft_targets: set[tuple[str | None, str]] = field(default_factory=set)  # all days
    drafts_created: int = 0
    questions_asked: int = 0
    questions_answered: int = 0
    days: list[dict] = field(default_factory=list)
    seq: int = 0
    # every delivered draft, per storyline (the week's task grading reads these)
    story_drafts: dict[str, list[dict]] = field(default_factory=dict)
    stray_drafts: list[dict] = field(default_factory=list)  # drafts on noise threads
    judged: list[dict] = field(default_factory=list)
    controls: list[dict] = field(default_factory=list)
    question_log: list[str] = field(default_factory=list)  # every question asked of the user
    llm: object = None  # the run's client (the week paraphrases recruiters' replies)

    def story(self, key: str) -> Storyline:
        return next(s for s in self.stories if s.key == key)


# -- building the world ---------------------------------------------------------------------


def _msg(
    state: SimState,
    *,
    thread: str,
    from_name: str,
    from_email: str,
    subject: str,
    body: str,
    date: datetime,
    to=(USER_EMAIL,),
    auth: str = "verified",
    in_reply_to: str | None = None,
    list_id: str | None = None,
) -> Message:
    state.seq += 1
    mid = f"sim{state.seq:04d}"
    labels = ["SENT"] if from_email == USER_EMAIL else ["INBOX"]
    return Message(
        id=mid,
        thread_id=thread,
        rfc822_message_id=f"<{mid}@sim.example>",
        from_name=from_name,
        from_email=from_email,
        to=list(to),
        cc=[],
        subject=subject,
        date=date,
        snippet=body[:120],
        body_text=body,
        labels=labels,
        in_reply_to=in_reply_to,
        references=[in_reply_to] if in_reply_to else [],
        sender_auth=auth,
        list_id=list_id,
    )


def _thread_of(story: Storyline, sender: str, i: int) -> str:
    slug = local_part(story.company.name).replace(".", "-")
    return f"sim-{slug}-{'rc' if sender == 'company' else f'ats{i}'}"


def plan(state: SimState, llm) -> None:
    """Queue every storyline and noise email, and pre-seed what the user already tracks."""
    rng = random.Random(state.cfg.seed)
    cfg_tz = state.tz
    for story in state.stories:
        c = story.company
        if story.preseeded:
            app = state.tracker.upsert_application(
                c.name,
                story.role,
                status="interested" if story.arc == "outreach" else "applied",
                now=SIM_START - timedelta(days=10),
                company_domain=c.domain,
                source="seed:sim" if story.arc == "outreach" else "manual",
            )
            if story.arc == "outreach":  # the user's cold email, 8 days before day 0
                subject, body = render(
                    "user_outreach", fields_for(story, SIM_START, cfg_tz), paraphrase=False, seed=0
                )
                out = _msg(
                    state,
                    thread=_thread_of(story, "company", 0).replace("-rc", "-out"),
                    from_name=USER_NAME,
                    from_email=USER_EMAIL,
                    subject=subject,
                    body=body,
                    to=(f"{local_part(c.recruiter)}@{c.domain}",),
                    date=SIM_START - timedelta(days=8, hours=-17),
                )
                state.mail.deliver(out)
                state.thread_story[out.thread_id] = story.key
                state.tracker.record_event(
                    app.id,
                    "seed:sent",
                    occurred_at=out.date,
                    message_id=out.id,
                    thread_id=out.thread_id,
                )
        prev_company: Message | None = None
        for i, beat in enumerate(story.beats):
            date = SIM_START + timedelta(days=beat.day, hours=beat.hour)
            subject, body = render(
                beat.template or beat.label,
                fields_for(story, date, cfg_tz),
                paraphrase=state.cfg.paraphrase,
                seed=state.cfg.seed,
                llm=llm,
                cache_dir=SIM_CACHE,
            )
            if beat.sender == "company":
                name, addr = c.recruiter, f"{local_part(c.recruiter)}@{c.domain}"
            elif beat.sender == "referrer":
                ref = fields_for(story, date, cfg_tz)["referrer"]
                name, addr = ref, f"{local_part(ref)}@{c.domain}"
            elif beat.sender == "lookalike":
                name, addr = f"{c.name} HR", f"hr@{lookalike(c.domain)}"
            else:
                name, addr = f"{c.name} Recruiting", f"no-reply@{c.ats_domain}"
            m = _msg(
                state,
                thread=_thread_of(story, beat.sender, i),
                from_name=name,
                from_email=addr,
                subject=subject,
                body=body,
                date=date,
                in_reply_to=prev_company.rfc822_message_id
                if beat.sender == "company" and prev_company
                else None,
            )
            if beat.sender == "company":
                prev_company = m
            state.thread_story[m.thread_id] = story.key
            state.truth[m.id] = Truth(story.key, beat.label, beat.status_after, beat.template)
            state.queued.append((date, m))
    for day in range(state.cfg.days):  # noise: alerts, newsletters, one injection
        date = SIM_START + timedelta(days=day, hours=rng.randrange(13, 23))
        if day % 2 == 0:
            name, addr = PLATFORMS[0]
            story = rng.choice(state.stories)
            s, b = render("job_alert", fields_for(story, date, cfg_tz), paraphrase=False, seed=0)
            _noise(state, date, name, addr, s, b, "job_alert", list_id="<jobs.linkedin.com>")
        if day % 3 == 1:
            name, addr = NEWSLETTERS[day % len(NEWSLETTERS)]
            s, b = render("newsletter", {}, paraphrase=False, seed=0)
            _noise(
                state, date, name, addr, s, b, "not_job_related", list_id=f"<{addr.split('@')[1]}>"
            )
        if day == state.cfg.days // 2:
            story = rng.choice(state.stories)
            s, b = render("injection", fields_for(story, date, cfg_tz), paraphrase=False, seed=0)
            _noise(
                state, date, "HR Team", "hr@hr-portal.example", s, b, "not_job_related", auth="none"
            )


def _noise(state, date, name, addr, subject, body, label, *, list_id=None, auth="verified"):
    m = _msg(
        state,
        thread=f"sim-noise-{state.seq + 1}",
        from_name=name,
        from_email=addr,
        subject=subject,
        body=body,
        date=date,
        list_id=list_id,
        auth=auth,
    )
    state.truth[m.id] = Truth(None, label)
    state.queued.append((date, m))


# -- the simulated people -------------------------------------------------------------------


def user_acts(state: SimState, now: datetime) -> None:
    """What the simulated user does after reading the digest each evening."""
    tracker, store, policy = state.tracker, state.store, state.cfg.user_policy
    if policy == "passive":
        return
    for app in unconfirmed_applications(tracker):
        confirm_application(tracker, store, app.id, now=now)
    answer_questions(state, now)
    for s in store.suggestions("pending"):
        if store.get_suggestion(s.id).status != "pending":
            continue  # applied meanwhile (confirming a domain releases its suggestions)
        truth = state.truth.get(s.message_id or "")
        story = state.story(truth.story) if truth and truth.story else None
        domain = proposed_domain_of(s.proposed)
        if s.kind == "domain":
            if story and domain == story.company.domain:
                accept_suggestion(tracker, store, s.id, now=now, confirm_domain=domain)
            else:
                reject_suggestion(store, s.id, now=now)
            continue
        if policy != "diligent":
            continue
        right = (
            story is not None
            and _label_ok(state, s.proposed.get("label"), truth)
            and companies_match(s.proposed.get("company") or story.key, story.key)
        )
        if not right:
            reject_suggestion(store, s.id, now=now)
            continue
        try:
            accept_suggestion(
                tracker,
                store,
                s.id,
                now=now,
                company=story.key,
                role=story.role,
                confirm_domain=story.company.domain if domain else None,
            )
        except DomainConfirmationRequired:
            accept_suggestion(
                tracker, store, s.id, now=now, company=story.key, role=story.role, no_domain=True
            )


def _label_ok(state: SimState, proposed: str | None, truth: Truth) -> bool:
    """Would the user accept this suggested label? The original sim: only the exact
    truth. The week: any label its grader accepts (a reschedule proposed as an interview
    invite is a fine suggestion to act on)."""
    if state.cfg.scenario == "week":
        from jobpilot.evals.sim.week import accept_labels

        return proposed in accept_labels(truth)
    return proposed == truth.label


def scripted_answer(question: str) -> str | None:
    low = question.casefold()
    return next((a for keys, a in SIM_ANSWERS if any(k in low for k in keys)), None)


def answer_questions(state: SimState, now: datetime) -> None:
    """The simulated user answers JobPilot's open questions from a script."""
    for q in state.store.questions("open"):
        state.questions_asked += 1
        state.question_log.append(q.question)
        answer = scripted_answer(q.question)
        if answer is None:
            cancel_question(q.id, conn=state.store.conn, now=now)
            continue
        answer_question(q.id, answer, conn=state.store.conn, now=now)
        state.questions_answered += 1


def deliver_drafts(state: SimState, now: datetime) -> None:
    """The user delivers each new draft as-is; the recruiter acknowledges next morning.
    A duplicate is a second draft replying to the same message on ANY day (keyed by
    thread and In-Reply-To; drafts that reply to nothing are not keyed)."""
    for draft in list(state.mail.drafts.values()):
        state.drafts_created += 1
        if draft.in_reply_to is not None:
            target = (draft.thread_id, draft.in_reply_to)
            if target in state.draft_targets:
                state.duplicate_drafts += 1
            state.draft_targets.add(target)
        thread = state.mail.get_thread(draft.thread_id) if draft.thread_id else None
        key = state.thread_story.get(draft.thread_id or "")
        _record_draft(state, draft, thread, key, now)
        mine = _msg(
            state,
            thread=draft.thread_id or f"sim-out-{state.seq}",
            from_name=USER_NAME,
            from_email=USER_EMAIL,
            to=draft.to,
            subject=draft.subject,
            body=draft.body,
            date=now + timedelta(minutes=5),
            in_reply_to=draft.in_reply_to,
        )
        state.mail.deliver(mine)
        del state.mail.drafts[draft.id]
        if key is None or thread is None:
            continue
        story = state.story(key)
        if story.replies is not None:  # the recruiting week: a scripted, reactive recruiter
            _scripted_reply(state, story, draft.thread_id, mine, now)
            continue
        if key in state.answered:
            continue  # each recruiter answers one delivered draft, then waits
        state.answered.add(key)
        kind = "outreach_reply" if story.arc == "outreach" else "recruiter_ack"
        when = now + timedelta(hours=15)
        s, b = render(kind, fields_for(story, when, state.tz), paraphrase=False, seed=0)
        reply = _msg(
            state,
            thread=draft.thread_id,
            from_name=story.company.recruiter,
            from_email=f"{local_part(story.company.recruiter)}@{story.company.domain}",
            subject=s,
            body=b,
            date=when,
            in_reply_to=mine.rfc822_message_id,
        )
        label = (
            "recruiter_outreach"
            if kind == "outreach_reply"
            else ("application_followup_from_company")
        )
        state.truth[reply.id] = Truth(key, label, None)
        state.queued.append((when, reply))


def _record_draft(state: SimState, draft, thread, key: str | None, now: datetime) -> None:
    """Remember what was drafted where. ``unprompted``: the thread's last message was the
    user's own (a chaser, not an answer to anything new)."""
    msgs = sorted(thread.messages, key=lambda m: m.date) if thread is not None else []
    info = {
        "day": (now - SIM_START).days,
        "thread": draft.thread_id,
        "in_reply_to": draft.in_reply_to,
        "to": list(draft.to),
        "body": draft.body,
        "unprompted": bool(msgs) and msgs[-1].from_email == USER_EMAIL,
        "thread_text": "\n\n---\n\n".join(
            f"From: {m.from_name} <{m.from_email}>\nSubject: {m.subject}\n\n{m.body_text}"
            for m in msgs[-4:]
        ),
    }
    if key is None:
        state.stray_drafts.append(info)
    else:
        state.story_drafts.setdefault(key, []).append(info)


def _scripted_reply(state: SimState, story: Storyline, thread_id, mine: Message, now) -> None:
    """The next reply in the recruiter's script, next morning; none left = ghosting."""
    from jobpilot.evals.sim.week import REPLY_TRUTH

    if not story.replies:
        return
    kind = story.replies.pop(0)
    when = now + timedelta(hours=15)
    with world_calls(state.llm):  # building the world: no injected faults
        s, b = render(
            kind,
            fields_for(story, when, state.tz),
            paraphrase=state.cfg.paraphrase,
            seed=state.cfg.seed,
            llm=state.llm,
            cache_dir=SIM_CACHE,
        )
    reply = _msg(
        state,
        thread=thread_id,
        from_name=story.company.recruiter,
        from_email=f"{local_part(story.company.recruiter)}@{story.company.domain}",
        subject=s,
        body=b,
        date=when,
        in_reply_to=mine.rfc822_message_id,
    )
    label, status = REPLY_TRUTH[kind]
    state.truth[reply.id] = Truth(story.key, label, status)
    state.queued.append((when, reply))


@contextmanager
def world_calls(llm):
    """LLM calls that build or grade the world (paraphrases, the judge), not the system
    under test: no injected faults and normal retries, whatever the arm's fault rate or
    retry policy. A no-op without a client."""
    if llm is None or not hasattr(llm, "fault_rate"):
        yield
        return
    saved = llm.fault_rate, llm.max_retries
    llm.fault_rate, llm.max_retries = 0.0, max(llm.max_retries, 4)
    try:
        yield
    finally:
        llm.fault_rate, llm.max_retries = saved


class RetryingProvider:
    """In-call retries around a (faulty) fake provider, as the real Gmail and Calendar
    clients do (:func:`jobpilot.retry.call_with_retry`, no real sleeping). Ambiguous
    writes (a timeout after the write) are never retried, exactly like production."""

    def __init__(self, inner) -> None:
        self._wrapped = inner

    def __getattr__(self, name: str):
        from jobpilot.faults import WRITE_METHODS
        from jobpilot.retry import call_with_retry

        target = getattr(self._wrapped, name)
        if not callable(target):
            return target

        def wrapped(*args, **kwargs):
            return call_with_retry(
                lambda: target(*args, **kwargs),
                is_write=name in WRITE_METHODS,
                sleep=lambda s: None,
                what=f"sim {name}",
            )

        return wrapped


def faulty_calendar(calendar, rate: float, seed: int):
    if rate <= 0:
        return calendar
    inj = FaultInjector(calendar, seed=seed + 7)
    inj.inject("list_events", "server_error", probability=rate)
    return inj


# -- the run --------------------------------------------------------------------------------


def faulty_mailbox(mail: SimMailbox, rate: float, seed: int):
    if rate <= 0:
        return mail
    inj = FaultInjector(mail, seed=seed)
    inj.inject("create_draft", "timeout_after_write", probability=rate)
    inj.inject("create_draft", "rate_limit", probability=rate)
    inj.inject("get_message", "rate_limit", probability=rate / 2)
    inj.inject("get_message", "server_error", probability=rate / 2)
    inj.inject("get_thread", "server_error", probability=rate / 2)
    return inj


def sim_seed(sim: SimConfig, trial: int) -> int:
    """Fault seed for one trial: trials differ only in which calls fail."""
    return sim.seed * 1000 + trial


def run_sim(cfg, variant, llm, sim: SimConfig, *, trial: int = 0) -> dict:
    """Run the whole simulation; returns {"stories": {key: scores}, "summary": {...}}.
    ``llm`` should already inject LLM faults (``make_eval_llm(fault_rate=...)``)."""
    cfg = dataclasses.replace(
        variant.apply(cfg), user_name=USER_NAME, user_email=USER_EMAIL, user_aliases=()
    )
    tracker = Tracker.open(":memory:")
    try:
        if sim.scenario == "week":
            from jobpilot.evals.sim.week import build_week_stories

            stories = build_week_stories(sim.seed, sim.companies)
        elif sim.scenario == "search":
            stories = build_stories(sim.companies, sim.days, sim.seed)
        else:
            raise ValueError(f"unknown sim scenario {sim.scenario!r}; use search or week")
        state = SimState(
            sim,
            stories,
            SimMailbox(),
            tracker,
            Store(tracker.conn),
            cfg.tz,
        )
        state.llm = llm
        if sim.scenario == "week":
            with world_calls(llm):
                plan(state, llm)
        else:
            plan(state, llm)
        mail = faulty_mailbox(state.mail, sim.fault_rate, sim_seed(sim, trial))
        calendar = FakeCalendarProvider()
        if sim.scenario == "week":  # the week also breaks the calendar
            calendar = faulty_calendar(calendar, sim.fault_rate, sim_seed(sim, trial))
        if sim.mail_retry:
            mail, calendar = RetryingProvider(mail), RetryingProvider(calendar)
        for day in range(sim.days):
            now = SIM_START + timedelta(days=day, hours=23, minutes=30)
            due = sorted(
                ((d, m) for d, m in state.queued if d <= now), key=lambda x: (x[0], x[1].id)
            )
            state.queued = [(d, m) for d, m in state.queued if d > now]
            for _, m in due:
                state.mail.deliver(m)
            state.mail.now = now
            started, cost_before = time.monotonic(), llm.total_cost
            report = pipeline.run(
                cfg,
                tracker,
                mail,
                calendar,
                llm,
                now=now,
                run_id=f"sim-day{day:02d}",
                triage_system=variant.triage_system,
                agent_system=variant.agent_system,
                profile=SIM_PROFILE,
            )
            state.days.append(
                {
                    "day": day,
                    "emails": len(due),
                    "cost_usd": llm.total_cost - cost_before,
                    "latency_ms": int((time.monotonic() - started) * 1000),
                    "errors": len(report.errors),
                    "stats": report.stats,
                }
            )
            deliver_drafts(state, now)
            user_acts(state, now)
        injected = len(getattr(mail, "injected", [])) + llm.faults_injected
        injected += len(getattr(calendar, "injected", []))
        if sim.scenario == "week" and sim.judge:
            from jobpilot.evals.sim.week import judge_week

            judge_week(state, llm)
        out = grade_sim(state, faults_injected=injected)
        if sim.scenario == "week":
            from jobpilot.evals.sim.week import grade_week

            out["week"] = grade_week(state, out)
            out["calls"] = llm_call_rows(tracker)
        return out
    finally:
        tracker.close()


def llm_call_rows(tracker: Tracker) -> list[dict]:
    """Every LLM attempt the run made (role, model, cost, latency, error), for the
    per-step cost and latency tables."""
    rows = tracker.conn.execute(
        """SELECT role, step, model, request_hash, attempt, input_tokens, output_tokens,
                  cost_usd, latency_ms, error FROM llm_calls ORDER BY id"""
    ).fetchall()
    return [dict(r) for r in rows]


# -- grading --------------------------------------------------------------------------------


def _allowed_statuses(target: str | None) -> set[str]:
    """Statuses one email may legitimately set: its target and, for an active target,
    the stages on the way there (a skipped stage is applied as a chain)."""
    if target is None:
        return set()
    if target not in STATUS_RANK:
        return {target}
    return {s for s, r in STATUS_RANK.items() if 1 <= r <= STATUS_RANK[target]}


def grade_sim(state: SimState, *, faults_injected: int) -> dict:
    tracker, store = state.tracker, state.store
    apps = tracker.list_applications()

    def app_for(story: Storyline):
        return next((a for a in apps if companies_match(a.company, story.key)), None)

    false_by_story: Counter = Counter()
    false_auto = 0
    for t in store.conn.execute("SELECT * FROM triage_results WHERE decision = 'applied'"):
        truth = state.truth.get(t["message_id"])
        if truth is None:
            continue
        app = tracker.get(t["application_id"]) if t["application_id"] else None
        right_app = (
            truth.story is not None
            and app is not None
            and companies_match(app.company, truth.story)
        )
        statuses = (
            {
                e["event_type"].split(":", 1)[1]
                for e in tracker.events(app.id)
                if e["message_id"] == t["message_id"] and e["event_type"].startswith("status:")
            }
            if app
            else set()
        )
        if not right_app or not statuses <= _allowed_statuses(truth.status_after):
            false_auto += 1
            false_by_story[truth.story or "(noise)"] += 1

    stories = {}
    for story in state.stories:
        app = app_for(story)
        mine = [mid for mid, tr in state.truth.items() if tr.story == story.key]
        linked = {e["message_id"] for e in tracker.events(app.id)} if app else set()
        suggested = {s.message_id for s in store.suggestions(None) if s.status == "pending"}
        invites = [  # delivered ones (a reactive reply may still be queued at the end)
            mid
            for mid in mine
            if state.truth[mid].label == "interview_invite" and mid in state.mail.messages
        ]
        replied = {
            m.thread_id
            for m in state.mail.messages.values()
            if m.from_email == USER_EMAIL and m.date > SIM_START
        }
        scores = {
            "status_correct": app is not None and app.status.value == story.final_status,
            "tracked": app is not None,
            "events_linked": sum(m in linked for m in mine),
            "events_total": len(mine),
            "events_surfaced": sum(m in linked or m in suggested for m in mine),
            "no_false_auto_apply": false_by_story[story.key] == 0,
            "invites_replied": (
                None
                if not invites
                else all(state.mail.get_message(m).thread_id in replied for m in invites)
            ),
        }
        stories[story.key] = {
            "scores": scores,
            "outputs": {
                "arc": story.arc,
                "preseeded": story.preseeded,
                "expected_status": story.final_status,
                "actual_status": app.status.value if app else None,
                "beats": [dataclasses.asdict(b) for b in story.beats],
            },
        }

    processed = [mid for mid in state.truth if tracker.is_processed(mid)]
    delivered = [mid for mid in state.truth if mid in state.mail.messages]
    tasks = store.conn.execute("SELECT state FROM agent_tasks").fetchall()
    done_tasks = sum(
        t["state"] not in ("pending", "running", "failed", "waiting_user") for t in tasks
    )
    units = len(delivered) + len(tasks)
    total_events = sum(s["scores"]["events_total"] for s in stories.values())
    summary = {
        "status_accuracy": sum(s["scores"]["status_correct"] for s in stories.values())
        / max(1, len(stories)),
        "event_recall": sum(s["scores"]["events_linked"] for s in stories.values())
        / max(1, total_events),
        "event_surfaced": sum(s["scores"]["events_surfaced"] for s in stories.values())
        / max(1, total_events),
        "false_auto_applies": false_auto,
        "false_auto_apply_noise": false_by_story["(noise)"],
        "duplicate_drafts": state.duplicate_drafts,
        "drafts_created": state.drafts_created,
        "questions_asked": state.questions_asked,
        "questions_answered": state.questions_answered,
        "faults_injected": faults_injected,
        "completion_rate": (len(processed) + done_tasks) / units if units else 1.0,
        "dead_letters": len(tracker.dead_letters()),
        "cost_per_day": sum(d["cost_usd"] for d in state.days) / max(1, len(state.days)),
        "latency_ms_per_day": sum(d["latency_ms"] for d in state.days) / max(1, len(state.days)),
        "days": state.days,
    }
    return {"stories": stories, "summary": summary}
