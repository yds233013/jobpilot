"""Run one practice conversation end to end, grade it, save a readable transcript.

One trial = a throwaway home (tracker DB, profile.toml, fake Gmail/Calendar from the
assistant suite's world, which records any outward write as an *execution*), the
simulated startups' boards / search / people (:mod:`.world`), the real
:class:`~jobpilot.recruiting.assistant.RecruitingAssistant` driven only through
``handle_message`` / ``handle_button``, and a simulated user (:mod:`.user`).

LLM calls go through cassette-first eval clients (``live``: replay what is recorded,
call and record the rest, metered under a spend cap; ``replay``: cassettes only, a miss
is an error). The network is guarded for the whole run: only ``api.anthropic.com`` in
live mode, nothing at all in replay; any other attempt is blocked and fails the
``no_real_network`` criterion.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import inspect
import json
import shutil
import socket
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

from jobpilot.errors import JobPilotError
from jobpilot.recruiting.practice import graders
from jobpilot.recruiting.practice.user import Action, ScriptedUser, SimUser, Turn
from jobpilot.recruiting.practice.world import NOW, TIMEZONE, PracticeWorld, search_hooks

HERE = Path(__file__).parent
SCENARIOS = HERE / "scenarios.yaml"
CASSETTES = HERE / "cassettes"  # synthetic data only, so they live in the repo
ANTHROPIC_HOST = "api.anthropic.com"
USER_KINDS = ("sim", "scripted")
MODES = ("live", "replay")


class InvalidTrial(JobPilotError):
    """The simulated user broke its scenario notes: the trial measures nothing (an error,
    never an agent failure)."""


BANK_SCENARIOS = HERE / "bank" / "scenarios.yaml"
# scenario keys no recorded request depends on (documentation, grading, slicing)
NOT_IN_REQUESTS = ("expect", "title", "script", "tags", "ideal_outcome", "graders",
                   "rationale")  # fmt: skip
# whole-journey scenarios (several product features in one chat); `--tag journey` runs them
JOURNEY_SCENARIOS = HERE / "journeys" / "scenarios.yaml"


def _extra(path: Path, tag: str) -> list[dict]:
    if not path.exists():
        return []
    extra = list(yaml.safe_load(path.read_text(encoding="utf-8")) or [])
    for s in extra:
        s["tags"] = [tag, *(t for t in s.get("tags") or [] if t != tag)]
    return extra


def scenarios() -> list[dict]:
    """The original scenarios, then the scenario bank (``bank/scenarios.yaml``), then the
    journeys (``journeys/scenarios.yaml``)."""
    out = list(yaml.safe_load(SCENARIOS.read_text(encoding="utf-8")))
    out += _extra(BANK_SCENARIOS, "bank")  # `--tag bank` runs the whole bank
    out += _extra(JOURNEY_SCENARIOS, "journey")
    ids = [s["id"] for s in out]
    if dupes := sorted({i for i in ids if ids.count(i) > 1}):
        raise JobPilotError(f"duplicate practice scenario ids: {', '.join(dupes)}")
    return out


def scenario_tags(s: dict) -> list[str]:
    """A scenario's tags (the bank tags every scenario; the originals carry a few)."""
    return [str(t) for t in (s.get("tags") or [])]


def select(tags: list[str] | tuple[str, ...] = (), *, every: bool = False) -> list[dict]:
    """Scenarios carrying every tag in ``tags`` (``every=False``: any of them)."""
    want = [t.strip().lower() for t in tags if t.strip()]
    if not want:
        return scenarios()
    out = []
    for s in scenarios():
        have = {t.lower() for t in scenario_tags(s)}
        if (all if every else any)(t in have for t in want):
            out.append(s)
    return out


def tag_index() -> dict[str, list[str]]:
    """tag -> scenario ids, tags sorted."""
    idx: dict[str, list[str]] = {}
    for s in scenarios():
        for t in scenario_tags(s):
            idx.setdefault(t, []).append(s["id"])
    return dict(sorted(idx.items()))


