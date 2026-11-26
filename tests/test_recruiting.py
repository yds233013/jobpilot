"""Recruiting: role finder, people finder, outreach drafts, answer co-writer, the recruit
background job, CLI and gates. HTTP and the model are scripted (no network)."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from jobpilot.errors import ConfigError, SendBlockedError
from jobpilot.recruiting import ats, http, outreach, roles
from jobpilot.recruiting import config as rconfig
from jobpilot.recruiting.evals import (
    gate,
    scenarios_advisor,  # noqa: F401 - registers
    scenarios_agent,  # noqa: F401 - registers
    scenarios_discover,  # noqa: F401 - registers
    scenarios_hosted,  # noqa: F401 - registers
    scenarios_proactive,  # noqa: F401 - registers
    scenarios_web,  # noqa: F401 - registers
)
from jobpilot.recruiting.evals.scenarios import SCENARIOS
from jobpilot.recruiting.evals.world import BOARDS, NOW, PROFILE, FakeBoards, make_world

runner = CliRunner()


@pytest.mark.parametrize("s", SCENARIOS, ids=[s.id for s in SCENARIOS])
def test_scenario(s):
    r = s.fn()
    assert r.passed, r.failures


def test_every_capability_has_enough_scenarios():
    for cap in gate.CAPABILITIES:
        assert sum(s.capability == cap for s in SCENARIOS) >= gate.MIN_SCENARIOS, cap


# -- http / ats -----------------------------------------------------------------------------


def test_fetch_json_retries_5xx_then_gives_up_and_never_retries_4xx():
    calls = []

    def fetch(url, method, body, headers):
        calls.append(url)
        return (503 if "a" in url else 403), {}, b"{}"

    with pytest.raises(http.FetchError) as e:
        http.fetch_json("https://x/a", fetch=fetch, sleep=lambda s: None)
    assert e.value.retryable and len(calls) == 4
    calls.clear()
    with pytest.raises(http.FetchError) as e:
        http.fetch_json("https://x/b", fetch=fetch, sleep=lambda s: None)
    assert e.value.status == 403 and len(calls) == 1


def test_fetch_json_honours_retry_after_capped():
    waits, n = [], iter([(429, {"retry-after": "300"}, b""), (200, {}, b'{"ok": 1}')])
    out = http.fetch_json("https://x", fetch=lambda *a: next(n), sleep=waits.append, max_wait=30)
    assert out == {"ok": 1} and 30 <= waits[0] <= 36


def test_fetch_json_never_retries_a_blocked_url():
    def fetch(*a):
        raise SendBlockedError("no")

    with pytest.raises(SendBlockedError):
        http.fetch_json("https://x", fetch=fetch, sleep=lambda s: None)


def test_default_fetch_goes_through_the_guard():
    with pytest.raises(SendBlockedError):
        http.fetch_json("https://www.linkedin.com/in/someone", sleep=lambda s: None)


def test_parsers_normalize_all_three_boards():
    gh = ats.parse_greenhouse(BOARDS["greenhouse:acme"], PROFILE.companies[0])
    lv = ats.parse_lever(BOARDS["lever:globex"], PROFILE.companies[1])
    ab = ats.parse_ashby(BOARDS["ashby:initech"], PROFILE.companies[2])
    assert gh[0].key == "greenhouse:acme:101" and "evaluation harness" in gh[0].description
    assert "<p>" not in gh[0].description and gh[0].posted_at.startswith("2026-10-30T16:00")
    assert lv[0].location == "New York, NY" and lv[0].posted_at.startswith("2025-11-01")
    assert [r.key for r in ab] == ["ashby:initech:i-1", "ashby:initech:i-2"]  # unlisted dropped
    assert ab[0].remote


def test_seniority_and_synonyms():
    assert roles.seniority_of("Sr. Software Engineer") == "senior"
    assert roles.seniority_of("Software Engineer II") == "mid"
    assert roles.seniority_of("SWE Intern") == "intern"
    assert roles.seniority_of("Machine Learning Engineer, New Grad") == "new grad"
    r = roles.rank(ats.Role("k", "lever", "x", "X", "MLE (Remote)", "Remote", True), PROFILE)
    assert r.title_match and r.good


# -- config -----------------------------------------------------------------------------------


def test_profile_accepts_a_recruiting_table(jobpilot_home):
    from jobpilot.profile import load_profile

    load_profile(jobpilot_home)
    p = jobpilot_home / "profile.toml"
    p.write_text(
        p.read_text() + '\n[recruiting]\ntarget_roles = ["ML Engineer"]\n'
        'companies = ["greenhouse:acme", { name = "Ramp", ats = "ashby", board = '
        '"ramp", domain = "ramp.com" }]\nseniority = ["new grad"]\n'
    )
    rp = rconfig.from_profile(load_profile(jobpilot_home))
    assert rp.target_roles == ("ML Engineer",)
    assert [c.key for c in rp.companies] == ["greenhouse:acme", "ashby:ramp"]


@pytest.mark.parametrize(
    "raw",
    [
        {"seniority": ["wizard"]},
        {"companies": ["workday:x"]},
        {"companies": ["greenhouse:../etc"]},
        {"max_usd_per_sweep": 100},
        {"writer_model": "gpt-5"},
        {"companies": [{"name": "A", "domain": "not a domain"}]},
    ],
)
def test_recruiting_config_rejects(raw):
    from jobpilot.profile import Profile

    with pytest.raises(ConfigError):
        rconfig.from_profile(Profile(recruiting=raw))


def test_unknown_recruiting_keys_are_ignored_with_a_warning(caplog):
    """A newer JobPilot may add keys: an older reader must keep its recruiting tools."""
    from jobpilot.profile import Profile

    rp = rconfig.from_profile(Profile(recruiting={"bogus": 1, "target_roles": ["SWE"]}))
    assert rp.target_roles == ("SWE",)
    assert "ignoring unknown keys in [recruiting]: bogus" in caplog.text


def test_config_accepts_recruit_kind(jobpilot_home):
    from phase2_helpers import make_cfg

    cfg = make_cfg(job_kinds_enabled=["chase", "recruit"])
    assert "recruit" in cfg.job_kinds_enabled


def test_service_builds_the_recruiting_assistant(jobpilot_home):
    from phase2_helpers import make_cfg

    from jobpilot.assistant.service import make_assistant
    from jobpilot.recruiting.assistant import RecruitingAssistant

    a = make_assistant(make_cfg())
    try:
        assert isinstance(a, RecruitingAssistant)
    finally:
        a.close()


def test_regular_buttons_still_reach_the_assistant(jobpilot_home):
    from phase2_helpers import make_cfg

    from jobpilot.recruiting.assistant import RecruitingAssistant

    a = RecruitingAssistant.for_terminal(make_cfg())
    try:
        assert "doesn't do anything" in a.handle_button("terminal", "nope:1")[0].text
    finally:
        a.close()


# -- handoff / voice ------------------------------------------------------------------------


def test_handoff_files_are_private_and_markable(tmp_path):
    home = tmp_path / "h"
    outreach.add_handoff(
        home,
        {
            "id": 3,
            "name": "Priya Raman",
            "title": "Recruiter",
            "company": "Acme",
            "linkedin_url": None,
            "note": "hi",
            "status": "to_send",
        },
    )
    js, md = outreach.handoff_paths(home)
    assert oct(js.stat().st_mode & 0o777) == "0o600" and "Priya Raman" in md.read_text()
    assert outreach.mark_handoff(home, 3) and outreach.load_handoff(home)[0]["status"] == "sent"
    assert "[x]" in md.read_text()


def test_voice_source_is_registered_in_code_not_imported():
    from dataclasses import replace

    from jobpilot.recruiting import voice

    voice.register_voice_source("unittest_voice", lambda cfg, rp, mail: "custom")
    try:
        rp = replace(PROFILE, voice_source="unittest_voice")
        assert voice.make_voice(None, rp) == "custom"
    finally:
        voice._REGISTRY.pop("unittest_voice")
    with pytest.raises(ConfigError):
        voice.make_voice(None, replace(PROFILE, voice_source="nope_not_registered"))
    with pytest.raises(ValueError):
        voice.register_voice_source("pkg.mod:factory", lambda *a: None)


def test_sent_mail_voice_uses_own_sent_mail():
    from phase2_helpers import msg

    from jobpilot.mail.fake import FakeMailProvider
    from jobpilot.recruiting.voice import SentMailVoice

    body = (
        "Hey Sam, thanks a ton for the intro yesterday. I read the platform doc twice and "
        "I have a couple of questions about on-call. Free Thursday?\n\nYash\n\n"
        "On Mon someone wrote:\n> old"
    )
    mail = FakeMailProvider([msg("s1", labels=("SENT",), body=body, date=NOW)])
    mail.now = NOW
    b = SentMailVoice(mail).brief()  # only used with voice_source = "sent_mail" (opt-in)
    assert b.samples and "> old" not in b.samples[0] and "thanks a ton" in b.samples[0]


# -- the CLI --------------------------------------------------------------------------------


def _write_profile(home):
    from jobpilot.profile import load_profile

    load_profile(home)
    p = home / "profile.toml"
    p.write_text(
        p.read_text() + '\n[recruiting]\ntarget_roles = ["Machine Learning Engineer",'
        ' "Software Engineer"]\nseniority = ["new grad", "junior"]\nlocations = '
        '["San Francisco", "New York", "Remote"]\ncompanies = ["greenhouse:acme", '
        '"lever:globex", "ashby:initech"]\nexclude_keywords = ["security clearance"]\n'
    )


def test_cli_roles_refresh(jobpilot_home, monkeypatch):
    from jobpilot.cli import app

    _write_profile(jobpilot_home)
    monkeypatch.setattr(http, "guarded_fetch", FakeBoards())
    res = runner.invoke(app, ["recruit", "roles", "--refresh"])
    assert res.exit_code == 0, res.output
    assert "Machine Learning Engineer, New Grad" in res.output and "R1" in res.output
    res = runner.invoke(app, ["recruit", "roles", "--json"])
    rows = json.loads(res.output)
    assert {r["key"] for r in rows} == {
        "greenhouse:acme:101",
        "lever:globex:g-1",
        "ashby:initech:i-1",
    }


def test_cli_gate_runs_offline(jobpilot_home):
    from jobpilot.cli import app

    res = runner.invoke(app, ["recruit", "gate", "--capability", "roles", "--no-write"])
    assert res.exit_code == 0, res.output
    assert "roles: PASS" in res.output


def test_gate_flag_goes_stale_when_code_changes(tmp_path, monkeypatch):
    gate.run_gates(("roles",), root=tmp_path)
    assert gate.gate_enabled("roles", tmp_path)
    monkeypatch.setattr(gate, "suite_hashes", lambda: {"code": "x", "scenarios": "y"})
    assert not gate.gate_enabled("roles", tmp_path)
    assert not gate.gate_enabled("people", tmp_path)  # missing file


def test_committed_gate_flags_pass():
    for cap in gate.CAPABILITIES:
        ok, why = gate.gate_status(cap)
        assert ok, f"{cap}: {why} (run `jobpilot recruit gate`)"


def test_world_never_uses_the_real_home():
    w = make_world()
    try:
        assert ".jobpilot" not in str(w.home)
    finally:
        w.close()


def test_crashing_sweeps_back_off_three_times_a_day():
    """The approver's adv5 backoff check, as a test (scratch scripts outside tests/ are
    not covered by the conftest home guard)."""
    import sqlite3
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from jobpilot.recruiting import agent, store

    conn = sqlite3.connect(":memory:")
    store.ensure_schema(conn)
    tz, rp = ZoneInfo("America/Los_Angeles"), rconfig.RecruitingProfile(sweep_hour=9)
    t, seq = NOW, []
    for _ in range(24 * 6):
        if agent.due(conn, rp, t, tz):
            agent._record_attempt(conn, t, tz)
            seq.append(t.astimezone(tz).strftime("%m-%d %H:%M"))
        t += timedelta(minutes=10)
    assert seq == ["11-02 10:00", "11-02 12:00", "11-02 16:00", "11-03 09:00"]


@pytest.mark.parametrize("spec", ["os:system", "jobpilot.recruiting.voice:make_voice", "os.path"])
def test_voice_source_import_paths_refused(spec):
    from jobpilot.profile import Profile

    with pytest.raises(ConfigError):
        rconfig.from_profile(Profile(recruiting={"voice_source": spec}))


# -- pinned from the first real run (2026-11-02) ------------------------------------------


def test_ashby_hybrid_role_flagged_remote_is_not_remote():
    # Ramp's NYC hybrid internships come back with isRemote=True
    co = rconfig.Company("Ramp", "ashby", "ramp")
    data = {
        "jobs": [
            {"id": "a", "title": "SWE Intern", "location": "New York, NY (HQ)",
             "isRemote": True, "workplaceType": "Hybrid"},
            {"id": "b", "title": "SWE", "location": "New York, NY",
             "isRemote": True, "workplaceType": "Remote"},
            {"id": "c", "title": "SWE", "location": "Remote - US", "isRemote": False},
        ]
    }
    got = {r.key.rsplit(":", 1)[1]: r.remote for r in ats.parse_ashby(data, co)}
    assert got == {"a": False, "b": True, "c": True}
    from dataclasses import replace

    rp = replace(PROFILE, locations=("San Francisco", "Remote"))
    hybrid = ats.parse_ashby(data, co)[0]
    assert roles.rank(hybrid, rp).location_ok is False


@pytest.mark.parametrize(
    ("result_title", "title"),
    [
        ("Ren Young - Anysphere", ""),  # employer, not a job title
        ("Ren Young - Anysphere | LinkedIn", ""),
        ("Ren Young - Software Engineer - Anysphere | LinkedIn", "Software Engineer"),
        ("Ren Young - Software Engineer @ Anysphere", "Software Engineer"),
        ("Someone Else - Recruiter - Cursor", ""),
    ],
)
def test_title_from_never_takes_the_employer_for_a_title(result_title, title):
    from jobpilot.recruiting.people import _title_from

    assert _title_from(result_title, "Ren Young") == title


REAL_RP = None


def _real_rp():
    from dataclasses import replace

    return replace(
        PROFILE,
        background=(
            "Graduated from UC Berkeley in May 2026 (Computer Science, Data Science and "
            "Economics)",
            "built JobPilot, an email and recruiting agent with evals",
        ),
        links={
            "github": "https://github.com/casey-candidate",
            "portfolio": "https://sales-engine.up.railway.app/cases/REQ-2041",
        },
    )


def test_a_portfolio_link_presented_as_another_project_is_caught():
    rp = _real_rp()
    bad = (
        "I built JobPilot, an email and recruiting agent with evals. You can open it here: "
        "https://sales-engine.up.railway.app/cases/REQ-2041."
    )
    assert any("portfolio" in p for p in outreach.mislabeled_links(bad, rp))
    ok = (
        "My portfolio: https://sales-engine.up.railway.app/cases/REQ-2041. "
        "The code is on my GitHub: https://github.com/casey-candidate."
    )
    assert outreach.mislabeled_links(ok, rp) == []


def test_a_true_graduation_year_is_not_flagged_as_invented():
    rp = _real_rp()
    g = outreach.Grounding("posting", "person", "\n".join(rp.background), ("Ren Young",))
    true = "I graduated from UC Berkeley in May 2026 with Computer Science, Data Science and Economics."
    assert outreach.unbacked_first_person(true, g) == []
    # still caught: a number the user never gave, and a number tied to a new noun
    assert outreach.unbacked_first_person("I graduated in May 2024 with honors.", g)
    assert outreach.unbacked_first_person("I have 2026 users on JobPilot.", g)


def test_a_role_title_with_a_comma_and_year_counts_as_about_the_role():
    rp = _real_rp()
    g = outreach.Grounding(
        "Software Engineer, New Grad 2027", "person", "\n".join(rp.background), ("Audrey L.",)
    )
    s = "I saw the Software Engineer, New Grad 2027 role at Cursor."
    assert outreach.unbacked_first_person(s, g) == []


# -- recruiting as chat tools (plain language on Telegram, 2026-11-02) ----------------------


def _chat_ra(monkeypatch, w, rp=PROFILE):
    from phase2_helpers import make_cfg

    from jobpilot.recruiting.assistant import RecruitingAssistant

    monkeypatch.setattr(rconfig, "load", lambda cfg: rp)
    return RecruitingAssistant.for_terminal(make_cfg(), recruit_ctx_factory=lambda a: w.ctx())


def test_chat_gets_recruiting_tools_only_when_recruiting_is_set_up(jobpilot_home, monkeypatch):
    from dataclasses import replace

    from jobpilot.assistant import tools

    w = make_world()
    a = _chat_ra(monkeypatch, w)
    try:
        names = {t["name"] for t in a.extra_tools()}
        assert names == {"find_roles", "find_people", "draft_outreach",
                         "start_application_answer", "get_about_me", "save_about_me",
                         "read_resume", "company_brief", "suggest_tracker_update",
                         "import_profile", "assess_fit", "find_connections", "outreach_angles",
                         "draft_with_angle", "send_later", "application_link",
                         "connection_note", "web_research"}  # fmt: skip
        assert set(a.extra_handlers()) == names and "find_roles" in a.extra_system()
        assert "web_research" in a.extra_system()
        # [recruiting] web_research = false: exactly the tools the cassettes were made with
        monkeypatch.setattr(rconfig, "load", lambda cfg: replace(PROFILE, web_research=False))
        assert {t["name"] for t in a.extra_tools()} == names - {"web_research"}
        assert set(a.extra_handlers()) == names - {"web_research"}
        assert "web_research" not in a.extra_system()
        monkeypatch.setattr(rconfig, "load", lambda cfg: PROFILE)
        assert not names & tools.TOOL_NAMES  # never shadows a core tool
        # the API caps strict tools at 20: the extras stay non-strict and the total fits
        assert not any(t.get("strict") for t in a.extra_tools())
        assert sum(1 for t in tools.TOOLS if t.get("strict")) <= 20
        monkeypatch.setattr(rconfig, "load", lambda cfg: replace(PROFILE, companies=()))
        assert a.extra_tools() == [] and a.extra_system() == "" and a.extra_handlers() == {}
    finally:
        a.close()
        w.close()


def test_chat_find_roles_searches_and_filters_by_keyword(jobpilot_home, monkeypatch):
    from types import SimpleNamespace

    w = make_world()
    a = _chat_ra(monkeypatch, w)
    try:
        tctx = SimpleNamespace(now=NOW, extra_out=[])
        out = json.loads(a.extra_handlers()["find_roles"](tctx, {"refresh": True,
                                                                  "keywords": None}))
        assert out["searched_now"]["boards_searched"] == 3 and out["roles"]
        assert all(set(r) >= {"ref", "title", "company", "url", "why"} for r in out["roles"])
        ml = json.loads(a.extra_handlers()["find_roles"](tctx, {"refresh": False,
                                                                 "keywords": "ML"}))
        assert ml["searched_now"] is None and ml["roles"]
        assert all("machine learning" in r["title"].lower() or " ml" in f" {r['title'].lower()}"
                   for r in ml["roles"])  # fmt: skip
    finally:
        a.close()
        w.close()


def _gtm_world():
    from jobpilot.recruiting.evals.world import DISCOVER_BOARDS

    return make_world(boards=FakeBoards({**BOARDS, **DISCOVER_BOARDS}))


GTM_ASK = {"refresh": False, "keywords": None, "role_family": "GTM engineering",
           "posted_within_days": 7, "new_grad_only": True, "early_stage_only": True,
           "discover": True, "query": None}  # fmt: skip


def test_chat_find_roles_answers_the_gtm_new_grad_early_stage_request(jobpilot_home, monkeypatch):
    """"find me GTM engineering roles at early-stage startups, posted in the last week,
    new-grad friendly": real postings from discovered boards, every filter explained."""
    from types import SimpleNamespace

    w = _gtm_world()
    a = _chat_ra(monkeypatch, w)
    try:
        tctx = SimpleNamespace(now=NOW, extra_out=[])
        out = json.loads(a.extra_handlers()["find_roles"](tctx, GTM_ASK))
        got = {r["title"] + " @ " + r["company"]: r for r in out["roles"]}
        assert set(got) == {"GTM Engineer @ Quill", "Solutions Engineer @ Tallyho",
                            "Sales Engineer @ Fernway"}  # fmt: skip
        quill, tally = got["GTM Engineer @ Quill"], got["Solutions Engineer @ Tallyho"]
        # Fernway: only a news page says "Series B" (third-party: not evidence), and its
        # board gives an updated date only, so both stay unknown, labelled
        fern = got["Sales Engineer @ Fernway"]
        assert fern["stage"] == "unknown" and fern["new_grad"] == "yes"
        assert any("doesn't say when it was first posted" in x for x in fern["why"])
        assert {r["labels_by"] for r in out["roles"]} == {"model"}
        assert quill["new_grad"] == "yes" and quill["stage"] == "early"
        assert quill["posted"] == "2026-10-31" and quill["found_by"] == "web search"
        assert quill["url"] == "https://jobs.ashbyhq.com/quill/q-1"
        assert tally["stage"] == "unknown" and any(
            x.startswith("stage unknown") for x in tally["why"]
        )
        assert out["excluded"]["posted more than 7 days ago"] == 1  # Quill's 3-week-old one
        assert out["excluded"]["not new-grad friendly"] == 1  # Fernway's 5+ years
        assert "not early-stage" not in out["excluded"]
        n_labels = sum("answer two questions" in r["system"][0]["text"] for r in w.model.requests)
        assert n_labels == 4  # the four postings that passed family + date: once each
        assert any("Ghostco" in s and "404" in s for s in out["discovery"]["skipped"])
        assert out["discovery"]["new_search"] and w.search.calls
        assert all(q.startswith("site:") for q in w.search.calls[0])
        # the refs work for the next step ("people for R…") and nothing became tracked
        assert roles.get_role(w.conn, quill["ref"])[0].key == "ashby:quill:q-1"
        assert not any(r["key"].startswith("ashby:quill")
                       for r in roles.suggested(w.conn, 100, include_picked=True))  # fmt: skip
        # asked again: the cached search is reused (no new spend)
        again = json.loads(a.extra_handlers()["find_roles"](tctx, GTM_ASK))
        assert not again["discovery"]["new_search"] and len(w.search.calls) == 1
        assert [r["ref"] for r in again["roles"]] == [r["ref"] for r in out["roles"]]
        assert {r["labels_by"] for r in again["roles"]} == {"cache"}  # no new label calls
        assert sum("answer two questions" in r["system"][0]["text"]
                   for r in w.model.requests) == n_labels  # fmt: skip
    finally:
        a.close()
        w.close()


