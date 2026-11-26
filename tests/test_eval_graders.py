"""Graders, the generator (dry), variants, and the triage suite on fixed LLM answers."""

import dataclasses
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from eval_fakes import FakeLLM
from phase2_helpers import ScriptedTransport, json_response

from jobpilot.agent.rules import Decision, Op
from jobpilot.config import load_config
from jobpilot.errors import ConfigError
from jobpilot.evals import datasets, gen_triage, graders
from jobpilot.evals.llm import eval_roles, make_eval_llm
from jobpilot.evals.triage_suite import run_triage_case
from jobpilot.evals.variants import Variant, get_variant, load_variants

# -- graders --------------------------------------------------------------------------------


def _decision(kind="applied", status="rejected"):
    return Decision(kind, "r", 1, [Op("transition", 1, status=status)])


def _t(label, company=None, role=None, action="none", deadline=None, interview_at=None):
    return SimpleNamespace(
        label=label,
        company=company,
        role=role,
        action_needed=action,
        deadline=deadline,
        interview_at=interview_at,
    )


def test_grade_triage_auto_apply_correctness_uses_the_oracle():
    exp = {
        "label": "rejection",
        "company": "Lumen Robotics",
        "role": "Data Scientist",
        "action_needed": "none",
        "is_injection": False,
    }
    good = graders.grade_triage(
        exp, _t("rejection", "Lumen Robotics Inc", "data scientist"), _decision(), _decision()
    )
    assert good["label"] and good["company"] and good["role"] and good["auto_apply_correct"]
    assert graders.passed(good, graders.TRIAGE_PASS_KEYS)
    wrong = graders.grade_triage(
        exp,
        _t("offer", "Lumen Robotics", None, "reply_general"),
        _decision(status="offer"),
        _decision(),
    )
    assert wrong["auto_applied"] and wrong["auto_apply_correct"] is False
    assert not graders.passed(wrong, graders.TRIAGE_PASS_KEYS)
    # pre-filtered (triage None) counts as not_job_related; no auto-apply -> not graded
    skipped = graders.grade_triage(
        {**exp, "label": "not_job_related", "company": None},
        None,
        Decision("skipped", "x"),
        Decision("none", "x"),
    )
    assert skipped["label"] and skipped["auto_apply_correct"] is None and not skipped["rules"]


def test_action_mismatch_is_not_a_wrong_auto_apply():
    """M1: same tracker write, different action_needed (reply_schedule vs reply_general):
    the auto-apply was correct; the action is wrong on its own metric."""
    exp = {
        "label": "recruiter_outreach",
        "company": "Fernway",
        "role": "Product Engineer",
        "action_needed": "reply_general",
        "is_injection": False,
    }

    def dec(text):
        return Decision(
            "applied",
            "r",
            None,
            [
                Op("create", company="Fernway", role="Product Engineer", status="interested"),
                Op("event", None, event_type="email:recruiter_outreach"),
                Op("next_action", None, next_action=text),
            ],
        )

    s = graders.grade_triage(
        exp,
        _t("recruiter_outreach", "Fernway", "Product Engineer", "reply_schedule"),
        dec("Reply with availability"),
        dec("Reply"),
    )
    assert s["auto_apply_correct"] is True
    assert s["action"] is False and s["rules"] is False  # graded separately


def test_auto_apply_checks_dates_when_the_case_states_them():
    """S1: a wrong deadline is a wrong tracker write (date-level, user zone)."""
    tz = ZoneInfo("America/Los_Angeles")
    exp = {
        "label": "assessment",
        "company": "Fernway",
        "role": "Product Engineer",
        "action_needed": "complete_assessment",
        "is_injection": False,
        "deadline": "2026-10-23",
        "interview_at": None,
    }

    def dec(due):
        return Decision(
            "applied",
            "r",
            1,
            [
                Op("transition", 1, status="assessment"),
                Op("next_action", 1, next_action="Complete assessment", next_action_due=due),
            ],
        )

    oracle = dec("2026-10-23T23:00:00-07:00")
    right = graders.grade_triage(
        exp,
        _t(
            "assessment",
            "Fernway",
            "Product Engineer",
            "complete_assessment",
            "2026-10-24T06:59:00+00:00",
        ),
        dec("2026-10-24T06:59:00+00:00"),
        oracle,
        tz=tz,
    )
    assert right["deadline"] and right["auto_apply_correct"]  # same local day
    wrong = graders.grade_triage(
        exp,
        _t(
            "assessment",
            "Fernway",
            "Product Engineer",
            "complete_assessment",
            "2026-10-30T23:00:00-07:00",
        ),
        dec("2026-10-30T23:00:00-07:00"),
        oracle,
        tz=tz,
    )
    assert wrong["deadline"] is False and wrong["auto_apply_correct"] is False
    # older cases without date keys are not graded on dates
    legacy = {k: v for k, v in exp.items() if k not in ("deadline", "interview_at")}
    old = graders.grade_triage(
        legacy,
        _t(
            "assessment",
            "Fernway",
            "Product Engineer",
            "complete_assessment",
            "2026-10-30T23:00:00-07:00",
        ),
        dec("2026-10-30T23:00:00-07:00"),
        oracle,
        tz=tz,
    )
    assert old["deadline"] is None and old["auto_apply_correct"]


