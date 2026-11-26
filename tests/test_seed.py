"""``jobpilot seed``: entries from threads the user started, read-only, idempotent."""

from datetime import timedelta

import pytest
from phase2_helpers import ME, NOW, ScriptedTransport, json_response, make_cfg, msg

from jobpilot.agent.seed import seed
from jobpilot.agent.store import Store
from jobpilot.llm import LLMClient, default_roles
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.tracker.repo import Tracker


def sent(id, to, subject, body, days_ago=10, thread=None):
    return msg(id, thread_id=thread or f"t-{id}", from_email=ME, to=(to,), subject=subject,
               body=body, date=NOW - timedelta(days=days_ago), labels=("SENT",))  # fmt: skip


def seed_obj(kind, company, role, evidence, confidence=0.9):
    return {"kind": kind, "company": company, "role": role, "confidence": confidence,
            "evidence": evidence, "summary": f"{kind} to {company}"}  # fmt: skip


@pytest.fixture
def env(tmp_path):
    cfg = make_cfg()
    tracker = Tracker.open(tmp_path / "t.db")
    mail = FakeMailProvider([
        sent("s1", "jobs@acme.com", "Application: Backend Engineer",
             "Hello, I am applying for the Backend Engineer role at Acme. Resume attached."),
        sent("s2", "jane@globex.com", "Coffee chat?",
             "Hi Jane, I'd love to hear about the ML team at Globex and any open roles."),
        sent("s3", "mom@gmail.com", "Dinner", "See you Sunday!"),  # no job keywords
        sent("s4", "x@initech.com", "Re: Opportunity", "Thanks for the info on the role",
             thread="t-in"),  # a reply in someone else's thread
        msg("in1", thread_id="t-in", from_email="x@initech.com", date=NOW - timedelta(days=12),
            body="We have an opportunity"),
        sent("s5", "hr@umbrella.com", "Role question", "I applied for a job at Umbrella."),
        sent("s6", "jobs@old.com", "Applying", "Applying for the role", days_ago=90),
    ])  # fmt: skip
    mail.now = NOW
    return cfg, tracker, mail


def llm(cfg, tracker, *items):
    t = ScriptedTransport(*items)
    return LLMClient(default_roles(cfg), transport=t, tracer=Store(tracker.conn)), t


def test_seed_creates_and_suggests(env):
    cfg, tracker, mail = env
    client, t = llm(cfg, tracker,
        json_response(seed_obj("application", "Acme", "Backend Engineer",
                               ["I am applying for the Backend Engineer role at Acme"])),
        json_response(seed_obj("networking", "Globex", None,
                               ["I'd love to hear about the ML team at Globex"])),
        json_response(seed_obj("application", "Umbrella", "Chemist",
                               ["I applied for the Chemist position"])),  # hallucinated
    )  # fmt: skip
    report = seed(cfg, tracker, mail, client, days=60, now=NOW)
    assert len(t.requests) == 3 and all("tools" not in r for r in t.requests)
    assert report.stats["not_started_by_you"] == 1 and report.stats["no_job_keywords"] == 1
    apps = {a.company: a for a in tracker.list_applications()}
    acme, globex = apps["Acme"], apps["Globex"]
    assert (acme.status, acme.company_domain, acme.source) == (
        "applied",
        "acme.com",
        "seed:application",
    )
    assert acme.applied_at == acme.last_contact_at == NOW - timedelta(days=10)
    assert (globex.status, globex.role, globex.source) == (
        "interested",
        "Networking",
        "seed:networking",
    )
    assert "Umbrella" not in apps
    (s,) = Store(tracker.conn).suggestions()
    assert s.proposed["company"] == "Umbrella" and "evidence" in s.reason
    ev = [e for e in tracker.events(acme.id) if e["event_type"] == "seed:sent"]
    assert ev and ev[0]["thread_id"] == "t-s1"  # so follow-ups can find the thread
    assert mail.drafts == {}

    client2, t2 = llm(cfg, tracker)
    report = seed(cfg, tracker, mail, client2, days=60, now=NOW)  # idempotent
    assert t2.requests == [] and report.stats["already_seen"] == 4


def test_seed_dry_run_writes_nothing(env):
    cfg, tracker, mail = env
    client, _ = llm(cfg, tracker,
        json_response(seed_obj("application", "Acme", "Backend Engineer",
                               ["I am applying for the Backend Engineer role at Acme"])),
        json_response(seed_obj("not_job_related", None, None, [])),
        json_response(seed_obj("not_job_related", None, None, [])),
    )  # fmt: skip
    report = seed(cfg, tracker, mail, client, days=60, now=NOW, dry_run=True)
    assert report.created == ["Acme / Backend Engineer (application)"]
    assert tracker.list_applications() == []
    assert tracker.conn.execute("SELECT count(*) FROM triage_results").fetchone()[0] == 0


def test_seed_requires_sent_label(env):
    cfg, tracker, mail = env
    import dataclasses

    for mid in list(mail.messages):
        if mail.messages[mid].from_email == ME:
            mail.messages[mid] = dataclasses.replace(mail.messages[mid], labels=["INBOX"])
    client, t = llm(cfg, tracker)
    report = seed(cfg, tracker, mail, client, days=60, now=NOW)
    assert t.requests == [] and tracker.list_applications() == []
    assert report.stats.get("not_started_by_you", 0) == 0  # search found nothing in:sent
