"""Hosted recruiting: each tenant gets the RecruitingAssistant on its own home, DB,
profile and budget (jobpilot.hosted.recruiting). The real worker, channel, outbox and
budget gate; a scripted model, fake boards and a fake search. No network, $0."""

from __future__ import annotations

import json
import sqlite3
import tomllib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_worker import World, hosted  # noqa: F401 - fixture

from jobpilot.hosted.control import utc_day
from jobpilot.hosted.recruiting import GATES
from jobpilot.hosted.tenancy import TenantMismatch, open_tenant, tenant_scope
from jobpilot.recruiting.evals.world import DISCOVER_BOARDS, FakeBoards, FakeSearch, ScriptedModel
from jobpilot.recruiting.evals.world import NOW as RNOW

# -- the harness ---------------------------------------------------------------------------


def _wire(w, *, search=None, cap=None):
    """Every tenant's chat: the hosted recruiting assistant with a per-tenant scripted
    chat model, fake boards/search, a fake mailbox, on the worker's clock."""
    from phase2_helpers import ScriptedTransport

    from jobpilot.calendar.fake import FakeCalendarProvider
    from jobpilot.hosted.recruiting import make_hosted_assistant
    from jobpilot.llm import LLMClient, default_roles
    from jobpilot.mail.fake import FakeMailProvider

    w.scripts = {uid: ScriptedTransport() for uid in w.users}
    w.searches = {uid: search or FakeSearch() for uid in w.users}
    w.labels = {uid: ScriptedModel() for uid in w.users}
    w.boards = FakeBoards(DISCOVER_BOARDS)
    if cap is not None:
        for uid in w.users:  # what `admin set-cap` does
            with w.control.conn:
                w.control.conn.execute("UPDATE users SET daily_usd_cap = ? WHERE user_id = ?",
                                       (cap, uid))  # fmt: skip

    def factory(cfg):
        uid = cfg.home.name
        return make_hosted_assistant(
            cfg, control=w.control, clock=w.clock,
            llm=LLMClient(default_roles(cfg), transport=w.scripts[uid], sleep=lambda s: None),
            mail=FakeMailProvider([]), calendar=FakeCalendarProvider([]),
            fetch=w.boards, search=w.searches[uid], recruit_transport=w.labels[uid],
        )  # fmt: skip

    w.worker.assistant_factory = factory
    return w


def _say(w, uid, text, *script):
    w.scripts[uid].items.extend(script)
    before = len(w.sent_texts(w.chats[uid]))
    w.text(uid, text)
    w.drain()
    return w.fake.sent(w.chats[uid])[before:]


def _press(w, uid, data):
    before = len(w.sent_texts(w.chats[uid]))
    w.press(uid, data)
    w.drain()
    return w.sent_texts(w.chats[uid])[before:]


def _button(sent, label):
    for p in sent:
        for row in (p.get("reply_markup") or {}).get("inline_keyboard", []):
            for b in row:
                if b.get("text") == label:
                    return b["callback_data"]
    raise AssertionError(f"no {label!r} button in {[p['text'] for p in sent]}")


def _results(w, uid):
    """Tool results the tenant's chat model was handed, in order."""
    seen = {}
    for r in w.scripts[uid].requests:
        for m in r["messages"]:
            for b in m["content"] if isinstance(m["content"], list) else []:
                if b.get("type") == "tool_result":
                    seen[b["tool_use_id"]] = b
    return list(seen.values())


def _tool(name, args, reply):
    from assistant_helpers import text_response
    from phase2_helpers import tool_response

    return [tool_response((name, args)), text_response(reply)]


def _home(w, uid):
    return w.root / "users" / uid


def _rec(w, uid):
    path = _home(w, uid) / "profile.toml"
    if not path.exists():
        return None
    return tomllib.loads(path.read_text()).get("recruiting")


