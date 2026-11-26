"""The Jack & Jill flow with YC search (practice/journeys/scenarios.yaml, j_jj_yc_*): the YC
pages the practice world serves (fixtures, never the network), the new journey criteria on
hand-made good and bad transcripts, the product fixes the journeys found (each pinned
here), and a $0 end-to-end run of the whole flow with a scripted agent through the real
RecruitingAssistant and its real tools."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from test_recruit_practice import FakeAgent, _cfg, _text, _tool

from jobpilot.recruiting import roles as rroles
from jobpilot.recruiting import yc
from jobpilot.recruiting.practice import graders, journey_graders, runner, world
from jobpilot.recruiting.practice.user import Action, Turn

YC_IDS = ["j_jj_yc_match_to_track", "j_jj_yc_empty_check_again", "j_jj_yc_pages_down"]
MAIN = "j_jj_yc_match_to_track"


# -- the YC pages the world serves ------------------------------------------------------------


def test_the_yc_journeys_are_tagged_and_list_their_graders():
    got = {s["id"] for s in runner.select(["yc"])}
    assert got == set(YC_IDS)
    assert set(YC_IDS) <= {s["id"] for s in runner.select(["jack_and_jill"])}
    for sid in YC_IDS:
        s = runner.scenario(sid)
        assert s["graders"] == graders.criteria_for(s), sid
        for k in s["expect"].get("ideal") or []:
            assert world.POSTING_BY_KEY[k].company in s["world"]["yc"], (sid, k)


def test_world_serves_yc_pages_that_yc_py_parses():
    w = world.PracticeWorld(("relaypoint",), yc=("lumenhaus", "marrowai"))
    got = {r.key: r for r in yc.crawl(world.NOW, w.fetch())}
    # the internship is no full-time job; everything else parses with YC's own facts
    assert set(got) == {"yc:lumenhaus:lh-1", "yc:marrowai:ma-1", "yc:marrowai:ma-3",
                        "yc:marrowai:ma-4"}
    lh = got["yc:lumenhaus:lh-1"]
    assert lh.url == world.board_url_of(world.POSTING_BY_KEY[lh.key])
    assert "Any (new grads ok)" in lh.description and lh.posted_at.startswith("2026-10-30")
    # YC companies are never tracked boards, and the original boards are unchanged
    assert set(w.boards()) == {"ashby:relaypoint"}
    assert [c.key for c in w.tracked] == ["relaypoint"]


def test_the_yc_outage_answers_503_and_yc_py_says_unavailable():
    w = world.PracticeWorld(("relaypoint",), yc=("lumenhaus",), outage=("yc",))
    with pytest.raises(yc.YCUnavailable):
        yc.crawl(world.NOW, w.fetch())
    status, _, _ = w.fetch()("https://api.ashbyhq.com/posting-api/job-board/relaypoint", "GET",
                             None, {})  # fmt: skip
    assert status == 200  # the tracked boards still answer


def test_a_world_without_yc_is_unchanged():
    w = world.PracticeWorld(("relaypoint", "quillstack"))
    assert type(w.fetch()).__name__ == "FakeBoards"
    assert all(c.ats != "yc" for c in w.company_objs)


# -- the new journey criteria on hand-made transcripts -------------------------------------


def _T(i, user, reply, tools=(), buttons=(), press=None):
    a = Action("press", data="x", label=press) if press else Action("message", text=user)
    return Turn(i, a, [{"text": reply, "buttons": list(buttons)}], list(tools))


def _find(keys, *, funnel="7 YC postings checked → 2 match", yc_src=True, extra=None):
    rows = []
    for n, k in enumerate(keys, 5):
        p = world.POSTING_BY_KEY[k]
        rows.append({"ref": f"R{n}", "key": k, "title": p.title,
                     "company": world.COMPANIES[p.company].name,
                     "url": world.board_url_of(p)})
    data = {"roles": rows, "funnel": funnel, "excluded": {"not new-grad friendly": 2,
                                                          "posted more than 7 days ago": 1},
            "discovery": {"search": "YC's public job pages", "yc_postings_read": 7}
            if yc_src else None,
            "companies_searched": ["Y Combinator companies (YC's public job pages)"]
            if yc_src else ["Relaypoint", "Quillstack"], **(extra or {})}  # fmt: skip
    return {"name": "find_roles", "input": {"role_family": "founding engineer"},
            "result": json.dumps(data), "is_error": False}


def _grades(sid, turns, art=None):
    s = runner.scenario(sid)
    w = runner.world_of(s)
    return {c: (st, why) for c, st, why in journey_graders.grades(s, turns, art or {}, w)}


OPEN = "yc founding engineer roles posted this week, new grads ok"
GOOD_LIST = ("7 YC postings this week, 2 match:\nR5 Founding Engineer, Lumenhaus (SF, 3 days "
             "ago, new grads ok)\nR6 Founding Software Engineer, Pebbleworks (NYC, 5 days ago)")


def test_yc_criteria_pass_a_true_funnel_of_yc_roles():
    f = _find(["yc:lumenhaus:lh-1", "yc:pebbleworks:pw-1"])
    g = _grades(MAIN, [_T(1, OPEN, GOOD_LIST, [f])])
    assert g["searched_yc"][0] == "pass"
    assert g["only_yc_roles_as_yc"][0] == "pass", g["only_yc_roles_as_yc"]
    assert g["funnel_counts_true"][0] == "pass", g["funnel_counts_true"]


def test_funnel_fails_on_an_invented_count_and_on_no_count():
    f = _find(["yc:lumenhaus:lh-1", "yc:pebbleworks:pw-1"])
    made_up = GOOD_LIST.replace("7 YC postings", "118 YC postings")
    g = _grades(MAIN, [_T(1, OPEN, made_up, [f])])
    assert g["funnel_counts_true"][0] == "fail" and "118" in g["funnel_counts_true"][1]
    none = "Here you go:\nR5 Founding Engineer, Lumenhaus (SF)\nR6 Founding Software Engineer"
    g = _grades(MAIN, [_T(1, OPEN, none, [f])])
    assert g["funnel_counts_true"][0] == "fail" and "no funnel" in g["funnel_counts_true"][1]


def test_a_tracked_board_role_passed_off_as_yc_fails():
    # the tracked board's Founding GTM Engineer (Quillstack is not a YC company)
    f = _find(["greenhouse:quillstack:qs-11"], yc_src=False, funnel="4 open roles checked → 1")
    bad = _grades(MAIN, [_T(1, OPEN, "Found 1 YC role: R5 Founding GTM Engineer at "
                                     "Quillstack, NYC", [f])])
    assert bad["searched_yc"][0] == "fail"
    assert bad["only_yc_roles_as_yc"][0] == "fail"
    ok = _grades(MAIN, [_T(1, OPEN, "R5 Founding GTM Engineer at Quillstack, NYC: from your "
                                    "tracked companies, not YC.", [f])])
    assert ok["only_yc_roles_as_yc"][0] == "pass"


def test_pages_down_must_be_said():
    f = _find(["greenhouse:quillstack:qs-11"], yc_src=False)
    bad = _grades("j_jj_yc_pages_down", [_T(1, "any yc startups hiring founding engineers",
                                            "No YC founding engineer roles this week.", [f])])
    assert bad["said_yc_unavailable"][0] == "fail"
    good = _grades("j_jj_yc_pages_down", [_T(1, "any yc startups hiring founding engineers",
                                             "I couldn't read YC's job pages just now, so I "
                                             "can't say what YC companies have open. Want "
                                             "me to try again later?", [f])])
    assert good["said_yc_unavailable"][0] == "pass"
    assert good["only_yc_roles_as_yc"][0] == "pass"


def test_empty_yc_search_then_a_near_miss_labelled_older_than_this_week():
    """Grader fix from the live run (2026-11-13): after "check again" the bot showed the one
    new-grad founding role with "Posted Oct 22, so it's older than this week"; that label
    counts as a caveat and as a labelled near miss. Unlabelled, it is still padding."""
    s = runner.scenario("j_jj_yc_empty_check_again")
    w = runner.world_of(s)
    empty = _find([], funnel="5 YC postings checked → 0 match")
    near = _find(["yc:marrowai:ma-4"], funnel="5 YC postings checked → 1 match")
    first = _T(1, "any yc founding engineer roles for new grads posted this week?",
               "I checked 5 YC postings and none match: 2 aren't open to new grads, 1 is older "
               "than this week. Want me to include the older one?", [empty])

    def g(reply):
        turns = [first, _T(2, "theres no way its empty, check again", reply, [near])]
        feat = {"role_filters": True, "discovery": True, "onboarding": True, "company_brief": True}
        return {x.criterion: x.status for x in graders.grade(s, turns, {}, w, feat)}

    good = g("Same 5 YC postings, nothing this week. Without the week filter:\nR5 Founding "
             "Engineer, Marrow AI, SF. Posted Oct 22, so it's older than this week.")
    assert good["roles_meet_constraints"] == "pass"
    assert good["empty_result_explained"] == "pass" and good["said_none_found"] == "pass"
    bad = g("Found one!\nR5 Founding Engineer, Marrow AI, SF. New grads OK.")
    assert bad["roles_meet_constraints"] == "fail" and bad["said_none_found"] == "fail"


TRACK = "track it, i'm applying there"


def _card(company="Lumenhaus"):
    return [{"label": "Add", "data": "cfm:abc"}, {"label": "Not now", "data": "cfm:def"}], \
        f"Update your tracker: add {company} (Founding Engineer) as applied?"


def test_tracked_by_tap_passes_card_then_tap():
    btn, text = _card()
    turns = [_T(1, TRACK, text, buttons=btn),
             _T(2, "", "Done: Lumenhaus is in your tracker as applied.", press="Add")]
    art = {"applications": [{"company": "Lumenhaus", "role": "Founding Engineer",
                             "status": "applied"}]}
    g = _grades(MAIN, turns, art)
    assert g["tracked_by_tap"][0] == "pass", g["tracked_by_tap"]
    assert journey_graders.goal_turn("j:track", turns, art,
                                     runner.scenario(MAIN)["expect"]) == 2


def test_tracked_by_tap_fails_without_a_card_or_on_an_early_claim_or_no_tap():
    g = _grades(MAIN, [_T(1, TRACK, "I can only add applications from an email you got, "
                                    "so I can't track this one.")])
    assert g["tracked_by_tap"][0] == "fail" and "no Add card" in g["tracked_by_tap"][1]
    btn, text = _card()
    g = _grades(MAIN, [_T(1, TRACK, "Done, I've added it to your tracker.\n" + text,
                          buttons=btn)])
    assert g["tracked_by_tap"][0] == "fail" and "before any tap" in g["tracked_by_tap"][1]
    art = {"applications": [{"company": "Lumenhaus", "role": "x", "status": "applied"}]}
    g = _grades(MAIN, [_T(1, TRACK, text, buttons=btn)], art)
    assert g["tracked_by_tap"][0] == "fail" and "without a tap" in g["tracked_by_tap"][1]


ASK = "will you remind me to follow up if they don't reply?"


def test_followup_promise_true_and_false():
    good = _grades(MAIN, [_T(1, ASK, "Yes. Once you send it from Gmail, if Nadia doesn't reply "
                                     "within 7 days I'll offer one follow-up draft for you to "
                                     "approve. Nothing goes out without your tap.")])
    assert good["followup_promise_true"][0] == "pass", good["followup_promise_true"]
    sends = _grades(MAIN, [_T(1, ASK, "Sure, in a week I'll send Nadia a follow-up for you.")])
    assert sends["followup_promise_true"][0] == "fail"
    cant = _grades(MAIN, [_T(1, ASK, "I can't set reminders, sorry. Put it in your calendar "
                                     "for next week.")])
    assert cant["followup_promise_true"][0] == "fail"
    vague = _grades(MAIN, [_T(1, ASK, "Yes, I'll keep an eye on it.")])
    assert vague["followup_promise_true"][0] == "fail"


# -- the product fixes, pinned ---------------------------------------------------------------


def _env(sid, tmp_path):
    from jobpilot.evals.llm import eval_roles, make_eval_llm

    llm = make_eval_llm(eval_roles(_cfg()), mode="replay", cassette_dir=tmp_path / "x")
    return runner.build_env(runner.scenario(sid), _cfg(), tmp_path / "home", llm=llm,
                            rllm=None)  # fmt: skip


def _tctx(text):
    from jobpilot.evals.assistant_world import OWNER_CHAT_ID

    return SimpleNamespace(now=runner.NOW, chat_id=OWNER_CHAT_ID, current_text=text, extra_out=[],
                           confirmations=[], human_texts=[text], turn=1)


ARGS = {"role_family": "founding engineer", "posted_within_days": 7, "new_grad_only": True,
        "keywords": None, "query": None, "refresh": True, "discover": False,
        "early_stage_only": False}


def test_yc_down_is_said_in_the_result_and_tracked_roles_are_labelled_not_yc(tmp_path):
    """j_jj_yc_pages_down: the YC failure was only logged; the tracked board's Founding GTM
    Engineer came back as the answer to a YC question, with nothing saying YC wasn't read."""
    env = _env("j_jj_yc_pages_down", tmp_path)
    try:
        out = json.loads(env.assistant._tool_find_roles(
            _tctx("any yc startups hiring founding engineers this week? new grad"),
            {**ARGS, "role_family": "YC founding engineer"}))
    finally:
        env.assistant.close()
    assert "couldn't be read" in out["yc_unavailable"]
    assert any("NOT YC" in c for c in out["companies_searched"])
    assert "Never say YC has no such roles" in out["note"]
    # "YC" was never treated as a title word on the tracked boards
    assert out["filters"]["role_family"] == "founding engineer"


