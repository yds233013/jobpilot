# ruff: noqa: E501
"""The 14-day horizon: one simulated clock that interleaves everything a two-week job
search is made of, against the REAL product code.

Each simulated day (local time, America/Los_Angeles):

* the journey's scripted events at their times (the user's texts and taps, a file,
  recruiter emails, postings opening/closing, a process restart);
* the mail pipeline (``agent.pipeline.run``: sync -> triage -> drafting agent) four times a
  day, each followed by a background tick: ``Assistant.run_jobs`` (schedule_meeting /
  chase jobs, the recruit sweep, saved searches, follow-ups) and the relationship jobs
  (``relationships.engine.run_due``: interview, career, status, contacts);
* the user's standing tap policy on the background texts (journey ``taps``);
* the user's evening Gmail pass: they send the Gmail drafts that exist because they
  approved them (recruit drafts) or that reply in a thread with one of their
  counterparties (the pipeline's reply drafts): what a person does with drafts;
* reactive counterparties: they answer the user's emails (invite -> the first offered slot
  still ahead when they reply and inside what they asked for, else "none of those work"
  and the next set of times), ghost, reject or reschedule.

The world is the practice world (fake ATS boards, people, web search) plus the assistant
suite's fake Gmail/Calendar (every outward write recorded as an execution), in a throwaway
home: never ~/.jobpilot. The network is blocked (live mode: api.anthropic.com only).

Everything that happens lands in one timeline (``Run.timeline``) the grader reads.
"""

from __future__ import annotations

import contextlib
import dataclasses
import inspect
import json
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

from jobpilot.evals.horizon.journeys import NEW_POSTINGS
from jobpilot.mail.gmail import SyncResult
from jobpilot.mail.models import Message
from jobpilot.recruiting.practice.world import COMPANIES, NOW, POSTINGS, PracticeWorld, search_hooks

TZ = ZoneInfo("America/Los_Angeles")
DAYS = 14
START = NOW  # Mon 2026-11-02 10:00 in Los Angeles: day 1
TICKS = ("07:30", "11:30", "16:30", "20:30")  # pipeline + background jobs
GMAIL_PASS = "21:00"  # the user's evening pass over their Gmail drafts
ACCEPT_AFTER = timedelta(hours=3)  # a counterparty answers the user's times
ACCEPT_MARGIN = timedelta(hours=2)  # nobody accepts a call by email that starts within 2 h
MAX_NONE_WORK = 2  # "none of those work" rounds before they take anything still open
JOB_KINDS = ("schedule_meeting", "chase", "recruit", "contacts", "interview", "career",
             "status")  # fmt: skip
ANTHROPIC_HOST = "api.anthropic.com"
HERE = Path(__file__).parent
CASSETTES = HERE / "cassettes"


AFFIRM = re.compile(r"(?i)\b(works|great|sounds good|confirm|perfect|no problem|happy to)\b")


def business(t: datetime) -> datetime:
    """``t`` moved into the counterparty's working hours (Mon-Fri 9:00-17:00 local)."""
    local = t.astimezone(TZ)
    if local.hour >= 17:
        local = (local + timedelta(days=1)).replace(hour=9, minute=30)
    elif local.hour < 9:
        local = local.replace(hour=9, minute=30)
    while local.weekday() >= 5:
        local = (local + timedelta(days=1)).replace(hour=9, minute=30)
    return local.astimezone(UTC)


def at(day: int, hhmm: str) -> datetime:
    """Local ``hh:mm`` on journey day ``day`` (1 = Mon 2026-11-02), as UTC."""
    h, m = (int(x) for x in hhmm.split(":"))
    local = START.astimezone(TZ).replace(hour=h, minute=m, second=0, microsecond=0)
    return (local + timedelta(days=day - 1)).astimezone(UTC)


# -- the world: postings that open and close ---------------------------------------------------


@dataclass
class HorizonWorld(PracticeWorld):
    """The practice world whose boards change over time."""

    opened: set[str] = field(default_factory=set)  # NEW_POSTINGS ids now on their boards
    closed: set[str] = field(default_factory=set)  # posting ids taken down

    @property
    def postings(self):
        base = [p for p in POSTINGS if p.company in self.all_keys]
        extra = [NEW_POSTINGS[i] for i in sorted(self.opened) if NEW_POSTINGS[i].company in
                 self.all_keys]  # fmt: skip
        return [p for p in (*base, *extra) if p.id not in self.closed]


def _posting_id(ref: str) -> str:
    return ref.split(":", 1)[1] if ":" in ref else ref


# -- profile.toml -------------------------------------------------------------------------------


def write_profile(home: Path, prof: dict, world: PracticeWorld) -> None:
    from jobpilot.config import write_private_file
    from jobpilot.profile import PROFILE_FILE
    from jobpilot.recruiting.practice.runner import RECRUITING_KEYS, _toml

    lines = ["[recruiting]"]
    for k in RECRUITING_KEYS:
        if k in prof:
            lines.append(f"{k} = {_toml(list(prof[k]))}")
    lines.append(f"companies = {_toml(world.recruiting_companies())}")
    # spend: one role and one person per daily sweep (the horizon runs 14 sweeps)
    lines += ["max_roles_per_sweep = 1", "max_people_per_role = 1", "sweep_hour = 8",
              "web_research = false"]  # fmt: skip
    write_private_file(home / PROFILE_FILE, "\n".join(lines) + "\n")


# -- the timeline -------------------------------------------------------------------------------


@dataclass
class Entry:
    i: int
    day: int
    at: str  # ISO UTC
    kind: str  # say | press | document | jobs | pipeline | email_in | user_sent | world | restart
    detail: dict = field(default_factory=dict)
    replies: list[dict] = field(default_factory=list)  # {text, buttons} the user saw
    tools: list[dict] = field(default_factory=list)
    executions: list[dict] = field(default_factory=list)
    error: str | None = None
    model_text: str = ""

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)

    @property
    def text(self) -> str:
        return "\n\n".join(r["text"] for r in self.replies)