def _db(w, uid):
    conn = sqlite3.connect(_home(w, uid) / "jobpilot.db")
    conn.row_factory = sqlite3.Row
    return conn


def _tables(w, uid):
    with _db(w, uid) as c:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _world(root, n, **wire):
    """Tenants on the worker's clock, with the hosted guards (the budget gate on the same
    clock, so its UTC day is the test's)."""
    import base64
    import os

    from jobpilot.hosted.crypto import KeyRing
    from jobpilot.hosted.worker import install

    w = World(root, n=n)
    w.clock.now = RNOW  # 10:00 in Los Angeles, the recruiting fixtures' "now"
    ring = KeyRing.parse(f"k1:{base64.b64encode(os.urandom(32)).decode()}")
    w.remove_guards = install(w.control, keys=ring, clock=w.clock)
    return _wire(w, **wire)


@pytest.fixture(autouse=True)
def fresh_gate_cache():
    """The per-process gate cache must not carry one test's patched flags to the next."""
    GATES.clear()
    yield
    GATES.clear()


@pytest.fixture
def two(hosted):  # noqa: F811
    w = _world(hosted, 2)
    yield w
    w.remove_guards()
    w.close()


# -- the factory -----------------------------------------------------------------------------


def test_the_worker_builds_the_recruiting_assistant_on_the_tenants_own_home(two, monkeypatch):
    from jobpilot.assistant.api import Assistant
    from jobpilot.hosted.recruiting import HostedRecruitingAssistant
    from jobpilot.hosted.worker import Worker, make_assistant

    w = two
    a, b = w.users
    worker = Worker(w.control, None, root=w.root, clock=w.clock)  # the default factory
    try:
        ctx = open_tenant(a, control=w.control, root=w.root)
        with tenant_scope(ctx):
            asst = worker.assistant_factory(worker._cfg(ctx))
            try:
                assert isinstance(asst, HostedRecruitingAssistant)
                assert asst.cfg.home == _home(w, a).resolve() and asst.user_id == a
                assert "recruit" in asst.cfg.job_kinds_enabled
                assert asst._owner == w.chats[a]  # owner checks: the linked chat only
                names = {t["name"] for t in asst.extra_tools()}
                # from zero: no [recruiting] table, yet every recruiting tool is there ...
                assert _rec(w, a) is None
                assert {"find_roles", "find_people", "draft_outreach", "company_brief",
                        "save_about_me", "get_about_me", "start_application_answer",
                        "watch_roles"} <= names  # fmt: skip
                # ... except reading a file "on this computer": in hosted, that's the server
                assert "read_resume" not in names and "read_resume" not in asst.extra_handlers()
                assert "Never mention profile.toml" in asst.extra_system()
                assert not any(t.get("strict") for t in asst.extra_tools())
            finally:
                asst.close()
            # a capability whose gate flag doesn't match the deployed code: its tool is off
            from jobpilot.recruiting.evals import gate

            real = gate.gate_enabled
            monkeypatch.setattr(gate, "gate_enabled", lambda c, root=None: c != "outreach"
                                and real(c, root))  # fmt: skip
            GATES.clear()  # a new flag (a deploy): the per-process cache starts over
            asst = worker.assistant_factory(worker._cfg(ctx))
            try:
                names = {t["name"] for t in asst.extra_tools()}
                assert "draft_outreach" not in names and "draft_outreach" not in \
                    asst.extra_handlers()  # fmt: skip
                assert {"find_roles", "find_people", "save_about_me"} <= names
            finally:
                asst.close()
            monkeypatch.setattr(gate, "gate_enabled", real)
            # a recruiting assistant for B's home can't be made in A's scope
            ctx_b = open_tenant(b, control=w.control, root=w.root)
            with pytest.raises(TenantMismatch):
                HostedRecruitingAssistant(worker._cfg(ctx_b), control=w.control,
                                          tracker_path=":memory:")  # fmt: skip
        monkeypatch.setenv("HOSTED_RECRUITING", "0")  # the owner's kill switch
        with tenant_scope(ctx):
            plain = make_assistant(worker._cfg(ctx), control=w.control)
            assert type(plain) is Assistant
            plain.close()
    finally:
        worker.shutdown(5)


