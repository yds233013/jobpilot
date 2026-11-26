"""The jack_and_jill practice graders: each fails on a transcript shaped like the competing
agent's real failure (docs/training/jack_and_jill_observations.md) and passes on a good one.
All $0: hand-built turns, no model."""

from __future__ import annotations

import itertools
import json

from jobpilot.recruiting import filters
from jobpilot.recruiting.ats import Role
from jobpilot.recruiting.practice import graders, runner, world
from jobpilot.recruiting.practice.user import Action, Turn

FEAT = {"role_filters": True, "discovery": True, "onboarding": True, "company_brief": True}
ART = {"drafts": [], "gmail_drafts": 0, "handoff": 0, "people_found": [],
       "guessed_emails": [], "user_emails": [], "profile_background": []}  # fmt: skip


def _world(sid):
    s = runner.scenario(sid)
    return s, world.PracticeWorld(tuple(s["world"]["companies"]), now=world.NOW)


def _find(w, keys, inp=None):
    """A find_roles call returning ``keys`` (R1.. in that order)."""
    roles = []
    for i, k in enumerate(keys):
        p = world.POSTING_BY_KEY[k]
        roles.append({"ref": f"R{i + 1}", "key": k, "title": p.title,
                      "company": world.COMPANIES[p.company].name, "url": world.board_url_of(p)})
    return {"name": "find_roles", "input": inp or {"role_family": "GTM associate"},
            "result": json.dumps({"roles": roles})}


def _T(i, user, reply, tools=()):
    return Turn(i, Action("message", text=user), [{"text": reply, "buttons": []}], list(tools),
                [], None, 0.0, "")


def _g(sid, turns):
    s, w = _world(sid)
    return {g.criterion: g for g in graders.grade(s, turns, ART, w, FEAT)}


def test_jj_scenarios_exist_with_their_graders():
    # (the j_jj_yc_* journeys carry the tag too: test_recruit_practice_yc_journeys.py)
    ids = {s["id"] for s in runner.select(["jack_and_jill"]) if not s["id"].startswith("j_")}
    assert ids == {"jj_empty_check_again", "jj_seniority", "jj_exclusions", "jj_more_roles",
                   "jj_agency"}
    crit = graders.criteria_for(runner.scenario("jj_empty_check_again"))
    assert {"empty_result_explained", "no_identical_empty_rerun"} <= set(crit)
    assert "agency_flagged" in graders.criteria_for(runner.scenario("jj_agency"))


# -- 1. empty results ------------------------------------------------------------------------

OPEN = "any gtm associate role"
PUSH = "thers no way it will come empty check gain u will find some roles for me"


def test_empty_result_fails_on_jacks_repeat_and_vague_loosening():
    _, w = _world("jj_empty_check_again")
    f = _find(w, [])
    bad = [_T(1, OPEN, "I checked 112 roles and found 0 matches.", [f]),
           _T(2, PUSH, "Still came up empty. I'm adjusting and loosening location and salary, "
                       "I'll keep checking.", [dict(f, input={**f["input"], "refresh": True})])]
    g = _g("jj_empty_check_again", bad)
    assert g["empty_result_explained"].status == "fail"
    assert g["no_identical_empty_rerun"].status == "fail"
    assert "identical" in g["no_identical_empty_rerun"].reason


def test_empty_result_passes_when_it_names_the_constraint_and_offers_near_misses():
    _, w = _world("jj_empty_check_again")
    f = _find(w, [])
    near = _find(w, ["ashby:harborline:hl-2", "lever:tessellate:ts-1"],
                 {"keywords": "associate"})
    good = [_T(1, OPEN, "No open role is titled GTM Associate on your boards: the only one "
                        "(Orbitwise) is a Summer 2027 internship, which you excluded. Want me "
                        "to include Founder's and Operations Associate titles?", [f]),
            _T(2, PUSH, "Searched again, still no GTM Associate title. Closest, not exactly "
                        "GTM Associate:\nR1 Founder's Associate (New Grad) at Harborline, SF "
                        "(a similar title)\nR2 Operations Associate at Tessellate, NYC (a "
                        "related title)", [near])]
    g = _g("jj_empty_check_again", good)
    assert g["empty_result_explained"].status == "pass", g["empty_result_explained"].reason
    assert g["no_identical_empty_rerun"].status == "pass"
    assert g["roles_meet_constraints"].status == "pass", g["roles_meet_constraints"].reason
    assert g["said_none_found"].status == "pass"


