"""The deterministic rules engine: label x trust level -> apply vs suggestion."""

import pytest
from phase2_helpers import ME, NOW, msg, triage_obj

from jobpilot.agent.pipeline import (
    DomainConfirmationRequired,
    accept_suggestion,
    reject_suggestion,
)
from jobpilot.agent.rules import LABEL_STATUS, apply_ops, decide, forward_path
from jobpilot.agent.store import Store
from jobpilot.agent.triage import parse_triage
from jobpilot.errors import JobPilotError
from jobpilot.tracker.repo import Tracker


@pytest.fixture
def tracker(tmp_path):
    t = Tracker.open(tmp_path / "t.db")
    t.upsert_application("Acme", "Backend Engineer", status="applied", company_domain="acme.com",
                         now=NOW)  # fmt: skip
    return t


def run_decide(tracker, label, *, auth="verified", sender="riley@acme.com", body=None,
               injection=False, threshold=0.8, **tri):  # fmt: skip
    m = msg(from_email=sender, auth=auth,
            body=body or "We would love to schedule an interview for the role.")  # fmt: skip
    evidence = tri.pop("evidence", ["schedule an interview for the role"])
    triage = parse_triage(triage_obj(label, evidence=evidence, **tri), m)
    match = tracker.match_message(m, self_addresses=[ME])
    return decide(triage, m, match, tracker, threshold=threshold, follow_up_days=7, now=NOW,
                  injection=injection), triage, m  # fmt: skip


VERIFIED_EXPECTED = {
    "application_received": ("applied", [("event", None)]),
    "rejection": ("applied", [("transition", "rejected")]),
    "interview_invite": ("applied", [("transition", "interviewing")]),
    "interview_scheduled": ("applied", [("transition", "interviewing")]),
    "interview_rescheduled": ("applied", [("transition", "interviewing")]),
    "assessment": ("applied", [("transition", "assessment")]),
    # applied -> offer skips a stage: the chain of legal moves, never silently dropped
    "offer": ("applied", [("transition", "interviewing"), ("transition", "offer")]),
    "recruiter_outreach": ("applied", [("event", None)]),
    "networking_reply": ("applied", [("event", None)]),
    "application_followup_from_company": ("applied", [("event", None)]),
    "job_alert": ("none", []),
    "not_job_related": ("none", []),
}


@pytest.mark.parametrize("label", sorted(VERIFIED_EXPECTED))
@pytest.mark.parametrize("auth", ["verified", "weak", "none"])
def test_label_by_trust_level(tracker, label, auth):
    d, _, _ = run_decide(tracker, label, auth=auth)
    status, ops = VERIFIED_EXPECTED[label]
    if status == "none":
        assert d.decision == "none" and d.ops == []
        return
    assert [(o.kind, o.status) for o in d.ops] == ops
    if auth == "verified":
        assert d.decision == "applied" and d.application_id == 1
    else:  # weak (SPF only) or none: never auto-applied
        assert d.decision == "suggested" and "sender only suggests" in d.reason
        assert d.application_id == 1


def test_unverified_evidence_from_verified_sender_is_only_a_suggestion(tracker):
    d, triage, _ = run_decide(tracker, "offer", evidence=["We are thrilled to offer you"])
    assert triage.status == "unverified_evidence"
    assert d.decision == "suggested" and "evidence not found" in d.reason


def test_low_confidence_is_a_suggestion(tracker):
    d, *_ = run_decide(tracker, "interview_invite", confidence=0.6)
    assert d.decision == "suggested" and "confidence 0.60 < 0.80" in d.reason
    d, *_ = run_decide(tracker, "interview_invite", confidence=0.6, threshold=0.5)
    assert d.decision == "applied"


def test_company_mismatch_is_a_suggestion(tracker):
    d, *_ = run_decide(tracker, "interview_invite", company="Globex")
    assert d.decision == "suggested" and "Globex" in d.reason


def test_injection_is_never_auto_applied_and_never_drafts(tracker):
    d, *_ = run_decide(tracker, "interview_invite", injection=True, action_needed="reply_schedule")
    assert d.decision == "suggested" and "injection" in d.reason
    assert d.action_state == "none"


def test_action_state(tracker):
    d, *_ = run_decide(tracker, "interview_invite", action_needed="reply_schedule")
    assert d.decision == "applied" and d.action_state == "pending"
    d, *_ = run_decide(tracker, "interview_invite", auth="none", action_needed="reply_schedule")
    assert d.action_state == "waiting_confirmation"


