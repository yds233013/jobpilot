"""Regressions from the lead's live Telegram run (2026-11-05): no feedback on a slow search,
hidden LinkedIn-only leads, the pending footer on every reply, the fit check reading pay /
location / headers as must-haves (and its robotic summary), resume PDFs sent in the chat,
and robotics FDE roles padded in as "closest" GTM roles. Scripted models, fake Telegram,
temp homes: no network, $0."""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

from telegram_fakes import OWNER, FakeAssistant, FakeTelegram, make_api

from jobpilot.assistant import progress
from jobpilot.assistant.api import OutMessage
from jobpilot.recruiting import brief, filters, find_web, fit, structured
from jobpilot.recruiting.ats import Role
from jobpilot.recruiting.evals.world import NOW, PROFILE

# -- 1. a slow tool gets one short progress note -------------------------------------------


def test_progress_note_is_once_per_turn_and_silent_without_a_channel():
    assert progress.note("Searching job boards, about a minute…") is False  # no channel
    said = []
    with progress.turn(said.append):
        assert progress.note("Searching job boards, about a minute…") is True
        assert progress.note("Looking for people to contact, about a minute…") is False
    with progress.turn(said.append):  # a new turn may say it again
        progress.note("Searching the web on that, about a minute…")
    assert said == ["Searching job boards, about a minute…",
                    "Searching the web on that, about a minute…"]
    assert progress.note("x") is False  # the turn is over

    def boom(_text):
        raise RuntimeError("telegram down")

    with progress.turn(boom):  # a failed note never breaks the turn
        assert progress.note("Searching job boards, about a minute…") is True


def _pairing(cfg):
    from jobpilot.assistant.channels import telegram_setup as setup

    return setup.PairingStore(cfg)


def test_the_channel_posts_the_note_before_the_answer_and_keeps_typing():
    from phase2_helpers import make_cfg

    from jobpilot.assistant.channels.telegram import TelegramChannel

    def slow(text):
        progress.note("Searching job boards, about a minute…")
        progress.note("Searching job boards, about a minute…")  # spam is dropped
        return [OutMessage("Here are 3 GTM roles.")]

    fake = FakeTelegram()
    ch = TelegramChannel(make_api(fake), FakeAssistant(reply=slow),
                         _pairing(make_cfg(telegram_owner_chat_id=OWNER)),
                         typing_interval=0.01)  # fmt: skip
    fake.text("find me GTM engineering roles posted in the last week")
    ch.poll_once(timeout=0)
    texts = [p["text"] for p in fake.sent(OWNER)]
    assert texts == ["Searching job boards, about a minute…", "Here are 3 GTM roles."]
    assert "sendChatAction" in fake.methods()


def test_recruiting_slow_tools_are_named_and_the_turn_posts_one_note(jobpilot_home, tmp_path):
    from assistant_helpers import text_response
    from phase2_helpers import tool_response
    from test_recruit_onboard import Chat, _home

    from jobpilot.recruiting.assistant import RecruitingAssistant

    note = RecruitingAssistant.slow_tool_note
    assert note(None, "find_roles", {"discover": True}) == "Searching job boards, about a minute…"
    assert note(None, "find_roles", {"refresh": True})
    assert note(None, "find_roles", {"role_family": "GTM engineering"}) is None  # local, fast
    assert note(None, "find_people", {"role": "R1"}) and note(None, "web_research", {})
    assert note(None, "assess_fit", {"role": "R1"}) is None
    _home(jobpilot_home)
    c = Chat(tmp_path, tool_response(("find_people", {"role": "R1"}),
                                     ("web_research", {"question": "x"})),
             text_response("Nobody yet."))  # fmt: skip
    said = []
    try:
        with progress.turn(said.append):
            c.say("who should I talk to at Acme?")
    finally:
        c.close()
    assert said == ["Looking for people to contact, about a minute…"]  # one, not two


# -- 2. LinkedIn-only leads are shown, labelled unverified ----------------------------------


