"""The nag cap (max_unanswered_messages = 2), from the user's first real run: all four real
follow-ups were a 3rd unanswered message. Anonymized shapes (ME = the user, the draft day
is NOW). Plus: the create_draft post-check, "my earlier note", and v2 in production."""

from datetime import timedelta

import pytest
from phase2_helpers import ME, NOW, ScriptedTransport, SyncingFakeMail, make_cfg, msg

from jobpilot.agent import actions, pipeline
from jobpilot.agent.actions import (
    AgentContext,
    _tool_create_draft,
    counts_as_reply,
    follow_up_candidates,
    run_agent,
)
from jobpilot.agent.checks import time_like_leftovers
from jobpilot.agent.localmail import LocalMailIndex, ref_from_message
from jobpilot.agent.prompts import AGENT_SYSTEM, AGENT_SYSTEM_V3, AGENT_V2_TOOLS
from jobpilot.agent.store import Store
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.llm import LLMClient, default_roles
from jobpilot.tracker.repo import Tracker

CAP = "2 unanswered messages already (max 2)"


@pytest.fixture
def cfg():
    return make_cfg()


@pytest.fixture
def tracker(cfg):
    t = Tracker.open(cfg.db_path)
    yield t
    t.close()


def ago(days, hours=0):
    return NOW - timedelta(days=days, hours=hours)


def mine(id, thread, to, when):
    return msg(id, thread_id=thread, from_email=ME, from_name="Me", to=(to,),
               subject="Interested in your team", body="Hi, following up on my note.",
               date=when, labels=("SENT",))  # fmt: skip


def theirs(id, thread, frm, when, body="Thanks, let's talk soon."):
    return msg(id, thread_id=thread, from_email=frm, to=(ME,), subject="Re: Interested",
               body=body, date=when)  # fmt: skip


def app_with(tracker, company, domain, linked):
    """A seeded outreach application linked to the threads of ``linked`` messages."""
    a = tracker.upsert_application(company, "Engineer", status="interested",
                                   company_domain=domain, source="seed:cold_outreach",
                                   now=min(m.date for m in linked))  # fmt: skip
    for i, m in enumerate(linked):
        tracker.record_event(a.id, "seed:sent" if m.from_email == ME else "email:in",
                             occurred_at=m.date, message_id=m.id, thread_id=m.thread_id,
                             triage_id=500 + i)  # fmt: skip
    return a


def cache(*known):
    """What message_cache knew: only these messages (sent mail is never synced)."""
    idx = LocalMailIndex([ref_from_message(m) for m in known])
    idx.cached_domains = set(idx.by_domain)
    return idx


def run(tracker, mail, cfg, index=None):
    mail.now = NOW  # the fake's newer_than: is relative to this
    return follow_up_candidates(tracker, mail, cfg, NOW, index=index)


# (a) automated senders at the company's own domain reset the count ------------------------


def test_sellscale_reminder_does_not_answer(cfg, tracker):
    """ME@-29, reminder@company@-28, ME@-8 -> no 3rd message."""
    m1 = mine("s1", "ts", "ceo@sellco.example", ago(29))
    r = theirs("s2", "ts", "reminder@sellco.example", ago(28), "Reminder: you have a meeting.")
    m2 = mine("s3", "ts", "ceo@sellco.example", ago(8))
    app_with(tracker, "SellCo", "sellco.example", [m1])
    cands, skipped = run(tracker, SyncingFakeMail([m1, r, m2]), cfg, cache(m1, r, m2))
    assert cands == [] and (1, CAP) in skipped


def test_soff_reminder_does_not_answer(cfg, tracker):
    """ME@-20, reminder@-19, ME@-9 -> no 3rd message."""
    m1 = mine("f1", "tf", "founder@soffco.example", ago(20))
    r = theirs("f2", "tf", "reminder@soffco.example", ago(19), "Your call is coming up.")
    m2 = mine("f3", "tf", "founder@soffco.example", ago(9))
    app_with(tracker, "SoffCo", "soffco.example", [m1])
    cands, skipped = run(tracker, SyncingFakeMail([m1, r, m2]), cfg, cache(m1, r, m2))
    assert cands == [] and (1, CAP) in skipped


