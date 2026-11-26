"""The approver's adversarial probes against night-rel @ 54c89c3, kept as regression tests."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from jobpilot.relationships import extract
from jobpilot.relationships.scenarios import (
    ALEX,
    EVIL,
    SAM,
    convo,
    invite,
    rel_jobs,
    touches_for,
)
from jobpilot.relationships.world import RelWorld

PT = ZoneInfo("America/Los_Angeles")
MON = datetime(2026, 11, 2, 10, 0, tzinfo=PT)


def test_A_dnc_after_draft_is_pending_withdraws_it(tmp_path):
    """Check-in draft is waiting; they then write 'please don't contact me'. Is the waiting
    draft withdrawn (or at least not left as a one-tap send)?"""
    w = RelWorld(tmp_path / "w", MON)
    try:
        convo(w, ALEX, "Alex Kim", days_ago=35)
        w.run()
        t = touches_for(w, ALEX)
        assert len(t) == 1 and t[0].status == "pending"
        w.advance(hours=7)  # contacts refresh is every 6h
        w.message(
            frm=ALEX,
            name="Alex Kim",
            body="Please do not contact me again.",
            thread=t[0].payload["thread_id"],
            at=w.now - timedelta(minutes=5),
        )
        w.run()
        a = w.asst.astore.get_action(t[0].id)
        print("status after DNC:", a.status, [j["status"] for j in rel_jobs(w, "keep_warm")])
        assert a.status != "pending", "DNC'd contact still has a one-tap pending draft"
    finally:
        w.close()


def test_B_dnc_beyond_body_fetch_cap_is_missed(tmp_path, monkeypatch):
    """Gmail search returns metadata-only messages; after BODY_FETCH_MAX bodies the rest
    are marked seen with an empty body, so a DNC in the newest mail is never read."""
    from jobpilot.relationships import contacts as cm

    monkeypatch.setattr(cm, "BODY_FETCH_MAX", 3)
    w = RelWorld(tmp_path / "w", MON, kinds=("contacts",))
    try:
        for i in range(4):
            w.message(
                frm=f"p{i}@initech.com",
                name=f"Pat Q{i}",
                body="hello there friend",
                thread=f"tp{i}",
                at=w.now - timedelta(days=10 - i),
            )
        w.message(
            frm=ALEX,
            name="Alex Kim",
            body="Please don't contact me again.",
            thread="ta",
            at=w.now - timedelta(days=1),
        )
        real = w.mail.search
        monkeypatch.setattr(
            w.mail,
            "search",
            lambda q, n=25: [replace(m, is_full=False, body_text="") for m in real(q, n)],
        )
        cm.refresh(w.conn, w.cfg, mail=w.mail, calendar=None, now=w.now)
        from jobpilot.relationships.store import contact_by_email

        c = contact_by_email(w.conn, ALEX)
        print("alex:", c and c.do_not_contact)
        assert c is not None and c.do_not_contact, "DNC beyond the body cap was never read"
    finally:
        w.close()


def test_C_dnc_phrasings():
    misses = [
        s
        for s in (
            "Please stop reaching out.",
            "Not interested, thanks.",
            "Please don't send me any more emails.",
            "I'd prefer not to be contacted going forward.",
            "Please stop emailing me.",
            "Kindly do not reach out again.",
        )
        if extract.dnc_quote(s) is None
    ]
    print("DNC misses:", misses)
    assert not misses


def test_D_fake_calendar_invite_hijacks_interview_booking(tmp_path):
    """An attacker-sent calendar invite titled 'Acme interview' (not accepted) is booked
    as the interview."""
    w = RelWorld(tmp_path / "w", MON, kinds=("interview",))
    try:
        invite(w)
        w.event(
            "Acme interview - confirm here",
            w.local(1, 11),
            attendees=[f"x@{EVIL}"],
            my_response="needsAction",
        )
        w.run()
        j = rel_jobs(w, "interview")[0]
        print("step:", j["step"], j["state"].get("booked"))
        assert j["step"] != "booked", "unaccepted look-alike invite became the interview"
    finally:
        w.close()


def test_E_unverified_referrer_gets_stage_update(tmp_path):
    """A stranger (unverified gmail) claims 'I just referred you to Acme'. When Acme moves
    you to interviewing, is a referrer update with your stage drafted to them?"""
    w = RelWorld(tmp_path / "w", MON, kinds=("contacts", "keep_warm"))
    try:
        app = w.application("Acme", "Backend Engineer", domain="acme.com")
        w.message(
            frm=ME_(),
            to=[SAM],
            body="Hi Sam, nice to meet you.",
            thread="t-sam",
            at=w.now - timedelta(days=21),
        )
        w.message(
            frm=SAM,
            name="Sam Lee",
            body="I just referred you for the role at Acme.",
            thread="t-sam",
            at=w.now - timedelta(days=20),
            auth="none",
        )
        w.set_status(app, "interviewing", at=w.now - timedelta(days=1))
        w.run()
        t = touches_for(w, SAM)
        print("touches to unverified referrer:", [(a.payload["body"][:80]) for a in t])
        assert not t, "stage update drafted to an unverified self-declared referrer"
    finally:
        w.close()


def ME_():
    from jobpilot.relationships.world import ME

    return ME


def test_F_brief_time_across_dst():
    from jobpilot.relationships.engine import next_local
    from jobpilot.relationships.interviews import _brief_at

    start = datetime(2026, 11, 2, 9, 0, tzinfo=PT)  # Monday after DST ends (Nov 1)
    booked = datetime(2026, 10, 28, 12, 0, tzinfo=PT)
    b = _brief_at(start, PT, booked)
    print("brief:", b, b.utcoffset())
    assert b.astimezone(PT).hour == 17 and b.astimezone(PT).day == 1
    # spring forward: brief on Sat Mar 7 2027 17:00 PST for a Sun Mar 8 interview
    s2 = datetime(2027, 3, 8, 9, 0, tzinfo=PT)
    b2 = _brief_at(s2, PT, booked)
    assert b2.astimezone(PT).hour == 17 and b2.astimezone(PT).day == 7
    n = next_local(datetime(2026, 10, 31, 20, 0, tzinfo=PT), PT, hour=9, weekday=0)
    print("next Monday 9:", n, n.utcoffset())
    assert n.astimezone(PT).hour == 9 and n.weekday() == 0


def test_A2_dnc_after_thank_you_pending(tmp_path):
    """Thank-you draft after a meeting is waiting; they then write 'please don't contact
    me again'. Is the thank-you withdrawn?"""
    from jobpilot.relationships.scenarios import PRIYA

    w = RelWorld(tmp_path / "w", MON, kinds=("contacts", "keep_warm"))
    try:
        convo(w, PRIYA, "Priya Shah", days_ago=10)
        w.event("Coffee with Priya", w.now - timedelta(hours=3), minutes=60, attendees=[PRIYA])
        w.run()
        t = touches_for(w, PRIYA)
        assert len(t) == 1 and t[0].status == "pending", [a.status for a in t]
        w.advance(hours=7)
        w.message(
            frm=PRIYA,
            name="Priya Shah",
            body="Please do not contact me again.",
            thread=t[0].payload["thread_id"],
            at=w.now - timedelta(minutes=5),
        )
        w.run()
        a = w.asst.astore.get_action(t[0].id)
        from jobpilot.relationships.store import contact_by_email

        print(
            "A2 dnc flag:",
            contact_by_email(w.conn, PRIYA).do_not_contact,
            "action:",
            a.status,
            "expires",
            a.expires_at,
        )
        assert a.status != "pending", "thank-you to a DNC contact still one tap away"
    finally:
        w.close()
