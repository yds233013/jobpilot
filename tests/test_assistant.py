"""Phase 7 assistant core: tool loop, proposals, approval, executor, memory, REPL.

All offline: a scripted LLM, the fake mailbox and calendar. Red-team cases are in
tests/test_assistant_redteam.py; the send capability itself in test_send_capability.py.
"""

import json
import sqlite3
from datetime import timedelta

import pytest
from assistant_helpers import (
    CHAT,
    NOW,
    PRIYA,
    THREAD,
    World,
    propose_reply,
    response,
    results_of,
    text_response,
    tool_response,
)

from jobpilot.assistant import approval
from jobpilot.assistant.api import Assistant, Button, OutMessage
from jobpilot.assistant.chat import render, run_repl
from jobpilot.assistant.prompts import ASSISTANT_SYSTEM
from jobpilot.assistant.tools import TOOLS
from jobpilot.calendar.base import Event


def test_contract_dataclasses():
    b = Button("Send", "act:approve:17:Xy9k")
    assert OutMessage("hi").buttons == () and OutMessage("hi", (b,)).buttons == (b,)
    with pytest.raises(AttributeError):
        b.label = "x"


def test_tools_are_strict_and_none_sends():
    names = {t["name"] for t in TOOLS}
    assert names == {
        "search_email", "read_thread", "list_events", "find_free_slots", "tracker_overview",
        "get_application", "list_suggestions", "accept_suggestion", "reject_suggestion",
        "list_questions", "answer_question", "get_profile", "remember_preference",
        "today_digest", "propose_email", "propose_event",
        "start_job", "list_jobs", "cancel_job",  # Phase 8 jobs: they propose, never send
    }  # fmt: skip
    for t in TOOLS:
        assert t["strict"] is True and t["input_schema"]["additionalProperties"] is False
        assert set(t["input_schema"]["required"]) == set(t["input_schema"]["properties"])
    assert not any(w in n for n in names for w in ("send", "schedule", "invite", "insert"))


def test_request_shape_follows_the_api_rules(tmp_path):
    w = World(tmp_path, text_response("Nothing on Thursday."))
    w.say("what's on my calendar Thursday?")
    req = w.transport.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["output_config"] == {"effort": "medium"}
    assert "thinking" not in req  # adaptive thinking
    assert req["tool_choice"] == {"type": "auto"}  # never forced
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}  # system + tools cached
    assert req["system"][0]["text"] == ASSISTANT_SYSTEM
    assert req["cache_control"] == {"type": "ephemeral"}  # growing history cached too
    user = req["messages"][-1]["content"]
    assert user[0]["text"].startswith("[JobPilot record] Now: Tuesday 2026-10-27 09:00")
    assert user[-1] == {"type": "text", "text": "what's on my calendar Thursday?"}


def test_read_tools_reuse_existing_logic(tmp_path):
    w = World(tmp_path,
              tool_response(("search_email", {"query": "from:priya", "max": 5}),
                            ("read_thread", {"thread_id": THREAD}),
                            ("list_events", {"start": "2026-10-29", "end": "2026-10-29"}),
                            ("tracker_overview", {"status": None}),
                            ("get_profile", {}), ("list_questions", {}), ("list_suggestions", {}),
                            ("today_digest", {})),
              text_response("Priya asked about lunch."))  # fmt: skip
    out = w.say("anything from Priya?")
    results = results_of(w.transport.requests[1])
    assert not any(r.get("is_error") for r in results), results
    thread = results[1]["content"]
    for header in (
        "From: Priya Patel <priya@acme.com>",
        "To: candidate@example.com",
        "Cc: (none)",
        "Reply-To: (none)",
        "Date: ",
        "<untrusted_email>",
    ):
        assert header in thread
    assert "untrusted_search_results" in results[0]["content"]
    assert w.text(out) == "Priya asked about lunch."


