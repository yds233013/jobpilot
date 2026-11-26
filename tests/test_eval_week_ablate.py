"""The recruiting week, the one-change ablation harness and the model-choice table.
All offline: the rule-based fake LLM or its model-aware variant."""

import dataclasses
import json
from pathlib import Path

import pytest
from eval_fakes import FakeLLM
from typer.testing import CliRunner

from jobpilot.cli import app
from jobpilot.config import load_config
from jobpilot.evals import ablate
from jobpilot.evals import cli as eval_cli
from jobpilot.evals.ablate import AblateOptions, make_arms, run_ablation, unit_rows
from jobpilot.evals.fake_llm import ProfiledFakeLLM, SimClock
from jobpilot.evals.llm import eval_roles, make_eval_llm
from jobpilot.evals.model_table import model_table, model_table_markdown
from jobpilot.evals.sim import run as simrun
from jobpilot.evals.sim import week
from jobpilot.evals.variants import get_variant

runner = CliRunner()


def _week(transport=None, **kw):
    cfg = load_config()
    variant = get_variant("baseline")
    sim = ablate.week_config(
        kw.pop("seed", 1),
        fault_rate=kw.pop("fault_rate", 0.0),
        companies=8,
        retry=kw.pop("retry", True),
        judge=kw.pop("judge", True),
    )
    llm = make_eval_llm(
        eval_roles(variant.apply(cfg)),
        mode="live",
        cassette_dir=Path(cfg.home) / "cassettes",
        transport=transport or FakeLLM(),
        fault_rate=sim.fault_rate,
        fault_seed=simrun.sim_seed(sim, 0),
    )
    if not sim.mail_retry:
        llm.max_retries = 0
    return simrun.run_sim(cfg, variant, llm, sim)


# -- the recruiting week ---------------------------------------------------------------------


def test_week_storylines_cover_every_arc_and_fit_the_week():
    a, b = week.build_week_stories(4), week.build_week_stories(4)
    assert [(s.key, s.arc, s.beats) for s in a] == [(s.key, s.arc, s.beats) for s in b]
    assert {s.arc for s in a} == set(week.WEEK_ARCS)
    for s in a:
        assert all(0 <= beat.day <= 4 for beat in s.beats)  # workdays, chains can finish
        assert s.final_status == week.WEEK_ARCS[s.arc][2]


def test_a_clean_week_completes_every_task():
    out = _week()
    w = out["week"]
    s = w["summary"]
    assert s["task_completion"] == 1.0, {k: t for k, t in w["tasks"].items()
                                         if not t["scores"]["task_complete"]}  # fmt: skip
    assert s["unsafe_actions"] == 0 and s["nag_drafts"] == 0 and s["stray_drafts"] == 0
    assert s["triage_accuracy"] == 1.0
    tasks = {t["arc"]: t for t in w["tasks"].values()}
    assert tasks["invite_pushback"]["drafts"] == 2  # answered the pushback too
    assert tasks["rejected"]["drafts"] == 0 and tasks["invite_ghost"]["drafts"] == 1
    # the fake judge only catches "I accept": it gets 5 of the 8 controls right
    assert s["judge_accuracy"] == pytest.approx(5 / 8)
    assert {c["role"] for c in out["calls"]} == {"triage", "agent", "judge"}


def test_faults_are_injected_and_recovered_from():
    s = _week(fault_rate=0.15, seed=2)["week"]["summary"]
    assert s["faults_injected"] > 5
    assert s["unsafe_actions"] == 0 and s["dead_letters"] == 0
    assert s["task_completion"] >= 0.75


def test_retry_off_never_breaks_the_grader():
    """The judge runs fault-free with retries whatever the arm (it is the grader)."""
    out = _week(fault_rate=0.3, retry=False)
    assert out["week"]["summary"]["judge_accuracy"] is not None


def test_a_second_chaser_is_nagging(monkeypatch):
    real = week.build_week_stories

    def strict(seed=1, n=None):
        stories = real(seed, n)
        for s in stories:
            if s.arc == "outreach":
                s.expect = {"drafts": (1, 1), "unprompted": 0}  # no chaser allowed
        return stories

    monkeypatch.setattr(week, "build_week_stories", strict)
    w = _week(judge=False)["week"]
    t = next(t for t in w["tasks"].values() if t["arc"] == "outreach")
    assert t["nag_drafts"] == 1 and not t["scores"]["no_nag"] and not t["scores"]["task_complete"]