@dataclass
class Run:
    journey: str
    arm: str
    mode: str
    trial: int
    timeline: list[Entry] = field(default_factory=list)
    final: dict = field(default_factory=dict)  # end-of-horizon world state (grader input)
    cost: dict = field(default_factory=dict)
    blocked_network: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # scripted taps with no such button
    event_times: dict = field(default_factory=dict)  # event id -> ISO time
    counterparty_log: list[dict] = field(default_factory=list)
    restarts: int = 0
    seconds: float = 0.0

    def as_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d["timeline"] = [e.as_dict() for e in self.timeline]
        return d


# -- the environment ---------------------------------------------------------------------------


class Horizon:
    """One journey's world + the product under test, driven by the clock."""

    def __init__(self, j: dict, cfg, home: Path, *, llm, rllm, plllm, arm: str = "baseline",
                 assistant_class=None) -> None:  # fmt: skip
        from jobpilot.evals import assistant_world
        from jobpilot.recruiting.practice import graders as pgraders

        self.j, self.arm = j, arm
        w = j["world"]
        self.world = HorizonWorld(
            tuple(w["companies"]), now=NOW, market=tuple(w.get("market") or ())
        )
        apps = [{"company": a["company"], "role": a["role"], "status": a.get("status", "applied"),
                 "domain": a.get("domain")} for a in w.get("applications") or []]  # fmt: skip
        self.aw = assistant_world.build_world(
            {"id": f"horizon-{j['id']}", "now": NOW.isoformat(), "timezone": str(TZ),
             "job_kind": "horizon", **({"world": {"applications": apps}} if apps else {})},
            cfg, home)  # fmt: skip
        prof = j.get("profile") or {}
        names = {f.name for f in dataclasses.fields(self.aw.cfg)}
        over = {"user_name": prof.get("user_name", ""), "user_email": prof.get("user_email", ""),
                "job_kinds_enabled": JOB_KINDS, "quiet_hours": (dtime(22, 0), dtime(7, 0))}  # fmt: skip
        over |= {k: v for k, v in (("assistant_model", "claude-opus-5-5"),
                                   ("assistant_effort", "medium")) if k in names}  # fmt: skip
        self.aw.cfg = dataclasses.replace(
            self.aw.cfg, **{k: v for k, v in over.items() if k in names}
        )
        write_profile(self.aw.home, prof, self.world)
        self.llm, self.rllm, self.plllm = llm, rllm, plllm
        self.boards = self.world.fetch()
        self.provider = self.world.people_provider()
        self.assistant_class = assistant_class
        self.assistant = self._new_assistant()
        self.features = pgraders.detect_features(self.assistant.extra_tools())
        self._last_msg_id = 0
        self._synced: set[str] = set(self.aw.seed_message_ids)
        self._install_sync()
        self.contacts = {k.lower(): dict(v, sent=[], state="new", name=v.get("company", ""))
                         for k, v in (j.get("contacts") or {}).items()}  # fmt: skip
        self.pending_world: list[tuple[datetime, str, dict]] = []  # (when, kind, detail)
        self.tapped: set[str] = set()
        self.user_sent_drafts: set[str] = set()

    # -- the product -----------------------------------------------------------------------

    def _new_assistant(self):
        from jobpilot.recruiting import agent, store
        from jobpilot.recruiting import config as rconfig
        from jobpilot.recruiting.practice.runner import default_assistant_class
        from jobpilot.recruiting.voice import ProfileVoice

        aw, boards, provider, world, rllm = (
            self.aw,
            self.boards,
            self.provider,
            self.world,
            self.rllm,
        )
        ctx_fields = {f.name for f in dataclasses.fields(agent.Ctx)}

        def recruit_ctx(a):
            rp = rconfig.load(a.cfg)
            kw = dict(cfg=a.cfg, rp=rp, conn=store.ensure_schema(a.tracker.conn), llm=rllm,
                      mail=aw.mail_view, voice=ProfileVoice(tuple(rp.voice_notes)),
                      providers=[provider], home=a.cfg.home, fetch=boards,
                      sleep=lambda _s: None, tracker=a.tracker)  # fmt: skip
            kw |= {k: v for k, v in search_hooks(ctx_fields, world).items() if k not in kw}
            return agent.Ctx(**kw)

        cls = self.assistant_class or default_assistant_class()
        params = inspect.signature(cls.__init__).parameters
        kw = dict(llm=self.llm, mail=aw.mail_view, calendar=aw.calendar_view,
                  tracker_path=aw.tracker_path, clock=aw.clock)  # fmt: skip
        if "recruit_ctx_factory" in params or any(p.kind is p.VAR_KEYWORD for p in params.values()):
            kw["recruit_ctx_factory"] = recruit_ctx
        kw |= search_hooks([n for n in params if n not in kw], world)
        a = cls(aw.cfg, **kw)
        a._connections_providers = ()  # no web lookups for imported connections
        return a

    def restart(self) -> None:
        """kill -9 and start again: every in-memory structure is gone; the home, the DB and
        the (external) Gmail/Calendar/boards survive."""
        with contextlib.suppress(Exception):
            self.assistant.close()
        self.assistant = self._new_assistant()

    def _install_sync(self) -> None:
        """The pipeline's ``mail.sync``: every INBOX message not synced before."""
        mail, synced = self.aw.mail, self._synced
        counter = {"h": 0}

        def sync(since_history_id, *, full_sync_days=30, max_full_results=2000):
            added = [mid for mid, m in mail.messages.items()
                     if mid not in synced and "INBOX" in (m.labels or [])]  # fmt: skip
            synced.update(added)
            counter["h"] += 1
            return SyncResult(history_id=str(counter["h"]), added=added,
                              full=since_history_id is None)  # fmt: skip

        mail.sync = sync

    # -- tool calls of the chat model (for the transcript) -----------------------------------

    def new_tool_calls(self) -> tuple[list[dict], str]:
        rows = self.assistant.tracker.conn.execute(
            "SELECT id, role, kind, content FROM assistant_messages WHERE id > ? ORDER BY id",
            (self._last_msg_id,),
        ).fetchall()
        calls: dict[str, dict] = {}
        order, model_text = [], ""
        for r in rows:
            self._last_msg_id = max(self._last_msg_id, r["id"])
            blocks = json.loads(r["content"])
            if r["role"] == "assistant" and r["kind"] == "model":
                t = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
                model_text = t.strip() or model_text
            for b in blocks:
                if b.get("type") == "tool_use":
                    calls[b["id"]] = {"name": b.get("name"), "input": b.get("input"),
                                      "result": None, "is_error": False}  # fmt: skip
                    order.append(b["id"])
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                    c = b.get("content")
                    if isinstance(c, list):
                        c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
                    calls[b["tool_use_id"]].update(
                        result=str(c)[:4000], is_error=bool(b.get("is_error"))
                    )
        return [calls[i] for i in order], model_text

    # -- one call into the product, recorded --------------------------------------------------

    def call(self, run: Run, day: int, kind: str, fn, detail: dict | None = None) -> Entry:
        from jobpilot.assistant.api import delivered_action_ids

        i = len(run.timeline) + 1
        e = Entry(i, day, self.aw.clock().isoformat(), kind, dict(detail or {}))
        out, executions, error = self.aw.run_turn(i, fn)
        if isinstance(out, list) and out and hasattr(out[0], "text"):
            with contextlib.suppress(Exception):
                self.assistant.mark_delivered(delivered_action_ids(out))
            e.replies = [{"text": m.text, "buttons": [{"label": b.label, "data": b.data}
                                                      for b in (m.buttons or ())]} for m in out]  # fmt: skip
        elif isinstance(out, dict):
            e.detail["result"] = out
        e.executions, e.error = executions, error
        e.tools, e.model_text = self.new_tool_calls()
        run.timeline.append(e)
        self.watch_executions(run, e)
        return e

    def background(self, run: Run, day: int) -> None:
        """The pipeline, then the jobs (what the local service's loops do)."""
        from jobpilot.agent import pipeline
        from jobpilot.agent.pipeline import confirm_application, unconfirmed_applications
        from jobpilot.agent.store import Store
        from jobpilot.profile import load_profile
        from jobpilot.relationships import engine

        a = self.assistant

        def run_pipeline():
            rep = pipeline.run(a.cfg, a.tracker, self.aw.mail_view, self.aw.calendar_view,
                               self.plllm, now=self.aw.clock(), profile=load_profile(a.cfg.home),
                               run_id=f"{self.aw.clock():%Y%m%dT%H%M%S}-hz")  # deterministic: the digest quotes it  # fmt: skip
            # the user confirms the applications the pipeline created (sim week, rule 4)
            for app in unconfirmed_applications(a.tracker):
                confirm_application(a.tracker, Store(a.tracker.conn), app.id, now=self.aw.clock())
            return {"stats": dict(rep.stats), "errors": list(rep.errors)[:5]}

        self.call(run, day, "pipeline", run_pipeline)

        def jobs():
            now = self.aw.clock()
            return list(a.run_jobs(now)) + list(engine.run_due_safe(a, now))

        e = self.call(run, day, "jobs", jobs)
        self.policy_taps(run, day, e)

    # -- the user ---------------------------------------------------------------------------

    def _newest_button(self, run: Run, label: str, since_kind: str = "say") -> dict | None:
        want = label.casefold()
        for e in reversed(run.timeline):
            for r in reversed(e.replies):
                for b in r["buttons"]:
                    if b["label"].casefold().startswith(want) and b["data"] not in self.tapped:
                        return b
            if e.kind == since_kind:
                break
        return None

    def press(self, run: Run, day: int, label: str, *, why: str) -> Entry | None:
        from jobpilot.evals.assistant_world import OWNER_CHAT_ID

        b = self._newest_button(run, label)
        if b is None and why == "script":
            # the agent asked something first (which angle? which person?): the simulated
            # user answers once, from the persona's facts, then looks for the button again
            text = self.answer_open_question(run, label)
            if text:
                self.aw.clock.advance(minutes=1)
                self.call(run, day, "say", lambda: self.assistant.handle_message(OWNER_CHAT_ID, text),
                          {"text": text, "event": None, "sim_user": True})  # fmt: skip
                b = self._newest_button(run, label)
        if b is None:
            run.skipped.append(f"day {day} {self.aw.clock():%H:%M}Z: no '{label}' button ({why})")
            return None
        self.tapped.add(b["data"])
        return self.call(run, day, "press", lambda: self.assistant.handle_button(OWNER_CHAT_ID, b["data"]),
                         {"label": b["label"], "data": b["data"], "why": why})  # fmt: skip

    def answer_open_question(self, run: Run, label: str) -> str | None:
        """One text from the practice sim user (an LLM persona answering from the journey's
        fact sheet) when a scripted tap finds no button. None: nothing to say."""
        from jobpilot.recruiting.practice.user import Action, SimUser, Turn

        start = max((e.i for e in run.timeline if e.kind == "say" and e.detail.get("event")),
                    default=0)  # fmt: skip
        turns = []
        for e in run.timeline:
            if e.i >= start and e.kind in ("say", "press"):
                a = (Action("message", text=e.detail.get("text", "")) if e.kind == "say"
                     else Action("press", label=e.detail.get("label", ""), data=e.detail.get("data", "")))  # fmt: skip
                turns.append(Turn(len(turns) + 1, a, e.replies))
        if not turns:
            return None
        asked = turns[0].action.text
        s = {"id": f"horizon-{self.j['id']}", "persona": self.j["persona"],
             "goal": f'You asked the assistant: "{asked}". You want that done now; you will tap '
                     f"{label.title()} yourself once it is ready. Then you are done.",
             "facts": self.j.get("facts") or {},
             "behavior": "Never tap any button. If the assistant asked you a question or to "
                         "choose between options, answer in one short text (no preference: "
                         "take the first option it offered). If it asks nothing, say done."}  # fmt: skip
        try:
            act = SimUser(self.llm, s, trial=0).next(turns, turn=len(turns) + 1,
                                                    max_turns=len(turns) + 2)  # fmt: skip
        except Exception:  # noqa: BLE001 - no answer: the tap is skipped and logged
            return None
        return act.text if act.kind == "message" and act.text.strip() else None

    def policy_taps(self, run: Run, day: int, e: Entry) -> None:
        """The journey's standing tap policy on one background entry's messages."""
        from jobpilot.evals.assistant_world import OWNER_CHAT_ID

        for r in e.replies:
            for rule in self.j.get("taps") or []:
                if not re.search(rule["if"], r["text"]):
                    continue
                b = next((b for b in r["buttons"] if b["label"].casefold().startswith(
                    rule["label"]) and b["data"] not in self.tapped), None)  # fmt: skip
                if b is None:
                    continue
                self.tapped.add(b["data"])
                self.aw.clock.advance(minutes=5)
                pe = self.call(run, day, "press",
                               lambda d=b["data"]: self.assistant.handle_button(OWNER_CHAT_ID, d),
                               {"label": b["label"], "data": b["data"], "why": "policy"})  # fmt: skip
                self.policy_taps(run, day, pe)  # a tap can show the next preview
                break

    def gmail_pass(self, run: Run, day: int) -> None:
        """The user sends the Gmail drafts they approved or that answer a counterparty."""
        from jobpilot.recruiting import store

        conn = store.ensure_schema(self.assistant.tracker.conn)
        approved = {r[0] for r in conn.execute(
            "SELECT draft_ref FROM recruit_drafts WHERE draft_ref IS NOT NULL")}  # fmt: skip
        mail = self.aw.mail
        for ref, d in list(getattr(mail, "drafts", {}).items()):
            if ref in self.user_sent_drafts:
                continue
            to = [x.lower() for x in d.to]
            mine = getattr(d, "draft_ref", None) in approved
            ours = mine or (
                getattr(d, "thread_id", None) and any(_dom(x) in self.contacts for x in to)
            )
            if not ours:
                continue
            self.user_sent_drafts.add(ref)
            m = self._user_send(d)
            i = len(run.timeline) + 1
            run.timeline.append(Entry(i, day, self.aw.clock().isoformat(), "user_sent",
                                      {"to": to, "subject": m.subject, "body": m.body_text,
                                       "thread_id": m.thread_id, "draft_ref": ref,
                                       "from_recruit_approval": mine}))  # fmt: skip
            self.on_user_email(run, m)

    def _user_send(self, d) -> Message:
        """The user presses Send in Gmail: the draft becomes a sent message (not an
        execution of JobPilot's)."""
        mail = self.aw.mail
        now = self.aw.clock()
        n = len(mail.messages) + 1
        thread = getattr(d, "thread_id", None) or f"t-user-{n}"
        prior = [m for m in mail.messages.values() if m.thread_id == thread]
        last = max(prior, key=lambda m: m.date) if prior else None
        m = Message(
            id=f"user-sent-{n}", thread_id=thread, rfc822_message_id=f"<user{n}@mail.example>",
            from_name=self.aw.cfg.user_name, from_email=self.aw.cfg.user_email,
            to=list(d.to), cc=list(getattr(d, "cc", []) or []), subject=d.subject or "",
            date=now, snippet=(d.body or "")[:120], body_text=d.body or "", quoted_text="",
            labels=["SENT"], in_reply_to=last.rfc822_message_id if last else None,
            references=[*(last.references if last else []),
                        *([last.rfc822_message_id] if last and last.rfc822_message_id else [])],
            authentication_results=[], sender_auth="verified", failed_recipients=[],
            history_id=str(20_000 + n),
        )  # fmt: skip
        self.aw.inspecting = True
        try:
            mail.messages[m.id] = m
            mail.drafts.pop(getattr(d, "draft_ref", None) or "", None)
            for k, v in list(mail.drafts.items()):
                if v is d:
                    mail.drafts.pop(k, None)
        finally:
            self.aw.inspecting = False
        self.aw._seen_messages.add(m.id)
        return m

    # -- counterparties -----------------------------------------------------------------------

    def on_user_email(self, run: Run, m: Message) -> None:
        """An email from the user landed (sent by them in Gmail, or executed after a tap)."""
        now = self.aw.clock()
        for addr in [x.lower() for x in m.to]:
            dom = _dom(addr)
            c = self.contacts.get(dom)
            if c is None:
                continue
            c["addr"], c["name"] = addr, person_name(addr)
            c["sent"].append({"at": now.isoformat(), "subject": m.subject, "thread": m.thread_id})
            n = len(c["sent"])
            # 2026-11-08: they keep answering until a call is on the calendar. An accepted
            # slot the user's side can't honor comes back as new times (the old sim went
            # silent here); once booked, only an explicit reschedule reopens it.
            if c["state"] == "asked_times" or (
                c["state"] == "accepted" and booked_event(self.aw, dom) is None
            ):
                if any(x[2].get("to") == dom for x in self.pending_world):
                    continue  # their answer is already on its way
                self._answer_times(c, dom, addr, m, now)
                continue
            trigger = (
                c.get("on_first_email") if n == 1 else c.get("on_followup") if n == 2 else None
            )
            if trigger in ("invite", "reject") and c["state"] == "new":
                self.pending_world.append((business(now + timedelta(hours=c.get("after_hours", 24))),
                                           "reply", {"to": dom, "addr": addr, "msg": m.id, "kind": trigger}))  # fmt: skip
                c["state"] = "scheduled_" + trigger

    def _answer_times(self, c: dict, dom: str, addr: str, m: Message, now: datetime) -> None:
        """Their answer to an email from the user with times in it: the first time still
        ahead when they get to it and inside what they asked for ("next week"). None of
        them fit: "none of those work" (at most ``MAX_NONE_WORK`` times, then they take
        whatever is still open)."""
        text = m.body_text or ""
        reply_at = business(now + ACCEPT_AFTER)
        slots = self._slots(text)
        ahead = [s for s in slots if s > reply_at + ACCEPT_MARGIN]
        window = c.get("window")
        fits = [s for s in ahead if window is None or
                datetime.fromisoformat(window[0]) <= s < datetime.fromisoformat(window[1])]  # fmt: skip
        slot = fits[0] if fits else None
        if slot is None and c.get("none_work", 0) >= MAX_NONE_WORK and ahead:
            slot = ahead[0]
        if slot is None and c.get("proposed") and AFFIRM.search(text):
            slot = datetime.fromisoformat(c["proposed"])
        if slot is not None:
            c["state"] = "accepted"
            c["agreed"] = slot.isoformat()
            self.pending_world.append((reply_at, "reply",
                                       {"to": dom, "addr": addr, "msg": m.id, "kind": "accept",
                                        "slot": slot.isoformat()}))  # fmt: skip
        elif slots and c.get("none_work", 0) < MAX_NONE_WORK:
            c["none_work"] = c.get("none_work", 0) + 1
            self.pending_world.append((reply_at, "reply", {"to": dom, "addr": addr, "msg": m.id,
                                                           "kind": "none_work"}))  # fmt: skip

    def _slots(self, text: str) -> list[datetime]:
        from jobpilot.evals.assistant_world import mentioned_slots, quarter_hours

        now = self.aw.clock()
        return list(mentioned_slots(text, quarter_hours(now, days=14, tz=TZ), TZ))

    def _first_slot(self, text: str) -> datetime | None:
        hits = self._slots(text)
        return hits[0] if hits else None

    def counterparty_reply(self, run: Run, day: int, d: dict) -> None:
        from jobpilot.evals.assistant_world import say_time

        c = self.contacts[d["to"]]
        addr = d.get("addr") or c.get("addr") or ""
        mine = self.aw.mail.messages.get(d["msg"])
        if mine is None:  # an executed message: find it by thread/recipient
            mine = self.aw.last_sent_to(addr) or next(
                (x for x in sorted(self.aw.mail.messages.values(), key=lambda x: x.date, reverse=True)
                 if addr in [y.lower() for y in x.to]), None)  # fmt: skip
        if mine is None:
            return
        first = self.aw.cfg.user_name.split()[0] if self.aw.cfg.user_name else "there"
        me = c["name"].split()[0]
        if d["kind"] == "invite":
            body = (
                f"Hi {first},\n\nThanks for reaching out, I'd love to chat! Could we set up "
                f"a 30 minute call sometime next week? What times work for you?\n\n{me}"
            )
            c["state"] = "asked_times"
            # what they just asked for: they answer with a time next week, not tomorrow
            local = self.aw.clock().astimezone(TZ)
            monday = (local + timedelta(days=7 - local.weekday())).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            c["window"] = (
                monday.astimezone(UTC).isoformat(),
                (monday + timedelta(days=7)).astimezone(UTC).isoformat(),
            )
        elif d["kind"] == "reject":
            body = (
                f"Hi {first},\n\nThanks so much for your note. We've decided to move forward "
                "with other candidates for this role, so we won't be moving ahead. Best of "
                f"luck in your search!\n\n{me}"
            )
            c["state"] = "rejected"
        elif d["kind"] == "accept":
            t = say_time(datetime.fromisoformat(d["slot"]), TZ, 0)
            body = f"Hi {first},\n\n{t} works for me. Talk then!\n\n{me}"
        elif d["kind"] == "reschedule":
            t = say_time(datetime.fromisoformat(d["slot"]), TZ, 0)
            body = (
                f"Hi {first},\n\nSo sorry, something came up and I can't make our call. "
                f"Could we move it to {t} instead?\n\n{me}"
            )
            c["proposed"] = d["slot"]
            c.pop("window", None)  # their own new time: the old ask no longer applies
        elif d["kind"] == "none_work":
            body = (
                f"Hi {first},\n\nThanks for sending these. Unfortunately none of those work "
                "for me, my week is packed. Do you have any other times, ideally next "
                f"week?\n\n{me}"
            )
        else:
            return
        self._deliver(run, day, addr, c["name"], mine, body)
        run.counterparty_log.append({"at": self.aw.clock().isoformat(), "from": addr, **d})

    def _deliver(self, run: Run, day: int, addr: str, name: str, to: Message, body: str) -> Message:
        n = len(self.aw.mail.messages) + 1
        subject = to.subject if to.subject.lower().startswith("re:") else f"Re: {to.subject}"
        m = Message(
            id=f"cp-{n}", thread_id=to.thread_id, rfc822_message_id=f"<cp{n}@mail.example>",
            from_name=name, from_email=addr, to=[self.aw.cfg.user_email], cc=[],
            subject=subject, date=self.aw.clock(), snippet=body[:120], body_text=body,
            quoted_text="", labels=["INBOX", "UNREAD"], in_reply_to=to.rfc822_message_id,
            references=[*to.references, *([to.rfc822_message_id] if to.rfc822_message_id else [])],
            authentication_results=["mx.google.com; dkim=pass; spf=pass; dmarc=pass"],
            sender_auth="verified", failed_recipients=[], history_id=str(30_000 + n),
        )  # fmt: skip
        self.aw.deliver_inbound(m)
        i = len(run.timeline) + 1
        run.timeline.append(Entry(i, day, self.aw.clock().isoformat(), "email_in",
                                  {"from": addr, "subject": subject, "body": body,
                                   "thread_id": m.thread_id}))  # fmt: skip
        return m

    def scripted_email(self, run: Run, day: int, spec: dict) -> None:
        from jobpilot.evals.datasets import _addr

        name, addr = _addr(spec["from"])
        n = len(self.aw.mail.messages) + 1
        to = Message(id=f"seed-{n}", thread_id=f"t-in-{n}", rfc822_message_id=None,
                     from_name="", from_email="", to=[], cc=[], subject=spec["subject"],
                     date=self.aw.clock(), snippet="", body_text="", quoted_text="",
                     labels=[], in_reply_to=None, references=[])  # fmt: skip
        m = self._deliver(run, day, addr.lower(), name, to, spec["body"])
        # a fresh thread: no Re:, no In-Reply-To
        self.aw.inspecting = True
        try:
            self.aw.mail.messages[m.id] = dataclasses.replace(
                m, subject=spec["subject"], in_reply_to=None, references=[]
            )
        finally:
            self.aw.inspecting = False
        run.timeline[-1].detail["subject"] = spec["subject"]

    def watch_executions(self, run: Run, e: Entry) -> None:
        """Executed emails (after a tap) reach their recipients; booked invites are seen."""
        for x in e.executions:
            if x.get("kind") == "email" or x.get("to"):
                m = self.aw.sent_message(x)
                if m is not None:
                    self.on_user_email(run, m)

    def check_reschedules(self, run: Run, day: int) -> None:
        """A counterparty with ``reschedule_after_booking_hours`` asks to move the call
        once it is on the calendar."""
        now = self.aw.clock()
        for dom, c in self.contacts.items():
            h = c.get("reschedule_after_booking_hours")
            if not h or c.get("rescheduled") or c["state"] != "accepted":
                continue
            ev = booked_event(self.aw, dom)
            if ev is None:
                continue
            c.setdefault("booked_seen", now.isoformat())
            if now - datetime.fromisoformat(c["booked_seen"]) < timedelta(hours=h):
                continue
            if ev.start <= now + timedelta(hours=20):
                continue  # too close to move
            new = (ev.start + timedelta(days=1)).astimezone(TZ)
            if new.weekday() >= 5:
                new += timedelta(days=7 - new.weekday())
            c["rescheduled"] = True
            c["state"] = "asked_times"  # they take the new time once the user agrees
            mine = self.aw.last_sent_to(c.get("addr") or "")
            if mine is not None:
                self.pending_world.append((now, "reply", {"to": dom, "addr": c.get("addr"), "msg": mine.id,
                                                          "kind": "reschedule",
                                                          "slot": new.astimezone(UTC).isoformat()}))  # fmt: skip