def test_chat_find_roles_filters_without_discovery_and_survives_a_search_outage(
    jobpilot_home, monkeypatch
):
    from types import SimpleNamespace

    from jobpilot.recruiting.evals.world import FakeSearch

    w = _gtm_world()
    w.search = FakeSearch(fail="search is down")
    a = _chat_ra(monkeypatch, w)
    try:
        tctx = SimpleNamespace(now=NOW, extra_out=[])
        # the profile's own targets, last week only: Acme's new-grad ML role (Oct 30) and
        # Initech's (Oct 31) stay; tracked boards only, no search
        out = json.loads(a.extra_handlers()["find_roles"](tctx, {
            "refresh": True, "keywords": None, "role_family": None, "posted_within_days": 7,
            "new_grad_only": False, "early_stage_only": False, "discover": False,
            "query": None}))  # fmt: skip
        assert out["discovery"] is None and not w.search.calls
        assert {r["company"] for r in out["roles"]} <= {"Acme", "Globex", "Initech"}
        assert all(r["posted"] >= "2026-10-26" for r in out["roles"])
        assert any("posted" in x or "created" in x for r in out["roles"] for x in r["why"])
        down = json.loads(a.extra_handlers()["find_roles"](tctx, GTM_ASK))
        assert "web search failed" in down["discovery"]["error"] and down["roles"] == []
    finally:
        a.close()
        w.close()