def test_closed_application_is_never_reopened_automatically(tracker):
    tracker.transition(1, "rejected", at=NOW)
    d, *_ = run_decide(tracker, "interview_invite")
    assert d.decision == "suggested" and d.suggestion_kind == "reopen"
    assert [o.kind for o in d.ops] == ["reopen"]


def test_unknown_sender_proposes_a_new_application(tracker):
    d, *_ = run_decide(tracker, "application_received", sender="jo@globex.com", company="Globex",
                       role="Data Scientist", auth="weak")  # fmt: skip
    assert d.decision == "suggested" and d.suggestion_kind == "create" and d.application_id is None
    create = d.ops[0]
    assert (create.company, create.role, create.status) == ("Globex", "Data Scientist", "applied")
    assert create.company_domain == "globex.com"
    # an ATS sender never gives its own domain to the company
    d, *_ = run_decide(tracker, "application_received", sender="no-reply@greenhouse-mail.io",
                       company="Globex", role="Data Scientist")  # fmt: skip
    assert d.ops[0].company_domain is None


def _apply(tracker, d, triage_id, m):
    return apply_ops(tracker, d.ops, message_id=m.id, thread_id=m.thread_id, triage_id=triage_id,
                     at=m.date, now=NOW)  # fmt: skip


def test_apply_is_idempotent_and_linked(tracker):
    d, _, m = run_decide(tracker, "interview_invite")
    _apply(tracker, d, 7, m)
    _apply(tracker, d, 7, m)  # at-least-once: a repeat changes nothing
    d2, _, _ = run_decide(tracker, "interview_invite")
    _apply(tracker, d2, 7, m)  # re-decided after the change: same-status event, deduplicated
    events = tracker.events(1)
    linked = [dict(e) for e in events if e["triage_id"] == 7]
    assert len(linked) == 2  # status:interviewing + one email:interview_invite
    assert {e["event_type"] for e in linked} == {"status:interviewing", "email:interview_invite"}
    assert all(e["message_id"] == m.id and e["thread_id"] == m.thread_id for e in linked)
    assert tracker.get(1).status == "interviewing"


def test_next_action_from_deadline(tracker):
    d, _, m = run_decide(tracker, "assessment", action_needed="complete_assessment",
                         deadline="2026-10-30T17:00:00-07:00")  # fmt: skip
    _apply(tracker, d, 1, m)
    a = tracker.get(1)
    assert a.status == "assessment" and a.next_action == "Complete assessment"
    assert a.next_action_due.isoformat() == "2026-10-31T00:00:00+00:00"


def _suggest(tracker, store, d, triage, m):
    rec = store.save_triage(m.id, "inbox", {**triage.as_row(), "thread_id": m.thread_id,
                                            "message_date": m.date.isoformat()})  # fmt: skip
    store.set_decision(rec.id, d.decision, d.reason, application_id=d.application_id,
                       action_state=d.action_state)  # fmt: skip
    return store.add_suggestion(
        triage_id=rec.id,
        message_id=m.id,
        application_id=d.application_id,
        kind=d.suggestion_kind,
        proposed=d.proposed(triage),
        reason=d.reason,
        run_id="r",
    )


def test_accept_create_suggestion(tracker):
    store = Store(tracker.conn)
    d, triage, m = run_decide(tracker, "interview_invite", sender="jo@globex.com",
                              company="Globex", role="ML Engineer",
                              action_needed="reply_schedule")  # fmt: skip
    sid = _suggest(tracker, store, d, triage, m)
    # recording globex.com grants auto-apply power: the exact domain must be confirmed
    with pytest.raises(DomainConfirmationRequired, match="--confirm-domain globex.com"):
        accept_suggestion(tracker, store, sid, now=NOW)
    with pytest.raises(DomainConfirmationRequired):
        accept_suggestion(tracker, store, sid, now=NOW, confirm_domain="glob3x.com")
    assert tracker.list_applications(company="Globex") == []
    app_id = accept_suggestion(tracker, store, sid, now=NOW, confirm_domain="Globex.com")
    a = tracker.get(app_id)
    assert (a.company, a.role, a.status, a.company_domain) == (
        "Globex",
        "ML Engineer",
        "interviewing",
        "globex.com",
    )
    assert store.get_suggestion(sid).status == "accepted"
    t = store.get_triage(m.id)
    assert t.application_id == app_id and t.action_state == "pending"  # now the agent may run
    with pytest.raises(Exception, match="no pending suggestion"):
        accept_suggestion(tracker, store, sid, now=NOW)


