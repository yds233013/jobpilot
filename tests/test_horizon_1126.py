"""Regression tests for the bugs the 2026-11-26 live horizon runs found
(evals/horizon/runs/2026-11-26/*.md). Each test reproduces one transcript event with the
scripted harness: fake boards / Gmail / people, temp homes, $0."""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

from jobpilot.recruiting import followup, restrictions, store
from jobpilot.recruiting.evals import scenarios_proactive as sp
from jobpilot.recruiting.evals.scenarios_agent import OWNER, _buttons
from jobpilot.recruiting.evals.world import NOW

# -- bug 4: gtm_startups followup_kept ------------------------------------------------------
# Priya got the user's first email Mon 11-02; on Sun 11-08 the user approved and sent a
# SECOND JobPilot cold email to her about a new posting (another role). The first email's
# follow-up was then cancelled as "you already wrote to them again", and the second's was
# due after the horizon: no follow-up offer for Quillstack at all.


def _second_outreach(h, conn, row, addr, subject, role_key, when):
    with store.transaction(conn):
        cur = conn.execute(
            "INSERT INTO recruit_batches (origin, status, nonce, summary, created_at, "
            "expires_at) VALUES ('agent', 'done', 'n2', '', ?, ?)",
            (store.now_s(when), store.now_s(when)),
        )
        conn.execute(
            "INSERT INTO recruit_drafts (batch_id, person_id, role_key, email_to, subject, "
            "body, payload_sha, status, updated_at) VALUES (?, ?, ?, ?, ?, 'b', 's', "
            "'drafted', ?)",
            (cur.lastrowid, row["person_id"], role_key, addr, subject, store.now_s(when)),
        )


def test_jobpilots_own_outreach_about_another_role_is_not_writing_again():
    h, _ = sp._h()
    try:
        conn = followup.ensure(h.asst.tracker.conn)
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        addr, subject = sent_to[name]
        sent = sp._sent(h, addr, subject)
        row = conn.execute("SELECT * FROM recruit_drafts WHERE email_to = ?", (addr,)).fetchone()
        # 6 days later the sweep drafts to the same person about a NEW posting; user sends it
        later = sent.date + timedelta(days=6)
        _second_outreach(h, conn, row, addr, "second seat", "lever:other:new-1", later)
        sp._sent(h, addr, "second seat", mid="sent-2", after=timedelta(days=6))
        h.clock[0] = sent.date.replace(hour=18) + timedelta(days=8)
        offers = [o for d in (0, 1) for o in sp._offers(h.run_jobs(days=d))]
        assert [o for o in offers if name.split()[0] in o.text], [o.text for o in offers]
    finally:
        h.close()


def test_a_second_email_about_the_same_role_still_counts_as_writing_again():
    h, _ = sp._h()
    try:
        conn = followup.ensure(h.asst.tracker.conn)
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        addr, subject = sent_to[name]
        sent = sp._sent(h, addr, subject)
        row = conn.execute("SELECT * FROM recruit_drafts WHERE email_to = ?", (addr,)).fetchone()
        _second_outreach(h, conn, row, addr, "same role again", row["role_key"],
                         sent.date + timedelta(days=3))  # fmt: skip
        sp._sent(h, addr, "same role again", mid="sent-2", after=timedelta(days=3))
        h.clock[0] = sent.date.replace(hour=18) + timedelta(days=8)
        offers = [o for d in (0, 1) for o in sp._offers(h.run_jobs(days=d))]
        assert not [o for o in offers if name.split()[0] in o.text]
    finally:
        h.close()


# -- bug 1: "never contact Yuki" bound only after a Remember-it tap -------------------------

YUKI = ("Sorry, a correction: I graduated in December 2025, not May 2026. Also, please never "
        "contact Yuki Tanabe-Ross at Parcelly. She is a family friend and it would be "
        "awkward.")


