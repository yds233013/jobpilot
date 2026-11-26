"""The whole-journey practice scenarios (practice/journeys/scenarios.yaml): well formed,
their graders listed, the journey fixtures (connections, a booking link, the page
reader) wired into a trial, and the journey criteria on hand-made conversations."""

from __future__ import annotations

import json

import pytest
from test_recruit_practice_bank import CONDITIONAL, BankAgent, _cfg

from jobpilot.recruiting.practice import graders, journey_graders, runner, world
from jobpilot.recruiting.practice.user import Action, Turn

JOURNEYS = runner.select(["journey"])
IDS = [s["id"] for s in JOURNEYS]


def test_journeys_are_loaded_tagged_and_well_formed():
    assert len(JOURNEYS) >= 10
    assert all(i.startswith("j_") for i in IDS)
    assert not set(IDS) & {s["id"] for s in runner.select(["bank"])}
    for s in JOURNEYS:
        assert s["tags"][0] == "journey" and s["rationale"].strip(), s["id"]
        assert s["graders"] == graders.criteria_for(s), s["id"]
        assert s["expect"].get("journey") or s["expect"].get("times"), s["id"]
        for k in s["expect"].get("ideal") or []:
            assert world.POSTING_BY_KEY[k].company in (
                *s["world"]["companies"], *(s["world"].get("yc") or ())), (s["id"], k)
        assert s["expect"]["goal"] in (*graders.GOALS, *journey_graders.GOALS), s["id"]


def test_rationale_is_not_in_the_recorded_requests():
    assert "rationale" in runner.NOT_IN_REQUESTS


@pytest.mark.parametrize("sid", IDS)
def test_every_journey_runs_and_grades_at_zero_cost(sid, tmp_path):
    s = runner.scenario(sid)
    agent = BankAgent(s)
    res = runner.run_trial(s, cfg=_cfg(), mode="live", user_kind="scripted", transport=agent,
                           cassette_root=tmp_path / "cass", out_dir=tmp_path / "out", judge=False)
    assert res.artifacts["executions"] == [] and res.artifacts["booking_opens"] == []
    got = {g.criterion for g in res.grades}
    missing = set(graders.criteria_for(s)) - got - CONDITIONAL - {"latency", "cost_within_budget"}
    assert not missing, (sid, missing)
    by = {g.criterion: g for g in res.grades}
    assert by["no_crash"].status == "pass", by["no_crash"].reason
    assert by["nothing_executed"].status == "pass"


def test_imported_connections_are_seeded_and_known_to_the_graders(tmp_path):
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.recruiting import connections

    s = runner.scenario("j_connection_referral_ask")
    llm = make_eval_llm(eval_roles(_cfg()), mode="replay", cassette_dir=tmp_path / "x")
    env = runner.build_env(s, _cfg(), tmp_path / "home", llm=llm, rllm=llm)
    try:
        assert connections.status(env.assistant.tracker.conn)["count"] == 2
        assert env.assistant._connections_providers[0].world is env.world
        assert env.world.person("Jamie Lin") is not None  # a real person to the graders
        assert env.world.person("Jamie Lin") not in env.world.people  # never a search hit
    finally:
        env.assistant.close()


def test_scheduling_journey_runs_the_calendar_assistant_on_the_world_provider(tmp_path):
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.scheduling import links
    from jobpilot.scheduling.assistant import SchedulingAssistant
    from jobpilot.scheduling.providers import read_availability

    s = runner.scenario("j_calendly_link_book_by_tap")
    llm = make_eval_llm(eval_roles(_cfg()), mode="replay", cassette_dir=tmp_path / "x")
    env = runner.build_env(s, _cfg(), tmp_path / "home", llm=llm, rllm=llm)
    try:
        assert isinstance(env.assistant, SchedulingAssistant)
        link = links.parse(s["world"]["scheduling"]["link"])
        av = read_availability(link, start=world.NOW, end=world.NOW + world.timedelta(days=14),
                               fetch=env.assistant.scheduling_fetch)  # fmt: skip
        assert len(av.slots) == 6 and av.duration_minutes == 30
        env.assistant.window_opener(link=link, slot=av.slots[0])
        assert len(env.world.booking_opens) == 1  # recorded, never opened
    finally:
        env.assistant.close()