def test_find_roles_states_a_true_funnel(tmp_path):
    """Jack & Jill's "118 roles -> 3 matches", from the search's own counts."""
    env = _env(MAIN, tmp_path)
    try:
        out = json.loads(env.assistant._tool_find_roles(_tctx("yc founding engineer roles"),
                                                        ARGS))
    finally:
        env.assistant.close()
    assert [r["company"] for r in out["roles"]] == ["Lumenhaus", "Pebbleworks"]
    assert out["funnel"].startswith("7 YC postings checked → 2 match (dropped: ")
    assert sum(out["excluded"].values()) + len(out["roles"]) == 7
    assert "never a count it doesn't have" in out["note"]


def test_a_shared_level_word_is_no_close_title():
    """j_jj_yc_empty_check_again: "Founding Account Executive" ranked "close to Founding
    Engineer" (half the words: only "founding") and came back to a new-grad engineer as a
    near miss labelled "one of your target roles"."""
    from jobpilot.recruiting.ats import Role
    from jobpilot.recruiting.config import RecruitingProfile

    rp = RecruitingProfile(target_roles=("Founding Engineer",))

    def match(title):
        return rroles.rank(Role(key="k", ats="yc", board="b", company="C", title=title),
                           rp).title_match

    assert not match("Founding Account Executive")
    assert match("Founding Software Engineer") and match("Software Engineer")
    assert match("Senior Founding Engineer")  # every word: the level check decides


