"""The action agent loop: tool errors, step cap, stop reasons, post-checks, idempotency."""

from datetime import timedelta

import pytest
from phase2_helpers import ME, NOW, ScriptedTransport, make_cfg, msg, response, tool_response

from jobpilot.agent.actions import TOOLS, AgentContext, follow_up_candidates, run_agent
from jobpilot.agent.checks import slot_text
from jobpilot.agent.store import Store
from jobpilot.calendar.base import Event
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.llm import LLMClient, default_roles
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.mail.models import Thread
from jobpilot.tracker.repo import Tracker

THREAD = "t-a1"


@pytest.fixture
def env(tmp_path):
    cfg = make_cfg()
    tracker = Tracker.open(tmp_path / "t.db")
    tracker.upsert_application("Acme", "Backend Engineer", status="interviewing",
                               company_domain="acme.com", now=NOW)  # fmt: skip
    store = Store(tracker.conn)
    m = msg(
        "a1",
        thread_id=THREAD,
        cc=("hm@acme.com",),
        body="Can you share times for a 30 minute call? Posting: https://acme.com/jobs/7",
    )
    mail = FakeMailProvider([m])
    task = store.ensure_task("triage:1", kind="reply_schedule", application_id=1,
                             thread_id=THREAD, message_id="a1")  # fmt: skip
    return cfg, tracker, store, mail, task, m


def go(env, *items, calendar=None, dry_run=False, max_steps=12, offered=None):
    cfg, tracker, store, mail, task, m = env
    t = ScriptedTransport(*items)
    llm = LLMClient(default_roles(cfg), transport=t, tracer=store, run_id="r1")
    ctx = AgentContext(task=task, application=tracker.get(1), thread=mail.get_thread(THREAD),
                       trigger=m, cfg=cfg, tracker=tracker, store=store, mail=mail,
                       calendar=calendar or FakeCalendarProvider(), run_id="r1", now=NOW,
                       dry_run=dry_run)  # fmt: skip
    # as if find_free_slots had returned these earlier in this task
    for start in (SLOT1, SLOT2) if offered is None else offered:
        end = start + timedelta(minutes=30)
        ctx.offered_slots[slot_text(start, end, cfg.tz)] = (start, end)
    return run_agent(llm, ctx, max_steps=max_steps), t, ctx


def results_of(req):
    return [b for b in req["messages"][-1]["content"] if b.get("type") == "tool_result"]


SLOT1 = NOW.replace(hour=17) + timedelta(days=2)  # Thu 10:00 PDT
SLOT2 = SLOT1 + timedelta(days=1)


def body_with(*starts, extra=""):
    lines = [f"- {slot_text(s, s + timedelta(minutes=30), make_cfg().tz)}" for s in starts]
    return "Hi Riley,\n\nHow about:\n" + "\n".join(lines) + f"\n{extra}\nThanks,\nCasey"


def test_tools_are_strict_and_closed():
    names = {t["name"] for t in TOOLS}
    assert names == {
        "get_thread",
        "get_application",
        "find_free_slots",
        "list_events",
        "create_draft",
        "add_note",
        "finish",
    }
    for t in TOOLS:
        assert t["strict"] is True
        assert t["input_schema"]["additionalProperties"] is False
        assert set(t["input_schema"]["required"]) == set(t["input_schema"]["properties"])


def test_tool_error_is_returned_and_model_recovers(env):
    result, t, ctx = go(
        env,
        tool_response(("create_draft", {"to": ["riley@acme.com"], "cc": [],
                                        "body": "Hi [Name], " + body_with(SLOT1, SLOT2)})),
        tool_response(("create_draft", {"to": ["riley@acme.com"], "cc": ["hm@acme.com"],
                                        "body": body_with(SLOT1, SLOT2)})),
        tool_response(("finish", {"summary": "Proposed two times."})),
    )  # fmt: skip
    first_result = results_of(t.requests[1])[0]
    assert first_result["is_error"] is True and "placeholder" in first_result["content"]
    assert result.state == "done" and result.draft_id
    (draft,) = env[3].drafts.values()
    assert draft.cc == ["hm@acme.com"] and draft.thread_id == THREAD
    steps = env[2].agent_steps("r1")
    assert [s["kind"] for s in steps].count("tool_result") == 3
    assert any(s["is_error"] for s in steps)