def test_find_roles_schema_has_the_filter_args_and_stays_non_strict():
    from jobpilot.recruiting.assistant import CHAT_TOOLS

    t = next(t for t in CHAT_TOOLS if t["name"] == "find_roles")
    assert set(t["input_schema"]["properties"]) == {
        "refresh", "keywords", "role_family", "posted_within_days", "new_grad_only",
        "early_stage_only", "discover", "query"}  # fmt: skip
    assert not t.get("strict")


@pytest.mark.parametrize(
    "text, want",
    [
        ("This is not an entry-level role.", False),
        ("Requires 3 years of professional experience.", False),
        ("At least 4 years in sales engineering.", False),
        ("1-3 years of experience.", True),
        ("Class of 2026 graduates welcome.", True),
        ("You love customers.", None),
    ],
)
def test_new_grad_check_reads_the_posting_and_never_guesses(text, want):
    from jobpilot.recruiting import filters

    r = ats.Role("a:b:1", "ashby", "b", "B", "GTM Engineer", description=text)
    assert filters.new_grad_check(r)[0] is want


@pytest.mark.parametrize(
    "text, want",
    [
        ("We are a 1,200-person company.", False),
        ("We are a 12-person team in SF.", True),
        ("A 12-person team in SF.", None),  # whose team? no subject: not evidence
        ("We're backed by a $3M pre-seed round.", True),
        ("We raised our Series C in 2025.", False),
        ("We sell to 40 million shoppers.", None),
    ],
)
def test_stage_check_cites_or_says_unknown(text, want):
    from jobpilot.recruiting import filters

    r = ats.Role("a:b:1", "ashby", "b", "B", "GTM Engineer", description=text)
    ok, why = filters.stage_check(r)
    assert ok is want
    assert ("the posting says" in why) if want is not None else why.startswith("stage unknown")