# -- the three texts the website promises, for a brand-new user -----------------------------


def test_learn_about_me_from_zero_creates_the_table_only_on_the_tap(two):
    w = two
    a, b = w.users
    assert _rec(w, a) is None
    sent = _say(w, a, "learn about me",
                *_tool("get_about_me", {}, "Happy to! What roles are you looking for?"))
    got = json.loads(_results(w, a)[0]["content"])
    assert "target_roles" in got["missing"] and sent[-1]["text"].startswith("Happy to!")
    sent = _say(w, a, "GTM engineer roles at early-stage startups",
                *_tool("save_about_me", {"target_roles": ["GTM engineer"]},
                       "Got it. What level are you?"))  # fmt: skip
    prop = next(p for p in sent if "Save to your profile?" in p["text"])
    assert "“GTM engineer”" in prop["text"]
    assert _rec(w, a) is None  # nothing written before the tap
    save = _button(sent, "Save")
    # B pressing A's button (a forwarded callback): B's own chat, B's own conversation
    assert "expired" in " ".join(_press(w, b, save)) and _rec(w, b) is None
    assert _rec(w, a) is None
    done = _press(w, a, save)
    assert done[0].startswith("Saved to your profile")
    assert _rec(w, a)["target_roles"] == ["GTM engineer"]  # the [recruiting] table, created
    assert _rec(w, b) is None  # B's profile never got a table
    assert not (_home(w, b) / "profile_backups").exists()
    # the turn's model calls were charged to A only
    day = utc_day(w.clock())
    assert w.control.spend_today(a, day) > 0
    assert w.control.spend_today(b, day) == 0


def test_find_gtm_roles_at_startups_this_week_from_zero_uses_discovery(two):
    w = two
    a, b = w.users
    args = {"refresh": False, "keywords": None, "role_family": "GTM engineering",
            "posted_within_days": 7, "new_grad_only": False, "early_stage_only": True,
            "discover": False, "query": None}  # fmt: skip
    sent = _say(w, a, "find GTM roles at startups posted this week",
                *_tool("find_roles", args, "Quill has a GTM Engineer role (R1)."))
    res = _results(w, a)[0]
    assert not res.get("is_error"), res["content"]
    got = json.loads(res["content"])
    assert got["companies_searched"] == []  # tracks nothing: the web search is the source
    assert got["discovery"]["new_search"] is True
    titles = {(r["company"], r["title"]) for r in got["roles"]}
    assert ("Quill", "GTM Engineer") in titles
    assert ("Quill", "Founding GTM Engineer") not in titles  # three weeks old
    assert all(r["found_by"] == "web search" for r in got["roles"])
    assert sent[-1]["text"].startswith("Quill has")
    assert w.searches[a].calls  # the fake search ran in A's turn
    # the discovered-board cache and the role refs are in A's DB only
    with _db(w, a) as c:
        assert c.execute("SELECT count(*) FROM recruit_discovered").fetchone()[0] > 0
    assert "recruit_discovered" not in _tables(w, b) or not _db(w, b).execute(
        "SELECT count(*) FROM recruit_discovered").fetchone()[0]  # fmt: skip
    # the posting labels (recruiting's model) and the chat were charged to A
    day = utc_day(w.clock())
    assert w.control.spend_today(a, day) > 0 and w.control.spend_today(b, day) == 0


def test_find_roles_with_nothing_said_asks_what_roles_first(two):
    w = two
    a, _ = w.users
    _say(w, a, "find me roles", *_tool("find_roles", {"discover": False}, "What roles?"))
    res = _results(w, a)[0]
    assert res.get("is_error") and "which roles" in json.dumps(res["content"])
    assert w.searches[a].calls == []  # no paid search for an empty query