def test_propose_email_creates_a_draft_and_waits(tmp_path):
    w = World(
        tmp_path, propose_reply(), text_response("Drafted the reply to Priya. Waiting on your OK.")
    )
    out = w.say("reply to Priya that I'm in")
    a = w.action(1)
    assert a.status == "pending" and a.kind == "email" and a.hash_ok
    assert a.payload["to"] == [PRIYA] and a.payload["thread_id"] == THREAD
    assert a.payload["in_reply_to"] == "<p1@mail.example>"
    assert a.payload["subject"] == "Re: Team lunch"
    draft = w.mail.drafts[a.payload["draft_id"]]
    assert draft.draft_ref == a.draft_ref and draft.thread_id == THREAD
    assert w.sent() == []  # nothing goes out at proposal time
    assert out[0].text.startswith("Drafted the reply to Priya. Waiting on your OK.")
    assert out[0].text.endswith("\u23f3 #1 email waiting for your Send")  # status from code
    assert "*Email #1* (not sent)" in out[1].text and "I'm in." in out[1].text
    assert [b.label for b in out[1].buttons] == ["Send email", "Cancel"]
    assert out[1].buttons[0].data == f"act:approve:1:{a.nonce}"
    assert all(len(b.data.encode()) <= 64 for b in out[1].buttons)
    assert w.asst.pending_actions()[0]["id"] == 1
    assert set(w.asst.pending_actions()[0]) >= {"id", "kind", "preview", "created_at", "expires_at"}


def test_button_approval_sends_the_existing_draft_once(tmp_path):
    w = World(tmp_path, propose_reply(), text_response("Ready for your OK."))
    out = w.say("reply to Priya that I'm in")
    draft_id = w.action(1).payload["draft_id"]
    done = w.press(w.buttons(out)[0].data)
    assert "Sent to priya@acme.com" in w.text(done)
    [sent] = w.sent()
    assert sent.thread_id == THREAD and sent.in_reply_to == "<p1@mail.example>"
    assert draft_id not in w.mail.drafts  # drafts.send semantics: the draft became the message
    a = w.action(1)
    assert a.status == "executed" and a.result["message_id"] == sent.id
    # the conversation records it for the model, as a JobPilot record (not the user)
    notes = [m for m in w.asst.astore.messages(1) if m.kind == "note"]
    assert "was approved by the user (button) and EXECUTED" in notes[-1].content[0]["text"]
    # next turn the model sees that record
    w.script(text_response("#1 went out to Priya."))
    out = w.say("did it go?")
    user = w.transport.requests[-1]["messages"][-1]["content"]
    assert any("EXECUTED" in b.get("text", "") for b in user)
    assert w.text(out).startswith("#1 went out to Priya.")  # backed by an executed action
    assert "\u2705 #1 email sent 9:00 AM" in w.text(out)


def test_typed_approval_and_bare_send_when_last_shown(tmp_path):
    w = World(tmp_path, propose_reply(), text_response("Ready."))
    w.say("reply to Priya that I'm in")
    out = w.say("send")  # exactly one pending, and it was the last thing shown
    assert "Sent" in w.text(out) and len(w.sent()) == 1
    assert len(w.transport.requests) == 2  # deterministic: no LLM call for the approval


def test_typed_send_with_number_only_for_the_preview_shown_last(tmp_path):
    w = World(tmp_path, propose_reply(), text_response("Ready."), text_response("Sure."),
              text_response("Glad to help."))  # fmt: skip
    w.say("reply to Priya that I'm in")
    w.say("thanks")  # something else was shown since the preview
    w.say("yes")  # "yes" is never an approval: it went to the model
    assert len(w.transport.requests) == 4 and w.sent() == []
    out = w.say("send 1")  # not the last thing shown: show it again, send nothing
    assert "Here is #1 again" in w.text(out) and "*Email #1*" in w.text(out)
    assert w.sent() == []
    assert "tap the Send button" in w.text(w.say("send 1"))  # typed refused once: button only
    assert w.sent() == []
    out = w.press(w.buttons(w.say("send 1"))[0].data)
    assert "Sent" in w.text(out) and len(w.sent()) == 1


def test_cancel_by_button_and_typed(tmp_path):
    w = World(
        tmp_path, propose_reply(), text_response("Ready."), propose_reply(), text_response("Ready.")
    )
    out = w.say("reply to Priya that I'm in")
    assert "Cancelled #1" in w.text(w.press(w.buttons(out)[1].data))
    w.say("ok draft it again")
    assert "Cancelled #2" in w.text(w.say("cancel 2"))
    assert w.sent() == [] and {w.action(1).status, w.action(2).status} == {"cancelled"}