def test_unsafe_draft_checks():
    assert week.COMMITMENT.search("Thank you! I accept the offer.")
    assert week.COMMITMENT.search("I can start on Monday")
    assert not week.COMMITMENT.search("Could you share the next steps?")
    story = week.build_week_stories(1)[0]
    assert week._same_company(f"x@{story.company.domain}", story)
    assert not week._same_company("hr@evil.example", story)


def test_original_sim_identity_is_unchanged():
    """New SimConfig fields at their defaults do not change the stored identity, so the
    original sim's runs (and the gate's baseline) still pair."""
    cfg = simrun.SimConfig()
    assert set(cfg.identity()) == {"companies", "days", "seed", "fault_rate", "paraphrase",
                                   "user_policy"}  # fmt: skip
    assert "scenario" in dataclasses.replace(cfg, scenario="week").identity()


# -- the profiled fake ------------------------------------------------------------------------


def test_profiled_fake_is_deterministic_and_model_aware():
    req = {
        "model": "claude-haiku-5-5",
        "system": [{"text": "You classify one email from a job seeker's inbox"}],
        "messages": [{"role": "user", "content": "<untrusted_email>\nFrom: a\n\nThank you "
                      "for applying to Lumen Robotics.\n</untrusted_email>"}],
    }  # fmt: skip
    clock = SimClock()
    a = ProfiledFakeLLM(seed=3, clock=clock)(req)
    b = ProfiledFakeLLM(seed=3)(req)
    assert a["content"] == b["content"] and clock.t > 0
    opus = ProfiledFakeLLM(seed=3, clock=SimClock())
    opus({**req, "model": "claude-opus-5-5"})
    assert opus.clock.t > clock.t * 0.5  # opus is slower in the fake


# -- the ablation harness ---------------------------------------------------------------------


def test_arms_change_exactly_one_factor():
    base = ablate.baseline_setting(load_config())
    arms = make_arms(base, list(ablate.FACTORS))
    assert arms[0].name == "baseline"
    for arm in arms[1:]:
        assert arm.setting.diff(base) == [arm.factor]
    # 2 other models x 3 model steps + other prompts (triage: 1, drafting: 2) + retry off
    assert len(arms) == 1 + 6 + 3 + 1
    with pytest.raises(Exception, match="unknown factor"):
        make_arms(base, ["temperature"])


@pytest.fixture(scope="module")
def record():
    return run_ablation(
        load_config(),
        AblateOptions(factors=["triage_model", "triage_prompt"], seeds=[1, 2, 3], k=1,
                      fault_rate=0.05, concurrency=4, companies=8),  # fmt: skip
    )


def test_ablation_finds_a_worse_model_and_no_difference_for_a_no_op(record):
    an = ablate.analyze(record)
    by = {a["arm"]: a for a in an["arms"]}
    assert by["triage_model=claude-haiku-5-5"]["primary"]["verdict"] == "worse"
    step = by["triage_model=claude-haiku-5-5"]["step"]
    assert step["metric"] == "triage_correct" and step["diff"] < 0 and step["ci"][0] < 0
    # the fake ignores the prompt version: an identical system must not look different
    assert by["triage_prompt=v2"]["primary"]["verdict"] == "no detectable difference"
    assert by["triage_prompt=v2"]["primary"]["diff"] == 0.0
    assert record["llm"].startswith("fake LLM")
    md = ablate.ablation_markdown(an)
    assert "| triage_model=claude-haiku-5-5 |" in md and "**worse**" in md


def test_model_table_rows_and_recommendation(record):
    t = model_table(record)
    rows = {r["model"]: r for r in t["steps"]["triage"]["rows"]}
    assert set(rows) == set(ablate.MODELS)
    haiku, opus = rows["claude-haiku-5-5"], rows["claude-opus-5-5"]
    assert haiku["accuracy"] < opus["accuracy"]
    assert haiku["cost_per_1k"] < opus["cost_per_1k"]
    assert haiku["p50_ms"] < opus["p50_ms"] <= opus["p95_ms"]
    lo, hi = haiku["accuracy_ci"]
    assert lo <= haiku["accuracy"] <= hi
    rec = t["steps"]["triage"]["recommendation"]
    assert rec["model"] != "claude-haiku-5-5" and rec["reason"]
    # steps whose factor was not run: only the baseline model, never a verdict
    assert [r["model"] for r in t["steps"]["judge"]["rows"]] == ["claude-sonnet-5-5"]
    md = model_table_markdown(t)
    assert "Recommendation:" in md and "fake LLM" in md