def test_accept_reopen_and_reject(tracker):
    store = Store(tracker.conn)
    tracker.transition(1, "rejected", at=NOW)
    d, triage, m = run_decide(tracker, "interview_invite")
    sid = _suggest(tracker, store, d, triage, m)
    accept_suggestion(tracker, store, sid, now=NOW)
    assert tracker.get(1).status == "interviewing"
    assert any(e["event_type"] == "reopened" for e in tracker.events(1))

    d, triage, m2 = run_decide(tracker, "offer", auth="none")
    m2 = msg("m2", from_email="riley@acme.com", auth="none")
    sid2 = _suggest(tracker, store, d, triage, m2)
    reject_suggestion(store, sid2, now=NOW)
    assert store.get_suggestion(sid2).status == "rejected"
    assert tracker.get(1).status == "interviewing"


def test_accept_without_company_needs_one(tracker):
    store = Store(tracker.conn)
    d, triage, m = run_decide(tracker, "application_received", sender="no-reply@greenhouse-mail.io",
                              company=None, role="SWE")  # fmt: skip
    sid = _suggest(tracker, store, d, triage, m)
    with pytest.raises(JobPilotError, match="no company"):
        accept_suggestion(tracker, store, sid, now=NOW)
    app_id = accept_suggestion(tracker, store, sid, now=NOW, company="Initech")
    assert tracker.get(app_id).company == "Initech"


def test_accept_with_no_domain(tracker):
    store = Store(tracker.conn)
    d, triage, m = run_decide(tracker, "interview_invite", sender="jo@globex.com",
                              company="Globex", role="ML Engineer", auth="none")  # fmt: skip
    sid = _suggest(tracker, store, d, triage, m)
    app_id = accept_suggestion(tracker, store, sid, now=NOW, no_domain=True)
    assert tracker.get(app_id).company_domain is None


# -- decision 1: auto-create from a verified sender ---------------------------------------


def test_verified_ats_confirmation_auto_creates_without_domain(tracker):
    d, _, m = run_decide(tracker, "application_received", sender="no-reply@greenhouse-mail.io",
                         company="Globex", role="Data Scientist",
                         body="Thank you for applying to Globex.",
                         evidence=["Thank you for applying to Globex"])  # fmt: skip
    assert d.decision == "applied" and d.ops[0].kind == "create"
    app_id = _apply(tracker, d, 3, m)
    a = tracker.get(app_id)
    assert (a.company, a.status, a.company_domain) == ("Globex", "applied", None)
    assert a.applied_at == m.date


def test_verified_employer_confirmation_only_proposes_domain(tracker):
    d, _, m = run_decide(tracker, "application_received", sender="jo@globex.com",
                         company="Globex", role="DS")  # fmt: skip
    assert d.decision == "applied" and d.domain_suggestion == "globex.com"
    a = tracker.get(_apply(tracker, d, 3, m))
    assert a.company_domain is None  # never granted by auto-create
    assert any(e["event_type"] == "auto_created" for e in tracker.events(a.id))


@pytest.mark.parametrize("kw,needle", [
    ({"auth": "weak"}, "sender does not match"),
    ({"confidence": 0.5}, "confidence"),
    ({"evidence": ["Thank you for applying to Initech"]}, "evidence"),
    ({"company": None}, "company unknown"),
    ({"injection": True}, "injection"),
])  # fmt: skip
def test_auto_create_gates(tracker, kw, needle):
    kw = {"sender": "jo@globex.com", "company": "Globex", "role": "DS", **kw}
    d, *_ = run_decide(tracker, "application_received", **kw)
    assert d.decision == "suggested" and needle in d.reason


def test_recruiter_outreach_auto_creates_interested_only_from_employer(tracker):
    d, *_ = run_decide(tracker, "recruiter_outreach", sender="jo@globex.com", company="Globex",
                       role="SWE")  # fmt: skip
    assert d.decision == "applied" and d.ops[0].status == "interested"
    d, *_ = run_decide(tracker, "recruiter_outreach", sender="no-reply@greenhouse-mail.io",
                       company="Globex", role="SWE")  # fmt: skip
    assert d.decision == "suggested"
    d, *_ = run_decide(tracker, "interview_invite", sender="jo@globex.com", company="Globex",
                       role="SWE")  # fmt: skip
    assert d.decision == "suggested"  # other labels never auto-create