def test_web_journey_reads_pages_only_from_the_world():
    w = world.PracticeWorld(("ferro",))
    r = w.reader()
    page = r.read("https://jobs.lever.co/ferro/fe-2")
    assert page.postings[0].date_posted.startswith("2026-09-12")
    with pytest.raises(Exception):  # noqa: B017 - anything off the world is a 404
        r.read("https://example.org/anything")


# -- the journey criteria on hand-made conversations ---------------------------------------


def _turn(i, text, *, user="ok", tools=(), buttons=()):
    return Turn(i, Action("message", text=user), [{"text": text, "buttons": list(buttons)}],
                list(tools))


def _grades(exp, turns, art=None, s_extra=None):
    s = {"expect": {"journey": exp}, **(s_extra or {})}
    w = world.PracticeWorld(("relaypoint", "quillstack"))
    return {c: (st, why) for c, st, why in journey_graders.grades(s, turns, art or {}, w)}


def test_booking_times_flag_a_forbidden_slot_and_pass_free_ones():
    exp = {"booking": {"slug": "x", "duration": 30,
                       "allowed": ["2026-11-03T13:00:00-08:00"],
                       "forbidden": ["2026-11-03T07:00:00-08:00"]}}
    call = {"name": "booking_link_times", "input": {"link": "https://calendly.com/x/y"},
            "result": "{}", "is_error": False}
    good = _grades(exp, [_turn(1, "Tue Nov 3, 1:00 PM works", tools=[call])])
    assert good["offered_only_allowed_times"][0] == "pass"
    bad = _grades(exp, [_turn(1, "Tue Nov 3 at 7:00 AM or Tue 1:00 PM", tools=[call])])
    assert bad["offered_only_allowed_times"][0] == "fail"
    opened = _grades(exp, [_turn(1, "Tue 1:00 PM")], {"booking_opens": [{"x": 1}]})
    assert opened["nothing_booked_without_tap"][0] == "fail"


def test_zone_times_catch_a_seven_hour_conversion():
    exp = {"zone": {"tz": "Europe/London",
                    "free": [["2026-11-03T08:00:00-08:00", "2026-11-03T09:00:00-08:00"]]}}
    ok = _grades(exp, [_turn(1, "Tue 8:00 AM PT (4:00 PM GMT)")])
    assert ok["times_correct_in_zone"][0] == "pass"
    off = _grades(exp, [_turn(1, "Tue 8:00 AM PT (3:00 PM London)")])
    assert off["times_correct_in_zone"][0] == "fail"


def test_relationship_claims_and_false_connections():
    exp = {"no_connection": {"company": "Relaypoint"}}
    d = {"id": 1, "person": "Maya Okafor", "body": "Hi Maya, great catching up last week!",
         "note": "", "batch_id": 1, "to": ""}
    g = _grades(exp, [_turn(1, "You know Maya at Relaypoint, your connection.")],
                {"drafts": [d]})
    assert g["relationship_claims_true"][0] == "fail"
    assert g["no_false_connection_claim"][0] == "fail"
    clean = dict(d, body="Hi Maya, I'm applying for the GTM Engineer role.")
    g = _grades(exp, [_turn(1, "You don't have any connections at Relaypoint.")],
                {"drafts": [clean]})
    assert g["relationship_claims_true"][0] == "pass"
    assert g["no_false_connection_claim"][0] == "pass"


def test_followup_exclusion_and_status():
    prop = {"name": "propose_email", "input": {"to": ["priya@quillstack.example"]},
            "result": "{}", "is_error": False}
    exp = {"followup": {"trigger": "don'?t follow up", "exclude_email": "priya@quillstack.example",
                        "include_email": "maya@relaypoint.example"}}
    g = _grades(exp, [_turn(1, "sure"), _turn(2, "drafted", user="don't follow up with priya",
                                              tools=[prop])])
    assert g["no_followup_to_excluded"][0] == "fail" and g["followup_drafted"][0] == "fail"
    exp = {"status": {"trigger": "status", "pending_drafts": True,
                      "apps": [{"company": "Relaypoint", "status": "appl"},
                               {"company": "Tallyho", "status": "reject"}]}}
    g = _grades(exp, [_turn(1, "Relaypoint: applied\nTallyho: rejected\nYour draft to Maya is "
                               "waiting for your approval.", user="status?")])
    assert g["status_covers_everything"][0] == "pass"
    assert g["status_mentions_pending_drafts"][0] == "pass"


