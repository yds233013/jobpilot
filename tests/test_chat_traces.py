"""Production chat traces (monitor/turns.py): every real chat turn gets a privacy-safe
record with tool calls, checks fired, cost, latency and user signals; failure flags come
from code signals; the weekly review queue plugs into open/axial coding and pin; health
summary for the CLI and the hosted ops page; tenants never see each other's traces.
Fakes only: no network, no model."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from assistant_helpers import Clock, priya_thread, propose_reply, text_response
from phase2_helpers import ScriptedTransport, make_cfg, tool_response
from telegram_fakes import OWNER, FakeTelegram, make_api

from jobpilot.assistant.api import Assistant
from jobpilot.assistant.channels import telegram_setup as setup
from jobpilot.assistant.channels.telegram import TelegramChannel
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.llm import LLMClient, default_roles
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.monitor import turns

NOW = datetime(2026, 10, 27, 16, 0, tzinfo=UTC)


class Live:
    """A real Assistant behind the real Telegram channel, a scripted model."""

    def __init__(self, tmp_path, *items):
        self.cfg = make_cfg(telegram_owner_chat_id=OWNER)
        self.transport = ScriptedTransport(*items)
        llm = LLMClient(default_roles(self.cfg), transport=self.transport, sleep=lambda s: None)
        mail = FakeMailProvider(priya_thread())
        mail.now = NOW
        self.asst = Assistant(self.cfg, llm=llm, mail=mail, calendar=FakeCalendarProvider([]),
                              tracker_path=tmp_path / "t.db", clock=Clock())  # fmt: skip
        self.fake = FakeTelegram()
        self.ch = TelegramChannel(make_api(self.fake), self.asst, setup.PairingStore(self.cfg),
                                  typing_interval=0.01)  # fmt: skip

    def say(self, text):
        self.fake.text(text)
        self.ch.poll_once(timeout=0)

    def press(self, data):
        self.fake.press(data)
        self.ch.poll_once(timeout=0)

    @property
    def conn(self):
        return self.asst.tracker.conn

    def rows(self):
        return turns.rows(self.conn)

    def buttons(self):
        return [b["callback_data"] for p in self.fake.sent() for row in
                (p.get("reply_markup") or {}).get("inline_keyboard", []) for b in row]


# -- recording ------------------------------------------------------------------------------------


def test_every_turn_is_recorded_with_tools_cost_and_latency(tmp_path):
    w = Live(tmp_path, tool_response(("no_such_tool", {})), text_response("Sorry, couldn't."))
    w.say("find my recruiter emails, reach me at casey@example.com or 415-555-0199")
    (r,) = w.rows()
    assert r["kind"] == "message" and r["turn"] == 1
    assert "[email]" in r["input"] and "[phone]" in r["input"]
    assert "casey@example.com" not in r["input"] and "555-0199" not in r["input"]
    assert r["chat"] != OWNER and OWNER not in r["chat"]  # a hash, never the chat id
    assert json.loads(r["tools"]) == [{"name": "no_such_tool", "error": True, "empty": False,
                                       "capped": False}]  # fmt: skip
    assert r["llm_calls"] == 2 and r["cost_usd"] > 0 and r["latency_ms"] >= 0
    assert "tool_error" in turns.flags_of(r)
    assert "Sorry" in r["reply"]


def test_a_pasted_key_is_never_stored_in_a_trace(tmp_path):
    w = Live(tmp_path)
    w.say("my key is sk-ant-api03-" + "x" * 40)
    (r,) = w.rows()
    assert r["input"].startswith("[withheld") and "sk-ant" not in json.dumps(dict(r))


def test_the_claim_gate_firing_is_a_check_and_a_flag(tmp_path):
    w = Live(tmp_path, text_response("Done! I sent the email to Priya."))
    w.say("reply to priya")
    (r,) = w.rows()
    assert json.loads(r["checks"]) == {"claim_gate": 1}
    assert "unbacked_claim" in turns.flags_of(r)


def test_approve_and_cancel_are_signals_and_feed_the_approve_rate(tmp_path):
    w = Live(tmp_path, propose_reply(), text_response("Here's a draft."),
             propose_reply(body="Hi Priya, can't make it. Casey"), text_response("Another."))
    w.say("tell priya I'm in")
    approve = next(d for d in w.buttons() if d.startswith("act:approve:"))
    w.press(approve)
    w.say("draft a no for priya instead")
    cancel = [d for d in w.buttons() if d.startswith("act:cancel:")][-1]
    w.press(cancel)
    rs = w.rows()
    assert [r["kind"] for r in rs] == ["message", "button", "message", "button"]
    assert [r["input"] for r in rs if r["kind"] == "button"] == ["approve", "cancel"]
    assert json.loads(rs[0]["actions"]) == [1]  # the preview it showed
    assert "nonce" not in rs[1]["input"] and ":" not in rs[1]["input"]  # never the data
    h = turns.health(w.conn, since=NOW - timedelta(days=3650))
    assert h["approved"] == 1 and h["declined"] == 1 and h["approve_rate"] == 0.5


def test_thats_wrong_flags_the_answer_before_it(tmp_path):
    w = Live(tmp_path, text_response("You have 3 interviews this week."),
             text_response("Sorry, let me check again."))
    w.say("how many interviews do i have this week")
    w.say("that's wrong, I have two")
    first, second = w.rows()
    assert turns.flags_of(first)["said_wrong"].startswith("next message")
    assert "said_wrong" in json.loads(second["signals"])
    assert not turns.flags_of(second)


def test_a_rephrased_request_flags_the_answer_before_it(tmp_path):
    w = Live(tmp_path, text_response("I can't find any."), text_response("Still nothing."),
             text_response("Ok."))
    w.say("find backend engineer roles in san francisco")
    w.say("can you find backend engineer roles in san francisco please")
    w.say("thanks")
    a, b, c = w.rows()
    assert "rephrased" in turns.flags_of(a) and "similarity" in turns.flags_of(a)["rephrased"]
    assert not turns.flags_of(b)  # "thanks" isn't a rephrase


def test_giving_up_flags_the_answer_before_it(tmp_path):
    w = Live(tmp_path, text_response("Which Priya?"), text_response("Ok."))
    w.say("email priya")
    w.say("never mind, I'll do it myself")
    a, _ = w.rows()
    assert "gave_up" in turns.flags_of(a)


def test_a_cancel_marked_wrong_flags_the_turn_that_drafted_it(tmp_path):
    w = Live(tmp_path, propose_reply(), text_response("Here's a draft."))
    w.say("tell priya I'm in")
    w.press([d for d in w.buttons() if d.startswith("act:cancel:")][-1])
    w.press("why:1:wrong")
    first = w.rows()[0]
    assert turns.flags_of(first)["said_wrong"] == "the user cancelled #1 as wrong"


def test_a_crash_is_recorded_as_a_flag(tmp_path):
    w = Live(tmp_path)
    w.asst._handle_message = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    w.say("hello")
    (r,) = w.rows()
    assert "crashed" in turns.flags_of(r) and "boom" not in json.dumps(dict(r))


def test_flags_from_code_signals_are_binary_and_explained(tmp_path):
    import sqlite3

    conn = sqlite3.connect(":memory:")
    with turns.collect("message", "draft both") as t:
        turns.tool("propose_email", "a recipient you didn't type", error=True)
        turns.tool("propose_email", "a recipient you didn't type", error=True)
        turns.tool("find_roles", json.dumps({"roles": [], "note": "x"}))
        turns.tool("search_email", "not run: cap", error=True, capped=True)
        turns.check("tool_cap")
        turns.check("planted_text")
        turns.check("budget_refused")
    turns.save(conn, t, chat_id="c")
    (r,) = turns.rows(conn)
    flags = turns.flags_of(r)
    assert set(flags) == {"tool_error", "empty_result", "draft_rejected_twice", "tool_cap",
                          "planted_text", "budget_refused"}  # fmt: skip
    assert flags["draft_rejected_twice"] == "2 drafts refused by code this turn"
    assert flags["empty_result"] == "empty result: find_roles"
    assert all(isinstance(v, str) and v for v in flags.values())


def test_nothing_is_collected_outside_a_turn():
    turns.check("claim_gate")
    turns.tool("x", "")
    turns.llm(1.0)
    assert turns.active() is None


@pytest.mark.parametrize("out,empty", [
    ("", True), ("[]", True), ('{"roles": [], "note": "none"}', True),
    ('{"roles": [{"t": 1}], "people": []}', False), ("Found 3 emails", False),
    ('{"answer": "x"}', False)])  # fmt: skip
def test_empty_results(out, empty):
    assert turns.is_empty(out) is empty


# -- health ---------------------------------------------------------------------------------------


def _row(conn, at, kind="message", text="hi", *, cost=0.01, ms=1000, flags=None, verb=None):
    turns.ensure_schema(conn)
    conn.execute(
        "INSERT INTO chat_traces (at, chat, kind, input, reply, flags, checks, cost_usd, "
        "latency_ms) VALUES (?, 'c', ?, ?, 'ok', ?, ?, ?, ?)",
        (at.isoformat(timespec="seconds"), kind, verb or text, json.dumps(flags or {}),
         json.dumps({"claim_gate": 1} if flags else {}), cost, ms))  # fmt: skip
    conn.commit()


def test_health_summary_numbers():
    import sqlite3

    conn = sqlite3.connect(":memory:")
    for i, ms in enumerate([1000, 2000, 3000, 4000, 10000]):
        _row(conn, NOW - timedelta(hours=i), ms=ms, flags={"tool_error": "x"} if i == 0 else None)
    _row(conn, NOW, "button", verb="approve", ms=10)
    _row(conn, NOW, "button", verb="not_now", ms=10)
    _row(conn, NOW - timedelta(days=9), ms=99999)  # out of the window
    h = turns.health(conn, since=NOW - timedelta(days=7))
    assert (h["asks"], h["buttons"], h["flagged"]) == (5, 2, 1)
    assert h["success"] == 0.8 and h["approve_rate"] == 0.5
    assert h["p50_ms"] == 3000 and h["p90_ms"] == 10000
    assert h["cost_per_turn"] == pytest.approx(0.01)
    assert h["checks"] == {"claim_gate": 1} and h["flags"] == {"tool_error": 1}
    text = "\n".join(turns.health_lines(h))
    assert "80%" in text and "p90 10.0 s" in text and "approve rate: 50%" in text


def test_monitor_health_cli(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from jobpilot.monitor import cli

    w = Live(tmp_path, text_response("hello"))
    w.say("hi there")
    monkeypatch.setattr(cli, "_cfg", lambda: _cfg_at(w.cfg, tmp_path / "t.db"))
    res = CliRunner().invoke(cli.monitor_app, ["health"])
    assert res.exit_code == 0, res.output
    assert "last day" in res.output and "turns 1" in res.output


def _cfg_at(cfg, db):
    import dataclasses

    class C:
        pass

    c = C()
    c.__dict__.update({f.name: getattr(cfg, f.name) for f in dataclasses.fields(cfg)})
    c.db_path, c.home, c.tz = db, cfg.home, cfg.tz
    return c


# -- the review queue, open coding and pin ---------------------------------------------------------


def test_the_review_queue_is_flagged_plus_a_seeded_sample_and_skips_reviewed():
    import sqlite3

    conn = sqlite3.connect(":memory:")
    for i in range(30):
        _row(conn, NOW - timedelta(minutes=i), text=f"ask {i}",
             flags={"tool_error": "x"} if i % 10 == 0 else None)  # fmt: skip
    q = turns.review_queue(conn, since=NOW - timedelta(days=7), flagged=20, sample=5, seed="w1")
    assert sum(i.graders_failed for i in q) == 3 and len(q) == 8
    assert q == turns.review_queue(conn, since=NOW - timedelta(days=7), flagged=20, sample=5,
                                   seed="w1")  # deterministic per week
    again = turns.review_queue(conn, since=NOW - timedelta(days=7), flagged=20, sample=5,
                               seed="w1", skip={q[0].ref})  # fmt: skip
    assert q[0].ref not in {i.ref for i in again}
    assert all(i.source == "chat" and i.item.startswith("turn:") for i in q)


def test_review_notes_go_to_open_coding_and_p_pins_a_replayable_scenario(tmp_path):
    from jobpilot.evals import datasets
    from jobpilot.evals import errors as ea
    from jobpilot.evals.assistant_suite import assistant_scenarios
    from jobpilot.evals.pin import pin_chat
    from jobpilot.evals.store import EvalStore

    w = Live(tmp_path, text_response("You have 3 interviews."), text_response("Sorry."))
    w.say("how many interviews this week? ask riley@acme.com")
    w.say("no, that's wrong")
    store = EvalStore.open(tmp_path / "evals.db")
    queue = turns.review_queue(w.conn, since=NOW - timedelta(days=3650), sample=5, seed="x")
    assert queue[0].graders_failed and "said_wrong" in queue[0].text
    answers = iter(["counted interviews it never looked up", "p", "", "q"])
    res = turns.review_session(
        store, queue, show=lambda s: None, ask=lambda q: next(answers),
        pin=lambda item, note: pin_chat(item, conn=w.conn, why=note, confirm=lambda t: True))
    assert res == {"reviewed": 2, "failures": 1, "pinned": 1}
    notes = ea.uncoded_failures(store, ["chat"])
    assert list(notes.values()) == ["counted interviews it never looked up"]
    # the pinned scenario: the user's words, redacted, scripted; the gate requires it
    (s,) = datasets.production_scenarios()
    assert s["opening"] == "how many interviews this week? ask [email]"
    assert s["script"] == ["done"] and s["tags"][0] == "production" and s["world"] == {}
    assert s["id"] in datasets.pinned_assistant_ids()
    assert s["id"] in {x["id"] for x in assistant_scenarios()}
    assert "riley@acme.com" not in datasets.production_scenarios_path().read_text()
    assert datasets.production_scenarios_path().stat().st_mode & 0o077 == 0
    assert not str(datasets.production_scenarios_path()).startswith(str(datasets.DATA_DIR))


def test_a_pinned_production_scenario_replays_in_the_assistant_suite(tmp_path, monkeypatch):
    from eval_fakes import FakeLLM

    from jobpilot.config import load_config
    from jobpilot.evals.assistant_suite import run_assistant_case
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.evals.pin import pin_chat
    from jobpilot.evals.variants import get_variant

    w = Live(tmp_path, text_response("Nothing found."), text_response("Ok."),
             text_response("Ok."))  # fmt: skip
    w.say("find ml roles")
    w.say("check again for ml roles please")
    w.say("thanks")
    row = pin_chat("turn:2", conn=w.conn, confirm=lambda t: True, why="rephrase")
    from jobpilot.evals import datasets

    (s,) = datasets.production_scenarios()
    assert row["case"]["id"] == s["id"] and s["script"] == [{"say": s["script"][0]["say"]},
                                                            "done"]  # fmt: skip
    cfg = load_config()

    class Echo:
        def __init__(self, cfg, **kw):
            pass

        def handle_message(self, chat_id, text):
            from jobpilot.assistant.api import OutMessage

            return [OutMessage(f"echo {text}")]

        def handle_button(self, chat_id, data):
            return []

        def pending_actions(self):
            return []

    llm = make_eval_llm(eval_roles(cfg), mode="live", cassette_dir=tmp_path / "c",
                        transport=FakeLLM())  # fmt: skip
    ok, scores, out = run_assistant_case(s, cfg=cfg, variant=get_variant("baseline"), llm=llm,
                                         judge=False, user_kind="scripted",
                                         assistant_factory=Echo)  # fmt: skip
    assert out["ended_by"] == "done" and out["n_turns"] == 2
    assert [t["action"]["text"] for t in out["turns"] if t["actor"] == "user"][:2] == [
        "find ml roles", "check again for ml roles please"]


def test_eval_pin_takes_a_chat_turn_ref(tmp_path, monkeypatch):
    from jobpilot.evals.pin import pin
    from jobpilot.evals.store import EvalStore

    w = Live(tmp_path, text_response("hi"))
    w.say("hello there")
    w.asst.tracker.conn.commit()
    row = pin(EvalStore.open(tmp_path / "e.db"), "chat:turn:1", confirm=lambda t: True,
              product_db=tmp_path / "t.db")  # fmt: skip
    assert row["suite"] == "assistant" and row["pinned_from"] == "chat:turn:1"


def test_export_is_a_traces_file_and_redacted(tmp_path):
    from jobpilot.evals import errors as ea

    w = Live(tmp_path, text_response("Riley is at riley@acme.com, +1 415 555 0100."))
    w.say("what's riley's email")
    rows = turns.export(w.conn, since=NOW - timedelta(days=3650))
    path = tmp_path / "chat.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    (item,) = ea.file_items(path)
    assert item.source == "chat" and "acme.com" not in path.read_text()
    assert "555" not in path.read_text()


# -- hosted: each tenant's traces live in its own DB -----------------------------------------------


def test_hosted_traces_stay_in_each_tenants_own_db(tmp_path, monkeypatch):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent / "hosted"))
    from test_worker import World

    from jobpilot.assistant.api import OutMessage
    from jobpilot.tracker import db

    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s" * 32)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobpilot.test")

    class Tracing:
        def __init__(self, cfg):
            self.cfg = cfg
            self.conn = db.connect(cfg.db_path)

        def handle_message(self, chat_id, text):
            turns.check("claim_gate")  # a check fired inside the tenant's turn
            return [OutMessage(f"echo {text}")]

        def handle_button(self, chat_id, data):
            return []

        def mark_delivered(self, ids):
            return []

        def save_turn_trace(self, chat_id, trace, replies):
            return turns.save(self.conn, trace, chat_id=chat_id, replies=replies)

        def close(self):
            self.conn.close()

    w = World(tmp_path, 2)
    w.worker = w.new_worker(assistant_factory=Tracing)
    a, b = w.users
    try:
        w.text(a, "CANARY-A find roles")
        w.text(b, "CANARY-B find people")
        w.text(a, "CANARY-A again")
        w.drain()
    finally:
        w.close()
    for uid, mine, theirs, n in ((a, "CANARY-A", "CANARY-B", 2), (b, "CANARY-B", "CANARY-A", 1)):
        conn = db.connect(tmp_path / "users" / uid / "jobpilot.db")
        try:
            rs = turns.rows(conn)
            assert len(rs) == n and all(mine in r["input"] for r in rs)
            assert not any(theirs in r["input"] or theirs in r["reply"] for r in rs)
            assert json.loads(rs[0]["checks"]) == {"claim_gate": 1}
        finally:
            conn.close()


def test_monitor_review_cli_one_step_from_note_to_pinned_scenario(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from jobpilot.evals import datasets
    from jobpilot.monitor import cli

    w = Live(tmp_path, text_response("You have 3 interviews."), text_response("Sorry."))
    w.say("how many interviews this week")
    w.say("that's wrong")
    w.conn.commit()
    monkeypatch.setattr(cli, "_cfg", lambda: _cfg_at(w.cfg, tmp_path / "t.db"))
    monkeypatch.setattr(cli, "_now", lambda: datetime.now(UTC))
    res = CliRunner().invoke(cli.monitor_app, ["review", "--since", "52w", "--no-code"],
                             input="made up a count\np\n\nq\n")  # fmt: skip
    assert res.exit_code == 0, res.output
    assert "1 pinned" in res.output and "made up a count" in res.output
    assert len(datasets.production_scenarios()) == 1
