"""Agent v2: the user profile, ask_user (park -> answer -> resume), and the Reply-To fix."""

import json
import os
import stat
import tomllib
from datetime import timedelta

import pytest
from phase2_helpers import (
    ME,
    NOW,
    ScriptedTransport,
    SyncingFakeMail,
    json_response,
    make_cfg,
    msg,
    tool_response,
    triage_obj,
)
from rich.console import Console
from typer.testing import CliRunner

from jobpilot import cli
from jobpilot.agent import pipeline
from jobpilot.agent.actions import (
    TOOLS,
    TOOLS_V2,
    AgentContext,
    _tool_get_thread,
    run_agent,
)
from jobpilot.agent.digest import build_digest
from jobpilot.agent.prompts import AGENT_SYSTEM_V1, AGENT_SYSTEM_V2, agent_version_of
from jobpilot.agent.questions import (
    answer_question,
    cancel_question,
    list_open_questions,
    preference_text,
)
from jobpilot.agent.store import Store
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.config import ConfigError
from jobpilot.llm import LLMClient, default_roles
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.profile import (
    DEFAULT_SALARY_APPROACH,
    Profile,
    append_standing_preference,
    load_profile,
    profile_path,
)
from jobpilot.tracker.repo import Tracker

THREAD = "t-q1"
ASK_BODY = (
    "Hi Casey, we would love to schedule an interview for the Backend Engineer role. "
    "Before that: what is your earliest possible start date?"
)
QUESTION = "What is your earliest possible start date?"


# -- A. the profile ---------------------------------------------------------------------


def test_profile_file_is_created_with_commented_defaults(jobpilot_home):
    p = load_profile()
    path = profile_path()
    assert path.parent == jobpilot_home and stat.S_IMODE(os.stat(path).st_mode) == 0o600
    text = path.read_text()
    assert "# work_authorization" in text and "# portfolio" in text  # commented = unknown
    assert p == Profile() and p.salary_approach == DEFAULT_SALARY_APPROACH
    out = p.as_tool_output()
    assert out["work_authorization"].startswith("(unknown")
    assert out["needs_sponsorship"].startswith("(unknown")
    assert out["links"]["portfolio"].startswith("(unknown")


def test_profile_parses_and_validates(jobpilot_home):
    load_profile()
    profile_path().write_text(
        'work_authorization = "US citizen"\nneeds_sponsorship = false\n'
        "earliest_start_date = 2026-01-05\n"
        'location_preferences = ["New York"]\nstanding_preferences = ["OK with pair programming"]\n'
        '[links]\nportfolio = "https://casey.example/work"\n'
    )
    p = load_profile()
    assert p.work_authorization == "US citizen" and p.needs_sponsorship is False
    assert p.earliest_start_date == "2026-01-05"
    assert p.links == {"portfolio": "https://casey.example/work"}
    facts = p.known_facts()
    assert "https://casey.example/work" in facts and "no visa sponsorship" in facts
    for bad in ('nickname = "x"\n', 'needs_sponsorship = "no"\n',
                '[links]\nportfolio = "http://plain.example"\n',
                '[links]\nmastodon = "https://x.example"\n'):  # fmt: skip
        profile_path().write_text(bad)
        with pytest.raises(ConfigError):
            load_profile()


def test_remember_appends_a_standing_preference_and_keeps_comments(jobpilot_home):
    load_profile()
    p = append_standing_preference('OK with "pair programming" interviews')
    p = append_standing_preference("Prefers remote first rounds")
    p = append_standing_preference("Prefers remote first rounds")  # no duplicate
    assert p.standing_preferences == (
        'OK with "pair programming" interviews',
        "Prefers remote first rounds",
    )
    text = profile_path().read_text()
    assert "# work_authorization" in text and "[links]" in text
    assert tomllib.loads(text)["standing_preferences"] == list(p.standing_preferences)


def test_remember_works_when_the_key_is_missing(jobpilot_home):
    load_profile()
    profile_path().write_text('# mine\nwork_authorization = "US citizen"\n[links]\n')
    p = append_standing_preference("Happy to relocate")
    assert p.standing_preferences == ("Happy to relocate",)
    assert p.work_authorization == "US citizen" and p.links == {}


