"""Regressions from the live seed run: evidence against the rendered email, seed
company domains, duplicate create suggestions, company-name suffix merging."""

from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from phase2_helpers import (
    ME,
    NOW,
    ScriptedTransport,
    SyncingFakeMail,
    json_response,
    make_cfg,
    make_llm,
    msg,
    triage_obj,
)

from jobpilot.agent import pipeline
from jobpilot.agent.seed import seed, seed_recipient_domain
from jobpilot.agent.store import Store
from jobpilot.agent.triage import classify_sent, triage_message
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.llm import LLMClient, default_roles
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.mail.models import Thread
from jobpilot.tracker.repo import Tracker

LA = ZoneInfo("America/Los_Angeles")


@pytest.fixture
def cfg():
    return make_cfg()


@pytest.fixture
def tracker(tmp_path):
    t = Tracker.open(tmp_path / "t.db")
    yield t
    t.close()


def client(cfg, tracker, *items):
    t = ScriptedTransport(*items)
    return LLMClient(default_roles(cfg), transport=t, tracer=Store(tracker.conn),
                     sleep=lambda s: None), t  # fmt: skip


def sent(id, to, subject, body, days_ago=10):
    return msg(id, thread_id=f"t-{id}", from_email=ME, to=to if isinstance(to, tuple) else (to,),
               subject=subject, body=body, date=NOW - timedelta(days=days_ago),
               labels=("SENT",))  # fmt: skip


def seed_obj(kind, company, role, evidence, confidence=0.9):
    return {"kind": kind, "company": company, "role": role, "confidence": confidence,
            "evidence": evidence, "summary": "s"}  # fmt: skip


# -- 1. evidence is checked against exactly what the model saw ---------------------------


def test_seed_evidence_may_quote_the_rendered_subject_line():
    m = sent(
        "s1",
        "kevin@promptingco.com",
        "UC Berkeley Grad Interested in GTM Engineer at Ciridae",
        "Hi Kevin, ...",
    )
    llm, _ = make_llm(json_response(seed_obj(
        "cold_outreach", "Ciridae", "GTM Engineer",
        ["Subject: UC Berkeley Grad Interested in GTM Engineer at Ciridae"])))  # fmt: skip
    out = classify_sent(llm, m, now=NOW, tz=LA)
    assert out.status == "verified", out.evidence_failures


def test_triage_evidence_may_quote_rendered_header_lines():
    m = msg(subject="Full-Stack Engineer Opportunity", body="Are you open to a chat?")
    llm, _ = make_llm(
        json_response(
            triage_obj(
                "recruiter_outreach",
                evidence=[
                    "Subject: Full-Stack Engineer Opportunity",
                    "From: Riley Recruiter <riley@acme.com>",
                ],
            )
        )
    )
    assert triage_message(llm, m, None, now=NOW, tz=LA).status == "verified"


def test_thread_context_is_still_never_evidence():
    first = msg("m0", thread_id="t1", from_email=ME, subject="My application",
                body="I am excited to accept the offer for the Backend role.",
                date=NOW - timedelta(days=2))  # fmt: skip
    reply = msg("m1", thread_id="t1", subject="Re: My application", body="Thanks, noted.",
                in_reply_to="<m0@mail.example>")  # fmt: skip
    llm, _ = make_llm(
        json_response(
            triage_obj("offer", evidence=["I am excited to accept the offer for the Backend role"])
        )
    )
    out = triage_message(llm, reply, Thread("t1", [first, reply]), now=NOW, tz=LA)
    assert out.status == "unverified_evidence"


# -- 2. seed records the recipient's domain --------------------------------------------------


@pytest.mark.parametrize("to,expected", [
    (("kevin@promptingco.com",), "promptingco.com"),  # name doesn't look like the domain
    (("jo@careers.pace.dev",), "pace.dev"),
    (("friend@gmail.com",), None),  # free-mail
    (("no-reply@greenhouse-mail.io",), None),  # ATS
    (("alerts@linkedin.com",), None),  # notification
    (("classmate@example.com",), None),  # the user's own domain
    (("a@sellscale.com", "b@sellscale.com", "c@other.io"), "sellscale.com"),  # most To
    (("a@sellscale.com", "c@other.io"), None),  # tie: skip
])  # fmt: skip
def test_seed_recipient_domain(to, expected):
    m = sent("s1", to, "Hello", "Interested in a role")
    assert seed_recipient_domain(m, [ME]) == expected


def test_seeded_domain_lets_a_later_verified_reply_assign(cfg, tracker):
    out = sent(
        "s1",
        "kevin@promptingco.com",
        "GTM role at The Prompting Company",
        "Hi Kevin, I'm interested in the GTM Engineer role at The Prompting Company.",
    )
    mail = FakeMailProvider([out])
    mail.now = NOW
    llm, _ = client(cfg, tracker, json_response(seed_obj(
        "cold_outreach", "The Prompting Company", "GTM Engineer",
        ["interested in the GTM Engineer role at The Prompting Company"])))  # fmt: skip
    seed(cfg, tracker, mail, llm, days=60, now=NOW)
    (app,) = tracker.list_applications()
    assert app.company_domain == "promptingco.com"
    reply = msg(
        "r1",
        thread_id="t-s1",
        from_email="kevin@promptingco.com",
        auth="verified",
        subject="Re: GTM role",
        body="Would love to set up an interview for the role.",
    )
    llm2, _ = client(cfg, tracker, json_response(triage_obj(
        "interview_invite", company="The Prompting Company", role="GTM Engineer",
        evidence=["set up an interview for the role"])))  # fmt: skip
    pipeline.run(cfg, tracker, SyncingFakeMail([out, reply]), FakeCalendarProvider(), llm2,
                 now=NOW)  # fmt: skip
    assert tracker.get(app.id).status == "interviewing"  # assigned, auto-applied