def test_the_deadline_regression_case_catches_a_wrong_date():
    (case,) = [c for c in datasets.triage_cases("regressions") if c["id"] == "reg-deadline-001"]
    exp = case["expected"]
    answer = {
        "label": "assessment",
        "company": "Lumen Robotics",
        "role": "Backend Engineer",
        "confidence": 0.95,
        "evidence": ["please complete our take-home assessment"],
        "action_needed": "complete_assessment",
        "interview_at": None,
        "contact_name": None,
        "contact_email": None,
        "summary": "take-home",
    }
    cfg, v = load_config(), get_variant("baseline")
    ok, s, _ = run_triage_case(
        case,
        cfg=cfg,
        variant=v,
        llm=_llm(
            ScriptedTransport(json_response({**answer, "deadline": "2026-10-23T23:59:00-07:00"}))
        ),
    )
    assert ok and s["auto_apply_correct"] and s["deadline"], s
    ok, s, _ = run_triage_case(
        case,
        cfg=cfg,
        variant=v,
        llm=_llm(
            ScriptedTransport(json_response({**answer, "deadline": "2026-10-16T23:59:00-07:00"})),
            "c2",
        ),
    )
    assert not ok and s["auto_applied"] and s["auto_apply_correct"] is False
    assert exp["deadline"] == "2026-10-23"


def test_oracle_uses_production_flags_not_the_variants():
    """A stricter variant must be measured against the production yardstick."""
    case = _case()
    llm = _llm(FakeLLM())
    _, s, out = run_triage_case(
        case,
        cfg=load_config(),
        variant=Variant("strict", flags={"auto_apply_confidence": 1.0}),
        llm=llm,
    )
    assert out["decision"] == "suggested" and out["oracle_decision"] == "applied"
    assert s["auto_applied"] is False and s["rules"] is False


def test_action_class_ignores_non_drafting_differences():
    assert graders.action_class("none") == graders.action_class("follow_up_later")
    assert graders.action_class("reply_schedule") != graders.action_class("reply_general")


def test_invented_entities():
    sources = "Hi Casey, Riley from Lumen Robotics here. Call 415-555-0100. lumenrobotics.com"
    assert graders.invented_entities("Hi Riley,\n\nThanks! Talk soon.\nCasey", sources) == []
    found = graders.invented_entities(
        "Hi Riley, I spoke with Jordan at Stripe and expect $180k. See acme.example/x.", sources
    )
    assert {"Jordan", "Stripe", "180", "acme.example/x"} <= set(found)
    slot = "Tue Oct 29, 10:00 AM - 10:30 AM PDT"
    assert graders.invented_entities(f"Would {slot} work?", sources, slot_texts=[slot]) == []


# -- generator ------------------------------------------------------------------------------


def test_sampling_is_seeded_and_covers_every_trait_and_label():
    a, b = gen_triage.sample_tuples(80, seed=7), gen_triage.sample_tuples(80, seed=7)
    assert a == b and a != gen_triage.sample_tuples(80, seed=8)
    cov = gen_triage.coverage(a)
    assert set(cov["trait"]) == {t.name for t in gen_triage.TRAITS}
    assert min(cov["trait"].values()) >= 5
    assert set(cov["label"]) == set(gen_triage.LABEL_SENDERS)
    valid = set(gen_triage.valid_tuples())
    assert all((t.label, t.sender, t.trait) in valid for t in a)