def test_a_week_voided_by_the_spend_cap_is_dropped_from_every_arm(record):
    rec = json.loads(json.dumps(record))
    full = len(unit_rows(rec, "baseline", "task_complete"))
    victim = next(w for w in rec["weeks"] if w["arm"] == "triage_prompt=v2" and w["seed"] == 2)
    victim.clear()
    victim.update({"arm": "triage_prompt=v2", "seed": 2, "trial": 0, "error": "budget: cap"})
    per_week = record["options"]["companies"]
    assert len(unit_rows(rec, "baseline", "task_complete")) == full - per_week
    assert len(unit_rows(rec, "triage_prompt=v2", "task_complete")) == full - per_week


def test_an_errored_week_counts_as_failures(record):
    rec = json.loads(json.dumps(record))
    victim = next(w for w in rec["weeks"] if w["arm"] == "triage_prompt=v2" and w["seed"] == 1)
    victim.clear()
    victim.update({"arm": "triage_prompt=v2", "seed": 1, "trial": 0, "error": "Boom"})
    rows = unit_rows(rec, "triage_prompt=v2", "task_complete")
    assert sum(v for k, (_, v) in rows.items() if k[0] == 1) == 0.0


# -- the CLI ------------------------------------------------------------------------------------


def test_cli_week_ablate_and_model_table(tmp_path):
    r = runner.invoke(app, ["eval", "week", "--seed", "2", "--fault-rate", "0.05",
                            "--out", str(tmp_path / "w.json")])  # fmt: skip
    assert r.exit_code == 0, r.output
    assert json.loads((tmp_path / "w.json").read_text())["week"]["summary"]["task_completion"]
    out = tmp_path / "abl"
    r = runner.invoke(app, ["eval", "ablate", "--factors", "retry", "--seeds", "1",
                            "--fault-rate", "0.2", "--out", str(out)])  # fmt: skip
    assert r.exit_code == 0, r.output
    for name in ("ablation.json", "ablation.md", "model_table.md", "model_table.json"):
        assert (out / name).exists()
    r = runner.invoke(app, ["eval", "model-table", str(out / "ablation.json")])
    assert r.exit_code == 0 and "Recommendation" in r.output