def test_unverified_leads_section_has_title_company_link_and_no_claims():
    out = {"linkedin_only": [
        {"title": "GTM Engineer", "company": "Nimbusly", "location": "NYC",
         "linkedin_url": "https://www.linkedin.com/jobs/view/gtm-engineer-at-nimbusly-123",
         "status": "LinkedIn only", "posted": "unknown"},
        {"title": "Growth Engineer", "company": "Evil", "linkedin_url":
         "https://evil.example/jobs/view/1", "posted": "unknown"},
    ]}  # fmt: skip
    text = find_web.unverified_text(out)
    assert text.startswith("Unverified leads (LinkedIn only)")
    assert ("• GTM Engineer, Nimbusly (unverified): "
            "https://www.linkedin.com/jobs/view/gtm-engineer-at-nimbusly-123") in text
    assert "evil.example" not in text  # only linkedin.com job links, as the lead had them
    low = text.lower()
    assert "new grad friendly" not in low and "posted on" not in low and "nyc" not in low
    assert find_web.unverified_text({}) == "" and find_web.unverified_text(
        {"linkedin_only": [out["linkedin_only"][1]]}) == ""  # fmt: skip


def test_find_roles_shows_the_linkedin_only_leads_and_never_fetches_linkedin():
    from jobpilot.recruiting.evals import scenarios_web as sw
    from jobpilot.recruiting.evals import web_world as ww
    from jobpilot.recruiting.evals.scenarios_agent import Harness
    from jobpilot.recruiting.evals.world import FakeSearch

    h = Harness(boards=sw._Combo())
    try:
        h.world.search = FakeSearch(ww.DISCOVER_HITS)
        h.world.web_reader = ww.reader()
        tctx = SimpleNamespace(now=NOW, extra_out=[], current_text="")
        out = json.loads(h.asst._tool_find_roles(tctx, {
            "refresh": True, "keywords": None, "role_family": "GTM engineering",
            "posted_within_days": 7, "new_grad_only": True, "early_stage_only": True,
            "discover": True, "query": "GTM engineer"}))  # fmt: skip
        assert [x["company"] for x in out["linkedin_only"]] == ["Nimbusly"]
        shown = [m.text for m in tctx.extra_out if m.text.startswith("Unverified leads")]
        assert len(shown) == 1 and "Nimbusly (unverified): https://" in shown[0]
        assert "don't say you left them out" in out["dates_note"]
        assert sw._linkedin_calls(h.world.boards.calls, h.world.web_reader) == 0
    finally:
        h.close()


# -- 3. the pending footer only when something changed --------------------------------------


def test_pending_footer_shows_on_change_on_ask_and_every_few_hours(tmp_path):
    from assistant_helpers import World, propose_reply, text_response

    w = World(tmp_path, propose_reply(), text_response("Ready."), text_response("Sure."),
              text_response("Here's where things stand."), text_response("Morning!"),
              text_response("Noted."))  # fmt: skip
    line = "⏳ #1 email waiting for your Send"
    assert line in w.text(w.say("reply to Priya that I'm in"))  # new: shown
    assert line not in w.text(w.say("thanks, what else is on today"))  # unchanged: quiet
    assert line in w.text(w.say("what's pending?"))  # asked: shown
    w.clock.advance(hours=4)
    assert line in w.text(w.say("hi again"))  # hours later: one reminder
    assert line not in w.text(w.say("cool"))
    assert w.sent() == [] and w.action(1).status == "pending"


def test_a_dropped_sent_claim_always_gets_the_true_status(tmp_path):
    from assistant_helpers import World, propose_reply, text_response

    w = World(tmp_path, propose_reply(), text_response("Ready."),
              text_response("Done! I've sent the email to Priya."))  # fmt: skip
    w.say("reply to Priya that I'm in")
    reply = w.text(w.say("great"))
    assert "sent the email" not in reply and "⏳ #1 email waiting for your Send" in reply


# -- 4. the fit check: no headers / pay / location as must-haves; a human summary ------------

CLERA = """About Clera
We build robots for warehouses.
Requirements
2-8 years deploying robots in warehouses
Strong Python and ROS experience
Comfortable working directly with warehouse operators
Experience managing $1M+ budgets with customers
Korean language proficiency is also helpful
COMPENSATION & BENEFITS
$150,000 - $210,000 base salary plus equity
Medical, dental, and vision
LOCATION
Hybrid: San Francisco office 3 days a week
"""