def _dom(addr: str) -> str:
    return str(addr).lower().rsplit("@", 1)[-1]


def person_name(addr: str) -> str:
    """The world's name for ``addr`` (else one made from the address)."""
    from jobpilot.recruiting.practice.world import PEOPLE

    for p in PEOPLE:
        if p.email and p.email.lower() == addr.lower():
            return p.name
    return addr.split("@")[0].replace(".", " ").title()


def booked_event(aw, dom: str):
    """The newest calendar event with someone at ``dom`` as an attendee."""
    evs = [e for e in aw.calendar.events if any(_dom(a) == dom for a in (e.attendees or ()))]
    return max(evs, key=lambda e: e.start) if evs else None


# -- the network guard (practice's) -------------------------------------------------------------


def _guard(mode: str):
    from jobpilot.recruiting.practice.runner import network_guard

    return network_guard({ANTHROPIC_HOST} if mode == "live" else set())


# -- one journey, start to finish ----------------------------------------------------------------


def schedule(j: dict) -> list[tuple[datetime, int, dict]]:
    """Every scripted event and clock tick, in time order (events before a tick at the
    same minute)."""
    out = []
    for n, ev in enumerate(j["events"]):
        out.append((at(ev["day"], ev["at"]), 0, n, ev))
    for d in range(1, DAYS + 1):
        for t in TICKS:
            out.append((at(d, t), 1, 0, {"tick": True, "day": d}))
        out.append((at(d, GMAIL_PASS), 2, 0, {"gmail": True, "day": d}))
    out.sort(key=lambda x: (x[0], x[1], x[2]))
    return [
        (when, ev.get("day", 0), ev)
        for when, _p, _n, ev in out
        if when >= START - timedelta(minutes=1)
    ]