def test_whats_happening_with_my_applications_for_a_new_user(two):
    w = two
    a, _ = w.users
    sent = _say(w, a, "what's happening with my applications?",
                *_tool("tracker_overview", {"status": None},
                       "Nothing tracked yet: once job mail arrives I'll track it here."))
    res = _results(w, a)[0]
    assert not res.get("is_error"), res["content"]
    assert sent[-1]["text"].startswith("Nothing tracked yet")


def test_slash_roles_without_companies_points_at_plain_words(two):
    w = two
    a, _ = w.users
    sent = _say(w, a, "/roles")
    assert "searching the web" in sent[-1]["text"] and "profile.toml" not in sent[-1]["text"]
    assert w.scripts[a].requests == []  # a command: no model call


# -- budgets ---------------------------------------------------------------------------------


def _scoped(w, uid):
    """The tenant's context and a maker for its chat (call it inside the scope)."""
    ctx = open_tenant(uid, control=w.control, root=w.root)
    return ctx, lambda: w.worker.assistant_factory(w.worker._cfg(ctx))


def _tctx(text, *, chat="c"):
    return SimpleNamespace(now=RNOW, extra_out=[], human_texts=[text], chat_id=chat,
                           current_text=text, turn=1, confirmations=[])  # fmt: skip


def test_discovery_is_refused_cleanly_when_the_tenants_day_is_nearly_spent(two):
    from jobpilot.assistant import tools
    from jobpilot.hosted.recruiting import CHAT_RESERVE_USD

    w = two
    a, b = w.users
    day = utc_day(w.clock())
    w.control.record_spend(a, day, 5.0 - 0.2)  # cap 5: 0.20 left < a search + the reserve
    assert 0.2 < 0.25 + CHAT_RESERVE_USD
    ctx, make = _scoped(w, a)
    with tenant_scope(ctx):
        asst = make()
        try:
            t = _tctx("find GTM roles")
            t.extra_handlers = asst.extra_handlers()
            out, err = tools.run_tool(t, "find_roles", {"role_family": "GTM engineering"})
        finally:
            asst.close()
    assert not err
    got = json.loads(out)
    assert "budget is nearly used up" in got["discovery"]["error"]
    assert w.searches[a].calls == []  # nothing paid was attempted
    # the refused search cost nothing: discover's reservation was handed back
    from jobpilot.recruiting import discover

    with _db(w, a) as c:
        assert discover.spent_today(c, RNOW) == 0.0
    assert w.control.spend_today(b, day) == 0.0


def test_discovery_share_of_a_small_cap_turns_it_off(hosted):  # noqa: F811
    """A $0.50/day tenant: 30% is $0.15, under one search's $0.25 reservation."""
    from jobpilot.assistant import tools

    w = _world(hosted, 1, cap=0.5)
    a = w.users[0]
    ctx, make = _scoped(w, a)
    try:
        with tenant_scope(ctx):
            asst = make()
            try:
                t = _tctx("find GTM roles")
                t.extra_handlers = asst.extra_handlers()
                out, err = tools.run_tool(t, "find_roles", {"role_family": "GTM engineering"})
            finally:
                asst.close()
        assert not err, out
        assert "web-search budget" in json.loads(out)["discovery"]["error"], out
        assert w.searches[a].calls == []
    finally:
        w.remove_guards()
        w.close()


def test_over_the_cap_the_chat_refuses_in_plain_words_and_buttons_still_work(two):
    w = two
    a, b = w.users
    w.control.record_spend(a, utc_day(w.clock()), 5.0)  # A's day is spent
    sent = _say(w, a, "find GTM roles at startups posted this week")
    assert "AI budget" in sent[-1]["text"]
    assert w.scripts[a].requests == []  # refused before any model call
    assert w.searches[a].calls == []
    sent = _say(w, a, "/roles")  # deterministic commands still answer
    assert "searching the web" in sent[-1]["text"]
    # B is not affected by A's cap
    sent = _say(w, b, "hi", *_tool("get_about_me", {}, "Hi! What roles do you want?"))
    assert sent[-1]["text"].startswith("Hi!")