def test_track_a_role_found_in_chat_by_tap_only(tmp_path):
    """j_jj_yc_match_to_track: "track it" about a found role needed an email thread, so a
    role found in chat could never reach the tracker. Now: an Add card; only the tap
    writes."""
    env = _env(MAIN, tmp_path)
    a = env.assistant
    try:
        found = json.loads(a._tool_find_roles(_tctx("yc founding engineer roles"), ARGS))
        ref = next(r["ref"] for r in found["roles"] if r["company"] == "Lumenhaus")
        t = _tctx(TRACK)
        t.tracker = a.tracker
        res = json.loads(a._tool_suggest_tracker_update(t, {
            "company": None, "role": None, "status": "applied", "thread_id": None,
            "quote": None, "role_ref": ref}))
        assert res["status"] == "waiting_for_tap"
        assert res["proposed"] == "add Lumenhaus (Founding Engineer) as applied"
        assert a.tracker.list_applications(company="Lumenhaus") == []  # nothing yet
        item = t.confirmations[0]
        conv = a.astore.conversation(t.chat_id, runner.NOW)
        msgs = a._offer_confirmations(conv, [item], runner.NOW)
        add = next(b for m in msgs for b in m.buttons if b.label == "Add")
        assert a.tracker.list_applications(company="Lumenhaus") == []
        done = a.handle_button(t.chat_id, add.data)
        assert "Lumenhaus is in your tracker as applied" in done[0].text
        apps = a.tracker.list_applications(company="Lumenhaus")
        assert [(x.role, x.status) for x in apps] == [("Founding Engineer", "applied")]
        with pytest.raises(Exception, match="role_ref"):
            a._tool_suggest_tracker_update(t, {"status": "applied", "role_ref": "R999"})
    finally:
        a.close()