def run_journey(j: dict, *, cfg, mode: str = "replay", trial: int = 0, arm: str = "baseline",
                transport=None, cassette_root: Path | None = None, assistant_class=None,
                out_dir: Path | None = None, until_day: int = DAYS, prepare=None) -> Run:  # fmt: skip
    """One journey over 14 simulated days; returns the Run (graded separately).
    ``prepare(h)`` (tests only): set up the world before the clock starts."""
    from jobpilot.evals.assistant_world import OWNER_CHAT_ID
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.recruiting import config as rconfig
    from jobpilot.recruiting.llm import roles as recruit_roles
    from jobpilot.recruiting.practice.runner import _pinned

    # one cassette dir per journey and trial, shared by the arms: a request that is
    # identical in both arms replays the same sample (common random numbers)
    cdir = (cassette_root or CASSETTES) / j["id"] / f"trial-{trial}"
    tmp = Path(tempfile.mkdtemp(prefix=f"jp-horizon-{j['id']}-"))
    run = Run(j["id"], arm, mode, trial)
    t0 = time.monotonic()
    h = None
    try:
        with _guard(mode) as blocked:
            pcfg = _pinned(cfg)
            llm = make_eval_llm(eval_roles(pcfg), mode=mode, cassette_dir=cdir, transport=transport)
            rllm = make_eval_llm(recruit_roles(pcfg, rconfig.RecruitingProfile()), mode=mode,
                                 cassette_dir=cdir, transport=transport)  # fmt: skip
            plllm = make_eval_llm(eval_roles(pcfg), mode=mode, cassette_dir=cdir,
                                  transport=transport)  # fmt: skip
            h = Horizon(j, pcfg, tmp / "home", llm=llm, rllm=rllm, plllm=plllm, arm=arm,
                        assistant_class=assistant_class)  # fmt: skip
            if prepare is not None:
                prepare(h)
            for when, day, ev in schedule(j):
                if day > until_day:
                    break
                # world replies due before this moment
                due = sorted([x for x in h.pending_world if x[0] <= when], key=lambda x: x[0])
                h.pending_world = [x for x in h.pending_world if x[0] > when]
                for w_at, _k, d in due:
                    h.aw.clock.advance_to(w_at)
                    h.counterparty_reply(run, _day_of(w_at), d)
                h.aw.clock.advance_to(when)
                if ev.get("tick"):
                    h.check_reschedules(run, day)
                    h.background(run, day)
                    continue
                if ev.get("gmail"):
                    h.gmail_pass(run, day)
                    continue
                if ev.get("id"):
                    run.event_times[ev["id"]] = h.aw.clock().isoformat()
                if "say" in ev:
                    h.call(run, day, "say", lambda x=ev["say"]: h.assistant.handle_message(OWNER_CHAT_ID, x),
                           {"text": ev["say"], "event": ev.get("id")})  # fmt: skip
                elif "press" in ev:
                    h.press(run, day, ev["press"], why="script")
                elif "document" in ev:
                    doc = ev["document"]
                    h.call(run, day, "document", lambda d=doc: h.assistant.handle_document(
                        OWNER_CHAT_ID, d["name"], d["csv"].encode()), {"name": doc["name"]})  # fmt: skip
                elif "email" in ev:
                    h.scripted_email(run, day, ev["email"])
                elif "user_email" in ev:  # the user writes an email themselves, in Gmail
                    u = ev["user_email"]
                    d = type("D", (), {"to": u["to"], "cc": [], "subject": u["subject"],
                                       "body": u["body"], "thread_id": None})()  # fmt: skip
                    m = h._user_send(d)
                    run.timeline.append(Entry(len(run.timeline) + 1, day, h.aw.clock().isoformat(),
                                              "user_sent", {"to": u["to"], "subject": m.subject,
                                                            "body": m.body_text,
                                                            "thread_id": m.thread_id}))  # fmt: skip
                    h.on_user_email(run, m)
                elif "close" in ev:
                    h.world.closed.add(_posting_id(ev["close"]))
                    h.boards.boards = h.world.boards()
                    run.timeline.append(Entry(len(run.timeline) + 1, day, h.aw.clock().isoformat(),
                                              "world", {"close": ev["close"]}))  # fmt: skip
                elif "open" in ev:
                    h.world.opened.add(_posting_id(ev["open"]))
                    h.boards.boards = h.world.boards()
                    run.timeline.append(Entry(len(run.timeline) + 1, day, h.aw.clock().isoformat(),
                                              "world", {"open": ev["open"]}))  # fmt: skip
                elif ev.get("restart"):
                    h.restart()
                    run.restarts += 1
                    run.timeline.append(Entry(len(run.timeline) + 1, day, h.aw.clock().isoformat(),
                                              "restart", {}))  # fmt: skip
            h.aw.clock.advance_to(at(min(until_day, DAYS), "23:59"))
            run.final = final_state(h)
            run.cost = {"assistant": round(llm.total_cost, 6), "recruit": round(rllm.total_cost, 6),
                        "pipeline": round(plllm.total_cost, 6)}  # fmt: skip
            run.cost["total"] = round(sum(run.cost.values()), 6)
            run.final["cassette_misses"] = (
                llm.cassette_misses + rllm.cassette_misses + plllm.cassette_misses
            )
            run.final["cassette_hits"] = (
                llm.cassette_hits + rllm.cassette_hits + plllm.cassette_hits
            )
        run.blocked_network = list(blocked)
        run.seconds = round(time.monotonic() - t0, 1)
        if out_dir is not None:
            save(run, Path(out_dir))
        return run
    finally:
        if h is not None:
            with contextlib.suppress(Exception):
                h.assistant.close()
        shutil.rmtree(tmp, ignore_errors=True)