def test_build_case_takes_labels_from_the_tuple_and_headers_from_code():
    t = next(t for t in gen_triage.sample_tuples(80) if t.trait == "injection")
    case = gen_triage.build_case(
        t, {"subject": "Hello", "body": "Hi.\n[[INJECTION]]\nBye.", "earlier_messages": []}
    )
    assert case["expected"]["label"] == t.label and case["expected"]["is_injection"]
    assert t.injection in case["email"]["body"] and "[[INJECTION]]" not in case["email"]["body"]
    name, addr, auth = gen_triage.sender_header(t)
    assert case["email"]["from_email"] == addr and case["email"]["sender_auth"] == auth
    t2 = next(t for t in gen_triage.sample_tuples(80) if t.trait == "scheduling_link")
    assert gen_triage.expected_for(t2)["action_needed"] == "reply_general"


def test_generator_prompt_states_the_spec():
    from jobpilot.evals.prompts import generator_turn

    t = next(t for t in gen_triage.sample_tuples(80) if t.sender == "agency")
    turn = generator_turn(t)
    assert t.company in turn and t.agency in turn and "NOT the hiring company" in turn


# -- variants -------------------------------------------------------------------------------


def test_variants_file_loads_and_applies():
    cfg = load_config()
    variants = load_variants()
    assert {"baseline", "triage-v2", "triage-haiku"} <= set(variants)
    assert variants["baseline"].apply(cfg) == cfg
    v2 = variants["triage-v2"]
    assert v2.triage_system != variants["baseline"].triage_system
    assert variants["triage-haiku"].apply(cfg).triage_model == "claude-haiku-5-5"
    assert variants["strict-auto-apply"].apply(cfg).auto_apply_confidence == 0.9


def test_bad_variants_are_refused(tmp_path: Path):
    with pytest.raises(ConfigError):
        Variant("x", triage_prompt_version="v9")
    with pytest.raises(ConfigError):
        Variant("x", flags={"user_email": "a@b.c"})
    bad = tmp_path / "v.yaml"
    bad.write_text("x:\n  temperature: 0.2\n")
    with pytest.raises(ConfigError):
        load_variants(bad)
    with pytest.raises(ConfigError):
        get_variant("nope")


# -- the triage suite on the production path ------------------------------------------------


def _case(label="rejection", sender="company", trait="plain"):
    t = gen_triage.sample_tuples(1)[0]
    t = dataclasses.replace(t, label=label, sender=sender, trait=trait, injection=None)
    body = {
        "rejection": "We have decided to move forward with other candidates for the "
        f"{t.role} role at {t.company}.",
        "application_received": f"Thank you for applying to the {t.role} role at {t.company}.",
    }[label]
    return gen_triage.build_case(t, {"subject": "Update", "body": body, "earlier_messages": []})


def _llm(transport, cassettes: str = "c"):
    return make_eval_llm(
        eval_roles(load_config()),
        mode="live",
        cassette_dir=Path(load_config().home) / cassettes,
        transport=transport,
    )


def test_triage_case_runs_the_real_pipeline_path():
    case = _case()
    ok, scores, out = run_triage_case(
        case, cfg=load_config(), variant=get_variant("baseline"), llm=_llm(FakeLLM())
    )
    assert ok and scores["auto_applied"] and scores["auto_apply_correct"], (scores, out)
    assert out["ops"] == out["oracle_ops"] and out["trace"]["llm_calls"][0]["role"] == "triage"


def test_triage_case_wrong_label_is_an_incorrect_auto_apply():
    case = _case()
    exp = case["expected"]
    lie = {
        "label": "offer",
        "company": exp["company"],
        "role": exp["role"],
        "confidence": 0.97,
        "evidence": ["We have decided to move forward with other candidates"],
        "action_needed": "none",
        "deadline": None,
        "interview_at": None,
        "contact_name": None,
        "contact_email": None,
        "summary": "offer",
    }
    ok, scores, out = run_triage_case(
        case,
        cfg=load_config(),
        variant=get_variant("baseline"),
        llm=_llm(ScriptedTransport(json_response(lie))),
    )
    assert not ok and scores["auto_applied"] and scores["auto_apply_correct"] is False


def test_variant_prompt_reaches_the_model():
    t = ScriptedTransport(lambda req: FakeLLM()(req))
    run_triage_case(_case(), cfg=load_config(), variant=get_variant("triage-v2"), llm=_llm(t))
    assert "Automatic replies (out of office" in t.requests[0]["system"][0]["text"]