# (b) the count ran on incomplete data (the user's own sent mail is not cached) -----------


def test_prompting_company_user_reply_missing_from_cache(cfg, tracker):
    """ME@-18 09:00, kevin@-18 10:00, ME@-18 11:00, ME@-11 (one thread). The cache lacked
    the user's 11:00 reply, so only ONE message looked unanswered."""
    base = ago(18)
    a = mine("p1", "tp", "kevin@promptco.example", base)
    k = theirs("p2", "tp", "kevin@promptco.example", base + timedelta(hours=1))
    b = mine("p3", "tp", "kevin@promptco.example", base + timedelta(hours=2))
    c = mine("p4", "tp", "kevin@promptco.example", ago(11))
    app_with(tracker, "PromptCo", "promptco.example", [a])
    cands, skipped = run(tracker, SyncingFakeMail([a, k, b, c]), cfg, cache(a, k, c))
    assert cands == [] and (1, CAP) in skipped


def test_macroscope_earlier_message_in_another_thread(cfg, tracker):
    """ME@-29 in thread A (never cached), ME@-8 in thread B (linked): the follow-up in B
    would have been the 3rd message. The sent-mail search finds A."""
    m1 = mine("m1", "tA", "team@macroco.example", ago(29))
    m2 = mine("m2", "tB", "team@macroco.example", ago(8))
    app_with(tracker, "MacroCo", "macroco.example", [m2])
    cands, skipped = run(tracker, SyncingFakeMail([m1, m2]), cfg, cache(m2))
    assert cands == [] and (1, CAP) in skipped


# controls: one unanswered message still gets its follow-up ------------------------------


def test_human_reply_then_one_message_is_followed_up(cfg, tracker):
    m1 = mine("h1", "th", "kevin@promptco.example", ago(20))
    k = theirs("h2", "th", "kevin@promptco.example", ago(19))
    m2 = mine("h3", "th", "kevin@promptco.example", ago(9))
    app_with(tracker, "PromptCo", "promptco.example", [m1])
    (c,) = run(tracker, SyncingFakeMail([m1, k, m2]), cfg, cache(m1, k, m2))[0]
    assert c.last.id == "h3" and c.why.endswith("1 unanswered")


def test_a_reminder_after_one_message_neither_blocks_nor_answers(cfg, tracker):
    m1 = mine("q1", "tq", "ceo@sellco.example", ago(9))
    r = theirs("q2", "tq", "no-reply@sellco.example", ago(8), "Reminder: meeting tomorrow.")
    app_with(tracker, "SellCo", "sellco.example", [m1])
    (c,) = run(tracker, SyncingFakeMail([m1, r]), cfg, cache(m1, r))[0]
    assert c.last.id == "q1"


def test_unsent_drafts_are_not_messages(cfg, tracker):
    m1 = mine("d1", "td", "ceo@sellco.example", ago(9))
    draft = msg("d2", thread_id="td", from_email=ME, to=("ceo@sellco.example",),
                date=ago(8), labels=("DRAFT",))  # fmt: skip
    app_with(tracker, "SellCo", "sellco.example", [m1])
    (c,) = run(tracker, SyncingFakeMail([m1, draft]), cfg, cache(m1, draft))[0]
    assert c.last.id == "d1"


@pytest.mark.parametrize(
    "addr,human",
    [
        ("kevin@promptco.example", True),
        ("reminder@sellco.example", False),
        ("reminders@sellco.example", False),
        ("calendar-reminder@sellco.example", False),
        ("noreply@soffco.example", False),
        ("scheduling@soffco.example", False),
        ("notifications@calendly.com", False),
        ("no-reply@greenhouse-mail.io", False),
        (ME, False),
    ],
)
def test_counts_as_reply(addr, human):
    assert counts_as_reply(addr, {ME}) is human