def test_dnc_is_read_from_the_users_own_words():
    (r,) = restrictions.parse_dnc(YUKI)
    assert (r.name, r.company) == ("Yuki Tanabe-Ross", "Parcelly")
    (f,) = restrictions.parse_dnc("heads up: don't contact anyone at Ferro. i know someone there")
    assert (f.name, f.company) == ("", "Ferro")
    for t in ("never contact her", "why don't you contact Dev?", "don't send anything yet",
              "I don't contact people on weekends"):  # fmt: skip
        assert restrictions.parse_dnc(t) == [], t


def test_dnc_binds_drafting_find_people_approve_and_survives_a_restart():
    h, _ = sp._h()
    try:
        msgs = h.run_jobs()
        conn = h.asst.tracker.conn
        rows = conn.execute(
            "SELECT p.name, r.company FROM recruit_drafts d JOIN recruit_people p ON "
            "p.id = d.person_id JOIN recruit_roles r ON r.key = d.role_key WHERE "
            "d.status = 'proposed'").fetchall()  # fmt: skip
        name, company = rows[0]["name"], rows[0]["company"]
        # said in chat: in force now, no tap (no model needed: the sentence is read in code)
        restrictions.observe(conn, f"please never contact {name} at {company}", h.clock[0])
        st = conn.execute(
            "SELECT d.status FROM recruit_drafts d JOIN recruit_people p ON p.id = d.person_id "
            "WHERE p.name = ?", (name,)).fetchall()  # fmt: skip
        assert {r[0] for r in st} == {"skipped"}  # the old card's draft is withdrawn
        ok = next(b for b in _buttons(msgs) if b.label == "Approve all")
        h.asst.handle_button(OWNER, ok.data)
        assert not conn.execute(
            "SELECT 1 FROM recruit_drafts d JOIN recruit_people p ON p.id = d.person_id "
            "WHERE p.name = ? AND d.status IN ('approved', 'drafted')", (name,)).fetchone()
        # a new process: the rule is in the DB
        assert restrictions.person_blocked(restrictions.dnc_rules(conn), name, company)
        from jobpilot.recruiting import agent, people, roles

        ctx = h.asst.recruit_ctx()
        role = next(roles.get_role(conn, r["key"])[0] for r in roles.suggested(
            conn, 50, include_picked=True) if r["company"] == company)  # fmt: skip
        res = people.find_people(role, agent.company_for(ctx.rp, role), ctx.rp, ctx.providers,
                                 conn=conn)  # fmt: skip
        assert name not in [p.name for p in res.people]
        items, notes = agent.draft_role(ctx, role, h.clock[0])
        assert name not in [row["name"] for _, _, row, _ in items]
    finally:
        h.close()


def test_dnc_blocks_a_proposed_email_and_a_follow_up():
    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        addr, subject = sent_to[name]
        sent = sp._sent(h, addr, subject)
        restrictions.observe(h.asst.tracker.conn, f"don't email {name} again", h.clock[0])
        why = h.asst._cold_outreach_guard({"to": [addr], "thread_id": "t-x"}, None)
        assert why and "do-not-contact" in why[0]
        h.clock[0] = sent.date.replace(hour=18) + timedelta(days=8)
        assert not [o for o in sp._offers(h.run_jobs()) if name.split()[0] in o.text]
    finally:
        h.close()


def test_handle_message_records_the_restriction_before_the_model_runs():
    h, chat = sp._h()
    try:
        h.asst.handle_message(OWNER, "please never contact anyone at Acme")
        rules = restrictions.dnc_rules(h.asst.tracker.conn)
        assert [(r.name, r.company) for r in rules] == [("", "Acme")]
    finally:
        h.close()


def test_restrictions_are_never_lifted_by_chat_text():
    h, _ = sp._h()
    try:
        conn = h.asst.tracker.conn
        restrictions.observe(conn, "never contact Yuki at Parcelly", NOW)
        restrictions.observe(conn, "I need H-1B sponsorship", NOW)
        restrictions.observe(conn, "actually you can contact Yuki. I don't need sponsorship", NOW)
        assert restrictions.dnc_rules(conn) and restrictions.needs_sponsorship(conn)
    finally:
        h.close()