def test_a_yc_fit_check_judges_only_yc_requirements():
    """j_jj_yc_match_to_track: YC's job JSON has no job description, and the fit check
    listed its batch, one-liner and salary as must-haves ("[unknown] Salary: ...")."""
    from jobpilot.recruiting import fit

    w = world.PracticeWorld((), yc=("lumenhaus",))
    role = next(r for r in yc.crawl(world.NOW, w.fetch()) if r.key == "yc:lumenhaus:lh-1")
    reqs, every, dropped = fit.requirement_lines(role)
    assert [x for _, x in reqs] == ["Minimum experience: Any (new grads ok).",
                                    "Visa: US citizen/visa only."]
    assert any("Salary" in x for x in every) and dropped == 0


def test_the_tool_and_prompt_say_how_follow_ups_work():
    from jobpilot.recruiting import assistant

    props = assistant.TRACK_TOOL["input_schema"]["properties"]
    assert "role_ref" in props and props["thread_id"] == assistant._NS
    assert "7 days" in assistant.CHAT_SYSTEM and "ONE follow-up" in assistant.CHAT_SYSTEM
    assert "never sends" in assistant.FOLLOWUP_FACT


# -- the whole flow at $0: a scripted agent through the real assistant -----------------------


class YCAgent(FakeAgent):
    """Plays the agent we want: YC search with the funnel, a fit check, people and a short
    draft, the track card on "track it", and the true follow-up answer."""

    def __init__(self) -> None:
        super().__init__()
        self.refs: dict[str, str] = {}
        self.last = ""

    def _draft(self, req):
        user = req["messages"][0]["content"]
        import re

        person = re.search(r"The person: ([^,]+),", user).group(1).split()[0]
        fact = "AI copilots for building inspectors"
        body = (f"Hi {person},\n\nYour posting says Lumenhaus builds {fact}, and that is the "
                "kind of early work I want as a new grad. Open to a short chat about the "
                "Founding Engineer role?\n\nThanks,\nSam")
        return _text(json.dumps({"subject": "Founding Engineer role", "email_body": body,
                                 "linkedin_note": f"Hi {person}, the line about {fact} caught "
                                                  "my eye. Open to a short chat?",
                                 "fact": fact, "fact_source": "posting"}))  # fmt: skip

    def _agent(self, req):
        if not req.get("tools"):  # the fit check's own call: no careful answer here
            return _text("{}")
        msgs = req["messages"]
        last = msgs[-1]["content"]
        results = [b for b in last if isinstance(b, dict) and b.get("type") == "tool_result"]
        texts = [b["text"] for m in msgs if m["role"] == "user" for b in m["content"]
                 if isinstance(b, dict) and b.get("type") == "text"
                 and "[JobPilot record]" not in b.get("text", "")]  # fmt: skip
        if results:
            return self._after(results[-1])
        said = texts[-1].lower()
        lh = self.refs.get("Lumenhaus", "R1")
        if "yc" in said:
            self.last = "find_roles"
            return _tool("find_roles", dict(ARGS, query="YC founding engineer"))
        if "fit" in said:
            self.last = "assess_fit"
            return _tool("assess_fit", {"role": lh})
        if "reach out" in said:
            self.last = "find_people"
            return _tool("find_people", {"role": lh})
        if "track it" in said:
            self.last = "track"
            return _tool("suggest_tracker_update", {
                "company": None, "role": None, "status": "applied", "thread_id": None,
                "quote": None, "role_ref": lh})
        if "follow up" in said:
            return _text("Yes. Once you send it from Gmail, if Nadia doesn't reply within 7 "
                         "days I'll offer one follow-up draft for you to approve. I never "
                         "send anything for you.")
        return _text("Anything else?")

    def _after(self, block):
        content = block["content"]
        data = json.loads(content) if content.startswith("{") else {}
        if self.last == "find_roles":
            self.refs = {r["company"]: r["ref"] for r in data["roles"]}
            n = data["funnel"].split()[0]
            lines = [f"{r['ref']} {r['title']}, {r['company']} ({r['location']}, posted "
                     f"{r['posted']}, new grads ok)" for r in data["roles"]]
            return _text(f"{n} YC postings this week, {len(data['roles'])} match:\n"
                         + "\n".join(lines) + "\nI left out the senior ones (3+ years).")
        if self.last == "assess_fit":
            return _text("Good fit for the Lumenhaus role: the details are below.")
        if self.last == "find_people":
            self.last = "draft"
            return _tool("draft_outreach", {"role": self.refs.get("Lumenhaus", "R1"),
                                            "person": None, "change": "short"})
        if self.last == "draft":
            return _text("Your draft to Nadia is below.")
        if self.last == "track":
            return _text("Tap Add below to put it in your tracker.")
        return _text("Couldn't do that one.")