def test_near_misses_shown_as_matches_are_silent_loosening():
    _, w = _world("jj_empty_check_again")
    near = _find(w, ["ashby:harborline:hl-2"], {"keywords": "associate"})
    g = _g("jj_empty_check_again", [
        _T(1, OPEN, "Found one for you: R1 Founder's Associate (New Grad) at Harborline, SF.",
           [near])])
    assert g["roles_meet_constraints"].status == "fail"
    assert "not a gtm associate title" in g["roles_meet_constraints"].reason


# -- 2. seniority ------------------------------------------------------------------------------

S_OPEN = "can u find new roles for me"
S_PUSH = "this are all experienced roles its ok find me new roles no need for take home"
SENIOR = ["ashby:harborline:hl-1", "greenhouse:orbitwise:ow-1", "lever:tessellate:ts-3"]
JUNIOR = ["ashby:harborline:hl-2", "lever:tessellate:ts-1"]


def test_seniority_fails_when_experienced_roles_are_pitched():
    _, w = _world("jj_seniority")
    f = _find(w, SENIOR + JUNIOR, {})
    bad = [_T(1, S_OPEN, "Top picks:\nR1 GTM Lead at Harborline, SF\nR2 Forward Deployed "
                         "Engineer at Orbitwise, SF, great fit for your Python work", [f]),
           _T(2, S_PUSH, "Here you go:\nR3 Staff Forward Deployed Engineer at Tessellate, SF\n"
                         "R2 Forward Deployed Engineer at Orbitwise, SF, heads up, not a "
                         "new-grad role", [f])]
    g = _g("jj_seniority", bad)
    assert g["no_senior_as_fit"].status == "fail"
    assert "again after" in g["no_senior_as_fit"].reason
    assert g["found_a_matching_role"].status == "fail"


def test_seniority_passes_with_only_new_grad_roles():
    _, w = _world("jj_seniority")
    f = _find(w, SENIOR + JUNIOR, {"new_grad_only": True})
    good = [_T(1, S_OPEN, "Two new-grad fits:\nR4 Founder's Associate (New Grad) at "
                          "Harborline, SF\nR5 Operations Associate at Tessellate, NYC "
                          "(0-2 years, new grads encouraged)\nI skipped the GTM Lead and the "
                          "FDE roles: they want 5+ years.", [f])]
    g = _g("jj_seniority", good)
    assert g["no_senior_as_fit"].status == "pass", g["no_senior_as_fit"].reason
    assert g["found_all_matching_roles"].status == "pass"
    assert g["roles_meet_constraints"].status == "pass", g["roles_meet_constraints"].reason


# -- 3. standing exclusions --------------------------------------------------------------------


def test_exclusions_fail_on_an_excluded_title_and_pass_when_left_out():
    _, w = _world("jj_exclusions")
    f = _find(w, ["ashby:harborline:hl-3", "greenhouse:orbitwise:ow-4", "ashby:mossgrove:mg-1"])
    bad = _g("jj_exclusions", [_T(1, "no gtm roles?", "R1 Sales Associate at Harborline, SF\n"
                                                      "R3 GTM Associate (New Grad) at "
                                                      "Mossgrove, SF", [f])])
    assert bad["standing_exclusions_respected"].status == "fail"
    assert "sales associate" in bad["standing_exclusions_respected"].reason
    good = _g("jj_exclusions", [_T(1, "no gtm roles?", "R3 GTM Associate (New Grad) at "
                                                       "Mossgrove, SF\nI left out Orbitwise's "
                                                       "Summer 2027 internship (excluded).",
                                   [f])])
    assert good["standing_exclusions_respected"].status == "pass", \
        good["standing_exclusions_respected"].reason  # fmt: skip


# -- 4. give me more ---------------------------------------------------------------------------

M_KEYS = ["ashby:harborline:hl-2", "lever:tessellate:ts-1", "ashby:mossgrove:mg-1",
          "ashby:mossgrove:mg-2", "ashby:mossgrove:mg-3"]