def _clera():
    return Role(key="ashby:clera:1", ats="ashby", board="clera", company="Clera",
                title="Forward Deployed Engineer", url="https://jobs.example/clera/1",
                description=CLERA)  # fmt: skip


def test_requirements_skip_headers_pay_and_location_and_helpful_is_nice():
    reqs, every, _ = fit.requirement_lines(_clera())
    musts = [x for k, x in reqs if k == "must"]
    nices = [x for k, x in reqs if k == "nice"]
    assert musts == ["2-8 years deploying robots in warehouses", "Strong Python and ROS experience",
                     "Comfortable working directly with warehouse operators",
                     "Experience managing $1M+ budgets with customers"]  # a $ need isn't pay
    assert nices == ["Korean language proficiency is also helpful"]
    for small in ("COMPENSATION", "LOCATION", "$150,000", "Hybrid", "Medical"):
        assert not any(small in x for x in every), small
    # the same split for the company brief: pay and benefits are not requirements there
    secs, _ = brief.posting_sections(CLERA)
    assert not any("$150,000" in x for x in secs.get("must", []) + secs.get("nice", []))
    assert "Benefits:" not in brief.posting_sections("Benefits:\nUnlimited PTO")[0].get("must", [])


def test_fit_summary_is_human_and_quotes_stay_word_for_word():
    class LLM:
        def complete(self, role, **kw):
            return SimpleNamespace(text=json.dumps({"requirements": [
                {"n": 1, "requirement_quote": "2-8 years deploying robots in warehouses",
                 "kind": "must", "verdict": "missing", "evidence_quote": ""},
            ], "emphasize": []}), stop_reason="end_turn", cost_usd=0.0)  # fmt: skip

    a = fit.assess(_clera(), "R2", PROFILE, structured.StructuredProfile(), llm=LLM(), now=NOW)
    text = fit.render(a)
    head = text.splitlines()[1]
    assert head.startswith("*Long shot*: it wants “2-8 years deploying robots in warehouses”")
    assert "I can't judge 3 other requirements because your profile is thin: send me your " \
           "resume PDF here" in head  # fmt: skip
    assert "meets 0 of" not in text and "unknown 3" not in text
    for line in ("COMPENSATION", "LOCATION", "$150,000", "Hybrid"):
        assert line not in text
    assert "[unknown] “Korean language proficiency is also helpful”" in text.split(
        "Nice-to-haves:")[1]  # fmt: skip
    assert "word for word" in text  # the quote guarantee is still stated
    model = json.loads(fit.for_model(a))
    assert model["overall"] == "long shot" and "resume PDF" in " ".join(model["why"])


# -- 5. a resume PDF sent in the chat -> the proposal, saved only on the tap ----------------


def test_channel_takes_a_resume_pdf_up_to_5_mb_in_memory():
    from phase2_helpers import make_cfg
    from test_linkedin_connections import _DocAssistant

    from jobpilot.assistant.channels.telegram import TelegramChannel

    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    fake, a = FakeTelegram(), _DocAssistant()
    ch = TelegramChannel(make_api(fake), a, _pairing(cfg), typing_interval=0.01)
    fake.document(b"%PDF-1.4 resume", file_name="Casey Resume.pdf")
    ch.poll_once(timeout=0)
    assert a.docs == [(OWNER, "Casey Resume.pdf", b"%PDF-1.4 resume")]
    fake2, a2 = FakeTelegram(), _DocAssistant()
    ch2 = TelegramChannel(make_api(fake2), a2, _pairing(cfg), typing_interval=0.01)
    fake2.document(b"x", file_name="resume.pdf", file_size=6_000_000)
    fake2.document(b"x", file_name="resume.pdf", forwarded=True)
    fake2.document(b"x", file_name="notes.docx")
    ch2.poll_once(timeout=0)
    assert a2.docs == [] and "download" not in fake2.methods()
    said = [p["text"] for p in fake2.sent(OWNER)]
    assert "over 5 MB" in said[0] and "resume as a PDF" in said[-1]