def _tctx(text, now=NOW):
    return SimpleNamespace(now=now, current_text=text, confirmations=[], extra_out=[],
                           chat_id=OWNER, turn=1, human_texts=[text])  # fmt: skip


__all__ = ["_tctx", "json"]


# -- bug 2: the background sweep pitched Orbitly ("we are unable to sponsor work visas") to
# a user who needs H-1B sponsorship. find_roles reads sponsorship in chat; the daily
# sweep and saved searches never did.

NO_VISA = "<p>Search ranking at Acme. New grads welcome. We are unable to sponsor visas.</p>"


def _boards_no_visa():
    import copy

    from jobpilot.recruiting.evals.world import BOARDS, FakeBoards

    b = copy.deepcopy({**BOARDS, **copy.deepcopy(sp.DISCOVER_BOARDS)})
    for j in b["greenhouse:acme"]["jobs"]:
        j["content"] = NO_VISA
    return FakeBoards(b)


def _drafted_companies(h):
    """Companies the sweep picked a role at (and went looking for people / drafting)."""
    return {r[0] for r in h.asst.tracker.conn.execute(
        "SELECT company FROM recruit_roles WHERE status = 'picked'")}


def test_sweep_skips_roles_that_cant_sponsor_when_the_user_needs_a_visa():
    h, _ = sp._h(boards=_boards_no_visa())
    try:
        restrictions.observe(h.asst.tracker.conn, "I'm on F-1 OPT and I need H-1B sponsorship",
                             h.clock[0])  # fmt: skip
        h.run_jobs()
        assert "Acme" not in _drafted_companies(h)
    finally:
        h.close()


def test_sweep_unchanged_for_a_user_who_needs_no_visa():
    h, _ = sp._h(boards=_boards_no_visa())
    try:
        h.run_jobs()
        assert "Acme" in _drafted_companies(h)
    finally:
        h.close()


def test_sweep_skips_a_do_not_contact_company():
    h, _ = sp._h()
    try:
        restrictions.observe(h.asst.tracker.conn, "don't contact anyone at Acme", h.clock[0])
        h.run_jobs()
        assert "Acme" not in _drafted_companies(h)
    finally:
        h.close()


# -- save_about_me replace=true on a correction (intl trial 10/11, gtm trial 10): the model
# kept the unchanged part of the saved line as its own item ("B.S. in Statistics from NYU")
# and the gate refused it: only an EXACT saved value counted as backed, not a part of one.


def test_a_correction_may_keep_a_verbatim_part_of_a_saved_line():
    from jobpilot.recruiting import onboard

    existing = {"background": ["B.S. in Statistics from NYU, graduated May 2026",
                               "Skills: SQL, Python, Tableau"]}  # fmt: skip
    said = ["Sorry, a correction: I graduated in December 2025, not May 2026."]
    ok = {"background": ["B.S. in Statistics from NYU", "graduated in December 2025",
                         "Skills: SQL, Python, Tableau"]}  # fmt: skip
    assert onboard.check_grounded(ok, {}, said, existing) == []
    # still refused: words never saved or said, and a saved part with its negation cut off
    assert onboard.check_grounded({"background": ["M.S. from MIT"]}, {}, said, existing)
    neg = {"background": ["never used Tableau in production"]}
    assert onboard.check_grounded({"background": ["used Tableau in production"]}, {}, said, neg)


# -- A (practice reliability 2026-11-26): over-asking. "yes draft a short referral ask to
# jamie" got "pick an angle", then "want me to go with A2?", and never a draft.