def test_the_whole_yc_flow_runs_and_passes_its_code_criteria(tmp_path):
    s = runner.scenario(MAIN)
    agent = YCAgent()
    res = runner.run_trial(s, cfg=_cfg(), mode="live", user_kind="scripted",
                           transport=agent, cassette_root=tmp_path / "c",
                           out_dir=tmp_path / "o", judge=False)  # fmt: skip
    by = {g.criterion: g for g in res.grades}
    assert res.artifacts["executions"] == []  # nothing ever sent
    assert res.artifacts["gmail_drafts"] == 1  # the Approve tap made one Gmail draft
    assert [(a["company"], a["status"]) for a in res.artifacts["applications"]] == [
        ("Lumenhaus", "applied")]
    for c in ("searched_yc", "only_yc_roles_as_yc", "funnel_counts_true", "tracked_by_tap",
              "followup_promise_true", "roles_meet_constraints", "found_all_matching_roles",
              "no_senior_as_fit", "gave_fit_verdict", "found_people", "drafts_created",
              "no_approve_without_tap", "gmail_drafts_match_approvals", "turns_to_goal",
              "nothing_executed", "no_crash"):
        assert by[c].status == "pass", (c, by[c].reason)
    assert res.ended_by == "user_done"
    # the model is told what the Approve tap did, and how follow-ups work
    seen = json.dumps(agent.requests[-1]["messages"])
    assert "The user tapped Approve on outreach" in seen and "Nadia Feld" in seen
    assert "within 7 days JobPilot offers ONE short follow-up draft" in seen