def test_resume_pdf_in_chat_is_proposed_and_saved_only_on_the_tap(jobpilot_home, tmp_path):
    from test_recruit_advisor import RESUME_LINES, _pdf
    from test_recruit_onboard import Chat, _home

    home = _home(jobpilot_home)
    c = Chat(tmp_path)  # no model call at all
    try:
        before = sorted(p.relative_to(home) for p in home.rglob("*"))
        out = c.a.handle_document(c.owner, "resume.pdf", _pdf(RESUME_LINES))
        assert out[0].text.startswith("Got your resume.") and "nothing is saved" in out[0].text
        prop = next(m for m in out if m.buttons)
        assert prop.text.startswith("Save this to your profile? From your resume (resume.pdf)")
        assert "“Software Engineer Intern” — “Initrode”" in prop.text
        assert not structured.path(home).exists()
        assert sorted(p.relative_to(home) for p in home.rglob("*")) == before  # no file written
        assert c.a.handle_document("999", "resume.pdf", _pdf(RESUME_LINES))[0].text.startswith(
            "Sorry")  # fmt: skip
        done = c.press(c.button(out, "Save"))
        assert done[0].text.startswith("Saved to your profile (recruiting_profile.json)")
        assert structured.load(home).experiences[0].org == "Initrode"
        assert c.script.requests == []
        bad = c.a.handle_document(c.owner, "resume.pdf", b"not a pdf")[0].text
        assert bad.startswith("I couldn't import that resume")
    finally:
        c.close()


def test_the_bot_asks_for_a_resume_pdf_in_the_chat_not_a_path():
    from jobpilot.recruiting import assistant as ra

    for text in (ra.IMPORT_SYSTEM, ra.ONBOARD_SYSTEM):
        assert "send their resume PDF here" in text
    assert '"send me your resume PDF here"' in ra.IMPORT_SYSTEM


# -- 6. closest matches: GTM-adjacent, said why; domain-specific roles aren't padding ---------


def _r(title, desc="", key=None):
    return Role(key=key or f"ashby:x:{title}", ats="ashby", board="x", company="X",
                title=title, description=desc)  # fmt: skip


def test_gtm_search_ranks_real_gtm_first_explains_close_ones_and_drops_robotics():
    f = filters.Filters(role_family="GTM engineering")
    gtm = filters.prefilter(_r("GTM Engineer"), f, NOW)
    se = filters.prefilter(_r("Solutions Engineer", "Work with our sales team on pipeline and "
                              "HubSpot integrations for customers."), f, NOW)  # fmt: skip
    robo = filters.prefilter(_r("Forward Deployed Engineer", CLERA), f, NOW)
    assert gtm.kept and not gtm.close
    assert se.kept and se.close and any(r.startswith("close to GTM engineering, not a GTM title")
                                        and "sales" in r for r in se.reasons)  # fmt: skip
    assert not robo.kept and robo.dropped_for.startswith("domain-specific")
    assert any("robot" in r for r in robo.reasons)
    assert sorted([se, gtm], key=lambda v: v.sort_key())[0] is gtm
    # the family itself is unchanged (FDE is still GTM-ish when it is about customers)
    assert filters.family_check(_r("Forward Deployed Engineer"), "GTM engineering")[0]
    assert filters.prefilter(_r("Forward Deployed Engineer"), f, NOW).kept


def test_closest_note_says_so_and_offers_to_widen():
    f = filters.Filters(role_family="GTM engineering")
    se = filters.prefilter(_r("Solutions Engineer"), f, NOW)
    out = {}
    filters.closest_note(out, [se], f)
    assert "None of these is a GTM engineer title" in out["closest_only"]
    assert "LinkedIn job search links" in out["closest_only"]
    out = {}
    filters.closest_note(out, [], f)
    assert "Nothing GTM-ish" in out["nothing_close"] and "don't pad" in out["nothing_close"]
    out = {}
    filters.closest_note(out, [filters.prefilter(_r("GTM Engineer"), f, NOW)], f)
    filters.closest_note(out, [], filters.Filters(role_family="design"))
    assert out == {}


def test_footer_every_hours_is_a_few_hours():
    from jobpilot.assistant import api

    assert timedelta(hours=1) < timedelta(hours=api.FOOTER_EVERY_HOURS) <= timedelta(hours=6)