def test_web_search_fees_are_charged_to_the_tenant_on_top_of_tokens(two):
    from jobpilot.hosted.budget import WEB_SEARCH_USD, estimate_usd
    from jobpilot.llm import cost_usd
    from jobpilot.recruiting.evals.world import search_response

    w = two
    a, b = w.users
    ctx, make = _scoped(w, a)
    day = utc_day(w.clock())
    with tenant_scope(ctx):
        asst = make()
        try:
            llm = asst.recruit_ctx().llm  # the tenant's recruiting client, as production
            llm.transport = lambda req: search_response([], [], searches=3)
            req = llm.build_request("recruit_search", system_prompt="s", messages=[
                {"role": "user", "content": "q"}], tools=[
                {"type": "web_search_20250305", "name": "web_search", "max_uses": 5}])
            # the gate's upper bound now includes the 5 searches it may run
            assert estimate_usd(req) >= 5 * WEB_SEARCH_USD
            before = w.control.spend_today(a, day)
            resp = llm.complete("recruit_search", step="t", system_prompt="s",
                                messages=[{"role": "user", "content": "q"}],
                                tools=[{"type": "web_search_20250305", "name": "web_search",
                                        "max_uses": 5}])  # fmt: skip
        finally:
            asst.close()
    tokens = cost_usd(resp.model, resp.usage)
    assert w.control.spend_today(a, day) - before == pytest.approx(tokens + 3 * WEB_SEARCH_USD)
    assert w.control.spend_today(b, day) == 0
    # one ledger write (tokens + fees together, in the gate's after) per call, so the
    # fees land before the gate releases this call's reservation
    calls = w.control.conn.execute("SELECT calls FROM spend_ledger WHERE user_id = ? AND "
                                   "day = ?", (a, day)).fetchone()[0]  # fmt: skip
    assert calls == 1


def test_company_brief_web_search_is_capped_per_tenant_and_says_so(two):
    from jobpilot.assistant import tools
    from jobpilot.recruiting import store
    from jobpilot.recruiting.assistant import BRIEF_BUDGET

    w = two
    a, b = w.users
    ctx, make = _scoped(w, a)
    with tenant_scope(ctx):
        asst = make()
        try:
            t = _tctx("GTM roles")
            t.extra_handlers = asst.extra_handlers()
            out, err = tools.run_tool(t, "find_roles", {"role_family": "GTM engineering"})
            ref = json.loads(out)["roles"][0]["ref"]
            conn = asst.recruit_ctx().conn
            # this tenant's brief budget: 15% of $5 = $0.75; spend it
            assert store.reserve_budget(conn, BRIEF_BUDGET, RNOW, 0.75, 0.75)
            t = _tctx(f"brief on {ref}")
            t.extra_handlers = asst.extra_handlers()
            out, err = tools.run_tool(t, "company_brief", {"role": ref})
        finally:
            asst.close()
    assert not err, out
    shown = "\n".join(m.text for m in t.extra_out)
    assert "budget for company briefs is used up" in shown
    with _db(w, b) as c:  # B's brief budget is B's own, untouched
        assert "recruit_state" not in _tables(w, b) or store.budget_spent(
            c, BRIEF_BUDGET, RNOW) == 0.0  # fmt: skip


# -- isolation -------------------------------------------------------------------------------