# -- review fixes (2026-11-03): each one reproduced first -----------------------------------


@pytest.mark.parametrize(
    "text, want",
    [
        ("We are not looking for entry-level candidates.", False),
        ("New grads are not eligible for this position.", False),
        ("We do not hire new grads.", False),
        ("Sorry, no new grads.", False),
        ("This role is not suitable for new graduates.", False),
        ("Early-career folks need not apply.", False),
        # years about the team, not asked of the candidate
        ("Our team has 20+ years of combined experience. New grad friendly.", True),
        ("We have 30 years in business. 0-1 years of experience is fine.", True),
        ("You have 5+ years of experience. New grads welcome.", False),
        ("No experience required; new grads welcome.", True),
    ],
)
def test_new_grad_negations_and_team_years(text, want):
    from jobpilot.recruiting import filters

    r = ats.Role("a:b:1", "ashby", "b", "B", "GTM Engineer", description=text)
    ok, why = filters.new_grad_check(r)
    assert ok is want, why


@pytest.mark.parametrize(
    "text, want",
    [
        ("We help seed-stage companies grow revenue.", None),
        ("Our customers include Series B startups. We are seed-funded.", True),
        ("We sell to NYSE-listed firms.", None),
        ("Our portfolio includes Series C companies.", None),
        ("Quill is a seed-stage startup.", True),
        ("Unlike Quill, Acme raised a Series C.", None),  # about Acme, not Quill
    ],
)
def test_stage_counts_only_statements_about_the_company(text, want):
    from jobpilot.recruiting import filters

    r = ats.Role("ashby:quill:1", "ashby", "quill", "Quill", "GTM Engineer", description=text)
    ok, why = filters.stage_check(r)
    assert ok is want, why


