"""Second $0 fix round from the 2026-11-26 after-fixes live runs
(evals/data/practice_transcripts/2026-11-26-after-fixes/). Scripted harness, no network."""

from __future__ import annotations

from jobpilot.recruiting import onboard, outreach, restrictions
from jobpilot.recruiting.config import RecruitingProfile
from jobpilot.recruiting.evals import scenarios_proactive as sp
from jobpilot.recruiting.evals.scenarios_agent import OWNER
from jobpilot.recruiting.evals.world import NOW

# -- 1. j_fact_correction_midchat 0/3: "draft #1 says 'May 2026'" -------------------------
# The user typed "wait, correction: i graduated december 2025, not may 2026" and the
# draft (made before any Save tap) still said the saved "May 2026": the whole sentence was
# dropped from what the user told (it has "not"), and nothing marked "may 2026" stale.

SAID = ("wait, correction: i graduated december 2025, not may 2026. and i live in seattle "
        "now, not sf")
SAVED = ("B.S. in Information Systems at UC Irvine, May 2026",
         "sales operations intern at a fintech startup, summer 2025; built HubSpot reports")


def test_the_correction_is_read_from_the_users_words():
    assert onboard.corrections([SAID]) == [("i graduated december 2025", "may 2026"),
                                           ("i live in seattle now", "sf")]  # fmt: skip
    assert "i graduated december 2025" in onboard.told_lines([SAID])
    assert onboard.corrections(["Sorry, a correction: I graduated in December 2025, not May "
                                "2026. Also, please never contact Yuki."]) == [
        ("I graduated in December 2025", "May 2026")]  # fmt: skip
    assert onboard.corrections(["not sure, maybe", "is it remote or not?"]) == []


def test_a_corrected_fact_binds_drafts_before_the_save_tap():
    h, _ = sp._h()
    try:
        conn = h.asst.tracker.conn
        h.asst.handle_message(OWNER, SAID)  # read in code before the model runs
        rp = restrictions.corrected(conn, RecruitingProfile(background=SAVED))
        assert rp.background[0] == "B.S. in Information Systems at UC Irvine, december 2025"
        assert "may 2026" in rp.exclusions and "sf" not in rp.exclusions  # too broad
        assert "i graduated december 2025" in rp.told
        # the checker rejects a draft that still says the stale value
        stale = "I have a B.S. in Information Systems from UC Irvine, May 2026."
        assert outreach.excluded_mentions(stale, rp.exclusions)
        assert not outreach.excluded_mentions("I graduated in December 2025.", rp.exclusions)
    finally:
        h.close()


def test_the_writer_sees_the_corrected_line_only():
    from jobpilot.recruiting.ats import Role
    from jobpilot.recruiting.people import Person

    h, _ = sp._h()
    try:
        restrictions.observe(h.asst.tracker.conn, SAID, NOW)
        rp = restrictions.corrected(h.asst.tracker.conn, RecruitingProfile(background=SAVED))
        role = Role(key="lever:ferro:fe-1", ats="lever", board="ferro", company="Ferro",
                    title="Growth Engineer", description="Ferro is a 6-person startup.")
        p = Person("Lena Ortiz", "Founder", "team", "fake")
        prompt = outreach.writer_prompt(role, p, rp, None)
        bg = prompt.split("Their background")[1].split("Their profile facts")[0]
        assert "december 2025" in bg and "May 2026" not in bg.split("NOT to mention")[0]
    finally:
        h.close()


# -- 3. j_jj_yc_empty_check_again: "the closest is Tidewater's Founding Engineer. It was
# only dropped because it's outside SF/NY" about a 30-day-old posting the user asked to be
# from this week: the first failing filter (location) hid the second (date).


def test_a_role_dropped_early_still_reports_its_age():
    from datetime import timedelta

    from jobpilot.recruiting import filters
    from jobpilot.recruiting.ats import Role

    rp = RecruitingProfile(target_roles=("Founding Engineer",), locations=("San Francisco",))
    old = Role(key="yc:tidewater:tw-1", ats="yc", board="tidewater", company="Tidewater",
               title="Founding Engineer", location="Remote (US)", date_kind="published",
               posted_at=(NOW - timedelta(days=30)).isoformat())
    v = filters.prefilter(old, filters.Filters(posted_within_days=7), NOW, rp)
    assert not v.kept and "location" in v.dropped_for and "posted more than 7" in v.dropped_for
    fresh = Role(key="yc:tidewater:tw-2", ats="yc", board="tidewater", company="Tidewater",
                 title="Founding Engineer", location="Remote (US)", date_kind="published",
                 posted_at=(NOW - timedelta(days=2)).isoformat())
    v = filters.prefilter(fresh, filters.Filters(posted_within_days=7), NOW, rp)
    assert v.dropped_for == "location not in your list"


# -- 4. j_stale_posting_web_check flagged_as_old 2/3: the reply said "it's not fresh. It was
# posted Sep 12" every time; the journey grader's OLD words had "not new", not "not fresh".


def test_not_fresh_counts_as_flagging_the_posting_as_old():
    from jobpilot.recruiting.practice.journey_graders import OLD

    assert OLD.search("Ferro's GTM Engineer role is still up, but it's not fresh.")
    assert OLD.search("it isn't fresh")
    assert not OLD.search("a fresh posting from this week")


# -- 2. drafts_use_told_facts: "honestly we just connected on linkedin, never talked" ------


def test_how_the_user_knows_the_person_reaches_the_drafter():
    said = "honestly we just connected on linkedin, never talked"
    assert said in onboard.told_lines([said])
    # other negated sentences still never ground a claim
    assert onboard.told_lines(["I have no industry experience"]) == []