def test_counts_as_reply_uses_the_triage_sender_class():
    assert counts_as_reply("", {ME}, "employer") is True
    for cls in ("list", "notification", "ats", "self"):
        assert counts_as_reply("jo@acme.example", {ME}, cls) is False


# defense in depth: create_draft refuses a 3rd unanswered follow-up ------------------------


def test_create_draft_refuses_a_follow_up_over_the_cap(cfg, tracker):
    m1 = mine("x1", "tx", "ceo@sellco.example", ago(29))
    r = theirs("x2", "tx", "reminder@sellco.example", ago(28))
    m2 = mine("x3", "tx", "ceo@sellco.example", ago(8))
    mail = SyncingFakeMail([m1, r, m2])
    app = app_with(tracker, "SellCo", "sellco.example", [m1])
    store = Store(tracker.conn)

    def ctx(kind):
        task = store.ensure_task(f"{kind}:1", kind=kind, application_id=app.id, thread_id="tx",
                                 message_id="x3")  # fmt: skip
        return AgentContext(task=task, application=app, thread=mail.get_thread("tx"),
                            trigger=m2, cfg=cfg, tracker=tracker, store=store, mail=mail,
                            calendar=FakeCalendarProvider(), run_id="r", now=NOW)  # fmt: skip

    body = {"to": [], "cc": [], "body": "Hi,\n\nJust checking in once more.\n\nCasey"}
    with pytest.raises(actions.ToolError, match="2 unanswered messages"):
        _tool_create_draft(ctx("follow_up"), body)
    assert mail.drafts == {}
    # a reply task in the same thread is not a follow-up: no cap there
    assert "draft_id" in _tool_create_draft(ctx("reply_general"), dict(body))


# "my earlier note" is not a time ----------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["Following up on my earlier note.", "As in my earlier email,", "my earlier messages",
     "see the earlier thread", "a later reply", "the earlier conversation", "an earlier point",
     "your earlier question"],
)  # fmt: skip
def test_earlier_or_later_before_a_mail_noun_is_allowed(text):
    assert time_like_leftovers(text) == []


@pytest.mark.parametrize(
    "text", ["I can talk later.", "Earlier works too.", "later this week", "earlier today",
             "talk later, thanks", "my earlier availability"],
)  # fmt: skip
def test_other_earlier_or_later_is_still_rejected(text):
    assert time_like_leftovers(text)


# v2 ships -------------------------------------------------------------------------------


def test_production_runs_agent_v3(cfg, tracker):
    # v3 = v2's tools and task wording + "sound like a person" (production since 2026-11-02)
    assert AGENT_SYSTEM is AGENT_SYSTEM_V3
    assert pipeline.RunContext.__dataclass_fields__["agent_system"].default is AGENT_SYSTEM_V3
    m = msg("v1", thread_id="tv")
    tracker.upsert_application("Acme", "Backend Engineer", company_domain="acme.com", now=NOW)
    store = Store(tracker.conn)
    task = store.ensure_task("k", kind="reply_general", application_id=1, thread_id="tv",
                             message_id="v1")  # fmt: skip
    t = ScriptedTransport(
        {"id": "x", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
         "content": [{"type": "tool_use", "id": "tu", "name": "finish",
                      "input": {"summary": "s"}}],
         "stop_reason": "tool_use", "stop_details": None,
         "usage": {"input_tokens": 1, "output_tokens": 1}})  # fmt: skip
    mail = SyncingFakeMail([m])
    ctx = AgentContext(task=task, application=tracker.get(1), thread=mail.get_thread("tv"),
                       trigger=m, cfg=cfg, tracker=tracker, store=store, mail=mail,
                       calendar=FakeCalendarProvider(), run_id="r", now=NOW)  # fmt: skip
    run_agent(LLMClient(default_roles(cfg), transport=t), ctx)  # the default = production
    assert [x["name"] for x in t.requests[0]["tools"]] == list(AGENT_V2_TOOLS)