def test_stage_evidence_from_search_must_be_about_that_company():
    from jobpilot.recruiting import discover, filters

    blog = discover.Hit(
        "https://blog.example/how-to",
        "Growth tips",
        "How to ramp up a seed-funded startup: linear growth for a 10-person team.",
    )
    other = discover.Hit(
        "https://jobs.ashbyhq.com/quill/q-9", "GTM Engineer @ Quill",
        "Acme is a seed-funded 3-person team.",
    )  # fmt: skip
    hits = [discover.Hit("https://jobs.ashbyhq.com/ramp/1", "Jobs at Ramp"),
            discover.Hit("https://jobs.lever.co/linear/2", "Linear jobs"), blog, other]  # fmt: skip
    found = {f.board: f for f in discover.boards_from_hits(hits)}
    for board, name in (("ramp", "Ramp"), ("linear", "Linear"), ("quill", "Quill")):
        f = found[board]
        role = ats.Role(f"{f.ats}:{board}:1", f.ats, board, name, "GTM Engineer")
        ok, why = filters.stage_check(role, f.evidence)
        assert ok is None and why.startswith("stage unknown"), (board, why)
    # the generic blog isn't even collected for Ramp/Linear: "ramp"/"linear" are words
    assert not any(u == blog.url for u, _ in found["ramp"].evidence + found["linear"].evidence)


def _gtm_rows(out):
    return {(r["title"], r["company"]) for r in out["roles"]}