# -- shared world -------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    cfg = make_cfg()
    tracker = Tracker.open(tmp_path / "t.db")
    tracker.upsert_application("Acme", "Backend Engineer", status="interviewing",
                               company_domain="acme.com", now=NOW)  # fmt: skip
    store = Store(tracker.conn)
    m = msg("q1", thread_id=THREAD, body=ASK_BODY,
            reply_to=("recruiting@acme.com",), cc=("hm@acme.com",))  # fmt: skip
    mail = FakeMailProvider([m])
    task = store.ensure_task("triage:1", kind="reply_general", application_id=1,
                             thread_id=THREAD, message_id="q1")  # fmt: skip
    yield cfg, tracker, store, mail, task, m
    tracker.close()


def make_ctx(env, *, profile=None, dry_run=False, resume=None, answers=()):
    cfg, tracker, store, mail, task, m = env
    return AgentContext(
        task=store.get_task(task.task_key), application=tracker.get(1),
        thread=mail.get_thread(THREAD), trigger=m, cfg=cfg, tracker=tracker, store=store,
        mail=mail, calendar=FakeCalendarProvider(), run_id="r1", now=NOW, dry_run=dry_run,
        profile=profile or Profile(), resume=resume, answers=list(answers),
    )  # fmt: skip


def go(env, *items, system=AGENT_SYSTEM_V2, **kw):
    cfg = env[0]
    t = ScriptedTransport(*items)
    llm = LLMClient(default_roles(cfg), transport=t, tracer=env[2], run_id="r1")
    ctx = make_ctx(env, **kw)
    return run_agent(llm, ctx, system_prompt=system), t, ctx


def results_of(req):
    return [b for b in req["messages"][-1]["content"] if b.get("type") == "tool_result"]


ASK = ("ask_user", {"question": QUESTION, "options": None,
                    "why": "Hannah asked for the earliest start date."})  # fmt: skip


# -- C. the Reply-To bug ------------------------------------------------------------------


def test_get_thread_shows_every_routing_header(env):
    """Regression: the agent saw only no-reply@... and said 'the thread shows no
    Reply-To'. Every message now lists From, To, Cc, Reply-To and Date."""
    out = _tool_get_thread(make_ctx(env), {"thread_id": THREAD})
    assert "From: Riley Recruiter <riley@acme.com>" in out
    assert f"To: {ME}" in out and "Cc: hm@acme.com" in out
    assert "Reply-To: recruiting@acme.com" in out
    assert "Date: 2026-10-27T07:00:00-07:00" in out


def test_get_thread_says_none_for_missing_headers(env):
    cfg, tracker, store, mail, task, m = env
    mail.messages["q2"] = msg("q2", thread_id=THREAD, date=NOW - timedelta(hours=1))
    out = _tool_get_thread(make_ctx(env), {"thread_id": THREAD})
    assert out.count("Reply-To: (none)") == 1 and out.count("Cc: (none)") == 1


def test_task_prompt_email_shows_reply_to(env):
    _, t, _ = go(env, tool_response(("finish", {"summary": "x"})))
    assert "Reply-To: recruiting@acme.com" in t.requests[0]["messages"][0]["content"]


# -- versions and tools -------------------------------------------------------------------


def test_v1_tools_unchanged_and_v2_adds_profile_and_ask_user():
    assert [t["name"] for t in TOOLS] == [
        "get_thread",
        "get_application",
        "find_free_slots",
        "list_events",
        "create_draft",
        "add_note",
        "finish",
    ]
    v2 = {t["name"] for t in TOOLS_V2}
    assert v2 == {t["name"] for t in TOOLS} | {"get_profile", "ask_user"}
    for t in TOOLS_V2:
        assert t["strict"] is True and t["input_schema"]["additionalProperties"] is False
    assert agent_version_of(AGENT_SYSTEM_V1) == "v1" and agent_version_of(AGENT_SYSTEM_V2) == "v2"
    assert agent_version_of("custom prompt") == "v1"


def test_v1_does_not_offer_or_run_ask_user(env):
    result, t, _ = go(env, tool_response(ASK), tool_response(("finish", {"summary": "x"})),
                      system=AGENT_SYSTEM_V1)  # fmt: skip
    assert {x["name"] for x in t.requests[0]["tools"]} == {x["name"] for x in TOOLS}
    (r,) = results_of(t.requests[1])
    assert r["is_error"] and "unknown tool" in r["content"]
    assert result.state == "done" and env[2].questions("open") == []