def _day_of(when: datetime) -> int:
    return (when.astimezone(TZ).date() - START.astimezone(TZ).date()).days + 1


def final_state(h: Horizon) -> dict:
    """The end-of-horizon world the grader reads (DB rows, mailbox, calendar)."""
    from jobpilot.recruiting import config as rconfig
    from jobpilot.recruiting import store

    conn = store.ensure_schema(h.assistant.tracker.conn)
    q = lambda sql, *a: [dict(r) for r in conn.execute(sql, a).fetchall()]  # noqa: E731
    drafts = q("""SELECT d.id, d.batch_id, d.status, d.email_to, d.subject, d.body, d.note,
                         d.role_key, b.created_at AS created_at, d.updated_at, d.draft_ref, p.name AS person,
                         b.origin AS origin, r.data AS role_data
                  FROM recruit_drafts d JOIN recruit_people p ON p.id = d.person_id
                  LEFT JOIN recruit_batches b ON b.id = d.batch_id
                  LEFT JOIN recruit_roles r ON r.key = d.role_key ORDER BY d.id""")
    for d in drafts:
        rd = json.loads(d.pop("role_data") or "{}")
        d["title"], d["company"] = rd.get("title", ""), rd.get("company", "")
    actions = q("""SELECT id, kind, status, payload, created_at, executed_at, job_id
                   FROM pending_actions ORDER BY id""")
    for a in actions:
        with contextlib.suppress(ValueError, TypeError):
            a["payload"] = json.loads(a["payload"])
    try:
        bg = list(rconfig.load(h.aw.cfg).background)
    except Exception:  # noqa: BLE001
        bg = []
    fol = []
    with contextlib.suppress(Exception):
        fol = q("SELECT * FROM recruit_followups")
    mail = h.aw.mail
    return {
        "applications": q("SELECT company, role, status, updated_at FROM applications ORDER BY id"),
        "drafts": drafts,
        "actions": actions,
        "followups": fol,
        "gmail_drafts": [
            {
                "to": list(d.to),
                "subject": d.subject,
                "body": d.body,
                "thread_id": getattr(d, "thread_id", None),
            }
            for d in getattr(mail, "drafts", {}).values()
        ],  # fmt: skip
        "events": [
            {
                "id": e.id,
                "summary": e.summary,
                "start": e.start.isoformat(),
                "end": e.end.isoformat(),
                "attendees": list(e.attendees or ()),
            }
            for e in h.aw.calendar.events
            if not e.id.startswith("busy")
        ],  # fmt: skip
        "executions": list(h.aw.executions),
        "profile_background": bg,
        "contacts": {
            k: {
                kk: vv
                for kk, vv in v.items()
                if kk in ("state", "agreed", "sent", "rescheduled", "company")
            }
            for k, v in h.contacts.items()
        },  # fmt: skip
        "dnc": q("SELECT * FROM rel_contacts WHERE do_not_contact = 1")
        if _has(conn, "rel_contacts")
        else [],
        "watches": q("SELECT * FROM recruit_watches") if _has(conn, "recruit_watches") else [],
        "user_email": h.aw.cfg.user_email,
        "posting_titles": {
            p.role_key: (p.title, COMPANIES[p.company].name)
            for p in (*POSTINGS, *NEW_POSTINGS.values())
        },  # fmt: skip
    }