def test_find_roles_applies_exclusions_and_locations_to_every_path(jobpilot_home, monkeypatch):
    import copy
    from types import SimpleNamespace

    from jobpilot.recruiting.evals.world import DISCOVER_BOARDS

    boards = copy.deepcopy({**BOARDS, **DISCOVER_BOARDS})
    extra = [
        {"id": "q-8", "title": "GTM Engineer – security clearance required",
         "location": "Remote", "isRemote": True, "jobUrl": "https://jobs.ashbyhq.com/quill/q-8",
         "publishedAt": "2026-11-01T00:00:00Z", "isListed": True,
         "descriptionPlain": "We are a seed-stage startup. New grads welcome."},
        {"id": "q-9", "title": "GTM Engineer", "location": "London, UK",
         "jobUrl": "https://jobs.ashbyhq.com/quill/q-9", "publishedAt": "2026-11-01T00:00:00Z",
         "isListed": True, "descriptionPlain": "We are a seed-stage startup. New grads welcome."},
    ]  # fmt: skip
    boards["ashby:quill"]["jobs"] += extra
    boards["greenhouse:acme"]["jobs"].append({
        "id": 199, "title": "Solutions Engineer (security clearance)",
        "location": {"name": "San Francisco, CA"}, "updated_at": "2026-11-01T12:00:00Z",
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/199", "content": "New grads."})
    w = make_world(boards=FakeBoards(boards))
    a = _chat_ra(monkeypatch, w)
    try:
        tctx = SimpleNamespace(now=NOW, extra_out=[])
        out = json.loads(a.extra_handlers()["find_roles"](tctx, {**GTM_ASK, "refresh": True}))
        titles = {t for t, _ in _gtm_rows(out)}
        assert not any("clearance" in t for t in titles)  # discovered and tracked alike
        assert ("GTM Engineer", "Quill") in _gtm_rows(out)
        assert all(r["location"] != "London, UK" for r in out["roles"])
        assert out["excluded"]["mentions a keyword you excluded"] == 2
        assert out["excluded"]["location not in your list"] == 1
    finally:
        a.close()
        w.close()


def test_legacy_rows_without_date_kind_never_claim_a_posting_date():
    from jobpilot.recruiting import filters

    gh = ats.Role("greenhouse:b:1", "greenhouse", "b", "B", "GTM Engineer",
                  posted_at="2026-11-01T00:00:00+00:00")  # old row: no kind
    ok, why, _ = filters.posted_check(gh, 7, NOW)
    assert ok is None and "doesn't say when it was first posted" in why
    lv = ats.Role("lever:b:1", "lever", "b", "B", "GTM Engineer",
                  posted_at="2026-11-01T00:00:00+00:00")  # fmt: skip
    assert filters.posted_check(lv, 7, NOW)[1].startswith("created")


def test_future_and_naive_dates():
    from datetime import datetime

    from jobpilot.recruiting import filters

    fut = ats.Role("ashby:b:1", "ashby", "b", "B", "X", posted_at="2027-01-01T00:00:00+00:00",
                   date_kind="published")  # fmt: skip
    ok, why, _ = filters.posted_check(fut, 7, NOW)
    assert ok is None and "future" in why
    naive = ats.Role("ashby:b:1", "ashby", "b", "B", "X", posted_at="2026-11-01T00:00:00",
                     date_kind="published")  # fmt: skip
    assert filters.posted_check(naive, 7, NOW)[0] is True
    assert filters.posted_check(naive, 7, datetime(2026, 11, 2, 18))[0] is True


def test_discovery_spend_is_capped_per_day_and_per_call(jobpilot_home, monkeypatch):
    from types import SimpleNamespace

    from jobpilot.recruiting import discover
    from jobpilot.recruiting.evals.world import FakeSearch

    w = _gtm_world()
    try:
        w.search = FakeSearch()
        d = discover.discover(w.conn, "GTM engineer", w.search, now=NOW, fetch=w.boards,
                              sleep=lambda s: None, max_usd_per_day=0.27)  # fmt: skip
        assert d.searched
        # the same words in another order / case / punctuation: the cache, not a search
        again = discover.discover(w.conn, "engineer, GTM", w.search, now=NOW, fetch=w.boards,
                                  sleep=lambda s: None, max_usd_per_day=0.27)  # fmt: skip
        assert not again.searched and len(w.search.calls) == 1
        with pytest.raises(discover.DiscoveryBudget):  # 0.03 spent + 0.25 cap > 0.27
            discover.discover(w.conn, "growth engineer", w.search, now=NOW, fetch=w.boards,
                              sleep=lambda s: None, max_usd_per_day=0.27)  # fmt: skip
        assert len(w.search.calls) == 1
        # the chat turns it into a tool message and still answers from tracked boards
        monkeypatch.setattr(discover, "MAX_USD_PER_DAY", 0.0)
        a = _chat_ra(monkeypatch, w)
        try:
            out = json.loads(a.extra_handlers()["find_roles"](
                SimpleNamespace(now=NOW, extra_out=[]), {**GTM_ASK, "query": "sales engineer"}))
        finally:
            a.close()
        assert "budget" in out["discovery"]["error"] and isinstance(out["roles"], list)
    finally:
        w.close()

    # per call: one search per board host in all, even when the model keeps pausing
    class PausingLLM:
        def __init__(self):
            self.tools = []

        def complete(self, role, *, step, system_prompt, messages, tools):
            self.tools.append(tools[0]["max_uses"])
            return SimpleNamespace(content=[], stop_reason="pause_turn", cost_usd=0.01,
                                   usage={"server_tool_use": {"web_search_requests": 2}})

    llm = PausingLLM()
    discover.WebSearch(llm)(discover.search_queries("x"))
    assert llm.tools == [3, 1]  # 3 searches in total, then it stops


def test_discovered_role_stays_off_the_tracked_listing_once_picked(jobpilot_home):
    from jobpilot.recruiting import discover

    w = _gtm_world()
    try:
        roles.sweep(w.conn, w.rp, now=NOW, fetch=w.boards, sleep=lambda s: None)
        d = discover.discover(w.conn, "GTM engineer", w.search, now=NOW,
                              tracked=w.rp.companies, fetch=w.boards, sleep=lambda s: None)
        discover.remember(w.conn, d.roles, NOW)
        roles.set_status(w.conn, "ashby:quill:q-1", "picked")  # outreach was drafted for it
        keys = {r["key"] for r in roles.suggested(w.conn, 100, include_picked=True)}
        assert "ashby:quill:q-1" not in keys and keys  # tracked ones still list
    finally:
        w.close()


def test_tracked_skip_matches_the_ats_and_is_reported():
    from jobpilot.recruiting import discover
    from jobpilot.recruiting.evals.world import FakeSearch

    boards = {**BOARDS, "lever:acme": [{"id": "x", "text": "GTM Engineer",
                                         "hostedUrl": "https://jobs.lever.co/acme/x"}]}  # fmt: skip
    w = make_world(boards=FakeBoards(boards))
    try:
        gh = discover.Hit("https://boards.greenhouse.io/acme/jobs/1", "Acme")
        w.search = FakeSearch(hits=[gh,
                                    discover.Hit("https://jobs.lever.co/acme/x", "Acme")])
        d = discover.discover(w.conn, "q", w.search, now=NOW, tracked=w.rp.companies,
                              fetch=w.boards, sleep=lambda s: None)  # fmt: skip
        assert any("already track" in s for s in d.skipped)
        assert [r.key for r in d.roles] == ["lever:acme:x"]  # same slug, another ATS: read
    finally:
        w.close()


def test_cached_evidence_is_merged_across_searches():
    from jobpilot.recruiting import discover
    from jobpilot.recruiting.evals.world import FakeSearch

    w = make_world()
    try:
        own = discover.Hit("https://jobs.ashbyhq.com/quill", "Quill jobs")
        a1 = discover.Hit("https://jobs.ashbyhq.com/quill/a", "x", "Quill raised a seed round.")
        a2 = discover.Hit("https://jobs.ashbyhq.com/quill/b", "y", "Quill is a 9-person team.")
        for q, hits in (("first", [own, a1]), ("second", [own, a2])):
            discover.discover(w.conn, q, FakeSearch(hits=hits), now=NOW, fetch=w.boards,
                              sleep=lambda s: None)  # fmt: skip
        ev = json.loads(w.conn.execute(
            "SELECT evidence FROM recruit_discovered WHERE key = 'ashby:quill'").fetchone()[0])
        assert {u for u, _ in ev} >= {"https://jobs.ashbyhq.com/quill/a",
                                      "https://jobs.ashbyhq.com/quill/b"}
    finally:
        w.close()


def test_label_set_replays_the_live_haiku_answers_per_sentence(capsys):
    """The labelled review set on the model path (recorded live Claude Haiku 5.5, replayed:
    $0) next to the offline rules. Printed per sentence so a miss is visible (pytest -s)."""
    from jobpilot.recruiting import filters
    from jobpilot.recruiting.evals import label_set

    fn = label_set.model_labeller("replay")
    try:
        model = label_set.evaluate(fn)
    finally:
        fn.close()
    rules = label_set.evaluate(lambda r, src: filters.rule_labels(r, src))
    for m, r in zip(model, rules, strict=True):
        print(f"{m['id']:24} want={m['want']:8} model={m['got']:8} rules={r['got']:8}")
    print("model", label_set.accuracy(model), "rules", label_set.accuracy(rules))
    assert [m["id"] for m in model if not m["ok"]] == []  # 32/32 when recorded, 2026-11-03
    assert label_set.accuracy(rules) < 1  # the rules stay a fallback for a reason


def test_day_budget_reservation_is_atomic_across_connections(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone

    from jobpilot.recruiting import discover, store

    db = tmp_path / "t.db"
    a = store.ensure_schema(sqlite3.connect(db, isolation_level=None, timeout=5))
    b = store.ensure_schema(sqlite3.connect(db, isolation_level=None, timeout=5))
    assert discover.reserve(a, NOW, 0.6, cap=1.0)
    assert not discover.reserve(b, NOW, 0.6, cap=1.0)  # sees a's reservation
    discover.settle(a, NOW, 0.6, 0.1)  # a really spent 0.10
    assert discover.reserve(b, NOW, 0.6, cap=1.0)
    assert round(discover.spent_today(a, NOW), 4) == 0.7
    # the day is the UTC day: 23:30 in Los Angeles on Nov 2 is already Nov 3 in UTC
    la = timezone(timedelta(hours=-8))
    late = datetime(2026, 11, 2, 23, 30, tzinfo=la)
    assert discover._day_key(late) == "discover_spend:2026-11-03"
    a.close()
    b.close()


def test_label_cache_is_keyed_on_prompt_schema_and_verifier(monkeypatch):
    from jobpilot.recruiting import classify
    from jobpilot.recruiting.evals.scenarios_discover import _label_calls, _labeler, _world

    w = _world()
    try:
        role = ats.Role("ashby:quill:z", "ashby", "quill", "Quill", "GTM Engineer",
                        description="New grads welcome; 0-2 years of experience is fine. "
                        "Quill is a seed-stage startup: a 9-person team building billing "
                        "tools for clinics.")  # fmt: skip
        assert _labeler(w).labels(role).source == "model"
        assert _labeler(w).labels(role).source == "cache"
        monkeypatch.setattr(classify, "SALT", classify._sha("a new verifier"))
        assert _labeler(w).labels(role).source == "model"  # re-labelled, not stale
        assert len(_label_calls(w)) == 2
    finally:
        w.close()


def test_sentences_quotes_and_mixed_scripts():
    from jobpilot.recruiting import classify

    sents = classify._sentences('Clinics love us. "We are seed-stage." says a founder. We ship.')
    assert [q for _, q in sents] == [False, True, True, False]  # "says a founder." attributes
    assert classify._mixed_script("Our custоmers")  # Cyrillic о
    assert not classify._mixed_script("Our customers, Zürich")
    assert classify._find_sentence("new grad", "This is not a new grad role.") is None


def test_web_search_keeps_result_urls_and_cited_text_only():
    from jobpilot.recruiting import discover

    content = [
        {"type": "web_search_tool_result", "content": [
            {"type": "web_search_result", "url": "https://jobs.ashbyhq.com/quill", "title":
             "Jobs at Quill"},
            {"type": "web_search_result", "url": "https://example.com/x", "title": "x"}]},
        {"type": "text", "text": "Quill is seed-stage and also https://jobs.lever.co/made-up",
         "citations": [{"url": "https://jobs.ashbyhq.com/quill", "title": "Jobs at Quill",
                        "cited_text": "Quill, a seed-stage team"}]},
    ]  # fmt: skip
    hits = discover.hits_from_content(content)
    assert [h.url for h in hits] == ["https://jobs.ashbyhq.com/quill", "https://example.com/x"]
    found = discover.boards_from_hits(hits)
    assert [(f.key, f.name) for f in found] == [("ashby:quill", "Quill")]  # not "made-up"
    assert found[0].evidence and "seed-stage" in found[0].evidence[0][1]


def test_chat_tool_errors_reach_the_model_not_the_user(jobpilot_home, monkeypatch):
    from types import SimpleNamespace

    from jobpilot.assistant import tools

    w = make_world()
    a = _chat_ra(monkeypatch, w)
    try:
        ctx = SimpleNamespace(extra_handlers=a.extra_handlers(), now=NOW, extra_out=[])
        out, is_error = tools.run_tool(ctx, "draft_outreach", {"role": "R999"})
        assert is_error and "which role" in out
    finally:
        a.close()
        w.close()


@pytest.mark.parametrize(
    ("name", "guess"),
    [
        ("Sean O'Sullivan", "sean.osullivan@scale.com"),
        ("Sean O’Sullivan", "sean.osullivan@scale.com"),
        ("Mary Smith-Jones", "mary.smithjones@scale.com"),
        ("Brandon Yamamoto", "brandon.yamamoto@scale.com"),
    ],
)
def test_email_guess_keeps_apostrophe_and_hyphen_names_whole(name, guess):
    from jobpilot.recruiting.people import guess_email

    assert guess_email(name, "scale.com") == guess


def test_chat_drafts_for_exactly_the_people_it_just_showed(jobpilot_home, monkeypatch):
    """find_people then draft_outreach: no second search that finds someone else."""
    from types import SimpleNamespace

    from jobpilot.recruiting import people as rpeople

    class Fixed:
        name = "fixed"

        def find(self, role, company, rp, *, limit):
            return [rpeople.Person("Audrey Lee", "Recruiter", "recruiter", "fixed")]

    w = make_world()
    from phase2_helpers import make_cfg

    from jobpilot.recruiting.assistant import RecruitingAssistant

    monkeypatch.setattr(rconfig, "load", lambda cfg: PROFILE)
    a = RecruitingAssistant.for_terminal(
        make_cfg(), recruit_ctx_factory=lambda _: w.ctx(providers=[Fixed()])
    )
    try:
        tctx = SimpleNamespace(now=NOW, extra_out=[])
        a.extra_handlers()["find_roles"](tctx, {"refresh": True, "keywords": None})
        ref = json.loads(a.extra_handlers()["find_roles"](tctx, {"refresh": False,
                                                                  "keywords": None}))
        r = ref["roles"][0]["ref"]
        calls = []
        real = rpeople.find_people

        def counting(*args, **kw):
            calls.append(1)
            return real(*args, **kw)

        monkeypatch.setattr(rpeople, "find_people", counting)
        shown = json.loads(a.extra_handlers()["find_people"](tctx, {"role": r}))
        out = json.loads(a.extra_handlers()["draft_outreach"](tctx, {"role": r}))
        assert shown["people"], shown
        assert len(calls) == 1  # the draft reused who was shown
        names = {p["name"] for p in shown["people"]}
        assert set(out.get("drafted_for", [])) <= names
    finally:
        a.close()
        w.close()


@pytest.mark.parametrize(
    "text",
    [
        "I'm finishing a B.S. in Computer Science at UC Berkeley in June 2026.",
        "I will graduate in May and would love to chat.",
        "After graduating I want to work on GTM tooling.",
        "I'm currently a student at Berkeley.",
    ],
)
def test_a_graduate_is_never_described_as_still_studying(text):
    """Practice-environment drafts did this for a June 2026 graduate (2026-11-03)."""
    rp = _real_rp()
    g = outreach.Grounding("posting", "person", "\n".join(rp.background), ("Ren Young",))
    assert outreach.student_tense(text, g)
    assert outreach.student_tense("I graduated from UC Berkeley in May 2026.", g) == []
    current = outreach.Grounding("p", "q", "Currently a student at UC Berkeley", ("X",))
    assert outreach.student_tense(text, current) == []


def test_cold_outreach_to_a_found_person_must_use_draft_outreach(jobpilot_home, monkeypatch):
    """A practice run wrote Maya's email with propose_email after draft_outreach dropped it,
    skipping the outreach checks (2026-11-03)."""
    from jobpilot.recruiting import people as rpeople
    from jobpilot.recruiting import store as rstore

    w = make_world()
    a = _chat_ra(monkeypatch, w)
    try:
        conn = a.tracker.conn
        rstore.ensure_schema(conn)
        rpeople.save_people(conn, "ashby:x:1", [rpeople.Person(
            "Maya Okafor", "Recruiter", "recruiter", "web_search",
            email="maya@relaypoint.example")], NOW)  # fmt: skip
        guard = a.email_guard()
        cold = {"to": ["maya@relaypoint.example"], "cc": [], "thread_id": None,
                "body": "Hi Maya,\n\nI'd love to chat.\n\nYash"}  # fmt: skip
        assert guard(cold, None)
        typed = {**cold, "to": ["m.okafor@relaypoint.example"]}
        assert guard(typed, None)  # the address the user typed fits her name
        reply = {**cold, "thread_id": "t1"}
        assert guard(reply, object()) == []  # replying in her own thread is fine
        other = {"to": ["mark@friend.example"], "cc": [], "thread_id": None,
                 "body": "Hi Mark, dinner Friday?"}  # fmt: skip
        assert guard(other, None) == []
    finally:
        a.close()
        w.close()


def test_draft_checks_from_the_practice_run():
    """Two good drafts were dropped (a possessive, 'Open') and one speaking as the company
    was kept (2026-11-03)."""
    rp = _real_rp()
    posting = "You will own the systems behind our outbound motion at Relaypoint."
    g = outreach.Grounding(posting, "Maya Okafor", "\n".join(rp.background),
                           ("Maya Okafor", "Relaypoint", "Yash"))  # fmt: skip
    ok = "Relaypoint's posting caught my eye. Open to a quick chat?"
    assert outreach._unknown_names(ok, g) == []
    assert outreach.speaks_as_company("I'd love to build the systems behind our outbound "
                                      "motion.", g)  # fmt: skip
    assert outreach.speaks_as_company("I'd love to help with your outbound motion.", g) == []
    assert outreach.speaks_as_company("Could we find 15 minutes to chat?", g) == []


def test_quoting_the_posting_with_attribution_is_not_speaking_as_the_company():
    g = outreach.Grounding("You will build the evaluation harness for our ranking models.",
                           "x", "bg", ("X",))  # fmt: skip
    quoted = ("The line that you will build the evaluation harness for our ranking models "
              "caught my eye.")
    assert outreach.speaks_as_company(quoted, g) == []
    assert outreach.speaks_as_company('Your posting says "for our ranking models".', g) == []


def test_practice_rerecord_draft_fixes():
    """From the k=3 re-record (2026-11-03): a dated degree in the past means graduated;
    'UW' is the user's own school; 'Interested' starts a sentence."""
    from datetime import UTC, datetime

    nov = datetime(2026, 11, 2, tzinfo=UTC)
    g = outreach.Grounding("posting", "p", "B.S. in Cognitive Science, UC San Diego, June 2026",
                           ("X",))  # fmt: skip
    assert outreach.student_tense("I'm finishing a B.S. in Cognitive Science in June 2026.", g,
                                  nov)  # fmt: skip
    march = datetime(2026, 3, 1, tzinfo=UTC)
    assert outreach.student_tense("I'm finishing a B.S. this spring.", g, march) == []
    uw = outreach.Grounding("p", "q", "MS in Computer Science at the University of Washington",
                            ("Dana",))  # fmt: skip
    assert outreach._unknown_names("I studied CS at UW. Interested in your team.", uw) == []
    assert outreach._unknown_names("I interned at Globex.", uw)


def test_a_school_in_the_background_is_not_asked_again(tmp_path):
    from jobpilot.recruiting import onboard

    home = tmp_path / "h"
    home.mkdir()
    (home / "profile.toml").write_text(
        '[recruiting]\nbackground = ["B.S. in Cognitive Science, UC San Diego, June 2026"]\n'
    )
    assert "schools" not in onboard.about_me(home)["missing"]