def test_get_profile_returns_the_profile(env):
    prof = Profile(work_authorization="US citizen", links={"github": "https://github.com/c"})
    _, t, _ = go(env, tool_response(("get_profile", {})),
                 tool_response(("finish", {"summary": "x"})), profile=prof)  # fmt: skip
    data = json.loads(results_of(t.requests[1])[0]["content"])
    assert data["work_authorization"] == "US citizen"
    assert data["links"]["github"] == "https://github.com/c"
    assert data["salary_approach"] == DEFAULT_SALARY_APPROACH


def test_profile_links_and_answers_are_known_facts_for_the_checks(env):
    body = "Hi Riley,\n\nMy portfolio: https://casey.example/work\n\nBest,\nCasey"
    draft = ("create_draft", {"to": [], "cc": [], "body": body})
    # without the profile the link is invented and rejected
    result, t, _ = go(env, tool_response(draft), tool_response(("finish", {"summary": "x"})))
    assert "never invent links" in results_of(t.requests[1])[0]["content"]
    assert env[3].drafts == {}
    prof = Profile(links={"portfolio": "https://casey.example/work"})
    result, t, ctx = go(env, tool_response(draft), tool_response(("finish", {"summary": "x"})),
                        profile=prof)  # fmt: skip
    assert result.draft_id and ctx.allowed_recipients() >= {"recruiting@acme.com"}


def test_user_stated_dates_may_be_repeated_but_nothing_else(env):
    ctx = make_ctx(env, answers=[(QUESTION, "I can start on January 12.")])
    assert "january" in ctx.allowed_time_words()
    ok = ("create_draft", {"to": [], "cc": [], "body": "Hi, I could start January 12.\nCasey"})
    bad = ("create_draft", {"to": [], "cc": [], "body": "Hi, I could start in March.\nCasey"})
    result, t, _ = go(env, tool_response(bad), tool_response(ok),
                      tool_response(("finish", {"summary": "x"})),
                      answers=[(QUESTION, "I can start on January 12.")])  # fmt: skip
    assert "outside the slot text: 'March'" in results_of(t.requests[1])[0]["content"]
    assert result.draft_id is not None


# -- B. ask_user: park, answer, resume ----------------------------------------------------


def test_ask_user_parks_the_task_without_a_draft(env):
    cfg, tracker, store, mail, task, m = env
    result, t, _ = go(env, tool_response(("get_thread", {"thread_id": THREAD})), tool_response(ASK))
    assert result.state == "waiting_user" and result.question_id is not None
    assert mail.drafts == {} and len(t.requests) == 2  # stops right after asking
    (q,) = store.questions("open")
    assert (q.question, q.task_id, q.application_id, q.thread_id) == (QUESTION, task.id, 1, THREAD)
    assert q.transcript["tool_use_id"] and q.transcript["step"] == 2
    assert [m["role"] for m in q.transcript["messages"]] == ["user", "assistant", "user",
                                                             "assistant"]  # fmt: skip
    views = list_open_questions(store.conn)
    assert views[0].company == "Acme" and views[0].question == QUESTION


def test_no_draft_after_asking_and_no_question_after_drafting(env):
    draft = ("create_draft", {"to": [], "cc": [], "body": "Hi Riley,\n\nThanks!\n\nCasey"})
    result, t, _ = go(env, tool_response(ASK, draft))  # same turn: the draft is refused
    assert result.state == "waiting_user" and env[3].drafts == {}
    saved = env[2].questions("open")[0].transcript["results"]
    assert saved[1]["is_error"] and "no draft until they answer" in saved[1]["content"]


def test_ask_after_draft_is_refused(env):
    draft = ("create_draft", {"to": [], "cc": [], "body": "Hi Riley,\n\nThanks!\n\nCasey"})
    result, t, _ = go(env, tool_response(draft), tool_response(ASK),
                      tool_response(("finish", {"summary": "x"})))  # fmt: skip
    assert result.state == "done" and results_of(t.requests[2])[0]["is_error"]
    assert env[2].questions(None) == []


def test_dry_run_question_writes_nothing(env):
    result, _, _ = go(env, tool_response(ASK), dry_run=True)
    assert result.state == "waiting_user" and result.dry_run_question["question"] == QUESTION
    assert env[2].questions(None) == []