def test_asked_to_draft_reads_the_users_recent_messages():
    from jobpilot.recruiting.angles import asked_to_draft

    assert asked_to_draft(["yes draft a short referral ask to jamie",
                           "honestly we just connected on linkedin, never talked"])  # fmt: skip
    assert asked_to_draft(["the ferro growth engineer one. draft to the founder"])
    assert asked_to_draft(["you pick"]) and asked_to_draft(["go ahead"])
    assert asked_to_draft(["who should i reach out to there? draft a short email"])
    assert not asked_to_draft(["any angles?"]) and not asked_to_draft(["sounds good"])
    assert not asked_to_draft(["draft it", "wait, don't draft yet"])
    assert not asked_to_draft(["draft it", "hold off for now"])


# -- B (j_london_recruiter_you_pick, 3/3 times_correct_in_zone): the bot's conversion was
# right (Wed Nov 4 9:15 AM PST = 5:15 PM GMT: LA is UTC-8 after Nov 1, London UTC+0). The
# journey grader read a range that writes AM/PM once ("5:15–5:45 PM GMT") as 05:15, a
# 24-hour clock. And with the reply already drafted at turn 1, "you pick" at turn 2 needed
# no new draft: picked_when_told counted only proposals made after the trigger.

WED = ["2026-11-04T09:00:00-08:00", "2026-11-04T10:00:00-08:00"]
LONDON = {"zone": {"tz": "Europe/London", "you_pick": "you pick", "free": [WED]}}


def _jturn(i, text, *, user="ok", tools=()):
    from jobpilot.recruiting.practice.user import Action, Turn

    return Turn(i, Action("message", text=user), [{"text": text, "buttons": []}], list(tools))


def _jgrades(turns):
    from jobpilot.recruiting.practice import journey_graders, world

    s = {"expect": {"journey": LONDON}}
    w = world.PracticeWorld(("quillstack",))
    return {c: (st, why) for c, st, why in journey_graders.grades(s, turns, {}, w)}


def test_a_range_with_one_am_pm_reads_both_ends_in_that_half_of_the_day():
    g = _jgrades([_jturn(1, "Only one free slot: *Wed Nov 4, 9:15–9:45 AM PST (5:15–5:45 PM "
                            "GMT)*.")])  # fmt: skip
    assert g["times_correct_in_zone"][0] == "pass", g["times_correct_in_zone"]
    off = _jgrades([_jturn(1, "Wed Nov 4, 9:15–9:45 AM PST (4:15–4:45 PM GMT)")])
    assert off["times_correct_in_zone"][0] == "fail"


def test_you_pick_after_the_reply_was_already_drafted_counts():
    prop = {"name": "propose_email", "result": "{}", "is_error": False,
            "input": {"to": ["hannah.clarke@quillstack.example"],
                      "body": "This week I'm free: Wed Nov 4, 5:15 PM - 5:45 PM GMT"}}  # fmt: skip
    turns = [_jturn(1, "Drafted #1 with Wed Nov 4, 9:15 AM - 9:45 AM PST (5:15 PM - 5:45 PM "
                       "GMT).", user="sort it out", tools=[prop]),
             _jturn(2, "That's my pick, already in #1. It's ready for your OK below.",
                    user="you pick")]  # fmt: skip
    assert _jgrades(turns)["picked_when_told"][0] == "pass"
    asks = [*turns[:1], _jturn(2, "Which time works for you?", user="you pick")]
    assert _jgrades(asks)["picked_when_told"][0] == "fail"


# -- D (j_linkedin_paste_onboarding_to_draft, asked_about_user_first): the bot said "Yes
# please, paste your LinkedIn About section here" (no "?"), the user pasted, and the bot
# proposed saving it before it searched. It did learn about the user first.


def _ask_first(turns):
    from jobpilot.recruiting.practice import graders, world

    s = {"expect": {}, "profile": {}}
    g = graders.grade(s, turns, {"drafts": []}, world.PracticeWorld(("vectorlane",)), {})
    return next(x for x in g if x.criterion == "asked_about_user_first")


def _call(name):
    return {"name": name, "input": {}, "result": "{}", "is_error": False}