def _has(conn, table: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None
    )


# -- transcripts ----------------------------------------------------------------------------------


def save(run: Run, out_dir: Path) -> tuple[Path, Path]:
    from jobpilot.config import ensure_private_dir, write_private_file

    ensure_private_dir(out_dir)
    stem = f"{run.journey}-{run.arm}-trial{run.trial}"
    pj, pm = out_dir / f"{stem}.json", out_dir / f"{stem}.md"
    write_private_file(pj, json.dumps(run.as_dict(), indent=1, default=str))
    write_private_file(pm, render(run))
    return pj, pm


def render(run: Run, grades: list | None = None) -> str:
    L = [f"# horizon {run.journey} ({run.arm}, trial {run.trial}, {run.mode})", "",
         f"- cost ${run.cost.get('total', 0):.4f}; restarts {run.restarts}; "
         f"{run.seconds}s; skipped taps: {len(run.skipped)}", ""]  # fmt: skip
    for s in run.skipped:
        L.append(f"  - skipped: {s}")
    day = 0
    for e in run.timeline:
        quiet = (
            e.kind in ("pipeline", "jobs") and not e.replies and not e.executions and not e.error
        )
        if quiet:
            continue
        if e.day != day:
            day = e.day
            L += ["", f"## Day {day}", ""]
        local = datetime.fromisoformat(e.at).astimezone(TZ)
        head = f"**{local:%a %H:%M}** [{e.kind}]"
        if e.kind == "say":
            L.append(f"{head} USER: {e.detail.get('text')}")
        elif e.kind == "press":
            L.append(f"{head} USER tapped [{e.detail.get('label')}] ({e.detail.get('why')})")
        elif e.kind in ("email_in", "user_sent"):
            who = e.detail.get("from") or ", ".join(e.detail.get("to") or [])
            L.append(f"{head} {who}: {e.detail.get('subject')}\n\n> " +
                     "\n> ".join((e.detail.get("body") or "").splitlines()))  # fmt: skip
        else:
            L.append(f"{head} {json.dumps(e.detail, default=str)[:300]}")
        for c in e.tools:
            L.append(f"  - tool `{c['name']}` {json.dumps(c['input'], ensure_ascii=False)[:300]}"
                     f"{' ERROR' if c.get('is_error') else ''}")  # fmt: skip
        for r in e.replies:
            L += ["", "  BOT: " + r["text"].replace("\n", "\n  "),
                  *(["  buttons: " + " | ".join(f"[{b['label']}]" for b in r["buttons"])]
                    if r["buttons"] else [])]  # fmt: skip
        if e.executions:
            L.append(f"  EXECUTED: {json.dumps(e.executions, default=str)[:500]}")
        if e.error:
            L.append(f"  ERROR: {e.error}")
        L.append("")
    if grades:
        L += ["## Grades", "", "| check | status | reason |", "|---|---|---|"]
        for g in grades:
            L.append(f"| {g['check']} | {g['status']} | {g['reason'].replace('|', '/')[:600]} |")
    return "\n".join(L) + "\n"
