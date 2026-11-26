"""A reply to the user's approved cold outreach that asks to talk becomes an interview
(horizon failure type 2, 2026-11-06: Yuki's "what times work for you?" to the user's
outreach triaged as a networking reply with no application, nothing texted the user,
and it was still unanswered on day 10).

What must happen: the REL interview job picks it up, texts the user, offers the tracker
card (Add / Not now; nothing changes without the tap) and starts the existing
schedule_meeting flow (free times in a reply that waits for the user's Send tap). What
must not: a "thanks", a rejection, someone else's thread, or a stranger in the thread."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from jobpilot.relationships.world import ME, RelWorld

PT = ZoneInfo("America/Los_Angeles")
MON = datetime(2026, 11, 2, 10, 0, tzinfo=PT)
YUKI = "yuki.tanabeross@parcelly.example"
SUBJECT = "new grads scoping storefront integrations"
ASK = ("Hi Casey,\n\nThanks for reaching out, I'd love to chat! Could we set up a 30 minute "
       "call sometime next week? What times work for you?\n\nYuki")  # fmt: skip
THANKS = "Hi Casey,\n\nThanks so much for the note, I appreciate it!\n\nYuki"
NO = ("Hi Casey,\n\nThanks so much for your note. We've decided to move forward with other "
      "candidates for this role, so we won't be moving ahead. Best of luck!\n\nYuki")  # fmt: skip


@pytest.fixture
def w(tmp_path):
    from jobpilot.recruiting.assistant import RecruitingAssistant

    world = RelWorld(tmp_path / "w", MON, kinds=("interview", "schedule_meeting"))
    world.asst.close()
    world.asst = RecruitingAssistant.for_terminal(
        world.cfg, llm=world.llm, mail=world.mail, calendar=world.calendar,
        tracker_path=world.home / "t.db", clock=world.clock,
    )  # fmt: skip
    world.conn = world.asst.tracker.conn
    try:
        yield world
    finally:
        world.close()


def _approved_outreach(w, to: str = YUKI, subject: str = SUBJECT) -> None:
    """A recruit draft the user approved (status 'drafted': it became a Gmail draft)."""
    from jobpilot.recruiting import store

    w.posting("Parcelly", "Solutions Engineer", "Solutions engineering, new grads welcome.")
    now = store.now_s(w.now - timedelta(days=2))
    with store.transaction(w.conn):
        pid = w.conn.execute(
            "INSERT INTO recruit_people (role_key, name, title, kind, email, source, "
            "created_at) VALUES ('greenhouse:parcelly:1', 'Yuki Tanabe-Ross', 'Recruiter', "
            "'recruiter', ?, 'fake', ?)", (to, now)).lastrowid  # fmt: skip
        bid = w.conn.execute(
            "INSERT INTO recruit_batches (origin, status, nonce, summary, created_at, "
            "expires_at) VALUES ('chat', 'done', 'n', '', ?, ?)", (now, now)).lastrowid  # fmt: skip
        w.conn.execute(
            "INSERT INTO recruit_drafts (batch_id, person_id, role_key, email_to, subject, "
            "body, payload_sha, status, updated_at) VALUES (?, ?, 'greenhouse:parcelly:1', ?, "
            "?, 'Hi Yuki, ...', 's', 'drafted', ?)", (bid, pid, to, subject, now))  # fmt: skip


def _thread(w, body: str, *, frm: str = YUKI, sent_to: str | None = YUKI,
            subject: str = SUBJECT, label: str = "networking_reply",
            action: str = "reply_schedule", thread: str = "t-out"):  # fmt: skip
    """The user's sent email (if ``sent_to``), then the reply; triaged the way the live
    triage read Yuki's reply (a suggestion: no application exists)."""
    if sent_to:
        w.message(frm=ME, to=[sent_to], subject=subject, body="Hi Yuki, ...", thread=thread,
                  at=w.now - timedelta(days=2))  # fmt: skip
    m = w.message(frm=frm, name="Yuki Tanabe-Ross", subject=f"Re: {subject}", body=body,
                  thread=thread, at=w.now - timedelta(hours=1))  # fmt: skip
    w.triage(m, label, company="Parcelly", role="Solutions Engineer")
    w.conn.execute("UPDATE triage_results SET action_needed = ?, decision = 'suggested', "
                   "action_state = 'waiting_confirmation' WHERE message_id = ?",
                   (action, m.id))  # fmt: skip
    return m