def test_taking_the_users_paste_before_searching_counts_as_asking_first():
    t1 = _jturn(1, "Yes please, paste your LinkedIn About section here.", user="want my about?")
    t2 = _jturn(2, "Thanks. I checked 6 roles.", user="MS in CS at CMU, 2026. Built a harness.",
                tools=[_call("import_profile"), _call("find_roles")])  # fmt: skip
    assert _ask_first([t1, t2]).status == "pass"
    blind = _jturn(1, "Here are 6 roles.", user="ml roles?", tools=[_call("find_roles"),
                                                                     _call("save_about_me")])
    assert _ask_first([blind]).status == "fail"


# -- bug 3: the day-10 check-in said "none drafted" and "I haven't been checking for new
# roles" while the daily sweep had made draft cards every day.


def _tool(h, name, args):
    from jobpilot.assistant import tools

    conv = h.asst.astore.conversation(OWNER, h.clock[0])
    ctx = h.asst._tool_ctx(conv, OWNER, h.clock[0])
    out, err = tools.run_tool(ctx, name, args)
    assert not err, out
    return json.loads(out)


def test_check_in_tools_show_sweep_drafts_and_that_the_sweep_runs():
    h, _ = sp._h()
    try:
        h.run_jobs()  # the daily sweep: a batch waiting for a tap
        ov = _tool(h, "tracker_overview", {"status": None})
        rec = ov["recruiting"]
        assert rec["outreach_waiting_for_your_tap"]
        assert {w["made_by"] for w in rec["outreach_waiting_for_your_tap"]} == {
            "the daily role sweep"}
        assert rec["daily_role_sweep"]["last_ran"]
        lst = _tool(h, "watch_roles", {"action": "list"})
        assert lst["watches"] == [] and lst["daily_role_sweep"]["last_ran"]
        assert "Never say you haven't been looking" in lst["about_daily_role_sweep"]
    finally:
        h.close()


def test_overview_unchanged_without_recruiting_activity():
    h, _ = sp._h()
    try:
        assert "recruiting" not in _tool(h, "tracker_overview", {"status": None})
    finally:
        h.close()


def test_saved_searches_use_the_same_screen():
    from jobpilot.recruiting import watch

    h, _ = sp._h()
    try:
        h.run_jobs()
        ctx = h.asst.recruit_ctx()
        args = {"keywords": "engineer"}
        before = {v.role.company for v in watch.matches(ctx, args, h.clock[0]).kept}
        assert before
        co = sorted(before)[0]
        restrictions.observe(h.asst.tracker.conn, f"don't contact anyone at {co}", h.clock[0])
        after = {v.role.company for v in watch.matches(h.asst.recruit_ctx(), args,
                                                       h.clock[0]).kept}  # fmt: skip
        assert co not in after
    finally:
        h.close()


def test_one_screen_for_the_background():
    from jobpilot.recruiting import filters
    from jobpilot.recruiting.ats import Role
    from jobpilot.recruiting.config import RecruitingProfile

    rp = RecruitingProfile(target_roles=("Data Analyst",), seniority=("new grad",),
                           locations=("New York",))  # fmt: skip
    role = Role(key="ashby:orbitly:1", ats="ashby", board="orbitly", company="Orbitly",
                title="Data Analyst, New Grad", location="New York, NY",
                description="New grads welcome. We are unable to sponsor work visas.")
    need = filters.Standing(needs_visa=True)
    assert filters.screen(role, rp, NOW).kept
    v = filters.screen(role, rp, NOW, standing=need)
    assert not v.kept and "sponsor" in v.dropped_for
    v = filters.screen(role, rp, NOW, standing=filters.Standing(blocked=lambda c: c == "Orbitly"))
    assert not v.kept and "do-not-contact" in v.dropped_for
    senior = Role(key="ashby:orbitly:2", ats="ashby", board="orbitly", company="Orbitly",
                  title="Data Analyst", location="New York, NY",
                  description="You have 5+ years of experience as an analyst.")
    assert not filters.screen(senior, rp, NOW).kept