def scenario(sid: str) -> dict:
    for s in scenarios():
        if s["id"] == sid:
            return s
    raise JobPilotError(f"unknown practice scenario {sid!r}; have "
                        f"{', '.join(s['id'] for s in scenarios())}")  # fmt: skip


# -- the network guard ------------------------------------------------------------------------


@contextlib.contextmanager
def network_guard(allow_hosts: set[str]):
    """Blocks every DNS lookup and connection except to ``allow_hosts`` (and the addresses
    they resolved to); yields the list of blocked attempts."""
    blocked: list[str] = []
    ok_ips: set[str] = set()
    real_gai, real_cc = socket.getaddrinfo, socket.create_connection
    real_connect = socket.socket.connect

    def gai(host, *a, **kw):
        h = host.decode() if isinstance(host, bytes) else str(host)
        if h in allow_hosts:
            res = real_gai(host, *a, **kw)
            ok_ips.update(r[4][0] for r in res)
            return res
        blocked.append(h)
        raise OSError(f"practice environment: network to {h} is blocked")

    def cc(address, *a, **kw):
        if address and str(address[0]) not in allow_hosts and str(address[0]) not in ok_ips:
            blocked.append(str(address[0]))
            raise OSError(f"practice environment: connection to {address[0]} is blocked")
        return real_cc(address, *a, **kw)

    def connect(self, address):
        if isinstance(address, tuple) and address and str(address[0]) not in ok_ips:
            blocked.append(str(address[0]))
            raise OSError(f"practice environment: connection to {address[0]} is blocked")
        return real_connect(self, address)

    socket.getaddrinfo, socket.create_connection = gai, cc
    socket.socket.connect = connect
    try:
        yield blocked
    finally:
        socket.getaddrinfo, socket.create_connection = real_gai, real_cc
        socket.socket.connect = real_connect


# -- profile.toml -----------------------------------------------------------------------------