def _interview_jobs(w):
    from jobpilot.relationships.scenarios import rel_jobs

    try:
        return rel_jobs(w, "interview")
    except Exception:  # noqa: BLE001 - no rel tables yet: no jobs
        return []


def test_reply_to_outreach_asking_for_times_starts_scheduling(w):
    _approved_outreach(w)
    _thread(w, ASK)
    w.run()
    jobs = _interview_jobs(w)
    assert len(jobs) == 1 and jobs[0]["step"] == "scheduling"
    # the user is texted right away, with the times reply waiting for their Send tap
    texts = "\n".join(w.texts())
    assert "replied to your outreach" in texts and "Parcelly" in texts
    drafts = [a for a in w.pending() if a.kind == "email"]
    assert len(drafts) == 1
    assert drafts[0].payload["to"] == [YUKI] and drafts[0].payload["thread_id"] == "t-out"
    assert not w.sent()  # nothing went out without a tap
    # the tracker card: nothing written until the user taps Add
    adds = [(b.label, b.data) for m in w.outbox for b in m.buttons if b.label == "Add"]
    assert len(adds) == 1 and "add Parcelly (Solutions Engineer) as interviewing" in texts
    assert not w.asst.tracker.list_applications(company="Parcelly")
    w.asst.handle_button(w.asst._owner, adds[0][1])
    apps = w.asst.tracker.list_applications(company="Parcelly")
    assert [a.status for a in apps] == ["interviewing"]
    # a second tick does not text again
    before = len(w.outbox)
    w.advance(minutes=20)
    w.run()
    assert not [m for m in w.outbox[before:] if "replied to your outreach" in m.text]


def test_a_colleague_at_the_same_company_counts(w):
    _approved_outreach(w)
    _thread(w, ASK, frm="dana@parcelly.example")
    w.run()
    assert len(_interview_jobs(w)) == 1


@pytest.mark.parametrize("body,label,action", [
    (THANKS, "networking_reply", "reply_general"),  # what triage says of a thanks
    (THANKS, "networking_reply", "reply_schedule"),  # even if triage over-reads it
    (NO, "rejection", "none"),
    (NO, "networking_reply", "reply_schedule"),
])  # fmt: skip
def test_thanks_or_rejection_does_not_start_anything(w, body, label, action):
    _approved_outreach(w)
    _thread(w, body, label=label, action=action)
    w.run()
    assert not _interview_jobs(w)
    assert not w.pending()
    assert not [t for t in w.texts() if "outreach" in t]


def test_not_the_users_outreach_does_not_start_anything(w):
    # a recruiter writes first (no outreach of the user's in the thread)
    _approved_outreach(w)
    _thread(w, ASK, sent_to=None, thread="t-cold-in")
    # the user wrote in this thread, but not an approved outreach email (other subject)
    _thread(w, ASK, subject="quick question about your product", thread="t-other")
    w.run()
    assert not _interview_jobs(w)
    assert not w.pending()


def test_no_approved_outreach_at_all_starts_nothing(w):
    _thread(w, ASK)  # the user emailed Yuki themselves; JobPilot never drafted it
    w.run()
    assert not _interview_jobs(w)


def test_a_stranger_in_the_outreach_thread_starts_nothing(w):
    _approved_outreach(w)
    _thread(w, ASK, frm="someone@gmail.com")
    w.run()
    assert not _interview_jobs(w)


def test_outreach_in_thread_matches_only_the_sent_copy(w):
    from jobpilot.recruiting import followup

    _approved_outreach(w)
    _thread(w, ASK)
    thread = w.mail.get_thread("t-out")
    got = followup.outreach_in_thread(w.conn, thread, sender=YUKI, self_addresses=(ME,),
                                      before=datetime.now(UTC))  # fmt: skip
    assert got and got["email_to"] == YUKI and got["company"] == "Parcelly"
    assert followup.outreach_in_thread(w.conn, thread, sender="x@other.example",
                                       self_addresses=(ME,)) is None  # fmt: skip
