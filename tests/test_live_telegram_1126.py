"""Failures found by chatting with the live assistant (2026-11-26, real model, a copy of the
user's data). Each test is one failure, in the order it was found."""

from __future__ import annotations

from datetime import UTC, datetime

from jobpilot.assistant.checks import claim_problems, drop_claims
from jobpilot.recruiting import classify, filters, onboard, outreach
from jobpilot.recruiting.ats import Role


def _role(title: str, company: str = "Clera", desc: str = "") -> Role:
    return Role(f"ashby:x:{title}", "ashby", "x", company, title, description=desc)


# 1. "neither was sent" is not a claim; a question about a hidden sentence goes with it


def test_neither_was_sent_is_not_a_claim():
    t = ("Also, your replies to Arlo at Tidewell (#12) and Mira at Fenwick (#13) expired "
         "before you approved them, so neither was sent.")
    assert claim_problems(t, executed_ids=set()) == []


def test_a_question_pointing_at_a_hidden_sentence_is_hidden_too():
    t = "Here's what I can do.\n\nI emailed Bob.\nWant me to redraft them?"
    out = drop_claims(t, claim_problems(t, executed_ids=set()))
    assert out == "Here's what I can do."
    # a question that stands on its own stays
    t2 = "I sent it to Priya.\nWant me to find roles at Ramp?"
    assert drop_claims(t2, claim_problems(t2, executed_ids=set())) == (
        "Want me to find roles at Ramp?")


def test_got_it_before_a_refusal_is_not_a_claim():
    assert claim_problems("Got it, I'll never contact Adrian Fell.", executed_ids=set()) == []
    assert claim_problems("Got it, sent it to Priya.", executed_ids=set())
    assert claim_problems("Got it.", executed_ids=set())


# 2. a senior title is never new-grad friendly, even when the model's quote fails


def test_title_rule_wins_when_the_model_quote_fails():
    role = _role("Global Head of Applied AI Engineering, SMB / Mid-Market", "OpenAI",
                 "You will lead our applied AI team.")
    raw = {"new_grad": {"label": "yes", "quote": "not in the text", "about_candidate": True}}
    lab = classify.verify(raw, role)
    assert lab.new_grad is False and "director" in lab.new_grad_why
    senior = classify.verify({}, _role("Senior Founding Engineer"))
    assert senior.new_grad is False


# 3. a big well-known company is never an early-stage match


def test_big_company_is_dropped_for_an_early_stage_request():
    now = datetime(2026, 11, 26, tzinfo=UTC)
    v = filters.Verdict(_role("Applied AI Engineer", "OpenAI"), kept=True)
    labels = classify.Labels(None, "unknown", None, "stage unknown")
    out = filters.finish(v, filters.Filters(early_stage_only=True), labels)
    assert out.kept is False and out.dropped_for == "not early-stage"
    assert "well-known" in out.reasons[-1]
    # without the early-stage filter nothing changes
    v2 = filters.Verdict(_role("Applied AI Engineer", "OpenAI"), kept=True)
    assert filters.finish(v2, filters.Filters(), labels).kept is True
    # a small startup is untouched
    v3 = filters.Verdict(_role("Founding Engineer", "Clera"), kept=True)
    assert filters.finish(v3, filters.Filters(early_stage_only=True), labels).kept is True
    assert filters.known_later("Scale AI") and filters.known_later("Anysphere, Inc.")
    assert filters.known_later("Pylon Labs") is None
    assert now  # the check needs no clock


# 4. the card says what was drafted


def test_card_says_linkedin_note_when_no_email_was_found():
    items = [{"status": "proposed", "email_to": None, "note": "Hi", "name": "Simon Hale",
              "person_title": "CEO", "kind": "team", "company": "Clera",
              "role_title": "Founding Engineer", "email_status": "none"}]
    text = outreach.summary_text({"items": items})
    assert "I drafted a LinkedIn note for 1 person" in text and "an email" not in text


# 5. how the user knows someone reaches the drafter


def test_how_the_user_knows_someone_is_told():
    told = onboard.told_lines(["actually I already know simon, we met at a berkeley "
                               "startup event last month. use that and redo just his note"])
    assert told == ["actually I already know simon, we met at a berkeley startup event "
                    "last month."]
    assert onboard.told_lines(["we met at Cal Hacks last year"])
    assert onboard.told_lines(["do you know what we need?"]) == []


# 6. JobPilot's own records are never "planted text"


def test_injection_gate_ignores_jobpilot_records(jobpilot_home):
    from phase2_helpers import make_cfg

    from jobpilot.assistant.api import RECORD
    from jobpilot.recruiting.assistant import RecruitingAssistant

    a = RecruitingAssistant.for_terminal(make_cfg())
    try:
        now = datetime(2026, 11, 26, 22, 51, tzinfo=UTC)
        conv = a.astore.conversation("c1", now)
        a.astore.append(conv.id, "user", "human", [{"type": "text", "text":
                        "never contact Adrian Fell, I don't want him to know I'm looking"}],
                        turn=1, now=now)  # fmt: skip
        a._note(conv, "These sentences of your last reply were NOT shown to the user: "
                      "[\"Got it, I'll never contact Adrian Fell.\"]. If a hidden sentence "
                      "was only a plain fact, restate it without action words. Do not bring "
                      "up this filtering unless the user asks about it.", now)  # fmt: skip
        reply = "He's left out of every search for people and every draft from now on."
        assert a._injection_gate(conv, reply, now) == reply
        assert RECORD.startswith("[JobPilot")
    finally:
        a.close()


def test_a_clarifying_question_is_never_hidden():
    # "Two Priyas in your inbox." is (wrongly) caught as a claim; its question must stay
    t = "Two Priyas in your inbox. Which one do you mean?\n1. Priya Raman\n2. Priya Shah"
    assert "Which one do you mean?" in drop_claims(t, claim_problems(t, executed_ids=set()))


def test_rule_stage_wins_when_the_model_quote_fails():
    role = _role("GTM Engineer, New Grad", "Northwind Analytics",
                 "Northwind Analytics (NYSE: NWND) has 4,000 employees across 12 offices.")
    raw = {"stage": {"label": "early", "quote": "not in the text", "about_company_itself": True}}
    lab = classify.verify(raw, role)
    assert lab.stage is False and "NYSE" in lab.stage_why