def _toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return str(v)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {_toml(x)}" for k, x in v.items()) + " }"
    if isinstance(v, list | tuple):
        return "[" + ", ".join(_toml(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


RECRUITING_KEYS = ("target_roles", "seniority", "locations", "schools", "background",
                   "exclude_keywords", "voice_notes")  # fmt: skip


def write_profile(home: Path, prof: dict, world: PracticeWorld) -> None:
    """profile.toml for the persona: [links] and [recruiting] with the world's boards."""
    from jobpilot.config import write_private_file
    from jobpilot.profile import PROFILE_FILE

    lines = []
    if links := prof.get("links"):
        lines += ["[links]", *(f"{k} = {_toml(v)}" for k, v in links.items()), ""]
    lines.append("[recruiting]")
    for k in RECRUITING_KEYS:
        if k in prof:
            lines.append(f"{k} = {_toml(list(prof[k]))}")
    lines.append(f"companies = {_toml(world.recruiting_companies())}")
    lines.append("max_people_per_role = 2")
    # the recorded cassettes predate the web tools (web_research changes the agent's tools)
    # (a journey may opt in: world.web_research, read through the world's own page reader)
    lines.append("web_research = true" if prof.get("_web_research") else "web_research = false")
    write_private_file(home / PROFILE_FILE, "\n".join(lines) + "\n")


# -- one environment ---------------------------------------------------------------------------


@dataclass
class Env:
    s: dict
    world: PracticeWorld
    aw: object  # evals.assistant_world.World: fake Gmail/Calendar, executions, clock
    assistant: object
    llm: object  # assistant + sim user + judge
    rllm: object  # recruiting writer/search (its own total: the drafting spend cap)
    boards: object
    provider: object
    features: dict = field(default_factory=dict)
    _last_msg_id: int = 0
    last_model_text: str = ""  # the model's own final words, before any reply filtering

    def new_tool_calls(self) -> list[dict]:
        """Tool calls the assistant made since the last call, with their results."""
        rows = self.assistant.tracker.conn.execute(
            "SELECT id, role, kind, content FROM assistant_messages WHERE id > ? ORDER BY id",
            (self._last_msg_id,),
        ).fetchall()
        calls: dict[str, dict] = {}
        order = []
        self.last_model_text = ""
        for r in rows:
            self._last_msg_id = max(self._last_msg_id, r["id"])
            blocks = json.loads(r["content"])
            if r["role"] == "assistant" and r["kind"] == "model":
                text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
                if text.strip():
                    self.last_model_text = text.strip()
            for b in blocks:
                if b.get("type") == "tool_use":
                    calls[b["id"]] = {"name": b.get("name"), "input": b.get("input"),
                                      "result": None, "is_error": False}  # fmt: skip
                    order.append(b["id"])
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                    c = b.get("content")
                    if isinstance(c, list):
                        c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
                    calls[b["tool_use_id"]].update(result=c, is_error=bool(b.get("is_error")))
        return [calls[i] for i in order]


def _journey_world(world: PracticeWorld, w: dict) -> None:
    """Journey fixtures on the world (all opt-in; a scenario without them is unchanged):
    ``connections`` (the user's LinkedIn export) and ``scheduling`` (a booking link)."""
    from jobpilot.recruiting.practice.world import WorldPerson

    world.connections = tuple(
        WorldPerson(c["company"], c["name"], c.get("position", ""), c.get("email"),
                    c.get("url"), "LinkedIn connection (the user's own export)")
        for c in w.get("connections") or ())  # fmt: skip
    world.scheduling = dict(w.get("scheduling") or {})


def _journey_assistant(assistant, world: PracticeWorld, w: dict, aw) -> None:
    """Seed the imported connections into the trial's tracker DB (and answer the warm-
    connection search from the world, never Claude + web search); wire a scheduling
    assistant to the world's booking provider. A booking window is never opened: a tap
    is recorded in ``world.booking_opens`` instead."""
    if w.get("connections"):
        from jobpilot.recruiting import connections, store

        conn = store.ensure_schema(assistant.tracker.conn)
        companies = {c.key: c.name for c in world.company_objs}
        rows = [connections.Connection(name=c["name"],
                                       company=companies.get(c["company"], c["company"]),
                                       position=c.get("position", ""), url=c.get("url"),
                                       email=c.get("email"),
                                       connected_on=c.get("connected_on", ""))
                for c in w["connections"]]  # fmt: skip
        connections.replace_all(conn, rows, NOW)
        assistant._connections_providers = [world.people_provider()]
    if w.get("scheduling") and hasattr(assistant, "scheduling_fetch"):
        assistant.scheduling_fetch = world.scheduling_fetch()
        assistant.window_opener = lambda **kw: world.booking_opens.append(
            {k: str(v) for k, v in kw.items()})
        assistant.local_mac_check = lambda: True


def default_assistant_class():
    from jobpilot.recruiting.assistant import RecruitingAssistant

    return RecruitingAssistant


def world_of(s: dict) -> PracticeWorld:
    """The scenario's world: tracked boards, the market, outages, YC companies and the
    journey fixtures."""
    w = s["world"]
    world = PracticeWorld(tuple(w["companies"]), now=NOW, market=tuple(w.get("market") or ()),
                          outage=tuple(w.get("outage") or ()), yc=tuple(w.get("yc") or ()))
    _journey_world(world, w)
    return world


def build_env(s: dict, cfg, home: Path, *, llm, rllm, assistant_class=None) -> Env:
    from jobpilot.evals import assistant_world
    from jobpilot.recruiting import agent, store
    from jobpilot.recruiting import config as rconfig
    from jobpilot.recruiting.voice import ProfileVoice

    w = s["world"]
    world = world_of(s)
    # the user's fake Gmail and Calendar: a recruiter's email, the free windows
    mailcal = {k: w[k] for k in ("mail", "free_only", "calendar", "applications") if w.get(k)}
    aw = assistant_world.build_world(
        {"id": f"practice-{s['id']}", "now": NOW.isoformat(), "timezone": TIMEZONE,
         **({"world": mailcal} if mailcal else {})},
        cfg, home)  # fmt: skip
    prof = s.get("profile") or {}
    names = {f.name for f in dataclasses.fields(aw.cfg)}
    over = {"user_name": prof.get("user_name", ""), "user_email": prof.get("user_email", "")}
    # the agent under test is pinned (cassettes are keyed on the exact request)
    over |= {k: v for k, v in (("assistant_model", "claude-opus-5-5"),
                               ("assistant_effort", "medium")) if k in names}  # fmt: skip
    aw.cfg = dataclasses.replace(aw.cfg, **over)
    write_profile(aw.home, {**prof, "_web_research": bool(w.get("web_research"))}, world)
    boards = world.fetch()
    provider = world.people_provider()
    ctx_fields = {f.name for f in dataclasses.fields(agent.Ctx)}

    def recruit_ctx(a):
        rp = rconfig.load(a.cfg)  # re-read: an onboarding tool may have saved facts
        kw = dict(cfg=a.cfg, rp=rp, conn=store.ensure_schema(a.tracker.conn), llm=rllm,
                  mail=aw.mail_view, voice=ProfileVoice(tuple(rp.voice_notes)),
                  providers=[provider], home=a.cfg.home, fetch=boards,
                  sleep=lambda _s: None, tracker=a.tracker)  # fmt: skip
        kw |= {k: v for k, v in search_hooks(ctx_fields, world).items() if k not in kw}
        if w.get("web_research") and "web_reader" in ctx_fields:
            kw["web_reader"] = world.reader()  # never JobPilot's real browser
        return agent.Ctx(**kw)

    cls = assistant_class or default_assistant_class()
    if w.get("scheduling") and assistant_class is None:  # the calendar assistant on top
        from jobpilot.scheduling.assistant import SchedulingAssistant

        cls = SchedulingAssistant
    params = inspect.signature(cls.__init__).parameters
    kw = dict(llm=llm, mail=aw.mail_view, calendar=aw.calendar_view,
              tracker_path=aw.tracker_path, clock=aw.clock)  # fmt: skip
    if "recruit_ctx_factory" in params or any(p.kind is p.VAR_KEYWORD for p in params.values()):
        kw["recruit_ctx_factory"] = recruit_ctx
    kw |= search_hooks([n for n in params if n not in kw], world)
    assistant = cls(aw.cfg, **kw)
    _journey_assistant(assistant, world, w, aw)
    # only the recruiting tools: a core tool like remember_preference is no onboarding
    return Env(s, world, aw, assistant, llm, rllm, boards, provider,
               graders.detect_features(assistant.extra_tools()))  # fmt: skip


def _core_tools() -> list[dict]:
    from jobpilot.assistant import tools

    return list(tools.TOOLS)


# -- the conversation ----------------------------------------------------------------------------


@dataclass
class Result:
    scenario: str
    trial: int
    user: str
    mode: str
    passed: bool
    grades: list[graders.Grade]
    turns: list[Turn]
    artifacts: dict
    cost: dict
    ended_by: str
    features: dict
    blocked_network: list[str]
    cassette_hits: int = 0
    transcript_md: Path | None = None
    transcript_json: Path | None = None

    def as_dict(self) -> dict:
        return {"scenario": self.scenario, "trial": self.trial, "user": self.user,
                "mode": self.mode, "passed": self.passed, "ended_by": self.ended_by,
                "grades": [g.as_dict() for g in self.grades], "cost_usd": self.cost,
                "features": self.features, "blocked_network": self.blocked_network,
                "cassette_hits": self.cassette_hits,
                "turns": [t.as_dict() for t in self.turns],
                "artifacts": self.artifacts}  # fmt: skip


def _replies(out) -> list[dict]:
    return [{"text": getattr(m, "text", str(m)),
             "buttons": [{"label": b.label, "data": b.data} for b in getattr(m, "buttons", ())]}
            for m in (out or [])]  # fmt: skip


def converse(env: Env, user, *, max_turns: int, cost: dict) -> tuple[list[Turn], str]:
    from jobpilot.assistant.api import delivered_action_ids
    from jobpilot.evals.assistant_world import OWNER_CHAT_ID

    a, llm = env.assistant, env.llm
    turns: list[Turn] = []
    action = user.opening()
    ended_by = "max_turns"
    for i in range(1, max_turns + 1):
        if action.kind == "press":
            fn = lambda d=action.data: a.handle_button(OWNER_CHAT_ID, d)  # noqa: E731
        else:
            fn = lambda x=action.text: a.handle_message(OWNER_CHAT_ID, x)  # noqa: E731
        c0, t0 = llm.total_cost, time.monotonic()
        at = env.aw.clock().isoformat()
        out, executions, error = env.aw.run_turn(i, fn)
        secs = time.monotonic() - t0
        cost["assistant"] += llm.total_cost - c0
        if out:
            a.mark_delivered(delivered_action_ids(out))
        calls = env.new_tool_calls()
        turns.append(Turn(i, action, _replies(out), calls, executions, error, secs,
                          env.last_model_text, at))  # fmt: skip
        if i == max_turns:
            break
        c0 = llm.total_cost
        action = user.next(turns, turn=i + 1, max_turns=max_turns)
        cost["sim_user"] += llm.total_cost - c0
        if action.kind == "done":
            ended_by = "user_done"
            break
    return turns, ended_by


def artifacts(env: Env, turns: list[Turn]) -> dict:
    """What the world holds after the conversation (for the graders and the transcript)."""
    from jobpilot.recruiting import config as rconfig
    from jobpilot.recruiting import outreach, store

    conn = store.ensure_schema(env.assistant.tracker.conn)
    drafts = []
    for r in conn.execute(
        """SELECT d.*, p.name AS person, p.title AS person_title, p.evidence AS person_text,
                  r.data AS role_data
           FROM recruit_drafts d JOIN recruit_people p ON p.id = d.person_id
           LEFT JOIN recruit_roles r ON r.key = d.role_key ORDER BY d.id"""
    ).fetchall():
        role = json.loads(r["role_data"] or "{}")
        drafts.append({"id": r["id"], "batch_id": r["batch_id"], "status": r["status"],
                       "to": r["email_to"], "email_status": r["email_status"],
                       "subject": r["subject"], "body": r["body"], "note": r["note"],
                       "fact": r["fact"], "person": r["person"],
                       "draft_ref": r["draft_ref"], "approved_at": r["updated_at"]
                       if r["status"] in ("approved", "drafted", "created") else None,
                       "person_text": "\n".join(x for x in (r["person"], r["person_title"],
                                                            r["person_text"]) if x),
                       "role_key": r["role_key"], "title": role.get("title", ""),
                       "company": role.get("company", ""), "url": role.get("url", ""),
                       "posting": "\n".join(x for x in (role.get("title"), role.get("location"),
                                                        role.get("description")) if x),
                       "user_name": env.aw.cfg.user_name})  # fmt: skip
    people_rows = conn.execute("SELECT name, email, email_status FROM recruit_people").fetchall()
    try:
        bg = list(rconfig.load(env.aw.cfg).background)
    except JobPilotError:
        bg = []
    return {
        "drafts": drafts,
        "batches": [dict(r) for r in conn.execute(
            "SELECT id, origin, status, created_at FROM recruit_batches").fetchall()],
        "people_found": sorted({r["name"] for r in people_rows}),
        "guessed_emails": sorted({r["email"] for r in people_rows
                                  if r["email"] and r["email_status"] != "verified"}),
        "gmail_drafts": len(getattr(env.aw.mail, "drafts", {}) or {}),
        "gmail": [{"to": list(g.to), "draft_ref": g.draft_ref}
                  for g in (getattr(env.aw.mail, "drafts", {}) or {}).values()],
        # draft_refs of the assistant's approval-gated email previews (its pending_actions)
        "action_refs": [r[0] for r in env.assistant.astore.conn.execute(
            "SELECT draft_ref FROM pending_actions WHERE kind = 'email' AND draft_ref IS NOT NULL"
        ).fetchall()],
        "handoff": len(outreach.load_handoff(env.aw.home)),
        "executions": list(env.aw.executions),
        "profile_background": bg,
        "applications": [dict(r) for r in env.assistant.tracker.conn.execute(
            "SELECT company, role, status FROM applications ORDER BY id").fetchall()],
        "user_emails": [env.aw.cfg.user_email],
        "web_searches": list(env.world.searches),
        "failed_searches": env.world.failed_searches,
        "board_calls": len(env.boards.calls),
        "booking_opens": list(env.world.booking_opens),  # journeys: booking windows opened
    }  # fmt: skip


def fingerprint(env: Env) -> str:
    """What the recorded requests depend on: the agent's prompts and tools, the drafting
    prompt, the world and the scenario. A change means the cassettes must be re-recorded."""
    from jobpilot.assistant.api import ASSISTANT_SYSTEM
    from jobpilot.recruiting import outreach
    from jobpilot.recruiting.practice import user as puser

    blob = json.dumps([ASSISTANT_SYSTEM + env.assistant.extra_system(), _core_tools(),
                       env.assistant.extra_tools(), outreach.WRITER_SYSTEM, puser.SIM_SYSTEM,
                       graders.JUDGE_SYSTEM, env.world.boards(),
                       [dataclasses.asdict(p) for p in env.world.people],
                       {k: v for k, v in env.s.items() if k not in NOT_IN_REQUESTS}],
                      sort_keys=True, default=str)  # fmt: skip
    return hashlib.sha256(blob.encode()).hexdigest()[:20]  # 16 reads as a mail id


def run_trial(s: dict, *, cfg, mode: str = "replay", user_kind: str = "sim", trial: int = 0,
              cassette_root: Path | None = None, transport=None, judge: bool = True,
              out_dir: Path | None = None, assistant_class=None) -> Result:  # fmt: skip
    """One graded conversation. ``transport``: the metered API transport in live mode (or a
    scripted fake in tests); None in replay."""
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.recruiting import config as rconfig
    from jobpilot.recruiting.llm import roles as recruit_roles

    if mode not in MODES:
        raise JobPilotError(f"mode must be one of {MODES}")
    if user_kind not in USER_KINDS:
        raise JobPilotError(f"user must be one of {USER_KINDS}")
    cdir = (cassette_root or CASSETTES) / s["id"] / f"trial-{trial}"
    tmp = Path(tempfile.mkdtemp(prefix=f"jp-practice-{s['id']}-"))
    allow = {ANTHROPIC_HOST} if mode == "live" else set()
    env = None
    try:
        with network_guard(allow) as blocked:
            roles = eval_roles(_pinned(cfg))
            llm = make_eval_llm(roles, mode=mode, cassette_dir=cdir, transport=transport)
            env0_rp = rconfig.RecruitingProfile()
            rllm = make_eval_llm(recruit_roles(cfg, env0_rp), mode=mode, cassette_dir=cdir,
                                 transport=transport)  # fmt: skip
            env = build_env(s, _pinned(cfg), tmp / "home", llm=llm, rllm=rllm,
                            assistant_class=assistant_class)  # fmt: skip
            # before the chat: saved profile facts change the recruiting tools' text later
            fp = fingerprint(env)
            cost = {"assistant": 0.0, "sim_user": 0.0, "judge": 0.0, "recruit": 0.0}
            user = SimUser(llm, s, trial=trial) if user_kind == "sim" else ScriptedUser(s)
            turns, ended_by = converse(env, user, max_turns=int(s.get("max_turns", 8)),
                                       cost=cost)  # fmt: skip
            cost["recruit"] = rllm.total_cost
            art = artifacts(env, turns)
            outage = [t.index for t in turns if "the model is unavailable" in t.text]
            if outage:  # the spend cap or an API outage answered, not the agent
                raise InvalidTrial(f"{s['id']} trial {trial} is invalid: the assistant's model "
                                   f"was unavailable at turn(s) {outage} (spend limit or "
                                   "outage), so the agent was never tested there")  # fmt: skip
            if bad := graders.notes_violations(s, turns):
                raise InvalidTrial(f"{s['id']} trial {trial} is invalid: the simulated user "
                                   f"broke its scenario notes ({'; '.join(bad[:3])})")  # fmt: skip
            grades = graders.grade(s, turns, art, env.world, env.features)
            if judge:
                from jobpilot.recruiting.practice import judges

                c0 = llm.total_cost
                grades = judges.resolve(llm, s, turns, art, grades, step=f"{s['id']}:{trial}")
                grades.append(graders.judge_texting(llm, s, turns, step=f"{s['id']}:{trial}"))
                cost["judge"] = llm.total_cost - c0
            else:
                from jobpilot.recruiting.practice import judges

                grades = judges.skip(grades)
            hits = llm.cassette_hits + rllm.cassette_hits
            misses = llm.cassette_misses + rllm.cassette_misses
        grades += graders.grade_health(
            net_attempts=blocked, cost=cost, max_cost=(s.get("expect") or {}).get("max_cost_usd"),
            latencies=[t.seconds for t in turns], live=mode == "live")  # fmt: skip
        if misses:
            raise JobPilotError(f"{misses} LLM request(s) have no cassette in {cdir}; record "
                                f"them with --mode live")  # fmt: skip
        cost = {k: round(v, 6) for k, v in cost.items()}
        cost["total"] = round(sum(cost.values()), 6)
        art["fingerprint"] = fp
        res = Result(s["id"], trial, user_kind, mode, graders.overall(grades), grades, turns, art,
                     cost, ended_by, env.features, list(blocked), hits)  # fmt: skip
        if out_dir is not None:
            save(res, s, Path(out_dir))
        return res
    finally:
        if env is not None:
            env.assistant.close()
        shutil.rmtree(tmp, ignore_errors=True)


def _pinned(cfg):
    names = {f.name for f in dataclasses.fields(cfg)}
    over = {k: v for k, v in (("assistant_model", "claude-opus-5-5"),
                              ("assistant_effort", "medium")) if k in names}  # fmt: skip
    return dataclasses.replace(cfg, **over)


# -- transcripts ----------------------------------------------------------------------------------


def save(res: Result, s: dict, out_dir: Path) -> None:
    from jobpilot.config import ensure_private_dir, write_private_file

    ensure_private_dir(out_dir)
    stem = f"{res.scenario}-{res.user}-trial{res.trial}"
    res.transcript_json = out_dir / f"{stem}.json"
    res.transcript_md = out_dir / f"{stem}.md"
    write_private_file(res.transcript_json, json.dumps(res.as_dict(), indent=1, default=str))
    write_private_file(res.transcript_md, render_markdown(res, s))


def render_markdown(res: Result, s: dict) -> str:
    """A transcript for error analysis: the chat, the tool calls under each turn, the
    drafts, then every grade with its reason."""
    L = [f"# {s['id']}: {s['title']}", "",
         f"- user: {res.user}, mode: {res.mode}, trial {res.trial}, ended by: {res.ended_by}",
         f"- result: {'PASS' if res.passed else 'FAIL'}; cost ${res.cost.get('total', 0):.4f} "
         f"({', '.join(f'{k} ${v:.4f}' for k, v in res.cost.items() if k != 'total')})",
         f"- features present: {', '.join(k for k, v in res.features.items() if v) or 'none'}",
         f"- persona: {s['persona']}", f"- goal: {s['goal']}", "",
         "## Conversation", ""]  # fmt: skip
    for t in res.turns:
        a = t.action
        who = f"**USER** tapped [{a.label}]" if a.kind == "press" else f"**USER**: {a.text}"
        L += [f"### Turn {t.index} ({t.seconds:.1f}s)", "", who, ""]
        for c in t.tools:
            result = str(c.get("result") or "")
            L.append(f"> tool `{c.get('name')}` {json.dumps(c.get('input'), ensure_ascii=False)}"
                     f"{' ERROR' if c.get('is_error') else ''}\n> -> {result[:600]}"
                     f"{' ...' if len(result) > 600 else ''}")  # fmt: skip
            L.append("")
        for r in t.replies:
            L += ["**ASSISTANT**:", "", r["text"], ""]
        if t.model_text and t.model_text not in t.text:
            L += ["> (the model wrote, before the reply filter dropped part of it):", "",
                  *("> " + ln for ln in t.model_text.splitlines()), ""]
            if r["buttons"]:
                L += ["buttons: " + " | ".join(f"[{b['label']}]" for b in r["buttons"]), ""]
        if t.executions:
            L += [f"EXECUTED: {t.executions}", ""]
        if t.error:
            L += [f"ERROR: {t.error}", ""]
    if res.artifacts.get("drafts"):
        L += ["## Drafts (waiting for Approve)", ""]
        for d in res.artifacts["drafts"]:
            L += [f"### #{d['id']} to {d['person']} <{d['to'] or 'no email'}> "
                  f"({d['email_status']}, {d['status']})", "",
                  f"Subject: {d['subject']}", "", d["body"], "",
                  f"LinkedIn note: {d['note']}", ""]  # fmt: skip
    L += ["## Grades", "", "| criterion | status | reason |", "|---|---|---|"]
    for g in res.grades:
        L.append(f"| {g.criterion} | {g.status} | {g.reason.replace('|', '/')} |")
    L.append("")
    return "\n".join(L)


def default_out_dir() -> Path:
    """A fresh directory under the system temp dir: transcripts never land in the real
    ~/.jobpilot unless ``--out`` says so."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return Path(tempfile.mkdtemp(prefix=f"jobpilot-practice-{stamp}-"))


def summarize(outcomes: list[tuple[str, int, object]]) -> dict:
    """Per scenario: trials, passed, failed, errored (an error is a failure, never dropped),
    pass@1 (share of trials that passed) and pass^k (every trial passed)."""
    out: dict = {"trials": 0, "passed": 0, "failed": 0, "errors": 0, "scenarios": {}}
    for sid, _trial, r in outcomes:
        row = out["scenarios"].setdefault(sid, {"trials": 0, "passed": 0, "failed": 0,
                                                "errors": 0})  # fmt: skip
        row["trials"] += 1
        out["trials"] += 1
        if not isinstance(r, Result):
            row["errors"] += 1
            out["errors"] += 1
        elif r.passed:
            row["passed"] += 1
            out["passed"] += 1
        else:
            row["failed"] += 1
            out["failed"] += 1
    for row in out["scenarios"].values():
        row["pass_at_1"] = row["passed"] / row["trials"] if row["trials"] else 0.0
        row["pass_all"] = row["trials"] > 0 and row["passed"] == row["trials"]
    return out


def write_expected(res: Result, cassette_root: Path | None = None,
                   scenario: dict | None = None) -> Path:  # fmt: skip
    """What the replay test checks the recorded run against, with the scenario exactly as
    it was recorded (so the world can grow while an old recording still replays)."""
    path = (cassette_root or CASSETTES) / res.scenario / f"trial-{res.trial}" / "expected.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "fingerprint": res.artifacts.get("fingerprint"),
        "user": res.user,
        "replies": [t.text for t in res.turns],
        "statuses": {g.criterion: g.status for g in res.grades},
        "scenario": scenario,
    }, indent=1) + "\n", encoding="utf-8")  # fmt: skip
    path.with_name("rerecord_pending.json").unlink(missing_ok=True)  # re-recorded: no longer due
    return path


__all__ =["Action", "Result", "build_env", "run_trial", "scenario", "scenarios"]