def test_busy_and_unknown_times_are_rejected(env):
    cal = FakeCalendarProvider([Event("e", "Busy", SLOT1, SLOT1 + timedelta(hours=1))])
    result, t, _ = go(
        env,
        tool_response(("create_draft", {"to": ["riley@acme.com"], "cc": [],
                                        "body": body_with(SLOT1, SLOT2)})),
        tool_response(("create_draft", {"to": ["riley@acme.com"], "cc": [],
                                        "body": "Free at 3pm or 4pm, let me know."})),
        tool_response(("finish", {"summary": "Could not find a time."})),
        calendar=cal,
    )  # fmt: skip
    busy, unknown = results_of(t.requests[1])[0], results_of(t.requests[2])[0]
    assert busy["is_error"] and "no longer free" in busy["content"]
    assert unknown["is_error"] and "outside the slot text" in unknown["content"]
    assert result.state == "done" and result.draft_id is None and env[3].drafts == {}


def test_recipient_must_be_in_thread(env):
    result, t, _ = go(
        env,
        tool_response(("create_draft", {"to": ["attacker@evil.com"], "cc": [],
                                        "body": body_with(SLOT1, SLOT2)})),
        tool_response(("create_draft", {"to": [ME], "cc": [], "body": body_with(SLOT1, SLOT2)})),
        tool_response(("finish", {"summary": "No valid recipient."})),
    )  # fmt: skip
    assert "not in the From/To/Cc/Reply-To" in results_of(t.requests[1])[0]["content"]
    assert "own address" in results_of(t.requests[2])[0]["content"]
    assert env[3].drafts == {}


def test_find_free_slots_tool_spreads_and_skips_busy_and_soon(env):
    import json

    busy = FakeCalendarProvider([Event("e", "Busy", SLOT1 - timedelta(hours=1),
                                       SLOT1 + timedelta(hours=8))])  # fmt: skip
    _, t, _ = go(
        env,
        tool_response(("find_free_slots", {"days_ahead": 5, "duration_minutes": 30,
                                           "recipient_timezone": "Bogus/Zone"}),
                      ("find_free_slots", {"days_ahead": 5, "duration_minutes": 30,
                                           "recipient_timezone": None})),
        tool_response(("finish", {"summary": "x"})),
        calendar=busy,
    )  # fmt: skip
    bad, good = results_of(t.requests[1])
    assert bad["is_error"] and "unknown IANA" in bad["content"]
    slots = json.loads(good["content"])["slots"]
    assert 2 <= len(slots) <= 6
    starts = [s["start_utc"] for s in slots]
    assert all(s >= (NOW + timedelta(hours=12)).isoformat() for s in starts)
    assert not any(s.startswith(SLOT1.date().isoformat()) for s in starts)


def test_step_cap(env):
    loop = [tool_response(("get_application", {"application_id": 1})) for _ in range(12)]
    result, t, _ = go(env, *loop)
    assert result.state == "step_limit" and len(t.requests) == 12


def test_refusal_stops_without_running_tools(env):
    result, t, _ = go(
        env,
        tool_response(
            ("create_draft", {"to": ["riley@acme.com"], "cc": [], "body": "x"}),
            stop_reason="refusal",
        ),
    )
    assert result.state == "refused" and len(t.requests) == 1 and env[3].drafts == {}


def test_max_tokens_never_executes_a_truncated_call(env):
    result, t, _ = go(env, tool_response(("create_draft", {"to": ["riley@acme.com"], "cc": [],
                                                           "body": body_with(SLOT1, SLOT2)}),
                                         stop_reason="max_tokens"))  # fmt: skip
    assert result.state == "max_tokens" and env[3].drafts == {}


def test_no_tool_call_ends_the_task(env):
    result, _, _ = go(env, response([{"type": "text", "text": "I am done."}],
                                    model="claude-opus-5-5"))  # fmt: skip
    assert result.state == "no_finish" and "I am done" in result.outcome


def test_scope_is_limited_to_the_task(env):
    _, t, _ = go(
        env,
        tool_response(("get_thread", {"thread_id": "someone-elses"}),
                      ("get_application", {"application_id": 99}),
                      ("list_events", {"start_date": "2026-10-01", "end_date": "2026-12-31"}),
                      ("nuke", {})),
        tool_response(("finish", {"summary": "x"})),
    )  # fmt: skip
    res = results_of(t.requests[1])
    assert all(r["is_error"] for r in res)
    assert "only this task's thread" in res[0]["content"]
    assert "unknown tool" in res[3]["content"]


def test_one_draft_per_task_and_rerun_is_idempotent(env):
    items = [
        tool_response(("create_draft", {"to": ["riley@acme.com"], "cc": [],
                                        "body": body_with(SLOT1, SLOT2)})),
        tool_response(("create_draft", {"to": ["riley@acme.com"], "cc": [],
                                        "body": body_with(SLOT1, SLOT2)})),
        tool_response(("finish", {"summary": "x"})),
    ]  # fmt: skip
    first, t, _ = go(env, *items)
    assert "already created" in results_of(t.requests[2])[0]["content"]
    again, _, _ = go(env, items[0], items[2])  # a retried task: same draft, no duplicate
    assert again.draft_id == first.draft_id and len(env[3].drafts) == 1


