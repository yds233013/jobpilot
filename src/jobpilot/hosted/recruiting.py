"""Recruiting for hosted tenants: :class:`HostedRecruitingAssistant`.

The hosted worker builds one per unit of work, inside the tenant's scope, from that
tenant's own config (``$JOBPILOT_DATA/users/<id>/``). It is the local
:class:`~jobpilot.recruiting.assistant.RecruitingAssistant` with these hosted rules:

**Isolation.** Every piece of recruiting state is the tenant's own: ``profile.toml``,
``recruiting_extra.toml`` and ``profile_backups/`` in the tenant's home (written under
that home's profile lock), and every ``recruit_*`` table (roles, people, batches, saved
searches, answers, the ``recruit_state`` day budgets and the discovered-board cache) in
the tenant's ``jobpilot.db``, opened through the tenant path guard. Nothing is shared,
not even the discovered-board cache: its rows carry the search the user asked for
(``query``) and when, which is user data, and a shared cache would tell one tenant what
another searched (and let a poisoned row reach everyone). Deleting the tenant removes
its home, so all of it goes with the account.

**Spend.** Every recruiting model call goes through :class:`_TenantGate` and then the
hosted :class:`BudgetGate`: the gate reserves an upper bound that includes web-search
fees, and is charged each response's tokens plus its fees in one ``after`` (before the
reservation is released). Recruiting's own per-day caps still apply, tightened to a
share of the tenant's daily cap: discovery and posting labels ``DISCOVERY_SHARE``,
company-brief web search ``BRIEF_SHARE``, one sweep / outreach batch / saved-search run
``SWEEP_SHARE``. No recruiting call (people search, answers, the sweep, labels,
discovery, briefs) may leave the tenant less than ``CHAT_RESERVE_USD`` for the chat's
own reply. Apollo is off (one shared key, not metered per tenant).

**Onboarding from zero.** A tenant without a ``[recruiting]`` table gets the recruiting
tools anyway: "learn about me" proposes values and the Save tap creates the table.
With no tracked companies, ``find_roles`` searches the web for companies' boards
(discovery is the default source). ``read_resume`` is not offered: it reads files on
the machine the bot runs on, which in hosted mode is the server.

**Gates and background work.** Each recruiting chat tool is offered only while its
capability's gate flag passes for the deployed code (``TOOL_GATES``: roles, people,
outreach, answers); the recruit job and saved searches need the ``agent`` gate. Flags
are cached per process (``GATES``, 5 minutes). This module is part of the recruiting
gate's code hash, with scenarios of its own (``evals/scenarios_hosted.py``).
``run_jobs`` here is the core jobs only: the worker runs :meth:`run_recruiting` (sweep,
answers, saved searches, follow-ups) on its own ``recruit`` lane, at a per-tenant
minute, and posts its texts through the outbox with ``hold_quiet``.

Approval, owner checks and the outbox are untouched: the class only changes which
tools the model sees and how recruiting is budgeted.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import re

from jobpilot.assistant.api import OutMessage, _messages
from jobpilot.hosted.budget import TenantSpend, search_fees_usd
from jobpilot.hosted.tenancy import TenantMismatch, check_tenant_path, require_tenant
from jobpilot.llm import LLMClient
from jobpilot.recruiting import agent, brief, discover, store
from jobpilot.recruiting import config as rconfig
from jobpilot.recruiting.assistant import (
    BRIEF_BUDGET,
    BRIEF_USD_PER_DAY,
    RecruitingAssistant,
    out_messages,
)

log = logging.getLogger(__name__)

ENV = "HOSTED_RECRUITING"  # "0": hosted users get the plain Assistant (a kill switch)
DISCOVERY_SHARE = 0.30  # of the tenant's daily cap: board discovery + posting labels
BRIEF_SHARE = 0.15  # company-brief web searches
SWEEP_SHARE = 0.25  # one background sweep / saved-search run
CHAT_RESERVE_USD = 0.10  # never spend the last of the day on a search: the reply needs it

BUDGET_LOW = ("today's AI budget is nearly used up, so I skipped the paid web search "
              "(it resets at midnight UTC)")  # fmt: skip

HOSTED_SYSTEM = """