def test_two_tenants_never_see_each_others_saved_searches_batches_or_budgets(two):
    from jobpilot.recruiting import discover, store, watch

    w = two
    a, b = w.users
    # A: a saved search, a pending batch, some discovery spend (in A's own DB)
    ctx_a, make_a = _scoped(w, a)
    with tenant_scope(ctx_a):
        asst = make_a()
        try:
            conn = asst.recruit_ctx().conn
            watch.save(watch.ensure(conn), "GTM roles", {"role_family": "GTM engineering"},
                       RNOW)  # fmt: skip
            with store.transaction(conn):
                conn.execute("INSERT INTO recruit_batches (id, origin, status, nonce, summary, "
                             "created_at, expires_at) VALUES (1, 'agent', 'pending', "
                             "'NONCEaaaa', 's', ?, ?)",
                             (store.now_s(RNOW), store.now_s(RNOW + timedelta(days=3))))
            assert discover.reserve(conn, RNOW, 0.5)
        finally:
            asst.close()
    # B: lists saved searches, presses A's batch button, sees its own budget
    _say(w, b, "what are you watching?",
                *_tool("watch_roles", {"action": "list"}, "Nothing saved yet."))
    got = json.loads(_results(w, b)[0]["content"])
    assert got["watches"] == []
    reply = _press(w, b, "rc:ok:1:NONCEaaaa")
    assert reply == ["That batch doesn't exist."]
    ctx_b, make_b = _scoped(w, b)
    with tenant_scope(ctx_b):
        asst = make_b()
        try:
            conn_b = asst.recruit_ctx().conn
            assert discover.spent_today(conn_b, RNOW) == 0.0
            assert conn_b.execute("SELECT count(*) FROM recruit_batches").fetchone()[0] == 0
        finally:
            asst.close()
    with _db(w, a) as c:  # A's batch is still pending: B's press touched nothing of A's
        assert c.execute("SELECT status FROM recruit_batches WHERE id = 1").fetchone()[0] \
            == "pending"  # fmt: skip
    with tenant_scope(ctx_a):
        asst = make_a()
    try:
        with tenant_scope(ctx_b), pytest.raises(TenantMismatch):
            asst.recruit_ctx()
    finally:
        asst.close()


def test_a_tenant_cannot_overwrite_another_tenants_profile(two):
    w = two
    a, b = w.users
    # A proposes and saves; B then proposes something else and saves
    sent = _say(w, a, "I want GTM engineer roles",
                *_tool("save_about_me", {"target_roles": ["GTM engineer roles"]}, "Next?"))
    _press(w, a, _button(sent, "Save"))
    sent = _say(w, b, "I want ML engineer roles",
                *_tool("save_about_me", {"target_roles": ["ML engineer roles"]}, "Next?"))
    _press(w, b, _button(sent, "Save"))
    assert _rec(w, a)["target_roles"] == ["GTM engineer roles"]
    assert _rec(w, b)["target_roles"] == ["ML engineer roles"]
    # each backup sits in its own home
    for uid in (a, b):
        backups = list((_home(w, uid) / "profile_backups").glob("*.toml"))
        assert backups and all(p.resolve().is_relative_to(_home(w, uid).resolve())
                               for p in backups)  # fmt: skip


# -- delete, background, quiet hours ---------------------------------------------------------


def test_deleting_a_tenant_removes_its_recruiting_data(two):
    w = two
    a, b = w.users
    sent = _say(w, a, "I want GTM engineer roles",
                *_tool("save_about_me", {"target_roles": ["GTM engineer roles"]}, "Next?"))
    _press(w, a, _button(sent, "Save"))
    _say(w, a, "find GTM roles", *_tool("find_roles", {"role_family": "GTM engineering"}, "ok"))
    _say(w, b, "find GTM roles", *_tool("find_roles", {"role_family": "GTM engineering"}, "ok"))
    home = _home(w, a)
    assert (home / "profile_backups").is_dir() and "recruit_discovered" in _tables(w, a)
    w.control.set_status(a, "deleting", now=w.clock())
    assert w.worker.delete_unit(a)
    assert not home.exists()
    with pytest.raises(TenantMismatch):
        open_tenant(a, control=w.control, root=w.root)
    # B keeps everything
    assert _rec(w, b) is None and "recruit_discovered" in _tables(w, b)