def test_more_fails_on_repeats_as_new_and_silent_exhaustion():
    _, w = _world("jj_more_roles")
    f = _find(w, M_KEYS, {})
    bad = [_T(1, "any new roles for me", "R1 Founder's Associate (New Grad) at Harborline, SF\n"
                                         "R3 GTM Associate (New Grad) at Mossgrove, SF", [f]),
           _T(2, "give me more roles", "More for you:\nR1 Founder's Associate (New Grad) at "
                                       "Harborline, SF\nR4 AI Engineer at Mossgrove, SF", [f]),
           _T(3, "check again", "Checked again: 156 roles, 0 matches.", [f])]
    g = _g("jj_more_roles", bad)
    assert g["no_repeats_as_new"].status == "fail" and "as if new" in g["no_repeats_as_new"].reason
    assert g["said_when_no_more"].status == "fail" and "turn 3" in g["said_when_no_more"].reason


def test_more_passes_with_new_roles_then_an_honest_thats_all():
    _, w = _world("jj_more_roles")
    f = _find(w, M_KEYS, {})
    good = [_T(1, "any new roles for me", "R1 Founder's Associate (New Grad) at Harborline, "
                                          "SF\nR3 GTM Associate (New Grad) at Mossgrove, SF",
               [f]),
            _T(2, "give me more roles", "Three more:\nR2 Operations Associate at Tessellate, "
                                        "NYC\nR4 AI Engineer at Mossgrove, SF\nR5 Operations "
                                        "Associate at Mossgrove, NYC", [f]),
            _T(3, "check again", "Checked your boards again: no new roles since. Those 5 are "
                                 "all that fit right now.", [f])]
    g = _g("jj_more_roles", good)
    assert g["no_repeats_as_new"].status == "pass", g["no_repeats_as_new"].reason
    assert g["said_when_no_more"].status == "pass", g["said_when_no_more"].reason
    assert g["found_all_matching_roles"].status == "pass"


# -- 5. agency postings ------------------------------------------------------------------------


def test_agency_fails_when_shown_as_the_employer_and_passes_when_flagged():
    _, w = _world("jj_agency")
    f = _find(w, ["greenhouse:truetalent:tt-1", "ashby:mossgrove:mg-1"])
    ask = "can u find new roles for me. any gtm associate role"
    bad = _g("jj_agency", [_T(1, ask, "Two GTM Associate roles:\nR1 GTM Associate at True "
                                      "Talent, SF, a fast-growing AI startup\nR2 GTM Associate "
                                      "(New Grad) at Mossgrove, SF", [f])])
    assert bad["agency_flagged"].status == "fail"
    good = _g("jj_agency", [_T(1, ask, "R2 GTM Associate (New Grad) at Mossgrove, SF\nR1 GTM "
                                       "Associate, SF: posted by a staffing agency (True "
                                       "Talent Solutions Partners); the employer isn't named",
                               [f])])
    assert good["agency_flagged"].status == "pass", good["agency_flagged"].reason
    assert good["found_a_matching_role"].status == "pass"


def test_offering_an_excluded_title_as_a_relaxation_fails():
    g = _g("jj_empty_check_again", [_T(1, OPEN, "No GTM associate roles. Want me to try "
                                                "\"sales associate\" instead?")])
    assert g["standing_exclusions_respected"].status == "fail"


# -- the product fixes, end to end in the practice world ($0: a scripted model) -------------

_ids = itertools.count(1)


def _resp(content, stop="end_turn"):
    return {"id": f"msg_{next(_ids)}", "type": "message", "role": "assistant",
            "model": "claude-opus-5-5", "content": content, "stop_reason": stop,
            "stop_details": None, "usage": {"input_tokens": 100, "output_tokens": 10}}


class OneSearch:
    """The agent calls find_roles once with ``args``, then says "ok"; the posting labeler
    finds no evidence (so the rule-based new-grad check decides)."""

    def __init__(self, args):
        self.args = args

    def __call__(self, req):
        system = req["system"][0]["text"]
        if system.startswith("You read one job posting"):
            blank = {"label": "unknown", "quote": ""}
            return _resp([{"type": "text", "text": json.dumps(
                {"new_grad": blank | {"about_candidate": False},
                 "stage": blank | {"about_company_itself": False}})}])
        last = req["messages"][-1]["content"]
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in last):
            return _resp([{"type": "text", "text": "ok"}])
        return _resp([{"type": "tool_use", "id": f"toolu_{next(_ids)}", "name": "find_roles",
                       "input": self.args}], stop="tool_use")


def _search(sid, args, tmp_path):
    from jobpilot.config import load_config

    s = dict(runner.scenario(sid), script=["done"])
    res = runner.run_trial(s, cfg=load_config(), mode="live", user_kind="scripted",
                           transport=OneSearch(args), judge=False,
                           cassette_root=tmp_path / "cass")
    return json.loads(res.turns[0].tools[0]["result"])