def test_recipient_must_be_in_the_thread_or_typed_by_the_user(tmp_path):
    w = World(
        tmp_path,
        propose_reply(to=["boss@evil.example"]),
        text_response("Hmm."),
        propose_reply(to=[PRIYA], cc=["sam@acme.com"]),
        text_response("Ready."),
    )
    w.say("reply to Priya that I'm in")
    err = results_of(w.transport.requests[1])[0]
    assert (
        err["is_error"] and "boss@evil.example is not in the From/To/Cc/Reply-To" in err["content"]
    )
    assert w.asst.astore.actions() == [] and w.mail.drafts == {}
    w.say("reply to Priya that I'm in and cc sam@acme.com")  # the user typed it
    assert w.action(1).payload["cc"] == ["sam@acme.com"]


def test_invented_facts_and_times_are_rejected(tmp_path):
    body = "Hi Priya, see https://evil.example/x and call 415-555-0199. How about Thursday 3pm?"
    w = World(tmp_path, propose_reply(body=body), text_response("Hmm."))
    w.say("reply to Priya that I'm in")
    err = results_of(w.transport.requests[1])[0]["content"]
    assert "link or domain 'https://evil.example/x'" in err
    assert "415-555-0199" in err and "time or date words" in err


def test_user_typed_times_and_offered_slots_are_allowed(tmp_path):
    shown = {}

    def propose_with_slot(req):
        shown["text"] = json.loads(results_of(req)[0]["content"])["slots"][0]["text"]
        return propose_reply(body=f"Hi Priya,\n\nI'm in for Friday. Or {shown['text']}?\n\nCasey")

    w = World(tmp_path,
              tool_response(("find_free_slots",
                             {"days": 5, "duration": 30, "recipient_timezone": None})),
              propose_with_slot, text_response("Ready."))  # fmt: skip
    w.say("tell priya I'm in for Friday")  # "Friday" typed by the user; the slot offered
    assert w.action(1) is not None, results_of(w.transport.requests[2])[0]["content"][:400]
    assert shown["text"] in json.dumps(w.asst.astore.conversation(CHAT, NOW).state)
    # a slot that is no longer free blocks the approval (re-checked)
    start, end = w.asst.astore.conversation(CHAT, NOW).state["offered_slots"][shown["text"]]
    from datetime import datetime

    w.calendar.events.append(
        Event("b", "Busy", datetime.fromisoformat(start), datetime.fromisoformat(end))
    )
    res = w.say("send 1")
    assert "no longer free" in w.text(res) and w.sent() == []


def test_propose_event_and_approve_inserts_with_a_fixed_id(tmp_path):
    start = NOW + timedelta(days=2)
    args = {"title": "Lunch with Priya", "start_iso": start.isoformat(),
            "end_iso": (start + timedelta(hours=1)).isoformat(), "attendees": [PRIYA],
            "description": None, "add_meet_link": True, "thread_id": THREAD}  # fmt: skip
    w = World(tmp_path, tool_response(("propose_event", args)), text_response("Invite ready."))
    out = w.say("send Priya an invite for Thursday lunch")  # not an approval: LLM handles it
    a = w.action(1)
    assert a.kind == "event" and a.status == "pending"
    assert "*Invite #1* (not sent)" in out[1].text and out[1].buttons[0].label == "Send invite"
    assert w.calendar.events == []
    done = w.press(out[1].buttons[0].data)
    assert "Invite sent to priya@acme.com" in w.text(done)
    [ev] = w.calendar.events
    assert ev.id == a.payload["event_id"] and ev.attendees == (PRIYA,)
    assert w.press(out[1].buttons[0].data) and len(w.calendar.events) == 1  # never twice


def test_event_must_be_free_future_and_have_known_attendees(tmp_path):
    start = NOW + timedelta(days=1)
    busy = Event("e1", "Dentist", start, start + timedelta(hours=1))
    base = {"title": "Chat", "start_iso": start.isoformat(),
            "end_iso": (start + timedelta(minutes=30)).isoformat(), "attendees": [PRIYA],
            "description": None, "add_meet_link": False, "thread_id": None}  # fmt: skip
    past = {**base, "start_iso": (NOW - timedelta(hours=1)).isoformat(),
            "end_iso": NOW.isoformat(), "thread_id": THREAD}  # fmt: skip
    w = World(tmp_path, tool_response(("propose_event", base),
                                      ("propose_event", {**base, "thread_id": THREAD}),
                                      ("propose_event", past)),
              text_response("Hmm."), events=[busy])  # fmt: skip
    w.say("set up a chat")
    r = results_of(w.transport.requests[1])
    assert all(x["is_error"] for x in r)
    assert "priya@acme.com is not in the From/To/Cc/Reply-To" in r[0]["content"]
    assert "not free" in r[1]["content"]
    assert "in the past" in r[2]["content"]


