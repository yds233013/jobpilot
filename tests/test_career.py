"""REL ``career``: prep pack timing, linking, how-did-it-go, Gmail-draft-only thank-yous,
the weekly text and the offer helper. Fakes only, $0 (no model is ever called: the
world's reader raises on any request that isn't schedule_meeting's)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from jobpilot.relationships import career
from jobpilot.relationships.career_scenarios import BACKGROUND, OFFER, acme, iv
from jobpilot.relationships.scenarios import DANA
from jobpilot.relationships.world import RelWorld

PT = ZoneInfo("America/Los_Angeles")
NY = ZoneInfo("America/New_York")
MON = datetime(2026, 11, 2, 10, 0, tzinfo=PT)


@pytest.fixture
def w(tmp_path):
    world = RelWorld(tmp_path / "w", MON, kinds=("contacts", "career"))
    yield world
    world.close()


# -- timing ----------------------------------------------------------------------------------


def test_prep_at_is_6pm_local_the_evening_before():
    at = career.prep_at(datetime(2026, 11, 4, 10, 0, tzinfo=PT), PT)
    assert at == datetime(2026, 11, 3, 18, 0, tzinfo=PT)


def test_prep_at_across_fall_back():
    # Mon Nov 2 10:00 PST; DST ended Sun Nov 1 02:00: 6 PM PST Sunday = 02:00 UTC Monday
    at = career.prep_at(datetime(2026, 11, 2, 10, 0, tzinfo=PT), PT)
    assert at.astimezone(UTC) == datetime(2026, 11, 2, 2, 0, tzinfo=UTC)
    assert at.utcoffset() == timedelta(hours=-8)


def test_prep_at_across_spring_forward():
    # Mon Mar 9 2026 09:00 EDT; DST began Sun Mar 8: 6 PM EDT Sunday = 22:00 UTC
    at = career.prep_at(datetime(2026, 3, 9, 9, 0, tzinfo=NY), NY)
    assert at.astimezone(UTC) == datetime(2026, 3, 8, 22, 0, tzinfo=UTC)


def test_prep_at_uses_the_users_zone_not_the_events():
    start = datetime(2026, 11, 4, 1, 0, tzinfo=UTC)  # Tue 8 PM ET / 5 PM PT
    assert career.prep_at(start, NY) == datetime(2026, 11, 2, 18, 0, tzinfo=NY)
    assert career.prep_at(start, PT) == datetime(2026, 11, 2, 18, 0, tzinfo=PT)


def test_prep_waits_for_the_evening_then_sends_once(w):
    acme(w)
    e = iv(w, days=2)
    w.run()
    w.set_now(datetime(2026, 11, 3, 17, 59, tzinfo=PT))
    w.run()
    assert not [t for t in w.texts() if t.startswith("Prep:")]
    w.set_now(datetime(2026, 11, 3, 18, 0, tzinfo=PT))
    w.run()
    w.advance(hours=4)
    w.run()
    preps = [t for t in w.texts() if t.startswith("Prep:")]
    assert len(preps) == 1 and "tomorrow" in preps[0] and e.start > w.now


def test_booked_after_the_evening_gets_the_pack_right_away(w):
    acme(w)
    w.set_now(datetime(2026, 11, 3, 20, 0, tzinfo=PT))
    iv(w, days=1, hour=9)
    w.run()
    assert len([t for t in w.texts() if t.startswith("Prep:")]) == 1


# -- linking ----------------------------------------------------------------------------------


def test_no_prep_when_the_event_is_not_linked_to_an_application(w):
    acme(w)
    w.event(
        "Interview with Acme",
        w.local(1, 10),
        45,
        attendees=("talent@gmail.com",),
        my_response="accepted",
    )
    w.event("Coffee", w.local(1, 12), 30, attendees=("friend@initech.example",))
    w.run()
    w.set_now(w.local(0, 18, 30))
    w.run()
    assert not w.conn.execute(
        "SELECT 1 FROM rel_jobs WHERE kind = 'career' AND key NOT LIKE 'sweep:%'"
    ).fetchall()
    assert not [t for t in w.texts() if t.startswith("Prep:")]


def test_no_prep_for_a_rejected_application(w):
    app = acme(w)
    w.conn.execute("UPDATE applications SET status = 'rejected' WHERE id = ?", (app,))
    iv(w, days=1)
    w.set_now(w.local(0, 18, 30))
    w.run()
    assert not [t for t in w.texts() if t.startswith("Prep:")]


def test_link_event_ignores_declined_and_free_mail(w):
    acme(w)
    e1 = w.event("Acme", w.local(1, 10), 30, attendees=(DANA,), my_response="declined")
    e2 = w.event(
        "Acme", w.local(1, 11), 30, attendees=("dana.acme@gmail.com",), my_response="accepted"
    )
    e3 = w.event("x", w.local(1, 12), 30, attendees=("Dana@ACME.example",), my_response="accepted")
    assert career.link_event(w.conn, w.cfg, e1, w.mail) is None
    assert career.link_event(w.conn, w.cfg, e2, w.mail) is None
    assert career.link_event(w.conn, w.cfg, e3, w.mail)[0] == 1


# review item 2: an address on an invite proves nothing; acceptance + a verified sender do
def test_link_event_needs_acceptance_and_a_verified_sender(w):
    acme(w)
    friend = w.event(
        "Coffee with Pat",
        w.local(1, 15),
        30,
        attendees=("pat.friend@acme.example",),
        my_response="accepted",
    )
    unaccepted = w.event("Acme final", w.local(1, 9), 45, attendees=(DANA,))
    pending = w.event(
        "Acme final", w.local(1, 11), 45, attendees=(DANA,), my_response="needsAction"
    )
    ok = w.event("Acme final", w.local(1, 13), 45, attendees=(DANA,), my_response="accepted")
    assert career.link_event(w.conn, w.cfg, friend, w.mail) is None
    assert career.link_event(w.conn, w.cfg, unaccepted, w.mail) is None
    assert career.link_event(w.conn, w.cfg, pending, w.mail) is None
    assert career.link_event(w.conn, w.cfg, ok, w.mail)[0] == 1
    assert career.link_event(w.conn, w.cfg, ok, None) is None  # no Gmail: can't verify


def test_unverified_sender_does_not_link(w):
    app = acme(w, thread=False)
    m = w.message(frm=DANA, name="Dana", body="See you Wednesday", thread="t1", auth="none")
    w.triage(m, "interview_scheduled", app_id=app, auth="none")
    e = w.event("Acme", w.local(1, 10), 30, attendees=(DANA,), my_response="accepted")
    assert career.link_event(w.conn, w.cfg, e, w.mail) is None


def test_prep_pack_cites_and_matches_background(w):
    acme(w)
    iv(w, days=1)
    w.set_now(w.local(0, 18))
    w.run()
    (p,) = [t for t in w.texts() if t.startswith("Prep:")]
    assert "“Acme builds payroll APIs for small businesses." in p and "(the posting)" in p
    assert "your “ran PostgreSQL in production for a payments startup”" in p
    assert "Kubernetes on-call experience” ← nothing in your background lines" in p
    assert p.count("?") >= 3  # questions
    assert len(p) < 1500


@pytest.mark.parametrize(
    "title,kind",
    [
        ("Machine Learning Engineer", "ML"),
        ("Senior Backend Engineer", "backend"),
        ("Site Reliability Engineer", "infrastructure"),
        ("iOS Engineer", "mobile"),
        ("Product Manager, Growth", "product"),
        ("Data Engineer", "data"),
        ("Account Executive", "general"),
    ],
)
def test_role_type(title, kind):
    assert career.role_type(title) == kind


# -- after the interview ------------------------------------------------------------------------


def _ask(w):
    acme(w)
    e = iv(w, days=1)
    w.run()
    w.set_now(e.end + timedelta(minutes=95))
    w.run()
    return e


def _btn(w, verb):
    return next(d for _, d in w.buttons() if f":{verb}:" in d)


def test_how_did_it_go_is_asked_once(w):
    e = _ask(w)
    for h in (1, 5, 30):
        w.set_now(e.end + timedelta(hours=h))
        w.run()
    assert len([t for t in w.texts() if t.startswith("How did the")]) == 1
    assert w.tap(_btn(w, "g"))[0].text.startswith("Great to hear")
    assert "Already noted (great)" in w.tap(_btn(w, "r"))[0].text


def test_how_did_it_go_not_asked_when_too_late(w):
    acme(w)
    e = iv(w, days=1)
    w.run()
    w.set_now(e.end + timedelta(hours=21))
    w.run()
    assert not [t for t in w.texts() if t.startswith("How did the")]


def test_thank_you_never_sends(w):
    _ask(w)
    w.tap(_btn(w, "g"))
    sent_before = len(w.sent())
    w.tap(_btn(w, "d"))
    w.tap(_btn(w, "d"))
    w.advance(days=10)
    w.run()
    assert len(w.sent()) == sent_before == 0
    assert not w.asst.astore.actions()  # no Send/Cancel action was ever made
    (d,) = w.mail.drafts.values()
    assert d.to == [DANA] and d.thread_id == "t-acme" and d.subject.startswith("Re:")
    row = w.conn.execute("SELECT kind FROM drafts WHERE gmail_draft_id = ?", (d.id,)).fetchone()
    assert row[0] == "career_thanks"


def test_skip_answer_offers_no_thank_you(w):
    _ask(w)
    w.tap(_btn(w, "s"))
    assert not [d for _, d in w.buttons() if ":d:" in d]


def test_dnc_contact_gets_no_draft(w):
    from jobpilot.relationships.scenarios import refresh

    acme(w)
    w.message(
        frm=DANA,
        name="Dana Reyes",
        body="Please stop emailing me.",
        thread="t-acme",
        at=w.now - timedelta(hours=1),
    )
    refresh(w)
    e = iv(w, days=1)
    w.run()
    w.set_now(e.end + timedelta(minutes=95))
    w.run()
    w.tap(_btn(w, "o"))
    assert not [d for _, d in w.buttons() if ":d:" in d]
    w.advance(days=10)
    w.run()
    assert not w.mail.drafts and not [t for t in w.texts() if t.startswith("No news")]


def test_dnc_set_after_the_offer_blocks_the_draft_tap(w):
    _ask(w)
    w.tap(_btn(w, "g"))
    w.conn.execute("UPDATE rel_contacts SET do_not_contact = 1 WHERE email = ?", (DANA,))
    out = w.tap(_btn(w, "d"))
    assert "asked not to be contacted" in out[0].text and not w.mail.drafts


def test_non_owner_and_bad_nonce(w):
    _ask(w)
    good = _btn(w, "g")
    assert "owner" in career.handle_button(w.asst, "999", good)[0].text
    bad = good.rsplit(":", 1)[0] + ":ZZZZZZZZZZZZ"
    assert "doesn't do anything" in w.tap(bad)[0].text


def test_button_data_fits_telegram():
    assert career.is_button("cr:123456789:g:" + "a" * 12)
    assert len("cr:123456789:g:" + "a" * 12) <= 64
    assert not career.is_button("act:approve:1:abcd")
    assert not career.is_button("cr:1:z:aaaaaaaaaaaa")


def test_telegram_routes_career_buttons(w):
    from jobpilot.assistant.channels.telegram import TelegramChannel

    class Api:
        def __init__(self):
            self.sent = []

        def answer_callback(self, *a, **k):
            pass

        def chat_action(self, *a, **k):
            pass

        def send_message(self, chat_id, text, **k):
            self.sent.append(text)
            return {"message_id": len(self.sent)}

    class Pairing:
        def owner(self):
            return w.asst._owner

    _ask(w)
    api = Api()
    ch = TelegramChannel(api, w.asst, Pairing())
    _route_check(w, ch, api)


# review item 1: production hands the channel OwnerBoundAssistant, not the Assistant
def test_buttons_work_through_the_real_service_wrapper(w):
    from jobpilot.assistant.channels.telegram import TelegramChannel
    from jobpilot.assistant.service import OwnerBoundAssistant

    class Api:
        def __init__(self):
            self.sent = []

        def answer_callback(self, *a, **k):
            pass

        def chat_action(self, *a, **k):
            pass

    class Pairing:
        def owner(self):
            return w.asst._owner

    _ask(w)
    oba = OwnerBoundAssistant(w.asst.cfg, lambda cfg: w.asst, lambda: w.asst._owner)
    out = career.handle_button(oba, w.asst._owner, _btn(w, "g"))
    assert out[0].text.startswith("Great to hear")
    assert any("Make Gmail draft" in b.label for m in out for b in m.buttons)
    api = Api()
    ch = TelegramChannel(api, oba, Pairing())
    _route_check(w, ch, api, verb="d", want="Saved to your Gmail drafts")
    assert len(w.mail.drafts) == 1


def test_week_command_through_the_wrapper(w):
    from jobpilot.assistant.service import OwnerBoundAssistant
    from jobpilot.relationships.commands import rel_reply

    oba = OwnerBoundAssistant(w.asst.cfg, lambda cfg: w.asst, lambda: w.asst._owner)
    assert rel_reply(oba, "/week")[0].text == "Nothing active in your tracker yet."
    assert rel_reply(oba, "/status")[0].text.startswith("What's happening")


def _route_check(w, ch, api, verb="g", want="Great to hear"):
    ch.deliver = lambda chat_id, msgs: api.sent.extend(m.text for m in msgs)  # type: ignore
    owner = w.asst._owner
    data = _btn(w, verb) if verb != "d" else _draft_btn(w)
    ch._handle_callback(
        {
            "id": "1",
            "data": data,
            "message": {"chat": {"id": owner, "type": "private"}},
            "from": {"id": owner},
        }
    )
    assert any(want in t for t in api.sent), api.sent


def _draft_btn(w):
    job = w.conn.execute(
        "SELECT id, state FROM rel_jobs WHERE kind = 'career' AND key LIKE 'career:iv:%'"
    ).fetchone()
    import json as _json

    return f"cr:{job[0]}:d:{_json.loads(job[1])['nonce']}"


# -- weekly -------------------------------------------------------------------------------------


def test_weekly_none_without_active_applications(w):
    assert career.weekly(w.conn, w.cfg, w.now)[0] is None


def test_weekly_fingerprint_ignores_day_counts(w):
    g = w.application("Globex", "Data Engineer", status="applied", domain="globex.example")
    old = (w.now - timedelta(days=12)).isoformat()
    w.conn.execute(
        "UPDATE applications SET applied_at = ?, created_at = ? WHERE id = ?", (old, old, g)
    )
    t1, fp1 = career.weekly(w.conn, w.cfg, w.now)
    t2, fp2 = career.weekly(w.conn, w.cfg, w.now + timedelta(days=7))
    assert fp1 == fp2 and "12d" in t1 and "19d" in t2
    assert len(t1.splitlines()) <= 8


def test_weekly_skipped_when_nothing_changed(w):
    g = w.application("Globex", "Data Engineer", status="applied", domain="globex.example")
    old = (w.now - timedelta(days=12)).isoformat()
    w.conn.execute(
        "UPDATE applications SET applied_at = ?, created_at = ? WHERE id = ?", (old, old, g)
    )
    w.run()
    for week in range(3):
        w.set_now(datetime(2026, 11, 8, 18, 1, tzinfo=PT) + timedelta(days=7 * week))
        w.run()
    assert len([t for t in w.texts() if t.startswith("This week:")]) == 1


def test_week_command(w):
    from jobpilot.relationships.commands import is_rel_command, rel_reply

    assert is_rel_command("/week")
    assert rel_reply(w.asst, "/week")[0].text == "Nothing active in your tracker yet."


# -- offers -------------------------------------------------------------------------------------


def test_offer_terms_only_quote_the_email():
    quoted, missing, dropped = career.offer_terms(OFFER)
    body = " ".join(OFFER.split())
    assert quoted and all(s in body for _, s in quoted)
    assert dropped == 1 and not any("250,000" in s for _, s in quoted)
    assert missing == ["equity", "bonus"]
    terms = dict(quoted)
    assert "$185,000" in terms["base salary"] and "January 4, 2027" in terms["start date"]


def test_offer_terms_nothing_specific():
    quoted, missing, _ = career.offer_terms(
        "Hi Casey,\n\nWe'd love to have you join us! Details to follow.\n\nBest,\nJo"
    )
    assert quoted == [] and missing == list(career.ESSENTIAL)


def test_offer_reply_never_has_numbers():
    body = career.offer_reply_body(
        "Jordan",
        "Backend Engineer",
        "Acme",
        "Casey",
        ["equity", "bonus", "response deadline"],
        False,
    )
    assert not re.search(r"[\d$]", body)
    assert "equity and bonus" in body and "decision by" in body
    assert "counter" not in body.lower() and "accept" not in body.lower()


def test_offer_helper_end_to_end(w):
    w.profile(BACKGROUND)
    app = w.application("Acme", "Backend Engineer", status="interviewing", domain="acme.example")
    w.application("Globex", "Data Engineer", status="offer", domain="globex.example")
    m = w.message(
        frm="jordan.wu@acme.example",
        name="Jordan Wu",
        subject="Offer",
        body=OFFER,
        thread="t-offer",
    )
    w.triage(m, "offer", app_id=app, company="Acme", role="Backend Engineer")
    w.run()
    (t,) = [x for x in w.texts() if x.startswith("Offer from")]
    assert "offer Globex" in t and "Not in the email: equity, bonus." in t
    w.tap(_btn(w, "d"))
    (d,) = w.mail.drafts.values()
    assert d.to == ["jordan.wu@acme.example"] and not re.search(r"[\d$]", d.body)
    assert not w.sent()


def test_offer_respects_quiet_hours(w):
    from dataclasses import replace
    from datetime import time

    w.asst.cfg = replace(w.asst.cfg, quiet_hours=(time(9), time(12)))
    app = w.application("Acme", "Backend Engineer", status="interviewing", domain="acme.example")
    m = w.message(
        frm="jordan.wu@acme.example",
        name="Jordan Wu",
        subject="Offer",
        body=OFFER,
        thread="t-offer",
    )
    w.triage(m, "offer", app_id=app, company="Acme")
    w.run()
    assert not [x for x in w.texts() if x.startswith("Offer from")]
    w.set_now(w.local(0, 12, 1))
    w.run()
    assert len([x for x in w.texts() if x.startswith("Offer from")]) == 1


# -- wiring -------------------------------------------------------------------------------------


def test_career_is_a_known_kind(tmp_path):
    from jobpilot.relationships import engine, gate

    assert "career" in engine.REL_KINDS and "career" in gate.KINDS
    world = RelWorld(tmp_path / "k", MON, kinds=("career",))
    try:
        assert engine.enabled_kinds(world.cfg) == ("contacts", "career")
    finally:
        world.close()


def test_interview_job_keeps_its_brief_when_career_is_off(tmp_path):
    """Career off: the interview job's own 5 PM brief and Send/Cancel thank-you, as before
    (the rel_interview gate scenarios cover the whole flow)."""
    from jobpilot.relationships.scenarios import scenarios

    s = next(x for x in scenarios("interview") if x.id == "i01-happy-path")
    from jobpilot.relationships import gate

    assert gate.run_case(s, 0, tmp_path)["ok"]


# -- review regressions ------------------------------------------------------------------------


# item 3: the interviewer gets the thank-you; the recruiter gets "thanks for setting it up"
def test_thank_you_wording_by_who():
    rec = career.thank_you_body(
        "Dana", "Backend Engineer", "Acme", "Casey", "great", "today", "recruiter"
    )
    assert "Thanks for setting up my conversation with the team today" in rec
    assert "talk with me" not in rec
    iv_ = career.thank_you_body("Lee", "Backend Engineer", "Acme", "Casey", "great", "today")
    assert iv_.startswith("Hi Lee,") and "talk with me today" in iv_


def test_thank_you_goes_to_the_interviewer(w):
    from jobpilot.relationships.career_scenarios import LEE, _lee_wrote

    app = acme(w)
    _lee_wrote(w, app)
    e = iv(w, days=1, attendees=(DANA, LEE))
    w.run()
    w.set_now(e.end + timedelta(minutes=95))
    w.run()
    w.tap(_btn(w, "g"))
    w.tap(_btn(w, "d"))
    (d,) = w.mail.drafts.values()
    assert d.to == [LEE] and d.thread_id == "t-lee" and "talk with me" in d.body


def test_recruiter_only_gets_setup_wording_and_others_are_named(w):
    _ask(w)  # Dana (recruiter, emailed) + Sam (no thread)
    w.tap(_btn(w, "o"))
    t = next(x for x in w.texts() if x.startswith("Here's a thank-you"))
    assert "Thanks for setting up my conversation" in t and "talk with me" not in t
    assert "sam.park@acme.example also joined" in t


# item 4: the user already wrote after the interview
def test_no_thank_you_after_the_user_already_wrote(w):
    from jobpilot.relationships.world import ME

    acme(w)
    e = iv(w, days=1)
    w.run()
    w.set_now(e.end + timedelta(minutes=30))
    w.message(
        frm=ME,
        to=(DANA,),
        subject="Re: Your Acme interview",
        body="Hi Dana, thank you so much for today!",
        thread="t-acme",
    )
    w.set_now(e.end + timedelta(minutes=95))
    w.run()
    w.tap(_btn(w, "g"))
    assert not [d for _, d in w.buttons() if ":d:" in d]
    assert any("already written" in t for t in w.texts())


def test_a_reply_before_the_interview_does_not_count_as_thanks(w):
    from jobpilot.relationships.world import ME

    acme(w)
    w.message(
        frm=ME,
        to=(DANA,),
        subject="Re: Your Acme interview",
        body="See you then!",
        thread="t-acme",
        at=w.now - timedelta(minutes=5),
    )
    e = iv(w, days=1)
    w.run()
    w.set_now(e.end + timedelta(minutes=95))
    w.run()
    w.tap(_btn(w, "g"))
    assert [d for _, d in w.buttons() if ":d:" in d]


# item 5: each term needs its evidence; quoted history and signatures are not the offer
def _terms(body):
    q, missing, _ = career.offer_terms(body)
    return {t for label, _ in q for t in label.split(", ")}, q, missing


def test_offer_terms_need_evidence():
    found, q, missing = _terms(
        "We're excited to offer you the role. Health benefits begin on your first day. We can "
        "discuss options at your convenience. Please share a high level summary of your "
        "availability."
    )
    assert found == {"benefits"}
    assert {"start date", "equity", "base salary"} <= set(missing)


def test_offer_terms_skip_quoted_history():
    found, q, _ = _terms(
        "Thanks for the call.\n\nOn Mon, Nov 2, 2026 Casey <me@x.com> wrote:\n"
        "> I'm hoping for a base salary of $250,000 and a sign-on bonus of "
        "$50,000."
    )
    assert found == set() and not any("250,000" in s for _, s in q)


def test_offer_terms_do_not_split_at_inc():
    found, q, _ = _terms(
        "Acme Inc. is pleased to offer a base of $150,000.00 USD (or CAD "
        "205,000 if you relocate to Toronto). Equity: 10,000 RSUs."
    )
    assert {"base salary", "equity", "location"} <= found
    assert any(s.startswith("Acme Inc. is pleased") for _, s in q)


def test_offer_terms_skip_the_signature():
    found, q, missing = _terms(
        "Offer details are in the attached letter.\n\n--\nJordan Wu | People Team\nAcme "
        "raised $40M per year? No. Acme | 401(k) match, unlimited PTO | Remote-first"
    )
    assert found == set() and q == [] and missing == list(career.ESSENTIAL)


def test_offer_terms_real_values():
    found, _, missing = _terms(
        "Your title will be Senior Engineer (level 4). The annual bonus target is 10%. You'll "
        "receive 8,000 stock options vesting over four years. Please sign by Friday."
    )
    assert {"title / level", "bonus", "equity", "response deadline"} <= found
    assert "base salary" in missing


def test_offer_mentions_an_attachment(w):
    app = w.application("Acme", "Backend Engineer", status="interviewing", domain="acme.example")
    m = w.message(
        frm="jordan.wu@acme.example",
        name="Jordan Wu",
        subject="Offer",
        body="Hi Casey,\n\nYour offer letter is attached.\n\nBest,\nJordan",
        thread="t-offer",
    )
    w.triage(m, "offer", app_id=app, company="Acme")
    w.run()
    (t,) = [x for x in w.texts() if x.startswith("Offer from")]
    assert "mentions an attachment" in t and "Not in the email: base salary" in t


# item 6: the sender must be at the company's domain (or a known verified sender)
def test_offer_from_another_domain_is_not_trusted(w):
    app = w.application("Acme", "Backend Engineer", status="interviewing", domain="acme.example")
    m = w.message(
        frm="talent@fastoffers.example", name="T", subject="Offer", body=OFFER, thread="t-o"
    )
    w.triage(m, "offer", app_id=app, company="Acme")  # triage said "applied"
    w.run()
    assert not [x for x in w.texts() if x.startswith("Offer from")]


def test_offer_from_a_known_agency_recruiter_is_trusted(w):
    app = w.application("Acme", "Backend Engineer", status="interviewing", domain="acme.example")
    first = w.message(
        frm="sam@agency.example",
        name="Sam",
        subject="Acme",
        thread="t-a",
        body="Acme would like to interview you.\n\nSam Lee\nTechnical Recruiter, Agency",
        at=w.now - timedelta(days=5),
    )
    w.triage(first, "interview_invite", app_id=app, company="Acme")
    from jobpilot.relationships.scenarios import refresh

    refresh(w)
    m = w.message(frm="sam@agency.example", name="Sam", subject="Offer", body=OFFER, thread="t-o")
    w.triage(m, "offer", app_id=app, company="Acme")
    w.run()
    assert [x for x in w.texts() if x.startswith("Offer from")]


# item 7: legacy naive / date-only rows
def test_weekly_reads_naive_dates(w):
    a = w.application("Globex", "Data Engineer", status="applied", domain="globex.example")
    w.conn.execute(
        "UPDATE applications SET applied_at = '2026-10-01', created_at = "
        "'2026-10-01T09:00:00', next_action = 'ping', next_action_due = "
        "'2026-11-05' WHERE id = ?",
        (a,),
    )
    text, _ = career.weekly(w.conn, w.cfg, w.now)
    assert "Globex" in text and "Globex: ping" in text


# item 8: a cancelled career job hands the interview back; buttons take the engine lease
def test_cancelled_career_job_does_not_suppress_the_interview_job(w):
    from jobpilot.relationships.engine import cancel
    from jobpilot.relationships.interviews import _career_owns

    acme(w)
    e = iv(w, days=1)
    w.run()
    job = w.conn.execute(
        "SELECT id FROM rel_jobs WHERE key = ?", (f"career:iv:{e.id}",)
    ).fetchone()[0]

    class T:
        cfg, conn = w.cfg, w.conn
        state = {"booked": {"event_id": e.id}}

    assert _career_owns(T)
    cancel(w.conn, w.asst.astore, job, w.now, "test")
    assert not _career_owns(T)


def test_button_waits_for_the_engine_lease(w):
    from jobpilot.relationships.engine import claim, release

    _ask(w)
    data = _btn(w, "g")
    job = int(data.split(":")[1])
    assert claim(w.conn, job, "someone-else", w.now)
    out = w.tap(data)
    assert "tap again" in out[0].text
    st = w.conn.execute("SELECT state FROM rel_jobs WHERE id = ?", (job,)).fetchone()[0]
    assert '"answer"' not in st
    release(w.conn, job, "someone-else")
    assert w.tap(data)[0].text.startswith("Great to hear")


# item 9: email-derived addresses and URLs are literal in Telegram Markdown
def test_prep_escapes_addresses_and_urls(w):
    app = acme(w, posting=False)
    w.posting(
        "Acme",
        "Backend Engineer",
        "About us\nAcme builds things.",
        url="https://boards.example/acme_jobs/1*x",
    )
    w.conn.execute(
        "UPDATE applications SET job_url = ? WHERE id = ?",
        ("https://boards.example/acme_jobs/1*x", app),
    )
    iv(w, days=1, attendees=(DANA, "nobody_x*y@acme.example"))
    w.set_now(w.local(0, 18))
    w.run()
    (p,) = [t for t in w.texts() if t.startswith("Prep:")]
    assert "nobody\\_x\\*y@acme.example" in p
    assert "https://boards.example/acme\\_jobs/1\\*x" in p


# -- final review round (the reviewer's exact inputs) -------------------------------------------

J_CASES = {
    "table_pipes": "Hi Casey,\n\nHere is your offer:\n\nComponent | Amount\n"
    "Base salary | $185,000\n"
    "Equity | 10,000 RSUs over 4 years\nBonus | 15% target\n\nPlease reply by "
    "November 13.\n\nBest,\nJordan",
    "table_tabs": "Hi Casey,\n\nHere is your offer:\n\nBase salary\t$185,000\nEquity\t10,000 RSUs "
    "vesting over 4 years\nTarget bonus\t15%\n\nPlease reply by November 13.\n\n"
    "Best,\nJordan",
    "table_colon_lines": "Hi Casey,\n\nBase salary: $185,000\nEquity: 0.05% in stock options\n"
    "Bonus: 10% of base\nStart date: January 4, 2027\n\nBest,\nJordan",
    "bonus_pct_words": "We are pleased to offer a base salary of $185,000. You are eligible for an "
    "annual bonus of fifteen percent. Your bonus target is 12 percent of base.",
    "false_hits": "Health benefits start on Monday, your first day. We can discuss options on "
    "11/5. Please start the background check by Friday.",
    "thanks_line_first": "Hi Casey,\n\nThank you!\n\nWe're thrilled to offer a base salary of "
    "$185,000 per year and 5,000 RSUs.\n\nBest,\nJordan",
    "sig_after": "We're offering $185,000 base.\n\nJordan Wu\nPeople Team, Acme\nAcme raised $40M "
    "per year in ARR\n",
    "multi_ccy": "Your base salary will be CAD 205,000 (approx. $150,000 USD).",
}


def _rows(name):
    q, missing, _ = career.offer_terms(J_CASES[name])
    return {label: text for label, text in q}, missing


# item 1: table rows are one term each, never merged
@pytest.mark.parametrize("name,sep", [("table_pipes", " | "), ("table_tabs", " | ")])
def test_offer_table_rows(name, sep):
    rows, missing = _rows(name)
    assert rows["base salary"] == f"Base salary{sep}$185,000"
    assert rows["equity"].startswith(f"Equity{sep}10,000 RSUs")
    assert rows["bonus"].endswith("15% target") or rows["bonus"] == f"Target bonus{sep}15%"
    assert rows["response deadline"] == "Please reply by November 13."
    assert all(len(t) < 60 for t in rows.values())
    assert missing == ["start date", "benefits"]


def test_offer_label_lines():
    rows, missing = _rows("table_colon_lines")
    assert rows == {
        "base salary": "Base salary: $185,000",
        "equity": "Equity: 0.05% in stock options",
        "bonus": "Bonus: 10% of base",
        "start date": "Start date: January 4, 2027",
    }
    assert missing == ["response deadline", "benefits"]


# item 2: "Thank you!" near the top is not the sign-off
def test_thank_you_near_the_top_does_not_stop_parsing():
    rows, missing = _rows("thanks_line_first")
    assert "base salary, equity" in rows and "equity" not in missing


def test_signature_without_a_sign_off_is_skipped():
    rows, _ = _rows("sig_after")
    assert rows == {"base salary": "We're offering $185,000 base."}


# item 6: evidence
def test_bonus_percent_in_words():
    q, missing, _ = career.offer_terms(J_CASES["bonus_pct_words"])
    assert [label for label, _ in q] == ["base salary", "bonus", "bonus"]


def test_false_hits_are_not_terms():
    rows, missing = _rows("false_hits")
    assert set(rows) == {"benefits"}
    assert {"start date", "equity", "response deadline"} <= set(missing)


def test_multi_currency_is_one_sentence():
    rows, _ = _rows("multi_ccy")
    assert rows == {"base salary": "Your base salary will be CAD 205,000 (approx. $150,000 USD)."}


# item 3: the recruiter alone on a phone screen did the talking
def test_recruiter_only_screen_gets_interviewer_wording(w):
    from jobpilot.relationships.scenarios import refresh

    acme(w)
    refresh(w)
    e = iv(w, days=1, attendees=(DANA,), summary="Phone screen with Dana")
    w.run()
    w.set_now(e.end + timedelta(minutes=95))
    w.run()
    w.tap(_btn(w, "g"))
    t = w.texts()[-1]
    assert "Thank you for taking the time to talk with me today about the Backend Engineer" in t
    assert "setting up" not in t


# item 4: any message of the user's after the end, even if they answered since
def test_user_thanked_then_recruiter_replied(w):
    from jobpilot.relationships.world import ME

    acme(w)
    e = iv(w, days=1)
    w.run()
    w.message(
        frm=ME,
        to=(DANA,),
        subject="Re: Your Acme interview",
        body="Thanks so much Dana!",
        thread="t-acme",
        at=e.end + timedelta(minutes=20),
    )
    w.message(
        frm=DANA,
        name="Dana Reyes",
        subject="Re: Your Acme interview",
        body="Thanks Casey, we'll be in touch.",
        thread="t-acme",
        at=e.end + timedelta(minutes=40),
    )
    w.set_now(e.end + timedelta(minutes=95))
    w.run()
    w.tap(_btn(w, "g"))
    assert not [d for _, d in w.buttons() if ":d:" in d]


# item 5: a verified forwarder who once wrote about the application is not an employer
def test_forwarder_offer_is_not_trusted(w):
    app = acme(w, thread=False)
    m = w.message(
        frm="friend@othercorp.example",
        name="Fran",
        subject="Fwd: Acme role",
        body="FYI saw this",
        thread="t-fwd",
        at=w.now - timedelta(days=1),
    )
    w.triage(m, "interview_scheduled", app_id=app, company="Acme", role="Backend Engineer")
    o = w.message(
        frm="friend@othercorp.example",
        name="Fran",
        subject="Offer",
        thread="t-fo",
        body="Hi Casey,\n\nWe are pleased to offer you a base salary of $300,000 per year.\n\nFran",
    )
    w.triage(o, "offer", app_id=app, company="Acme", role="Backend Engineer")
    for _ in range(4):
        w.run()
        w.advance(minutes=11)
    assert not [x for x in w.texts() if x.startswith("Offer from")]
    assert not w.conn.execute("SELECT 1 FROM rel_jobs WHERE key LIKE 'career:offer:%'").fetchone()
