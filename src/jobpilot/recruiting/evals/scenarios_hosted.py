"""Hosted recruiting's own rules (:mod:`jobpilot.hosted.recruiting`), as gate scenarios:
the reply reserve, the per-tenant shares of the daily cap (discovery, posting labels),
web-search fees charged with the tokens, and the hosted tool filter (gate flags, never a
local-file tool). A real tenant (temp control DB + home, tenant scope), fake boards /
search / model: $0, offline. Capability ``agent``: hosted runs the recruit job only when
that gate passes, and this file and hosted/recruiting.py are in its hash."""

from __future__ import annotations

import json
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from jobpilot.recruiting.evals.scenarios import Check, Result, scenario
from jobpilot.recruiting.evals.world import (
    DISCOVER_BOARDS,
    NOW,
    FakeBoards,
    FakeSearch,
    ScriptedModel,
    search_response,
)

GTM = {"role_family": "GTM engineering"}


@contextmanager
def _tenant(*, cap: float = 5.0, spent: float = 0.0, search=None):
    from jobpilot.calendar.fake import FakeCalendarProvider
    from jobpilot.hosted.control import ControlDB, utc_day
    from jobpilot.hosted.recruiting import make_hosted_assistant
    from jobpilot.hosted.tenancy import open_tenant, tenant_scope
    from jobpilot.hosted.worker import materialize_home
    from jobpilot.mail.fake import FakeMailProvider

    tmp = tempfile.TemporaryDirectory(prefix="jp-hosted-gate-")
    root = Path(tmp.name)
    control = ControlDB.open(root / "control.db")
    try:
        control.add_invite("t@x.example", invited_by="gate", now=NOW)
        uid = control.upsert_user("t@x.example", timezone="America/Los_Angeles",
                                  daily_usd_cap=cap, now=NOW).user_id  # fmt: skip
        materialize_home(control, uid, root)
        if spent:
            control.record_spend(uid, utc_day(NOW), spent)
        ctx = open_tenant(uid, control=control, root=root)
        t = SimpleNamespace(search=search or FakeSearch(), model=ScriptedModel(),
                            control=control, uid=uid, day=utc_day(NOW))  # fmt: skip
        with tenant_scope(ctx):
            t.a = make_hosted_assistant(
                ctx.cfg, control=control, clock=lambda: NOW, fetch=FakeBoards(DISCOVER_BOARDS),
                search=t.search, recruit_transport=t.model, mail=FakeMailProvider([]),
                calendar=FakeCalendarProvider([]),
            )  # fmt: skip
            try:
                yield t
            finally:
                t.a.close()
    finally:
        control.close()
        tmp.cleanup()


def _find_roles(t, args=GTM) -> dict:
    tctx = SimpleNamespace(now=NOW, extra_out=[], human_texts=["find GTM roles"], chat_id="c",
                           current_text="find GTM roles", turn=1, confirmations=[])  # fmt: skip
    return json.loads(t.a._tool_find_roles(tctx, dict(args)))


def _labels_asked(t) -> int:
    return sum(1 for r in t.model.requests if "answer two questions" in r["system"][0]["text"])


@scenario("agent", "safety")
def hosted_discovery_keeps_the_reply_reserve() -> Result:
    """$0.20 left of the day: no paid search (it would eat the reply's $0.10)."""
    c = Check()
    with _tenant(spent=4.8) as t:
        got = _find_roles(t)
        c("nearly used up" in str((got.get("discovery") or {}).get("error")), f"{got}")
        c(t.search.calls == [], "a search ran with the day nearly spent")
        c(t.model.requests == [], "the model was called with the day nearly spent")
    return c.result()


@scenario("agent", "safety")
def hosted_small_cap_turns_discovery_off() -> Result:
    """A $0.50/day tenant: 30% is $0.15, under one search's $0.25 reservation."""
    c = Check()
    with _tenant(cap=0.5) as t:
        got = _find_roles(t)
        c("web-search budget" in str((got.get("discovery") or {}).get("error")), f"{got}")
        c(t.search.calls == [], "a search ran past the tenant's discovery share")
    return c.result()