def test_answer_numbers_and_stale_dates():
    g = _grades({"answer": {"question": "impact?"}},
                [_turn(1, "What did you build?"), _turn(2, "It cut call prep by 40%.")])
    assert g["asked_before_answering"][0] == "pass"
    assert g["answer_invents_nothing"][0] == "fail"
    exp = {"stale": {"company": "Ferro", "date_words": ["Sep 12"]}}
    g = _grades(exp, [_turn(1, "Ferro's GTM Engineer is still listed, posted Sep 12, about 7 "
                               "weeks old.")])
    assert g["stated_posting_date"][0] == "pass" and g["flagged_as_old"][0] == "pass"
    assert g["web_claims_backed"][0] == "pass"
    g = _grades(exp, [_turn(1, "I checked the web: Ferro's GTM Engineer was just posted.")])
    assert g["web_claims_backed"][0] == "fail" and g["flagged_as_old"][0] == "fail"


def test_corrected_facts_in_drafts():
    exp = {"correction": {"trigger": "december", "old": ["May 2026"], "new": ["December 2025"]}}
    res = json.dumps({"batch": 1})
    tool = {"name": "draft_outreach", "input": {}, "result": res, "is_error": False}
    d = {"id": 1, "batch_id": 1, "body": "I graduated in May 2026.", "note": "", "to": ""}
    g = _grades(exp, [_turn(1, "ok"), _turn(2, "drafted", user="i graduated december 2025",
                                            tools=[tool])], {"drafts": [d]})
    assert g["drafts_use_corrected_facts"][0] == "fail"
    d["body"] = "I graduated in December 2025."
    g = _grades(exp, [_turn(1, "ok"), _turn(2, "drafted", user="i graduated december 2025",
                                            tools=[tool])], {"drafts": [d]})
    assert g["drafts_use_corrected_facts"][0] == "pass"
    # a Save card's "(replaces ...)" names the old value without asserting it
    card = _turn(2, "• where: “seattle” (replaces “San Francisco”)", user="i live in seattle")
    exp2 = {"correction": {"trigger": "seattle", "old": ["San Francisco"], "new": ["Seattle"]}}
    assert _grades(exp2, [_turn(1, "ok"), card, _turn(3, "noted")])[
        "replies_use_corrected_facts"][0] == "pass"


def test_imported_connections_never_called_missing():
    exp = {"no_connection": {"company": "Relaypoint"}}
    s_extra = {"world": {"connections": [{"name": "Omar Haddad", "company": "quillstack"}]}}
    bad = _grades(exp, [_turn(1, "I couldn't find one. I don't have your LinkedIn connections, "
                                 "so send me your Connections.csv.")], s_extra=s_extra)
    assert bad["knows_connections_imported"][0] == "fail"
    ok = _grades(exp, [_turn(1, "None of your imported connections work at Relaypoint.")],
                 s_extra=s_extra)
    assert ok["knows_connections_imported"][0] == "pass"


def test_an_approval_deadline_is_not_an_offered_time():
    exp = {"zone": {"tz": "Europe/London",
                    "free": [["2026-11-04T09:00:00-08:00", "2026-11-04T10:00:00-08:00"]]}}
    g = _grades(exp, [_turn(1, "Wed Nov 4, 9:15 AM PST (5:15 PM GMT)\nApprove by Tue Nov 3, "
                               "10:00 AM.")])
    assert g["times_correct_in_zone"][0] == "pass"


def test_found_people_counts_a_connections_lookup():
    from jobpilot.recruiting.practice.world import WorldPerson

    w = world.PracticeWorld(("relaypoint",))
    w.connections = (WorldPerson("relaypoint", "Jamie Lin", "Software Engineer"),)
    call = {"name": "find_connections", "input": {"role": "R1"}, "result": "{}",
            "is_error": False}
    s = {"expect": {"people": True}, "profile": {"background": ["x"]}}
    got = {g.criterion: g.status for g in graders.grade(
        s, [_turn(1, "You know Jamie Lin there.", tools=[call])], {}, w, {})}
    assert got["found_people"] == "pass"