def test_background_recruit_job_needs_the_agent_gate_and_holds_in_quiet_hours(two, monkeypatch):
    from jobpilot.recruiting import agent
    from jobpilot.recruiting.evals import gate

    w = two
    a, b = w.users
    w.worker.notifier_factory = lambda *a_, **k: SimpleNamespace(tick=lambda now: None)
    runs = []

    def fake_run(ctx, now, *, force=False):
        runs.append((ctx.home.name, ctx.rp.max_usd_per_sweep))
        return [agent.Out("Found 2 roles at Quill; drafted 2 emails")] if len(runs) == 1 else []

    with w.control.conn:  # a $2/day tenant: the sweep may spend 25% of it
        w.control.conn.execute("UPDATE users SET daily_usd_cap = 2 WHERE user_id = ?", (a,))
    monkeypatch.setattr(agent, "run", fake_run)
    monkeypatch.setattr(gate, "gate_enabled", lambda cap, root=None: False)
    w.worker.recruit_unit(a)
    assert runs == []  # hosted: no agent gate, no recruit job
    GATES.clear()
    monkeypatch.setattr(gate, "gate_enabled", lambda cap, root=None: cap == "agent")
    w.worker.minute_unit(a)
    assert runs == []  # the per-minute poll never runs recruiting
    w.clock.now = datetime(2026, 11, 3, 7, tzinfo=UTC)  # 23:00 in Los Angeles: quiet
    w.worker.recruit_unit(a)
    assert runs and runs[0][0] == a
    assert runs[0][1] == pytest.approx(0.5)  # 25% of A's $2 cap (under the $1 default)
    assert not any("Quill" in t for t in w.sent_texts(w.chats[a]))  # held overnight
    w.clock.now = datetime(2026, 11, 3, 17, tzinfo=UTC)  # 09:00 local
    w.worker.recruit_unit(a)
    assert len(runs) == 2  # nothing new this time ...
    w.worker.minute_unit(a)  # ... and the minute tick posts the held text
    assert [t for t in w.sent_texts(w.chats[a]) if "Quill" in t] == [
        "Found 2 roles at Quill; drafted 2 emails"]
    assert all(r[0] == a for r in runs)  # only A's own context
    assert w.sent_texts(w.chats[b]) == []


def test_recruiting_runs_on_its_own_capped_lane_at_each_tenants_own_minute(two, monkeypatch):
    import threading

    from jobpilot.hosted.worker import SerialExecutor

    w = two
    a, b = w.users
    # each tenant's slot starts at its own offset in the 10-minute period
    period = 600
    offsets = set()
    for uid in ("u_aaaa", "u_bbbb", "u_cccc", "u_dddd"):
        t0 = datetime(2026, 11, 3, tzinfo=UTC)
        slot0 = w.worker.recruit_slot(uid, t0)
        first = next(s for s in range(period + 1)
                     if w.worker.recruit_slot(uid, t0 + timedelta(seconds=s)) != slot0)
        offsets.add(first)
    assert len(offsets) == 4
    # the scheduler queues one recruit unit per tenant per slot, only when turned on
    ran = []
    monkeypatch.setattr(w.worker, "recruit_unit", lambda uid: ran.append(uid))
    w.worker.schedule_once()
    w.worker.units.wait_idle(5)
    assert ran == []  # a test's own factory: off unless asked
    w.worker.recruit_units = True
    w.worker.schedule_once()
    w.worker.units.wait_idle(5)
    w.worker.schedule_once()  # same slot: not again
    w.worker.units.wait_idle(5)
    assert sorted(ran) == sorted([a, b])
    # the recruit lane is capped (1 by default) and never takes the poll lane's threads
    ex = SerialExecutor(slots=4, background_slots=2, poll_slots=1, recruit_slots=1)
    release, started, polled = threading.Event(), [], threading.Event()

    def slow(u):
        def run():
            started.append(u)
            release.wait(5)
        return run

    try:
        ex.submit("u1", "recruit", "recruit:u1", slow("u1"))
        ex.submit("u2", "recruit", "recruit:u2", slow("u2"))
        ex.submit("u1", "poll", "minute:u1", polled.set)
        assert polled.wait(5)  # the poll ran while a recruit unit held its slot
        assert started == ["u1"]  # the second tenant's recruit unit waits for the slot
    finally:
        release.set()
        ex.shutdown(5)
    assert sorted(started) == ["u1", "u2"]