def _answered_resume(env, answer="Four weeks after accepting an offer."):
    from jobpilot.agent.actions import resume_state

    cfg, tracker, store, mail, task, m = env
    store.claim_task(task.task_key, "r1", NOW)  # as run_actions does
    result, t1, _ = go(env, tool_response(("get_thread", {"thread_id": THREAD})),
                       tool_response(ASK))  # fmt: skip
    store.park_task(task.task_key, result.outcome)
    assert store.get_task(task.task_key).state == "waiting_user"
    answer_question(result.question_id, answer, conn=store.conn, now=NOW)
    task = store.get_task(task.task_key)
    assert task.state == "pending" and task.attempts == 0  # the ask is not a failure
    resume, answers, stale = resume_state(store, task, mail.get_thread(THREAD),
                                          self_addresses=cfg.self_addresses)  # fmt: skip
    return t1, resume, answers, stale


def test_answer_resumes_the_same_conversation_append_only(env):
    t1, resume, answers, stale = _answered_resume(env)
    assert stale is None and answers == [(QUESTION, "Four weeks after accepting an offer.")]
    body = "Hi Riley,\n\nI could start four weeks after accepting an offer.\n\nBest,\nCasey"
    result, t2, ctx = go(env, tool_response(("create_draft", {"to": [], "cc": [], "body": body})),
                         tool_response(("finish", {"summary": "Drafted."})), resume=resume,
                         answers=answers)  # fmt: skip
    first = t2.requests[0]["messages"]
    # every earlier turn is replayed byte-for-byte; the answer is the ask_user result
    assert first[:-1] == t1.requests[-1]["messages"] + [
        {"role": "assistant", "content": first[-2]["content"]}
    ]
    assert first[:3] == t1.requests[-1]["messages"]
    (r,) = [b for b in first[-1]["content"] if b["type"] == "tool_result"]
    assert r["content"] == "The user answered: Four weeks after accepting an offer."
    assert result.state == "done" and result.draft_id
    assert ctx.answers and "four weeks" in env[3].drafts[result.draft_id].body


def test_resume_is_stale_when_the_user_replied_themselves(env):
    cfg, tracker, store, mail, task, m = env
    t1, *_ = _answered_resume(env)
    from jobpilot.agent.actions import resume_state

    mail.messages["me1"] = msg("me1", thread_id=THREAD, from_email=ME, to=("riley@acme.com",),
                               labels=("SENT",), date=NOW + timedelta(minutes=5))  # fmt: skip
    _, _, stale = resume_state(store, store.get_task(task.task_key), mail.get_thread(THREAD),
                               self_addresses=cfg.self_addresses)  # fmt: skip
    assert stale and "replied in the thread yourself" in stale


def test_cancel_ends_the_task_without_a_draft(env):
    cfg, tracker, store, mail, task, m = env
    result, _, _ = go(env, tool_response(ASK))
    store.park_task(task.task_key, result.outcome)
    cancel_question(result.question_id, conn=store.conn, now=NOW)
    assert store.get_task(task.task_key).state == "done"
    with pytest.raises(Exception, match="no open question"):
        answer_question(result.question_id, "late", conn=store.conn)


def test_at_most_two_questions_per_task(env):
    result, t, _ = go(env, tool_response(ASK), tool_response(("finish", {"summary": "x"})),
                      answers=[("a", "1"), ("b", "2")])  # fmt: skip
    assert (
        result.state == "done" and "already answered 2" in results_of(t.requests[1])[0]["content"]
    )


def test_answer_with_remember_saves_a_standing_preference(env, jobpilot_home):
    cfg, tracker, store, mail, task, m = env
    result, _, _ = go(env, tool_response(ASK))
    store.park_task(task.task_key, result.outcome)
    answer_question(result.question_id, "four weeks", conn=store.conn, remember=True)
    assert load_profile().standing_preferences == (preference_text(QUESTION, "four weeks"),)


# -- the pipeline end to end --------------------------------------------------------------