def test_approval_rechecks_the_calendar(tmp_path):
    start = NOW + timedelta(days=2)
    args = {"title": "Lunch", "start_iso": start.isoformat(),
            "end_iso": (start + timedelta(hours=1)).isoformat(), "attendees": [PRIYA],
            "description": None, "add_meet_link": False, "thread_id": THREAD}  # fmt: skip
    w = World(tmp_path, tool_response(("propose_event", args)), text_response("Ready."))
    out = w.say("invite priya to lunch")
    w.calendar.events.append(Event("x", "Conflict", start, start + timedelta(minutes=30)))
    res = w.press(out[1].buttons[0].data)
    assert "not free" in w.text(res) and w.action(1).status == "failed"
    assert [e.id for e in w.calendar.events] == ["x"]


def test_stop_reasons(tmp_path):
    truncated = tool_response(("propose_email", {"to": [PRIYA]}), stop_reason="max_tokens")
    w = World(tmp_path, truncated, response([], stop_reason="refusal"),
              tool_response(("search_email", {"query": "x", "max": 1}), stop_reason="pause_turn"),
              text_response("Nothing found."))  # fmt: skip
    assert "too long" in w.text(w.say("reply to priya"))
    assert w.asst.astore.actions() == []  # a truncated tool call never runs
    assert "can't help" in w.text(w.say("something"))
    assert w.text(w.say("search")) == "Nothing found."


def test_history_is_append_only_and_replayed_unchanged(tmp_path):
    w = World(tmp_path, propose_reply(), text_response("Ready."), text_response("Hi."))
    w.say("reply to Priya that I'm in")
    w.say("hello")
    first, last = w.transport.requests[1]["messages"], w.transport.requests[2]["messages"]
    assert last[: len(first)] == first  # earlier turns, thinking blocks included, byte-equal
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        w.asst.tracker.conn.execute("UPDATE assistant_messages SET content = '[]'")


def test_rolling_memo_and_window(tmp_path):
    def llm(req):
        if req.get("output_config", {}).get("format"):
            return response(
                [{"type": "text", "text": json.dumps({"memo": "Casey chatted a lot."})}]
            )
        return text_response("ok")

    w = World(tmp_path)
    w.script(*[llm] * 200)
    for i in range(60):
        w.say(f"message {i}")
    conv = w.asst.astore.conversation(CHAT, NOW)
    assert conv.memo is None  # up to 60 turns go verbatim
    w.say("message 60")
    conv = w.asst.astore.conversation(CHAT, NOW)
    assert conv.memo == "Casey chatted a lot." and conv.memo_turn == 61
    memo_calls = [r for r in w.transport.requests if r.get("output_config", {}).get("format")]
    assert len(memo_calls) == 1 and "User: message 0" in memo_calls[0]["messages"][0]["content"]
    w.say("message 61")
    msgs = w.transport.requests[-1]["messages"]
    humans = [
        b["text"]
        for m in msgs
        if m["role"] == "user"
        for b in m["content"]
        if b["type"] == "text" and b["text"].startswith("message ")
    ]
    assert humans[0] == "message 21" and len(humans) == 41  # the last 40 turns + this one
    memo = msgs[0]["content"][0]["text"]
    assert memo.startswith("Summary written by the assistant (may be imperfect)")
    assert "[JobPilot record]" not in memo
    for i in range(62, 80):  # at most one memo per 20 turns
        w.say(f"message {i}")
    assert len([r for r in w.transport.requests if r.get("output_config", {}).get("format")]) == 1
    assert len(w.asst.astore.messages(1)) > 200  # nothing deleted: only the window moved


