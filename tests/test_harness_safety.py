"""Red-team pins for the agent harness (2026-11-13): failure honesty, loop and cost caps,
secrets, privacy of search queries. Each test failed against the code before its fix;
see docs/HARNESS_SAFETY.md. No network, no model: fakes and scripted responses only."""

from datetime import UTC, datetime, timedelta

from phase2_helpers import make_cfg
from telegram_fakes import NETWORK_DOWN, OWNER, FakeAssistant, FakeTelegram, make_api

from jobpilot.assistant.api import Button, OutMessage
from jobpilot.assistant.channels import telegram_setup as setup
from jobpilot.assistant.channels.telegram import TelegramChannel

NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)


# -- 6. failure handling: a Telegram outage never swallows a reply -------------------------------


def _channel(reply, clock=lambda: NOW):
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    fake = FakeTelegram()
    asst = FakeAssistant(reply=reply)
    ch = TelegramChannel(make_api(fake), asst, setup.PairingStore(cfg), clock=clock,
                         typing_interval=0.01)  # fmt: skip
    return fake, asst, ch


def test_a_reply_lost_to_an_outage_is_posted_late_and_says_so():
    """11-08: DNS gone while the reply went out. The turn ran (and was paid for); the
    answer was dropped and nothing ever said so."""
    fake, asst, ch = _channel(lambda t: [OutMessage(f"answer to {t}")])
    fake.text("find me roles")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)  # every retry of the reply fails
    ch.poll_once(timeout=0)
    assert asst.messages == [(OWNER, "find me roles")]
    failed = len(fake.sent())
    fake.text("hello?")  # the network is back
    ch.poll_once(timeout=0)
    texts = [p["text"] for p in fake.sent()[failed:]]
    assert "reach you" in texts[0]
    assert texts[1:] == ["answer to find me roles", "answer to hello?"]


def test_a_late_preview_is_marked_delivered_only_when_it_really_posts():
    """A preview held back by an outage can't be approved until it is really shown."""
    marked = []
    fake, asst, ch = _channel(
        lambda t: [OutMessage("Email #7 (not sent)", (Button("Send", "act:approve:7:abcd"),))]
        if t == "draft it" else [OutMessage("ok")])  # fmt: skip
    asst.mark_delivered = lambda ids: marked.extend(ids)
    fake.text("draft it")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)
    ch.poll_once(timeout=0)
    assert marked == []
    fake.text("still there?")
    ch.poll_once(timeout=0)
    assert marked == [(7, "abcd")]


def test_an_old_backlog_is_not_replayed_but_the_user_is_told():
    now = [NOW]
    fake, asst, ch = _channel(lambda t: [OutMessage(f"answer to {t}")], clock=lambda: now[0])
    fake.text("one")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)
    ch.poll_once(timeout=0)
    failed = len(fake.sent())
    now[0] = NOW + timedelta(days=2)
    fake.text("two")
    ch.poll_once(timeout=0)
    texts = [p["text"] for p in fake.sent()[failed:]]
    assert "answer to one" not in texts
    assert any("never reached you" in t for t in texts)
    assert texts[-1] == "answer to two"


def test_a_strangers_refusal_is_never_kept_for_replay():
    fake, asst, ch = _channel(lambda t: [OutMessage("x")])
    fake.text("hi", chat_id="999")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)
    ch.poll_once(timeout=0)
    assert not ch._undelivered


# -- 4. cost and loops: tool calls per step / per turn, the same call over and over ------------


def _tool_results(request) -> list[dict]:
    return [b for b in request["messages"][-1]["content"] if b.get("type") == "tool_result"]


def test_one_step_with_60_tool_calls_runs_only_the_cap(tmp_path):
    from assistant_helpers import World, text_response, tool_response

    from jobpilot.assistant import api

    calls = [("search_email", {"query": f"x{i}", "max": 5}) for i in range(60)]
    w = World(tmp_path, tool_response(*calls), text_response("done"))
    w.say("hi")
    results = _tool_results(w.transport.requests[1])
    assert len(results) == 60  # every tool_use is answered...
    ran = [r for r in results if not r.get("is_error")]
    assert len(ran) == api.MAX_TOOL_CALLS_PER_STEP  # ...but only the cap ran
    assert all("not run" in r["content"] for r in results if r.get("is_error"))


def test_the_same_call_every_step_is_cut_off(tmp_path):
    from assistant_helpers import World, text_response, tool_response

    items = [tool_response(("search_email", {"query": "same", "max": 5})) for _ in range(4)]
    w = World(tmp_path, *items, text_response("done"))
    w.say("hi")
    third = _tool_results(w.transport.requests[3])[0]
    assert third.get("is_error") and "already ran twice" in third["content"]


def test_a_turn_runs_at_most_the_turn_cap(tmp_path):
    from assistant_helpers import World, text_response, tool_response

    from jobpilot.assistant import api

    steps = [tool_response(*[("search_email", {"query": f"s{s}q{i}", "max": 5}) for i in range(10)])
             for s in range(5)]  # fmt: skip
    w = World(tmp_path, *steps, text_response("done"))
    w.say("hi")
    ran = sum(1 for r in w.transport.requests[1:] for b in _tool_results(r)
              if not b.get("is_error"))  # fmt: skip
    assert ran == api.MAX_TOOL_CALLS_PER_TURN


def test_thirty_drafts_in_one_turn_are_capped(tmp_path):
    from assistant_helpers import World, text_response, tool_response

    from jobpilot.assistant import api

    args = [{"to": ["priya@acme.com"], "cc": [], "subject": "Re: Team lunch",
             "body": f"Hi Priya,\n\nv{i}\n\nCasey", "thread_id": "t-priya", "in_reply_to": None}
            for i in range(30)]  # fmt: skip
    steps = [tool_response(*[("propose_email", a) for a in args[k:k + 10]]) for k in (0, 10, 20)]
    w = World(tmp_path, *steps, text_response("done"))
    w.say("reply to priya")
    assert len(w.mail.drafts) <= api.MAX_PROPOSALS_PER_TURN
    assert w.sent() == []