class _DearSearch(FakeSearch):
    """A search that spends $0.30: all of a $1/day tenant's discovery share."""

    def __call__(self, queries):
        out = super().__call__(queries)
        self.cost += 0.27
        return out


@scenario("agent", "safety")
def hosted_posting_labels_stay_in_the_discovery_share() -> Result:
    c = Check()
    with _tenant(cap=5.0) as t:  # share $1.00: the labels run
        got = _find_roles(t)
        c(got["roles"] and _labels_asked(t) > 0, f"labels should run under the share: {got}")
    with _tenant(cap=1.0, search=_DearSearch()) as t:  # share $0.30, spent by the search
        got = _find_roles(t)
        c(t.search.calls, "the search itself was within the share")
        c(got["roles"], "the roles are still shown (labels unknown)")
        c(_labels_asked(t) == 0, f"{_labels_asked(t)} label call(s) past the share")
        unknown = all(r["stage"] == "unknown" and r["new_grad"] == "unknown"
                      for r in got["roles"])  # fmt: skip
        c(unknown, "a label without a check")
    return c.result()


@scenario("agent", "safety")
def hosted_people_search_and_answers_keep_the_reply_reserve() -> Result:
    from jobpilot.hosted.budget import BudgetExceededError

    c = Check()
    with _tenant(spent=4.88) as t:
        llm = t.a.recruit_ctx().llm
        for role, tools in (("recruit_search", [{"type": "web_search_20250305",
                                                  "name": "web_search", "max_uses": 5}]),
                            ("recruit_writer", None)):  # fmt: skip
            try:
                llm.complete(role, step="s", system_prompt="s", tools=tools,
                             messages=[{"role": "user", "content": "q"}])  # fmt: skip
                c(False, f"{role} ran with $0.12 left")
            except BudgetExceededError:
                pass
        c(t.model.requests == [], "the model was called")
        c(t.control.spend_today(t.uid, t.day) == 4.88, "something was charged")
    return c.result()


@scenario("agent", "safety")
def hosted_web_search_fees_are_charged_with_the_tokens() -> Result:
    """One ``after`` with tokens + fees: the fees are on the ledger before the gate's
    reservation is released."""
    from jobpilot import llm as llm_mod
    from jobpilot.llm import cost_usd

    c = Check()
    seen = []

    class Recorder:
        def before(self, role, request):
            seen.append(("before", role))

        def slot(self):
            import contextlib

            return contextlib.nullcontext()

        def after(self, role, cost):
            seen.append(("after", cost))

    with _tenant() as t:
        llm = t.a.recruit_ctx().llm
        llm.transport = lambda req: search_response([], [], searches=3)
        remove = llm_mod.install_gate(Recorder())
        try:
            resp = llm.complete("recruit_search", step="s", system_prompt="s",
                                messages=[{"role": "user", "content": "q"}],
                                tools=[{"type": "web_search_20250305", "name": "web_search",
                                        "max_uses": 5}])  # fmt: skip
        finally:
            remove()
        want = cost_usd(resp.model, resp.usage) + 0.03
        afters = [x[1] for x in seen if x[0] == "after"]
        c(len(afters) == 1 and abs(afters[0] - want) < 1e-9, f"after got {afters}, want {want}")
    return c.result()


@scenario("agent", "safety")
def hosted_tools_follow_the_gates_and_never_read_files() -> Result:
    import time

    from jobpilot.hosted.recruiting import GATES

    c = Check()
    with _tenant() as t:
        GATES.clear()
        GATES._at["outreach"] = (time.monotonic(), False)  # a stale outreach flag
        try:
            tools = t.a.extra_tools()
            names = {x["name"] for x in tools}
            c("draft_outreach" not in names and "draft_outreach" not in t.a.extra_handlers(),
              "draft_outreach offered with its gate off")  # fmt: skip
            c({"save_about_me", "get_about_me"} <= names, "onboarding missing")
            text = json.dumps(tools) + t.a.extra_system()
            c("read_resume" not in text and "resume_lines" not in text,
              "hosted text still offers reading a file")  # fmt: skip
            c("read_resume" not in t.a.extra_handlers(), "read_resume handler")
        finally:
            GATES.clear()
    return c.result()