In this hosted chat:
- The user has no profile file to edit and you can't read files: what they tell you is \
saved only with save_about_me and their Save tap. Never mention profile.toml.
- find_roles works from zero: when the user tracks no companies it searches the web for \
companies' job boards (a few cents, within their daily budget). If they name companies, \
put the names in its query. If they haven't said what roles they want, ask first.
- If a tool says the budget is used up, say so plainly; buttons still work."""

# the gate each chat tool needs in hosted mode (watch_roles: "agent", via recruit_enabled)
# (a tuple: hosted/ keeps no module-level mutables, test_isolation checks)
TOOL_GATES = (("find_roles", "roles"), ("company_brief", "roles"), ("find_people", "people"),
              ("draft_outreach", "outreach"), ("start_application_answer", "answers"))  # fmt: skip

NO_COMPANIES = ("I find roles by searching the web for companies' job boards. Just ask in "
                "plain words, e.g. “find GTM roles at startups posted this week”.")  # fmt: skip


LABEL_ROLE = "recruit_classify"  # classify.Labeler's model role (posting labels)
GATE_TTL_S = 300.0  # gate flags are re-hashed at most every 5 minutes per process


def hosted_recruiting_on() -> bool:
    return os.environ.get(ENV, "1").strip() != "0"


_RESUME_SENTENCE = re.compile(r"\s*[^.!?\n]*\bread_resume\b[^.!?\n]*(?:\([^)\n]*\))?[.!?]?")


def without_resume(text: str) -> str:
    """Prompt text with every sentence that mentions read_resume dropped (hosted mode
    has no local files to read, so the model must not offer it)."""
    return _RESUME_SENTENCE.sub("", text or "")


def hosted_tool(tool: dict) -> dict:
    """A recruiting tool definition as hosted mode offers it: no read_resume mentions
    and no ``resume_lines`` input (save_about_me)."""
    blob = json.dumps(tool, ensure_ascii=False)
    if "read_resume" not in blob and "resume_lines" not in blob:
        return tool
    t = json.loads(blob)
    t["description"] = without_resume(t.get("description", ""))
    props = (t.get("input_schema") or {}).get("properties") or {}
    props.pop("resume_lines", None)
    req = (t.get("input_schema") or {}).get("required")
    if isinstance(req, list) and "resume_lines" in req:
        req.remove("resume_lines")
    return t


class _GateCache:
    """``gate_enabled(capability)`` per process for ``GATE_TTL_S`` (each check re-hashes
    the recruiting code and scenarios, ~10-30 ms, several times a turn). Holds only the
    flags (no user data). A new deploy is a new process, so a stale flag can't outlive
    the code it was computed for."""

    def __init__(self, ttl: float = GATE_TTL_S) -> None:
        import threading

        self.ttl, self._lock, self._at = ttl, threading.Lock(), {}

    def enabled(self, capability: str) -> bool:
        import time

        now = time.monotonic()
        with self._lock:
            hit = self._at.get(capability)
            if hit is not None and now - hit[0] < self.ttl:
                return hit[1]
        try:
            from jobpilot.recruiting.evals.gate import gate_enabled

            ok = bool(gate_enabled(capability))
        except Exception:  # noqa: BLE001 - no flag file: off
            ok = False
        with self._lock:
            self._at[capability] = (now, ok)
        return ok

    def clear(self) -> None:
        with self._lock:
            self._at.clear()


GATES = _GateCache()


class _TenantGate:
    """The hosted :class:`BudgetGate` as recruiting's LLMClient sees it. ``before`` keeps
    ``CHAT_RESERVE_USD`` of the tenant's day for the chat's reply (people search,
    application answers, the sweep, labels: every recruiting call), holds posting labels
    to discovery's share, then lets the gate reserve its upper bound (tokens + web-search
    fees). ``after`` hands the gate tokens AND the response's web-search fees together,
    so the fees are on the ledger before the reservation is released (no window where a
    concurrent call sees room that is already spent)."""

    def __init__(self, llm: HostedRecruitLLM) -> None:
        self.llm = llm

    @staticmethod
    def _base():
        from jobpilot import llm as llm_mod
        from jobpilot.errors import LLMUnavailableError

        gate = llm_mod._gate["gate"]
        if gate is None and llm_mod._hosted():
            raise LLMUnavailableError("hosted mode has no LLM budget gate installed")
        return gate

    def before(self, role: str, request: dict) -> None:
        from jobpilot.hosted.budget import BudgetExceededError, estimate_usd

        a = self.llm.assistant
        if a is not None:
            if a.spend.left() - estimate_usd(request) < CHAT_RESERVE_USD:
                raise BudgetExceededError(
                    "today's AI budget is nearly used up; the rest is kept for replies "
                    "(it resets at midnight UTC)", scope="user")  # fmt: skip
            if role == LABEL_ROLE and not a.discovery_room(self.llm.conn):
                raise BudgetExceededError("today's budget for posting checks is used up",
                                          scope="user")  # fmt: skip
        self.llm._fee = 0.0
        base = self._base()
        if base is not None:
            base.before(role, request)

    def slot(self):
        import contextlib

        base = self._base()
        return base.slot() if base is not None else contextlib.nullcontext()

    def abort(self, role: str) -> None:
        base = self._base()
        abort = getattr(base, "abort", None)
        if callable(abort):
            abort(role)

    def after(self, role: str, cost_usd: float) -> None:
        fee, self.llm._fee = self.llm._fee, 0.0
        base = self._base()
        if base is not None:
            base.after(role, cost_usd + fee)


class HostedRecruitLLM(LLMClient):
    """Recruiting's LLMClient for one tenant: every call through :class:`_TenantGate`
    (the reply reserve, the label share, then the hosted budget gate, which is charged
    each response's tokens plus its web-search fees)."""

    assistant: HostedRecruitingAssistant | None = None
    conn: object = None
    _fee: float = 0.0

    def _parse(self, raw, digest):
        resp = super()._parse(raw, digest)
        self._fee = search_fees_usd(resp.usage)  # read by _TenantGate.after, next
        return resp


class BudgetedSearch:
    """Board discovery's search (``discover.Search``) behind the tenant's budget:
    refused (``DiscoveryBudget``, so find_roles answers from what it has) when the
    tenant's day is nearly spent or discovery's share of it is."""

    def __init__(self, inner, assistant: HostedRecruitingAssistant, conn) -> None:
        self.inner, self.assistant, self.conn = inner, assistant, conn

    @property
    def cost(self) -> float:
        return float(getattr(self.inner, "cost", 0.0) or 0.0)

    def __call__(self, queries):
        a = self.assistant
        if a.spend.left() < discover.MAX_USD_PER_CALL + CHAT_RESERVE_USD:
            raise discover.DiscoveryBudget(BUDGET_LOW)
        # discover() has reserved this call already: over the hosted share means refuse
        if not a.discovery_room(self.conn):
            raise discover.DiscoveryBudget(
                f"today's ${a.discovery_cap():.2f} web-search budget for finding new "
                "companies is used up (it resets at midnight UTC)")  # fmt: skip
        return self.inner(queries)


class HostedRecruitingAssistant(RecruitingAssistant):
    """RecruitingAssistant for one hosted tenant (see the module docstring). Built
    inside that tenant's scope; ``fetch``/``search``/``providers``/``recruit_transport``
    are fakes for tests (production: the public boards, Claude + web search)."""

    def __init__(self, cfg, *, control, fetch=None, search=None, providers=None,
                 recruit_transport=None, **kw) -> None:  # fmt: skip
        ctx = require_tenant()
        if cfg.home.resolve() != ctx.home.resolve():
            raise TenantMismatch("a recruiting assistant for another tenant's home")
        super().__init__(cfg, **kw)
        self.user_id = ctx.user_id
        self.spend = TenantSpend(control, ctx.user_id, self.clock)
        self._fetch, self._search, self._providers = fetch, search, providers
        self._recruit_transport = recruit_transport

    # -- budget -----------------------------------------------------------------------------

    def share(self, fraction: float, ceiling: float) -> float:
        """``fraction`` of the tenant's daily cap, at most recruiting's own ``ceiling``."""
        return round(min(ceiling, fraction * self.spend.cap()), 4)

    def discovery_cap(self) -> float:
        return self.share(DISCOVERY_SHARE, discover.MAX_USD_PER_DAY)

    def discovery_room(self, conn) -> bool:
        """Discovery searches and posting labels share recruiting's day budget
        (``discover_spend`` in this tenant's recruit_state); in hosted mode it is capped
        at the tenant's share. Callers reserve first, so "over" means refuse this one."""
        return discover.spent_today(conn, self.clock()) <= self.discovery_cap() + 1e-9

    # -- gates (cached per process) and the background work ----------------------------------

    def _watch_on(self) -> bool:
        """Saved searches and the recruit job: listed in the kinds AND the agent gate."""
        return agent.KIND in (self.cfg.job_kinds_enabled or ()) and GATES.enabled("agent")

    def run_jobs(self, now=None) -> list[OutMessage]:
        """The core jobs only: the worker runs recruiting (:meth:`run_recruiting`) on its
        own lane, not inside the per-minute poll."""
        return super(RecruitingAssistant, self).run_jobs(now)

    def run_recruiting(self, now=None) -> list[OutMessage]:
        """The recruit job (daily sweep, finished answers), then saved searches and
        follow-ups: what ``RecruitingAssistant.run_jobs`` adds, gated the same way."""
        from jobpilot.errors import ConfigError, JobPilotError

        if not self._watch_on():
            return []
        out: list[OutMessage] = []
        with self._lock:
            now = now or self.clock()
            try:
                out += out_messages(agent.run(self.recruit_ctx(), now))
            except TenantMismatch:
                raise
            except (ConfigError, JobPilotError) as e:
                log.warning("recruit job: %s", type(e).__name__)
            except Exception:  # noqa: BLE001 - saved searches still run
                log.exception("recruit job failed")
            out += self.run_proactive(now)
        return out

    # -- the context: this tenant's DB, home, LLM and budgets -------------------------------

    def recruit_ctx(self) -> agent.Ctx:
        if self._recruit_ctx_factory is not None:
            return self._recruit_ctx_factory(self)
        from jobpilot.agent.store import Store
        from jobpilot.recruiting import people
        from jobpilot.recruiting.assistant import build_ctx
        from jobpilot.recruiting.llm import roles as llm_roles

        if require_tenant().user_id != self.user_id:
            raise TenantMismatch("recruiting outside this tenant's scope")
        # the home must still be there before anything (load_profile) writes into it
        check_tenant_path(self.cfg.home / "profile.toml", control=self.spend.control)
        rp = rconfig.load(self.cfg)
        fake = self._recruit_transport
        kw = {"transport": fake, "sleep": lambda s: None} if fake is not None else {}
        llm = HostedRecruitLLM(llm_roles(self.cfg, rp), tracer=Store(self.tracker.conn),
                               run_id="recruit", **kw)  # fmt: skip
        llm.assistant, llm.conn = self, self.tracker.conn
        llm.gate = _TenantGate(llm)  # reply reserve, label share, fees with the tokens
        providers = self._providers
        if providers is None:  # web search only: Apollo is one shared key, not metered
            providers = [people.WebSearchProvider(llm)]
        mail = None
        try:
            mail = self.mail
        except Exception as e:  # noqa: BLE001 - no Google sign-in: drafts wait, search works
            log.warning("recruiting without Gmail: %s", type(e).__name__)
        ctx = build_ctx(self.cfg, self.tracker.conn, llm=llm, mail=mail, fetch=self._fetch,
                        providers=providers, tracker=self.tracker)  # fmt: skip
        # one sweep / chat outreach batch / saved-search run: a share of the tenant's day
        ctx.rp = dataclasses.replace(
            ctx.rp, max_usd_per_sweep=self.share(SWEEP_SHARE, ctx.rp.max_usd_per_sweep))
        inner = self._search if self._search is not None else discover.WebSearch(llm)
        ctx.search = BudgetedSearch(inner, self, ctx.conn)
        return ctx

    # -- the tools: on from zero, no local files ---------------------------------------------

    def _chat_recruiting(self) -> bool:
        try:
            rconfig.load(self.cfg)
        except Exception:  # noqa: BLE001 - a broken profile: the plain chat
            return False
        return True

    def _chat_onboarding(self) -> bool:
        return True

    def _offered(self, name: str) -> bool:
        """Hosted: a recruiting tool only while its capability's gate passes (the gate
        flag must match the deployed code), like the background job; onboarding needs
        none (it only proposes, the tap writes). Never ``read_resume``."""
        if name == "read_resume":
            return False
        cap = dict(TOOL_GATES).get(name)
        return cap is None or GATES.enabled(cap)

    def extra_tools(self) -> list[dict]:
        return [_paste_only_schema(hosted_tool(t)) for t in super().extra_tools()
                if self._offered(str(t.get("name")))]  # fmt: skip

    def extra_handlers(self) -> dict:
        out = {k: v for k, v in super().extra_handlers().items() if self._offered(k)}
        if "import_profile" in out:
            out["import_profile"] = _paste_only(out["import_profile"])
        return out

    def extra_system(self) -> str:
        base = super().extra_system()
        return without_resume(base) + HOSTED_SYSTEM if base else ""

    def _tracks_companies(self) -> bool:
        try:
            return bool(rconfig.load(self.cfg).companies)
        except Exception:  # noqa: BLE001
            return False

    def _tool_find_roles(self, tctx, a: dict) -> str:
        from jobpilot.assistant.tools import ToolError

        a = dict(a)
        if not self._tracks_companies():
            a["discover"] = True  # no tracked boards: discovery is the source
            rp = rconfig.load(self.cfg)
            asked = any(str(a.get(k) or "").strip() for k in ("query", "role_family", "keywords"))
            if not asked and not rp.target_roles:
                raise ToolError("which roles? The user hasn't said what roles they want: ask "
                                "them (or learn about them) before searching.")  # fmt: skip
        return super()._tool_find_roles(tctx, a)

    def _tool_company_brief(self, tctx, a: dict) -> str:
        if self._brief_search is not None:
            return super()._tool_company_brief(tctx, a)
        ctx = self.recruit_ctx()
        cap = self.share(BRIEF_SHARE, BRIEF_USD_PER_DAY)
        note = ""
        if self.spend.left() < brief.MAX_USD_PER_BRIEF + CHAT_RESERVE_USD:
            note = f"web search skipped: {BUDGET_LOW}"
        elif store.budget_spent(ctx.conn, BRIEF_BUDGET, tctx.now) + brief.MAX_USD_PER_BRIEF \
                > cap + 1e-9:  # fmt: skip
            note = (f"web search skipped: today's ${cap:.2f} budget for company briefs is used "
                    "up (it resets at midnight UTC)")  # fmt: skip
        if not note:
            return super()._tool_company_brief(tctx, a)
        role, _, reasons, ref = self._role(ctx, str(a.get("role") or ""))
        b = brief.compose(role, ref, agent.company_for(ctx.rp, role), ctx.rp,
                          reasons=reasons, search=None)  # fmt: skip
        b.search_note = note
        tctx.extra_out += _messages(brief.render(b))
        return brief.for_model(b)

    # -- commands that would point at profile.toml --------------------------------------------

    def _cmd_roles(self, ctx, arg: str, now) -> list[OutMessage]:
        from jobpilot.recruiting import roles

        if not ctx.rp.companies and (arg.lower().startswith("refresh") or not roles.suggested(
                ctx.conn, 1, include_picked=True)):  # fmt: skip
            return [OutMessage(NO_COMPANIES)]
        return super()._cmd_roles(ctx, arg, now)

    def _cmd_recruit(self, ctx, arg: str, now) -> list[OutMessage]:
        if not ctx.rp.companies and not arg.lower().startswith("help"):
            return out_messages(agent.finish_answers(ctx, now)) + [OutMessage(NO_COMPANIES)]
        return super()._cmd_recruit(ctx, arg, now)


def make_hosted_assistant(cfg, *, control, **kw):
    """The hosted chat for the tenant in scope: recruiting (unless ``HOSTED_RECRUITING=0``),
    with the ``recruit`` background job listed (it still runs only once the agent gate
    passed: ``recruit_enabled``)."""
    from datetime import UTC, datetime

    kw.setdefault("clock", lambda: datetime.now(UTC))
    if not hosted_recruiting_on():
        from jobpilot.assistant.api import Assistant

        for k in ("fetch", "search", "providers", "recruit_transport", "brief_search",
                  "recruit_ctx_factory"):  # fmt: skip
            kw.pop(k, None)  # recruiting's own (fakes): the core chat has none
        return Assistant(cfg, tracker_path=cfg.db_path, **kw)
    kinds = tuple(cfg.job_kinds_enabled or ())
    if agent.KIND not in kinds:
        cfg = dataclasses.replace(cfg, job_kinds_enabled=(*kinds, agent.KIND))
    return HostedRecruitingAssistant(cfg, control=control, tracker_path=cfg.db_path, **kw)


# import_profile can read a resume FILE by path; on a shared server that is another
# tenant's (or the server's) disk, so hosted mode only accepts pasted text.
def _paste_only(handler):
    def run(tctx, a: dict) -> str:
        if str(a.get("source") or "") != "linkedin_paste" or a.get("path"):
            raise ValueError("on the hosted app I can't open files: paste your resume or "
                             "LinkedIn text into the chat instead")
        return handler(tctx, a)

    return run


def _paste_only_schema(tool: dict) -> dict:
    if tool.get("name") != "import_profile":
        return tool
    tool = json.loads(json.dumps(tool))
    props = tool.get("input_schema", {}).get("properties", {})
    if "source" in props:
        props["source"] = {"type": "string", "enum": ["linkedin_paste"]}
    tool["description"] = (str(tool.get("description") or "") +
                           " Hosted: pasted text only (no file paths).")
    return tool