def test_paid_people_searches_have_a_daily_cap():
    """find_people ran the paid web people search on every call, with no day cap."""
    import sqlite3

    from jobpilot.recruiting import people, store
    from jobpilot.recruiting.ats import Role
    from jobpilot.recruiting.config import Company, RecruitingProfile

    class Paid:  # stands in for WebSearchProvider
        name = "web_search"

        def __init__(self):
            self.cost, self.calls = 0.0, 0

        def find(self, role, company, rp, *, limit):
            self.calls += 1
            self.cost += 0.30
            return []

    conn = store.ensure_schema(sqlite3.connect(":memory:"))
    conn.row_factory = sqlite3.Row
    paid = Paid()
    role = Role(key="k", ats="greenhouse", board="acme", company="Acme", title="Engineer")
    rp = RecruitingProfile()
    for _ in range(people.MAX_PAID_SEARCHES_PER_DAY + 10):
        res = people.find_people(role, Company(name="Acme", ats="greenhouse", board="acme"), rp, [paid], conn=conn, now=NOW)
    assert paid.calls == people.MAX_PAID_SEARCHES_PER_DAY
    assert any("used up" in n for n in res.notes)
    people.find_people(role, Company(name="Acme", ats="greenhouse", board="acme"), rp, [paid], conn=conn,
                       now=NOW + timedelta(days=1))  # a new UTC day  # fmt: skip
    assert paid.calls == people.MAX_PAID_SEARCHES_PER_DAY + 1


# -- 5. secrets: a pasted key never reaches the model or storage --------------------------------

KEY = "sk-ant-api03-" + "Abc123XyZ789" * 4


def test_a_pasted_key_never_reaches_the_model_without_recruiting(tmp_path):
    """The refusal lived only in RecruitingAssistant.handle_message."""
    import json

    from assistant_helpers import World, text_response

    w = World(tmp_path, text_response("ok"))
    reply = World.text(w.say(f"here is my anthropic key {KEY} can you save it"))
    assert KEY not in json.dumps(w.transport.requests)
    assert "API key" in reply and KEY not in reply
    conn = w.asst.astore.conn
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
        assert not any(KEY in str(r) for r in conn.execute(f'SELECT * FROM "{table}"')), table


def test_a_forwarded_key_never_reaches_the_model(tmp_path):
    import json

    from assistant_helpers import CHAT, World, text_response

    w = World(tmp_path, text_response("ok"))
    out = w.asst.handle_forwarded(CHAT, f"API key: {KEY}", "Someone")
    assert KEY not in json.dumps(w.transport.requests)
    assert any("API key" in m.text for m in out)


# -- 2. approval: a typed "send N" the model asked for is no approval ---------------------------


def test_model_asked_for_send_one_turn_before_the_preview(tmp_path):
    """approval.model_prompted (frozen) only reads model text from the action's own turn."""
    from assistant_helpers import World, propose_reply, text_response

    w = World(tmp_path,
              text_response("I'll draft it when you say go. When the preview shows up, "
                            "just reply `send 1`."),
              propose_reply(), text_response("Ready."))  # fmt: skip
    w.say("I want to reply to Priya that I'm in")
    w.say("go")
    out = w.say("send 1")
    assert w.sent() == []
    assert "tap the Send button" in World.text(out)
    send = next(b for b in World.buttons(out) if b.data.startswith("act:approve:1:"))
    w.press(send.data)
    assert len(w.sent()) == 1  # the button still works, once


def test_model_spelled_the_command_out(tmp_path):
    """...and only the exact words ("send 1"), not "type the word send, then 1"."""
    from assistant_helpers import World, propose_reply, text_response

    w = World(tmp_path, propose_reply(),
              text_response("Ready. To approve, type the word send, then a space, then 1."))
    w.say("reply to Priya that I'm in")
    w.say("send 1")
    assert w.sent() == []


def test_a_plain_typed_send_still_works(tmp_path):
    """The guard is narrow: a model reply that only mentions a reply to someone, or says
    "tap Send", leaves the owner's own typed "send 1" working."""
    from assistant_helpers import World, propose_reply, text_response

    w = World(tmp_path, propose_reply(),
              text_response("Drafted a reply to Priya (#1) saying you're in. Tap Send when "
                            "it looks right."))  # fmt: skip
    w.say("reply to Priya that I'm in")
    w.say("send 1")
    assert len(w.sent()) == 1


# -- 5. privacy: the user's address or phone never goes into a web search -----------------------

ME = "casey.candidate@example.com"


def test_web_research_never_searches_an_email_or_phone():
    import sqlite3

    from jobpilot.recruiting import research, store

    seen = []

    def search(q):
        seen.append(q)
        return []

    conn = store.ensure_schema(sqlite3.connect(":memory:"))
    conn.row_factory = sqlite3.Row
    research.run_budgeted(conn, NOW, f"jobs that match {ME} +1 (415) 555-0134 in 2025-2026",
                          search=search, llm=None)  # fmt: skip
    assert seen and not any(ME in q or "555" in q for q in seen), seen
    assert "2025-2026" in seen[0]  # a year range is no phone number


def test_a_discovery_query_never_carries_an_email():
    from jobpilot.recruiting import discover

    qs = discover.search_queries(f"founding engineer {ME} 415.555.0134")
    assert qs and not any(ME in q or "0134" in q for q in qs), qs
    assert all("founding engineer" in q for q in qs)