def test_run_asks_then_the_next_run_drafts_from_the_answer(tmp_path):
    cfg = make_cfg()
    tracker = Tracker.open(cfg.db_path)
    tracker.upsert_application("Acme", "Backend Engineer", status="applied",
                               company_domain="acme.com", now=NOW - timedelta(days=10))  # fmt: skip
    mail = SyncingFakeMail([msg("q1", thread_id=THREAD, body=ASK_BODY)])
    script = ScriptedTransport(
        json_response(triage_obj("interview_invite", action_needed="reply_general")),
        tool_response(("get_thread", {"thread_id": THREAD}), ("get_profile", {})),
        tool_response(ASK),
        # run 2 (no new mail): the resumed agent drafts from the answer
        tool_response(("create_draft", {"to": [], "cc": [], "body": (
            "Hi Riley,\n\nThanks! I could start four weeks after accepting an offer.\n\n"
            "Best,\nCasey")})),
        tool_response(("finish", {"summary": "Drafted the start-date reply."})),
    )  # fmt: skip
    llm = LLMClient(default_roles(cfg), transport=script, sleep=lambda s: None)
    store = Store(tracker.conn)
    r1 = pipeline.run(cfg, tracker, mail, FakeCalendarProvider(), llm, now=NOW,
                      agent_system=AGENT_SYSTEM_V2)  # fmt: skip
    assert r1.errors == [] and r1.stats["questions_asked"] == 1 and mail.drafts == {}
    (q,) = list_open_questions(tracker.conn)
    (task,) = store.tasks_for_run(r1.run_id)
    assert task.state == "waiting_user" and store.pending_actions() == []
    digest = build_digest(tracker, store, cfg, now=NOW, run_id=r1.run_id).markdown()
    assert "## Questions for you" in digest and f"jobpilot answer {q.id}" in digest
    # an unanswered question: the next run does nothing for it
    r_idle = pipeline.run(cfg, tracker, mail, FakeCalendarProvider(), llm, now=NOW,
                          agent_system=AGENT_SYSTEM_V2)  # fmt: skip
    assert "agent_done" not in r_idle.stats and len(script.requests) == 3

    answer_question(q.id, "four weeks after accepting an offer", conn=tracker.conn, now=NOW)
    later = NOW + timedelta(hours=1)
    r2 = pipeline.run(cfg, tracker, mail, FakeCalendarProvider(), llm, now=later,
                      agent_system=AGENT_SYSTEM_V2)  # fmt: skip
    assert r2.errors == [] and r2.stats["agent_done"] == 1
    (draft,) = mail.drafts.values()
    assert "four weeks" in draft.body and draft.thread_id == THREAD
    resumed = script.requests[3]["messages"]
    assert resumed[: len(script.requests[2]["messages"])] == script.requests[2]["messages"]
    assert "The user answered: four weeks" in json.dumps(resumed[-1])
    assert store.get_task(task.task_key).state == "done"
    assert store.get_triage("q1").action_state == "done"
    assert list_open_questions(tracker.conn) == []
    tracker.close()


# -- CLI ----------------------------------------------------------------------------------


def test_cli_questions_and_answer(monkeypatch, env, jobpilot_home):
    cfg, tracker, store, mail, task, m = env
    # the CLI opens the configured DB: park a question there
    real = Tracker.open(cfg.db_path)
    real.upsert_application("Acme", "Backend Engineer", status="interviewing", now=NOW)
    rs = Store(real.conn)
    t = rs.ensure_task("triage:9", kind="reply_general", application_id=1, thread_id=THREAD,
                       message_id="q1")  # fmt: skip
    q = rs.add_question(task_id=t.id, application_id=1, thread_id=THREAD, question=QUESTION,
                        options=["2 weeks", "4 weeks"], why="asked", transcript=None,
                        run_id="r", at=NOW)  # fmt: skip
    rs.park_task(t.task_key, "asked")
    real.close()
    monkeypatch.setattr(cli, "console", Console(width=250))
    runner = CliRunner()
    out = runner.invoke(cli.app, ["questions"])
    assert out.exit_code == 0 and QUESTION in out.output and "2 weeks / 4 weeks" in out.output
    out = runner.invoke(cli.app, ["answer", str(q.id)])
    assert out.exit_code != 0
    out = runner.invoke(cli.app, ["answer", str(q.id), "4 weeks", "--remember"])
    assert out.exit_code == 0, out.output
    assert "standing_preferences" in out.output
    assert load_profile().standing_preferences == (preference_text(QUESTION, "4 weeks"),)
    assert "No open questions" in runner.invoke(cli.app, ["questions"]).output
    assert "4 weeks" in runner.invoke(cli.app, ["questions", "--all"]).output