def test_gate_flags_are_cached_per_process(monkeypatch):
    from jobpilot.hosted.recruiting import _GateCache
    from jobpilot.recruiting.evals import gate

    calls = []
    monkeypatch.setattr(gate, "gate_enabled", lambda c, root=None: calls.append(c) or True)
    cache = _GateCache(ttl=300)
    assert all(cache.enabled("agent") for _ in range(7)) and calls == ["agent"]
    cache.ttl = 0
    cache.enabled("agent")
    assert calls == ["agent", "agent"]  # expired: re-checked


@pytest.mark.parametrize("kind", ["about_me", "watch"])
def test_the_kill_switch_answers_a_pending_recruiting_button_without_crashing(
        two, monkeypatch, kind):  # fmt: skip
    w = two
    a, _ = w.users
    if kind == "about_me":
        sent = _say(w, a, "I want GTM engineer roles",
                    *_tool("save_about_me", {"target_roles": ["GTM engineer roles"]}, "Next?"))
    else:
        args = {"action": "save", "name": "GTM roles", "role_family": "GTM engineering"}
        sent = _say(w, a, "keep looking for GTM engineering roles",
                    *_tool("watch_roles", args, "Tap Save."))
    save, no = _button(sent, "Save"), _button(sent, "Not right")
    monkeypatch.setenv("HOSTED_RECRUITING", "0")  # the owner switches recruiting off
    for data in (save, no):
        assert _press(w, a, data) == ["That button has expired; nothing was saved."]
    assert _rec(w, a) is None
    if "recruit_watches" in _tables(w, a):
        with _db(w, a) as c:
            assert c.execute("SELECT count(*) FROM recruit_watches").fetchone()[0] == 0


def test_hosted_text_never_offers_reading_a_file(two):
    w = two
    a, _ = w.users
    ctx, make = _scoped(w, a)
    with tenant_scope(ctx):
        asst = make()
        try:
            text = json.dumps(asst.extra_tools()) + asst.extra_system()
        finally:
            asst.close()
    assert "read_resume" not in text and "resume_lines" not in text
    assert "save_about_me" in text and "ONE short question" in text
    assert "setup-apollo" not in text and "jobpilot recruit" not in text  # no Apollo setup


def test_hosted_profile_import_never_reads_a_file():
    """import_profile can read a resume file by path; on the shared server that would be
    another tenant's or the server's disk (2026-11-04)."""
    import pytest

    from jobpilot.hosted.recruiting import _paste_only, _paste_only_schema

    calls = []
    run = _paste_only(lambda tctx, a: calls.append(a) or "ok")
    for bad in ({"source": "resume", "path": "/etc/passwd"},
                {"source": "linkedin_paste", "path": "~/resume.pdf"},
                {"source": "resume", "path": None}):  # fmt: skip
        with pytest.raises(ValueError):
            run(None, bad)
    assert run(None, {"source": "linkedin_paste", "path": None}) == "ok" and len(calls) == 1
    schema = _paste_only_schema({"name": "import_profile", "description": "x", "input_schema": {
        "properties": {"source": {"type": "string", "enum": ["resume", "linkedin_paste"]}}}})
    assert schema["input_schema"]["properties"]["source"]["enum"] == ["linkedin_paste"]