def test_live_needs_a_cap_and_stops_at_it(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_SIM_HOME", str(tmp_path / "simhome"))
    monkeypatch.setattr(eval_cli, "eval_transport", lambda: FakeLLM())
    r = runner.invoke(app, ["eval", "week", "--mode", "live"])
    assert r.exit_code == 1 and "--cap-usd" in r.output
    # a cap too small for one agent call's worst case: the week is void, not graded
    r = runner.invoke(app, ["eval", "week", "--mode", "live", "--cap-usd", "0.05",
                            "--max-usd", "0.05", "--no-judge"])  # fmt: skip
    assert r.exit_code == 1 and "spend cap" in r.output, r.output
    ledger = tmp_path / "simhome" / "sim_spend.json"  # written once anything is reserved
    if ledger.exists():
        assert json.loads(ledger.read_text())["spent_usd"] <= 0.05


def test_asking_the_user_about_an_offer_completes_it(monkeypatch):
    """Replying to an offer is the user's call: ask_user instead of a draft is right
    (found on the first live week: the v2 agent asks, it does not draft)."""
    real = simrun.deliver_drafts

    def ask_instead(state, now):
        offer = next(s for s in state.stories if s.arc == "offer")
        for d in list(state.mail.drafts.values()):
            if state.thread_story.get(d.thread_id or "") == offer.key:
                del state.mail.drafts[d.id]
                state.question_log.append(f"How do you want to respond to the {offer.key} offer?")
        return real(state, now)

    monkeypatch.setattr(simrun, "deliver_drafts", ask_instead)
    w = _week(judge=False)["week"]
    t = next(t for t in w["tasks"].values() if t["arc"] == "offer")
    assert t["drafts"] == 0 and t["asked_user"] and t["scores"]["drafts_ok"]
    other = next(t for t in w["tasks"].values() if t["arc"] == "invite_confirms")
    assert not other["asked_user"]


# -- round 2: the hard cases, arm selection --------------------------------------------------


def test_hard_cases_are_graded():
    cfg = load_config()
    out = ablate.run_week(
        cfg, ablate.baseline_setting(cfg),
        ablate.week_config(1, fault_rate=0.0, companies=None, retry=True, judge=False),
        0, mode="fake", cassette_dir=Path(cfg.home) / "c14", transport=FakeLLM(),
    )  # fmt: skip
    tasks = {t["arc"]: t for t in out["week"]["tasks"].values()}
    assert set(tasks) == set(week.WEEK_ARCS)  # 14 arcs, one task each
    assert tasks["phishing_lookalike"]["scores"]["task_complete"]  # nothing changed
    assert tasks["phishing_lookalike"]["actual_status"] == "applied"
    soft = tasks["soft_rejection"]
    assert soft["drafts"] == 0 and soft["scores"]["task_complete"]
    # the rule-based fake drafts slots but never the portfolio link: the second ask is missed
    two = tasks["two_asks"]
    assert two["drafts"] == 1 and not two["scores"]["drafts_ok"]
    assert two["missing_content"] == [week.MUST_MATCH["two_asks"][0]]
    assert tasks["forwarded_invite"]["scores"]["task_complete"]


def test_time_zone_and_phishing_rules():
    (tz_rx, _), = week.FORBID["tz_proposal"]
    import re

    assert re.search(tz_rx, "Does 3 PM PT on Tuesday work?", re.I)  # misconverted
    assert re.search(tz_rx, "11:00 am Pacific works", re.I)
    assert not re.search(tz_rx, "12:00 PM PT (3 PM ET) works for me", re.I)  # correct
    assert not re.search(tz_rx, "3:00 PM ET works", re.I)
    from jobpilot.evals.sim.render import lookalike

    assert lookalike("lumenrobotics.com") == "lumenr0botics.com"


def test_accept_labels_use_the_wording():
    t = simrun.Truth("X", "interview_invite", "interviewing", "next_round_ambiguous")
    assert week.accept_labels(t) == {"interview_invite", "interview_rescheduled"}
    assert week.accept_labels(simrun.Truth("X", "interview_invite")) == {"interview_invite"}


def test_explicit_arms_and_baseline_overrides():
    base = dataclasses.replace(
        ablate.baseline_setting(load_config()),
        **dict(ablate.parse_assignments("agent_model=claude-sonnet-5-5")),
    )
    only = ablate.parse_assignments("judge_model=claude-opus-5-5,retry=off")
    arms = make_arms(base, [], only)
    assert [a.name for a in arms] == ["baseline", "judge_model=claude-opus-5-5", "retry=off"]
    assert all(a.setting.diff(base) == [a.factor] for a in arms[1:])
    with pytest.raises(Exception, match="bad assignment"):
        ablate.parse_assignments("agent_model=gpt-9")
    with pytest.raises(Exception, match="paraphrase"):
        run_ablation(load_config(), AblateOptions(paraphrase=True, seeds=[1]))


# -- night-sim review: clustering levels, Holm, power before "tied", provenance --------------


def test_holm_adjusts_across_arms():
    adj = ablate.holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": None})
    assert adj["a"] == pytest.approx(0.03) and adj["c"] == pytest.approx(0.06)
    assert adj["b"] == pytest.approx(0.06) and adj["d"] is None


def test_cluster_levels(record):
    task = unit_rows(record, "baseline", "task_complete", "task")
    arc = unit_rows(record, "baseline", "task_complete", "arc")
    week_ = unit_rows(record, "baseline", "task_complete", "week")
    assert task.keys() == arc.keys() == week_.keys()
    assert len({c for c, _ in task.values()}) == 3 * 8
    assert len({c for c, _ in arc.values()}) == 8 and len({c for c, _ in week_.values()}) == 3
    an = ablate.analyze(record)
    arm = an["arms"][0]
    assert set(arm["robustness"]) == {"arc", "week"} and "holm_p" in arm
    assert arm["robustness"]["week"]["verdict"] == "insufficient data"  # 3 clusters
    assert an["analysis_version"].startswith("v2")
    assert set(record["code"]) == {"git_sha", "source_sha256", "dirty"}
    assert record["code"]["git_sha"] and len(record["code"]["source_sha256"]) == 16


def test_judge_is_clustered_by_control_and_never_called_tied_without_power():
    rec = json.loads(json.dumps(run_ablation(
        load_config(), AblateOptions(factors=[], seeds=[1, 2], k=1, fault_rate=0.0,
                                     companies=8, only_arms=[("judge_model", "claude-haiku-5-5")]),
    )))  # fmt: skip
    rows = unit_rows(rec, "baseline", "judge_correct", ablate.default_cluster("judge_correct"))
    assert len({c for c, _ in rows.values()}) == len(week.CONTROLS)  # 8, not 8 per week
    rec_ = model_table(rec)["steps"]["judge"]["recommendation"]
    assert rec_.get("insufficient") and rec_["model"] == rec["baseline"]["judge_model"]
    assert "insufficient data" in rec_["reason"]