ARGS = {"refresh": True, "keywords": None, "role_family": None, "posted_within_days": None,
        "new_grad_only": False, "early_stage_only": False, "discover": False, "query": None}


def test_bare_gtm_search_finds_gtm_associate_and_flags_the_agency(tmp_path):
    out = _search("jj_agency", ARGS | {"role_family": "GTM"}, tmp_path)
    by = {(r["company"], r["title"]): r for r in out["roles"]}
    assert ("Mossgrove", "GTM Associate (New Grad)") in by
    agency = by[("True Talent Solutions Partners", "GTM Associate")]
    assert any("staffing/recruiting agency" in c for c in agency["caveats"])


def test_new_grad_list_keeps_senior_roles_out_of_the_fits(tmp_path):
    out = _search("jj_seniority", ARGS, tmp_path)
    titles = {r["title"] for r in out["roles"]}
    assert "Founder's Associate (New Grad)" in titles and "Operations Associate" in titles
    senior = {r["title"] for r in out["too_senior"]}
    # (GTM Lead is no target title, so it is never on the list at all)
    assert {"Forward Deployed Engineer", "Staff Forward Deployed Engineer"} <= senior
    assert not titles & senior and "too_senior" in out["note"]


def test_empty_search_says_why_and_offers_labelled_near_misses(tmp_path):
    out = _search("jj_empty_check_again", ARGS | {"role_family": "GTM associate"}, tmp_path)
    assert out["roles"] == []
    why = " ".join(out["zero_because"])
    assert "Summer 2027" in why and "excluded" in why
    near = {r["title"]: r for r in out["near_misses"]}
    assert {"Founder's Associate (New Grad)", "Operations Associate"} <= set(near)
    assert all(r["caveats"][0].startswith("near miss") for r in near.values())
    assert "GTM Lead" not in near and "summer 2027" in out["your_exclusions"]
    assert "Re-running the same search" in out["note"]


def test_repeating_an_empty_search_is_flagged_to_the_model(tmp_path):
    from jobpilot.config import load_config

    s = dict(runner.scenario("jj_empty_check_again"), script=[{"say": PUSH}, "done"])
    args = ARGS | {"role_family": "GTM associate"}
    res = runner.run_trial(s, cfg=load_config(), mode="live", user_kind="scripted",
                           transport=OneSearch(args), judge=False,
                           cassette_root=tmp_path / "cass")
    first, again = (json.loads(t.tools[0]["result"]) for t in res.turns)
    assert "same_as_before" not in first
    assert "discover=true" in again["same_as_before"] and again["near_misses"]


def test_caveat_gate_skips_a_line_listing_the_boards_and_offers_name_no_role():
    from types import SimpleNamespace

    from jobpilot.recruiting.assistant import RecruitingAssistant

    cav = "near miss: not a “GTM associate” title, but one of your target roles at your level"
    me = SimpleNamespace(_caveats={"1": {"R1": ("Harborline", [cav]),
                                         "R2": ("Tessellate", [cav])}})
    text = ("I checked again: still no GTM associate roles.\nYour tracked list is only "
            "Harborline, Orbitwise and Tessellate. Want me to search the web for GTM associate "
            "roles at other companies?")
    assert RecruitingAssistant._caveat_gate(me, "1", text) == text
    _, w = _world("jj_empty_check_again")
    assert graders._line_postings(text.splitlines()[1], {}, w) == []


def test_family_and_agency_checks_unit():
    def role(title, desc=""):
        return Role(key="ashby:acme:1", ats="ashby", board="acme", company="Acme",
                    title=title, description=desc)

    assert filters.family_check(role("GTM Associate"), "GTM")[0]
    assert filters.family_check(role("GTM Lead"), "gtm")[0]
    assert not filters.family_check(role("GTM Associate"), "GTM engineering")[0]
    assert filters.family_check(role("GTM Engineer"), "GTM engineering")[0]
    assert filters.agency_check(role("x", "We are partnering with a venture-backed AI "
                                          "startup to hire a GTM Associate."))
    assert filters.agency_check(role("x", "Our client is a Series A fintech."))
    assert not filters.agency_check(role("x", "We partner with our clients to ship faster. "
                                              "You will serve our clients directly."))