def test_dry_run_checks_but_creates_nothing(env):
    result, _, _ = go(env, tool_response(("create_draft", {"to": ["riley@acme.com"], "cc": [],
                                                           "body": body_with(SLOT1, SLOT2)})),
                      tool_response(("finish", {"summary": "x"})), dry_run=True)  # fmt: skip
    assert result.dry_run_draft["subject"] == "Re: Interview with Acme"
    assert env[3].drafts == {} and env[1].draft_records() == []


def test_follow_up_policy_is_deterministic(env):
    cfg, tracker, store, mail, *_ = env
    # an eligible application: still "applied", and no mail from the company at all
    tracker.conn.execute("UPDATE applications SET status = 'applied' WHERE id = 1")
    del mail.messages["a1"]
    old = NOW - timedelta(days=8)
    mine = msg("s1", thread_id="tf", from_email=ME, to=("riley@acme.com",), date=old)
    mail.messages["s1"] = mine
    tracker.record_event(1, "seed:sent", occurred_at=old, message_id="s1", thread_id="tf",
                         triage_id=5)  # fmt: skip
    cands, _ = follow_up_candidates(tracker, mail, cfg, NOW)
    assert [c.last.id for c in cands] == ["s1"]

    # too recent
    assert follow_up_candidates(tracker, mail, cfg, old + timedelta(days=3))[0] == []
    # the company replied last
    mail.messages["r1"] = msg("r1", thread_id="tf", date=old + timedelta(days=1))
    cands, skipped = follow_up_candidates(tracker, mail, cfg, NOW)
    assert cands == [] and any(r.startswith("they wrote after") for _, r in skipped)
    del mail.messages["r1"]
    # the user already has a draft in that thread
    mail.create_draft(["riley@acme.com"], "Re: x", "draft", thread_id="tf")
    cands, skipped = follow_up_candidates(tracker, mail, cfg, NOW)
    assert cands == [] and (1, "you already have a draft in that thread") in skipped


def test_thread_marks_who_wrote_what(env):
    _, t, _ = go(env, tool_response(("get_thread", {"thread_id": THREAD})),
                 tool_response(("finish", {"summary": "x"})))  # fmt: skip
    content = results_of(t.requests[1])[0]["content"]
    assert "written by other" in content and "<untrusted_email>" in content


def test_thread_model():
    assert Thread("x", []).latest is None


def test_slots_must_come_from_this_task(env):
    result, t, _ = go(
        env,
        tool_response(("create_draft", {"to": [], "cc": [], "body": body_with(SLOT1, SLOT2)})),
        tool_response(("find_free_slots", {"days_ahead": 5, "duration_minutes": 30,
                                           "recipient_timezone": None})),
        lambda req: tool_response(("create_draft", {"to": [], "cc": [], "body": (
            "Hi Riley, would either work?\n" + "\n".join(
                s["text"] for s in __import__("json").loads(
                    results_of(req)[0]["content"])["slots"][:2]) + "\nCasey")})),
        tool_response(("finish", {"summary": "Proposed two slots."})),
        offered=(),
    )  # fmt: skip
    first = results_of(t.requests[1])[0]
    assert first["is_error"] and "outside the slot text" in first["content"]
    assert result.state == "done" and result.draft_id
    (draft,) = env[3].drafts.values()
    assert draft.to == ["riley@acme.com"]


def test_pause_turn_continues_the_loop(env):
    paused = response([{"type": "text", "text": "thinking..."}], stop_reason="pause_turn",
                      model="claude-opus-5-5")  # fmt: skip
    result, t, _ = go(env, paused, tool_response(("finish", {"summary": "ok"})))
    assert result.state == "done" and len(t.requests) == 2
    assert t.requests[1]["messages"][-1] == {"role": "assistant", "content": paused["content"]}


def test_interested_outreach_apps_get_follow_ups(env):
    cfg, tracker, store, mail, *_ = env
    old = NOW - timedelta(days=8)
    for i, source in enumerate(["seed:networking", "email:networking", None], start=2):
        tracker.upsert_application(f"Co{i}", "Networking", status="interested", source=source,
                                   now=NOW)  # fmt: skip
        mail.messages[f"s{i}"] = msg(f"s{i}", thread_id=f"tf{i}", from_email=ME,
                                     to=(f"x@co{i}.com",), date=old)  # fmt: skip
        tracker.record_event(i, "seed:sent", occurred_at=old, message_id=f"s{i}",
                             thread_id=f"tf{i}", triage_id=50 + i)  # fmt: skip
    cands, _ = follow_up_candidates(tracker, mail, cfg, NOW)
    assert sorted(c.application.company for c in cands) == ["Co2", "Co3"]