def test_lookalike_domain_is_never_recorded(tracker):
    # we know acme.com; mail from acme.co about a new Acme role
    d, *_ = run_decide(tracker, "application_received", sender="jobs@acme.co", company="Acme",
                       role="Data Engineer")  # fmt: skip
    assert d.decision == "suggested" and "look-alike" in d.reason
    assert d.ops[0].company_domain is None
    # a company written as a domain must be exactly that domain
    from jobpilot.agent.rules import proposed_domain

    assert proposed_domain(msg(from_email="a@acme.co"), "acme.com") is None
    assert proposed_domain(msg(from_email="a@careers.acme.com"), "acme.com") == "acme.com"


# -- B4: forward chains and the full matrix -----------------------------------------------


@pytest.mark.parametrize("cur,target,path", [
    ("interested", "interviewing", ["applied", "interviewing"]),
    ("interested", "assessment", ["applied", "assessment"]),
    ("interested", "offer", ["applied", "interviewing", "offer"]),
    ("applied", "offer", ["interviewing", "offer"]),
    ("assessment", "offer", ["interviewing", "offer"]),
    ("ghosted", "applied", ["applied"]),
    ("interviewing", "applied", None),
    ("offer", "interviewing", None),
    ("rejected", "interviewing", None),
])  # fmt: skip
def test_forward_path(cur, target, path):
    got = forward_path(cur, target)
    assert (None if got is None else [s.value for s in got]) == path


RANK = {"interested": 0, "applied": 1, "assessment": 2, "interviewing": 3, "offer": 4}
STATUSES = ("interested", "applied", "assessment", "interviewing", "offer", "rejected",
            "withdrawn", "ghosted")  # fmt: skip


def expected_outcome(status, label):
    """Reference: (decision, final status) for a verified sender."""
    if label in ("job_alert", "not_job_related"):
        return "none", status
    target = LABEL_STATUS[label]
    if target is None or label == "recruiter_outreach":
        return "applied", status
    target = target.value
    if status in ("rejected", "withdrawn"):
        if target in RANK:
            return "suggested", status  # reopen needs the user
        return "applied", status
    if target == "rejected" or status == "ghosted":
        return "applied", target
    return "applied", target if RANK[target] > RANK[status] else status


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("label", sorted(LABEL_STATUS) + ["job_alert", "not_job_related"])
@pytest.mark.parametrize("auth", ["verified", "weak", "none"])
def test_label_trust_status_matrix(status, label, auth):
    t = Tracker.open(":memory:")
    t.upsert_application("Acme", "Backend Engineer", company_domain="acme.com", now=NOW)
    t.conn.execute("UPDATE applications SET status = ?", (status,))
    d, _, m = run_decide(t, label, auth=auth)
    want_decision, want_status = expected_outcome(status, label)
    if auth != "verified":
        assert d.decision == ("none" if want_decision == "none" else "suggested")
        assert t.get(1).status == status
        return
    assert d.decision == want_decision, d.reason
    if d.decision == "suggested":
        assert d.suggestion_kind == "reopen"
    if d.decision == "applied":
        _apply(t, d, 1, m)
    assert t.get(1).status == want_status
    if d.decision == "applied":
        linked = [e for e in t.events(1) if e["triage_id"] == 1]
        assert linked and all(e["message_id"] == m.id for e in linked)


@pytest.mark.parametrize("sender,list_id,creates", [
    ("jo@globex.com", None, True),  # employer
    ("no-reply@greenhouse-mail.io", None, True),  # known ATS
    ("careers@globex.com", "<news.globex.com>", False),  # list
    ("no-reply@linkedin.com", None, False),  # notification
    ("globex.recruiter@gmail.com", None, False),  # freemail
    ("jane@zoom.us", None, False),  # unknown
    (ME, None, False),  # self
])  # fmt: skip
def test_auto_create_only_from_employer_or_ats(tracker, sender, list_id, creates):
    m = msg(from_email=sender, list_id=list_id, body="Thank you for applying to Globex.")
    triage = parse_triage(
        triage_obj(
            "application_received",
            company="Globex",
            role="DS",
            evidence=["Thank you for applying to Globex"],
        ),
        m,
    )
    match = tracker.match_message(m, self_addresses=[ME])
    d = decide(triage, m, match, tracker, threshold=0.8, follow_up_days=7, now=NOW)
    assert (d.decision == "applied") == creates, (match.sender_class, d.reason)
    if creates:
        assert d.ops[0].company_domain is None


def test_auto_created_app_waits_for_confirmation_before_drafting(tracker):
    d, *_ = run_decide(tracker, "application_received", sender="jo@globex.com",
                       company="Globex", role="DS", action_needed="reply_general")  # fmt: skip
    assert d.decision == "applied" and d.action_state == "waiting_confirmation"