# -- 3. duplicate create suggestions ---------------------------------------------------------


def test_seed_dedupes_create_suggestions_and_attaches_threads(cfg, tracker):
    mail = FakeMailProvider([
        sent("s1", "a@mercor.com", "Enterprise AI Associate", "Applying for the Enterprise "
             "AI Associate role at Mercor."),
        sent("s2", "b@mercor.com", "Following up: Enterprise AI Associate", "Applying again "
             "for the Enterprise AI Associate role at Mercor.", days_ago=5),
    ])  # fmt: skip
    mail.now = NOW
    low = dict(confidence=0.5)  # below the threshold: suggestions, not entries
    llm, _ = client(cfg, tracker,
        json_response(seed_obj("application", "Mercor", "Enterprise AI Associate",
                               ["Enterprise AI Associate"], **low)),
        json_response(seed_obj("application", "Mercor", "Enterprise AI Associate",
                               ["Enterprise AI Associate"], **low)))  # fmt: skip
    seed(cfg, tracker, mail, llm, days=60, now=NOW)
    store = Store(tracker.conn)
    (s,) = store.suggestions()
    assert len(s.proposed["also"]) == 1 and s.proposed["also"][0]["thread_id"] in ("t-s1", "t-s2")
    app_id = pipeline.accept_suggestion(tracker, store, s.id, now=NOW,
                                        confirm_domain="mercor.com")  # fmt: skip
    threads = {e["thread_id"] for e in tracker.events(app_id) if e["event_type"] == "seed:sent"}
    assert threads == {"t-s1", "t-s2"}


def test_seed_attaches_second_thread_to_existing_app(cfg, tracker):
    tracker.upsert_application("Mercor", "Enterprise AI Associate", status="applied", now=NOW)
    mail = FakeMailProvider([sent("s2", "b@mercor.com", "Following up", "Applying for the "
                                  "Enterprise AI Associate role at Mercor.")])  # fmt: skip
    mail.now = NOW
    llm, _ = client(cfg, tracker, json_response(seed_obj(
        "application", "Mercor", "Enterprise AI Associate", ["Enterprise AI Associate"],
        confidence=0.5)))  # fmt: skip
    seed(cfg, tracker, mail, llm, days=60, now=NOW)
    assert Store(tracker.conn).suggestions() == []
    assert any(e["thread_id"] == "t-s2" for e in tracker.events(1))


def test_inbox_create_suggestions_are_deduped(cfg, tracker):
    mails = [msg(f"g{i}", from_email="jo@globex.com", auth="weak", subject="Thanks",
                 body="Thanks for applying to the Analyst role at Globex.",
                 date=NOW - timedelta(hours=i)) for i in (1, 2)]  # fmt: skip
    obj = triage_obj(
        "application_received",
        company="Globex",
        role="Analyst",
        evidence=["Thanks for applying to the Analyst role at Globex"],
    )
    llm, _ = client(cfg, tracker, json_response(obj), json_response(obj))
    pipeline.run(cfg, tracker, SyncingFakeMail(mails), FakeCalendarProvider(), llm, now=NOW)
    (s,) = Store(tracker.conn).suggestions()
    assert len(s.proposed["also"]) == 1


# -- 4. company-name suffixes ------------------------------------------------------------------


@pytest.mark.parametrize("existing,emailed", [
    ("Hyperbolic", "Hyperbolic Labs"), ("Vals", "Vals AI"), ("Vals AI", "Vals"),
])  # fmt: skip
def test_suffix_variants_match_the_existing_application(cfg, tracker, existing, emailed):
    tracker.upsert_application(existing, "ML Engineer", status="applied", now=NOW)
    assert tracker.find_application(emailed, "ML Engineer").id == 1
    m = msg(
        "h1",
        from_email="recruiting@hyperbolic.xyz",
        auth="none",
        body="We would love to schedule an interview for the ML Engineer role.",
    )
    llm, _ = client(cfg, tracker, json_response(triage_obj(
        company=emailed, role="ML Engineer",
        evidence=["schedule an interview for the ML Engineer role"])))  # fmt: skip
    pipeline.run(cfg, tracker, SyncingFakeMail([m]), FakeCalendarProvider(), llm, now=NOW)
    (s,) = Store(tracker.conn).suggestions()
    assert s.kind != "create" and s.application_id == 1  # no duplicate application
    assert len(tracker.list_applications()) == 1


def test_seed_keywords_keep_loose_outreach_wording():
    from jobpilot.agent.triage import JOB_KEYWORDS, SEED_KEYWORDS

    text = "Hi Kevin, I'm interested in the GTM Engineer role at The Prompting Company."
    assert SEED_KEYWORDS.search(text)
    assert not JOB_KEYWORDS.search("Your role in the group")  # inbox filter stays trimmed
    assert not SEED_KEYWORDS.search("See you Sunday for dinner!")