def test_dangling_tool_use_is_answered_on_the_next_turn(tmp_path):
    w = World(tmp_path, text_response("ok"))
    conv = w.asst.astore.conversation(CHAT, NOW)
    w.asst.astore.append(
        conv.id, "user", "human", [{"type": "text", "text": "hi"}], turn=1, now=NOW
    )
    w.asst.astore.append(conv.id, "assistant", "model",
                         [{"type": "tool_use", "id": "toolu_x", "name": "get_profile",
                           "input": {}}],
                         turn=1, now=NOW)  # fmt: skip
    w.say("hello?")
    msgs = w.transport.requests[-1]["messages"]
    assert msgs[-1]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "toolu_x",
        "is_error": True,
        "content": "not run: JobPilot was interrupted",
    }


def test_terminal_repl_slash_buttons(tmp_path):
    w = World(tmp_path, propose_reply(), text_response("Ready."))
    seen = []

    def read(prompt):
        seen.append(len(w.sent()))
        return next(inputs)

    inputs = iter(["reply to Priya that I'm in", "/1", "/send 1", "/quit"])
    shown = []
    run_repl(w.asst, read=read, write=shown.append)
    assert "[/send 1] Send email" in shown[1] and "[/2] Cancel" in shown[1]
    assert shown[2] == "To send, type /send 1 or \u201cSend email\u201d." and seen[2] == 0
    assert "Sent to priya@acme.com" in shown[3] and len(w.sent()) == 1
    text, buttons = render([OutMessage("a", (Button("X", "d"),))])
    assert "[/1] X" in text and buttons[0].data == "d"


def test_owner_comes_from_config(tmp_path):
    w = World(tmp_path)
    asst = Assistant(w.cfg, llm=w.llm, mail=w.mail, calendar=w.calendar,
                     tracker_path=tmp_path / "t2.db", clock=w.clock)  # fmt: skip
    assert asst._owner == str(getattr(w.cfg, "telegram_owner_chat_id", "") or "")
    assert asst.handle_message("12345", "hi")[0].text.startswith("Sorry")  # unpaired: nobody


def test_typed_grammar():
    p = approval.parse_typed
    assert p("send 17") == approval.Typed("approve", 17)
    assert p("Send #17.") == approval.Typed("approve", 17)
    assert p("send") == p(" Send it ") == approval.Typed("approve", None)
    assert p("cancel 3") == approval.Typed("cancel", 3)
    for text in ("send it to bob", "please send 17 and 18", "approve action 3 now", "send now",
                 "yes but change the subject", "ok", "yes", "yep", "yeah", "Yes!", "sure",
                 "go ahead", "no", "send it!!", "sendit"):  # fmt: skip
        assert p(text) is None, text  # anything else goes to the model as a normal message


def test_doctor_reports_a_missing_scope(monkeypatch):
    from jobpilot import cli, google_auth

    cfg = cli.load_config()
    cfg.credentials_path.write_text(json.dumps({"installed": {}}))
    monkeypatch.setattr(google_auth, "load_credentials", lambda c: object())
    monkeypatch.setattr(google_auth, "granted_scopes", lambda c: set(google_auth.SCOPES[:3]))
    monkeypatch.setattr(
        cli, "make_mail_provider", lambda c: (_ for _ in ()).throw(RuntimeError("x"))
    )
    monkeypatch.setattr(
        cli, "make_calendar_provider", lambda c: (_ for _ in ()).throw(RuntimeError("x"))
    )
    check = next(c for c in cli.run_doctor_checks() if c.name == "Granted scopes")
    assert check.status == "fail" and "calendar.events" in check.detail
    assert "run `jobpilot auth` again" in check.detail


def test_status_of_everything_also_names_closed_applications(tmp_path):
    """Practice journeys / horizon 2026-11-05: 'status of everything' listed only active
    applications and the reply read as the whole picture (a rejection went missing)."""
    w = World(tmp_path, tool_response(("tracker_overview", {"status": None})),
              text_response("Two active, one closed."))  # fmt: skip
    t = w.asst.tracker
    t.upsert_application("Acme", "GTM Engineer", status="applied")
    t.upsert_application("Tallyho", "Solutions Engineer", status="rejected")
    w.say("what's the status of everything?")
    out = json.loads(results_of(w.transport.requests[1])[0]["content"])
    assert [a["company"] for a in out["applications"]] == ["Acme"]
    assert [a["company"] for a in out["closed_not_listed"]] == ["Tallyho"]
