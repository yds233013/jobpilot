"""Taste (docs/TASTE.md): the outreach writer's style checks and retry, the precision fixes
that stopped pushing drafts toward stiff wording, and the sounds_like_a_person judge's
labeled set and calibration code. Everything here is $0: no judge or writer runs live."""

from __future__ import annotations

import json
import re
from collections import Counter
from types import SimpleNamespace

import pytest

from jobpilot.recruiting import outreach
from jobpilot.recruiting.ats import Role
from jobpilot.recruiting.config import RecruitingProfile
from jobpilot.recruiting.evals import fixtures as fx
from jobpilot.recruiting.people import Person
from jobpilot.recruiting.practice import taste
from jobpilot.recruiting.voice import ProfileVoice, VoiceBrief

# -- the style checks ---------------------------------------------------------------------------

RECORDED_TEMPLATE = """Hi Dev,

I saw Relaypoint is hiring its first GTM Engineer to build the Clay and HubSpot automations \
behind your outbound motion. That's the kind of work I want to do.

A bit about me: I did a sales ops internship at Pinecrest. I also wrote a Python script \
enriching 2,000 leads. I know Python, SQL and Clay.

Would you be open to a short chat about the role? If someone else on the team is better to \
talk to, I'd appreciate a pointer.

Thanks,
Alex"""

TASTE_GOOD = """Hi Dev,

You write about outbound experiments, and the first GTM hire owning the Clay and HubSpot \
setup sounds like where those experiments would get built.

The closest thing I've made is a Python script that enriched 2,000 leads, and I use Clay \
and SQL. Before that I did sales ops at Pinecrest.

Would you be up for a 15-minute call next week?

Thanks,
Alex"""


def kinds(flags):
    return {f.split(":")[0] for f in flags}


def test_the_recorded_template_gets_named_problems():
    k = kinds(outreach.taste_flags(RECORDED_TEMPLATE, "email", sign="Alex"))
    assert {"found_it_opener", "stock_phrase", "about_me_header", "two_asks"} <= k


def test_a_draft_written_to_taste_has_no_flags():
    assert outreach.taste_flags(TASTE_GOOD, "email", sign="Alex") == []
    for first in ("Priya", "Dana"):  # the gate's canonical good drafts
        d = fx.good_draft(first)
        assert outreach.taste_flags(d["email_body"], "email", sign="Casey") == []
        assert outreach.taste_flags(d["linkedin_note"], "linkedin", sign="Casey") == []
    for d in (fx.globex_draft("Sam"), fx.initech_draft("Rita")):
        assert outreach.taste_flags(d["email_body"], "email", sign="Casey") == []


@pytest.mark.parametrize("text,kind,flag", [
    ("Hi Jo,\n\nMy name is Casey and I study CS. Worth a call?\n\nCasey", "email",
     "found_it_opener"),
    ("Hi Jo,\n\nI came across the role on LinkedIn. Worth a call?\n\nCasey", "email",
     "found_it_opener"),
    ("Hi Jo,\n\nYour eval post was great. Could we talk? Or who should I ask?\n\nCasey",
     "email", "two_asks"),
    ("Hi Jo,\n\nYour eval post was great. Could we talk? If you're not the right person, "
     "no problem.\n\nCasey", "email", "two_asks"),
    ("Hi Jo,\n\nI am finishing my MS. I am looking for ML roles. Could we talk?\n\nCasey",
     "email", "stiff"),
    ("Hi Jo,\n\nYour eval post was great. I'd be a great fit and could hit the ground running."
     "\n\nCasey", "email", "overclaim"),
    ("Hi Jo,\n\nSorry to bother you! Could we talk?\n\nCasey", "email", "apology_hedge"),
    ("Hi Jo,\n\nI was just wondering if you have a minute. No worries if not.\n\nCasey",
     "email", "apology_hedge"),
    ("Hi Jo,\n\nThank you so much for today. I really appreciate your time.\n\nThanks,\nCasey",
     "thank_you", "repeated_thanks"),
    ("Hi Jo,\n\nThe eval harness is why I'm writing. So I wanted to write to you directly. "
     "Could we talk?\n\nCasey", "email", "meta"),
    ("Hi Jo!\n\nLove the team! Could we talk!\n\nCasey", "email", "exclamations"),
    ("Hi Jo,\n\n" + "word " * 130 + "\n\nCasey", "email", "too_long"),
    ("Jo, one. Two here. Three there. Four now. Five?", "linkedin", "too_long"),
    ("I am passionate about your mission.", "answer", "ai_tell"),
])  # fmt: skip
def test_each_style_check_fires(text, kind, flag):
    assert flag in kinds(outreach.taste_flags(text, kind, sign="Casey"))


@pytest.mark.parametrize("text,kind", [
    ("Hi Priya,\n\nSure, any of these work for me:\n\n- Wed 1:00 PM ET\n- Thu 11:00 AM ET\n\n"
     "Thanks,\nCasey", "reply"),
    ("Hi Dana,\n\nThanks for the time today. The bit about per-query evals stuck with me.\n\n"
     "Looking forward to next steps.\n\nCasey", "thank_you"),
    ("Hi Rita,\n\nWho's the hiring manager for the Applied AI role, or is it you?\n\nThanks,\n"
     "Casey", "email"),  # one question, a routing ask to a recruiter is fine
    ("I saw your talk on ranking evals at PyData and it changed how I built mine.", "email"),
])  # fmt: skip
def test_no_style_flag_on_plain_human_notes(text, kind):
    assert outreach.taste_flags(text, kind, sign="Casey") == []


# -- the writer: style asks for one rewrite, never drops a grounded draft ------------------------

POSTING = ("As our first GTM Engineer you will build the Clay and HubSpot automations behind "
           "our outbound motion. New grads welcome.")


def _world():
    role = Role(key="gh:relay:1", ats="greenhouse", board="relay", company="Relaypoint",
                title="GTM Engineer (New Grad)", description=POSTING)
    person = Person(name="Dev Patel", title="Head of Growth", kind="hiring_manager",
                    source="web_search",
                    evidence="Dev Patel leads growth at Relaypoint and writes about outbound "
                    "experiments.")
    rp = RecruitingProfile(target_roles=("GTM Engineer",), user_name="Alex Rivera",
                           background=("sales ops internship at Pinecrest",
                                       "wrote a Python script that enriched 2,000 leads",
                                       "use Clay and SQL"))
    return role, person, rp


def _draft(body):
    return json.dumps({"subject": "the first gtm hire", "email_body": body,
                       "linkedin_note": "Dev, your Clay and HubSpot automations are why I'm "
                       "applying. I built a Python lead script and would love to connect.",
                       "fact": "build the Clay and HubSpot automations",
                       "fact_source": "posting"})


class Writer:
    def __init__(self, *bodies):
        self.bodies, self.calls = list(bodies), []

    def complete(self, role, *, step, system_prompt, messages, output_schema):
        self.calls.append(messages)
        body = self.bodies[min(len(self.calls), len(self.bodies)) - 1]
        return SimpleNamespace(text=_draft(body), stop_reason="end_turn")


def test_clean_draft_is_kept_first_time():
    role, person, rp = _world()
    w = Writer(TASTE_GOOD)
    d = outreach.write(w, ProfileVoice(), role, person, rp)
    assert d.problems == [] and d.style == [] and len(w.calls) == 1


def test_style_problems_get_one_rewrite_with_the_problems_listed():
    role, person, rp = _world()
    w = Writer(RECORDED_TEMPLATE, TASTE_GOOD)
    d = outreach.write(w, ProfileVoice(), role, person, rp)
    assert len(w.calls) == 2 and d.problems == [] and d.style == []
    feedback = w.calls[1][-1]["content"]
    assert "Style problems" in feedback and "found_it_opener" in feedback


def test_style_never_drops_a_grounded_draft():
    role, person, rp = _world()
    w = Writer(RECORDED_TEMPLATE, RECORDED_TEMPLATE)
    d = outreach.write(w, ProfileVoice(), role, person, rp)
    assert len(w.calls) == 2 and d.problems == [] and "two_asks" in kinds(d.style)


def test_a_grounding_problem_still_drops_the_draft():
    role, person, rp = _world()
    bad = TASTE_GOOD.replace("Before that", "After my internship at Google, before that")
    d = outreach.write(Writer(bad, bad), ProfileVoice(), role, person, rp)
    assert any("name not in the inputs: google" in p for p in d.problems)


def test_the_cleaner_grounded_attempt_wins():
    """A rewrite that breaks a grounding rule never replaces a grounded first draft."""
    role, person, rp = _world()
    bad = TASTE_GOOD.replace("Before that", "After my internship at Google, before that")
    d = outreach.write(Writer(RECORDED_TEMPLATE, bad), ProfileVoice(), role, person, rp)
    assert d.problems == [] and "Pinecrest" in d.body and "Google" not in d.body


def test_default_voice_only_without_the_users_own():
    role, person, rp = _world()
    assert outreach.DEFAULT_VOICE in outreach.writer_prompt(role, person, rp, VoiceBrief())
    mine = outreach.writer_prompt(role, person, rp, VoiceBrief(notes=("all lowercase",)))
    assert "all lowercase" in mine and outreach.DEFAULT_VOICE not in mine


def test_writer_system_teaches_taste_and_keeps_the_scripted_marker():
    s = outreach.WRITER_SYSTEM
    assert s.startswith("You write short cold outreach")  # the scripted models key on it
    for must in ("hook comes first", "One ask", "Bridge", "contractions", "Never oversell"):
        assert must in s


# -- precision fixes: plain human wording is no longer a hard failure ---------------------------


def _g(about="MS in Computer Science at UC San Diego, 2026", posting="Machine Learning "
       "Engineer, New Grad. Train ranking models in PyTorch."):
    return outreach.Grounding(posting, "Arjun Mehta", about, ("Arjun Mehta", "Vectorlane",
                              "Morgan Diaz", "Machine Learning Engineer, New Grad"))


def test_acronyms_of_the_users_own_names_and_plurals():
    g = _g()
    assert outreach._unknown_names("I'm at UCSD. Are you hiring MLEs? Sounds fun.", g) == []
    assert outreach._unknown_names("I interned at Globex.", g)


def test_a_line_after_the_sign_off_starts_a_sentence():
    g = _g()
    assert outreach._unknown_names("Thanks,\nMorgan\nSaw your ranking post.", g) == []


def test_last_summer_is_not_a_name():
    assert outreach._unknown_names("Last summer I trained models in PyTorch.", _g()) == []


def test_a_fallback_ask_is_style_not_an_invented_claim():
    s = "If someone else on the team is better to talk to, I'd appreciate a pointer."
    assert outreach.unbacked_first_person(s, _g()) == []
    assert "two_asks" in kinds(outreach.taste_flags("Hi Arjun,\n\nCould we talk? " + s, "email"))


# -- the sounds_like_a_person labeled set --------------------------------------------------------


@pytest.fixture(scope="module")
def all_cases():
    return taste.cases("all")


def test_test_split_is_frozen():
    assert taste.sha256(taste.TEST) == taste.TEST_SHA256, "taste_set/test.jsonl was edited"
    assert taste.TEST_SHA256 in taste.README.read_text(encoding="utf-8")


def test_a_changed_test_file_is_refused(tmp_path, monkeypatch):
    bad = tmp_path / "test.jsonl"
    bad.write_text(taste.TEST.read_text(encoding="utf-8").replace("pass", "fail", 1))
    monkeypatch.setattr(taste, "TEST", bad)
    with pytest.raises(ValueError, match="changed after it was frozen"):
        taste.cases("test")


def test_set_counts_and_fields(all_cases):
    n = Counter(c["label"] for c in all_cases)
    assert n["pass"] >= 30 and n["fail"] >= 30, n
    for split in ("dev", "test"):
        m = Counter(c["label"] for c in all_cases if c["split"] == split)
        assert m["pass"] >= 15 and m["fail"] >= 15, (split, m)
    assert {c["kind"] for c in all_cases} == set(taste.KINDS)
    for c in all_cases:
        assert c["reason"].strip() and c["source"] and c["text"].strip()
    assert len({c["id"] for c in all_cases}) == len(all_cases)


def test_split_is_by_group(all_cases):
    """An edited rewrite and its recorded original never straddle dev and test."""
    by = {}
    for c in all_cases:
        by.setdefault(c["group"], set()).add(c["split"])
    assert all(len(s) == 1 for s in by.values())
    assert {c["split"] for c in taste.load(taste.DEV)} == {"dev"}
    assert {c["split"] for c in taste.load(taste.TEST)} == {"test"}


def test_neither_source_decides_the_label(all_cases):
    """Recorded drafts include passes and hand-written ones include fails."""
    by = Counter((c["source"].split(" ")[0], c["label"]) for c in all_cases)
    assert by[("recorded", "pass")] >= 5 and by[("hand-written", "fail")] >= 15, by


def test_rubric_shares_no_phrase_with_any_case(all_cases):
    def grams(t, n=5):
        w = re.findall(r"[a-z0-9']+", t.lower())
        return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}

    rubric = grams(taste.SYSTEM)
    for c in all_cases:
        assert not rubric & grams(c["text"]), (c["id"], rubric & grams(c["text"]))


# -- the judge and its calibration (scripted model) ----------------------------------------------


class Judge:
    """Fails exactly the cases whose id is in ``fail_ids``."""

    def __init__(self, fail_ids=()):
        self.fail_ids, self.calls = set(fail_ids), []

    def complete(self, role, *, step, system_prompt, messages, output_schema):
        assert role == "judge" and system_prompt == taste.SYSTEM
        assert output_schema == taste.SCHEMA
        self.calls.append(messages[0]["content"])
        cid = step.rsplit(":", 1)[-1]
        ok = cid not in self.fail_ids
        return SimpleNamespace(text=json.dumps({"critique": "x", "pass": ok,
                                                "offending_quote": "" if ok else "q"}))


def test_prompt_shows_the_draft_and_its_context(all_cases):
    c = next(c for c in all_cases if c["kind"] == "cold_email" and c["subject"])
    p = taste.prompt(c)
    assert f"Subject: {c['subject']}" in p and c["text"] in p
    assert "<recipient>" in p and c["context"]["recipient"] in p and "<posting>" in p


def test_calibration_table_tpr_tnr_wilson():
    cs = taste.load(taste.DEV)
    fails = [c["id"] for c in cs if c["label"] == "fail"]
    passes = [c["id"] for c in cs if c["label"] == "pass"]
    j = Judge(fail_ids=fails[:-1] + passes[:1])  # misses one failure, fails one pass
    rows = taste.run(j, cs)
    tab = taste.table(rows)
    assert len(j.calls) == len(cs)
    assert tab["n_fail"] == len(fails) and tab["n_pass"] == len(passes)
    assert tab["tpr"] == round((len(fails) - 1) / len(fails), 4)
    assert tab["tnr"] == round((len(passes) - 1) / len(passes), 4)
    assert set(tab["misses"]) == {fails[-1], passes[0]}
    lo, hi = tab["tpr_ci95"]
    assert 0 < lo < tab["tpr"] < hi <= 1


def test_scored_needs_calibration_rates_and_the_same_rubric():
    assert taste.scored({}) == (False, "not calibrated")
    good = {"version": taste.version(), "tpr": 0.95, "tnr": 0.92, "n_fail": 25, "n_pass": 20}
    assert taste.scored(good)[0]
    assert not taste.scored({**good, "tnr": 0.85})[0]
    assert taste.scored({**good, "version": "old"}) == (False, "prompt changed since calibration")


def test_baseline_matches_the_readme():
    """The deterministic checks' numbers on the frozen test split, as documented."""
    tab, _ = taste.baseline("test")
    readme = taste.README.read_text(encoding="utf-8")
    lo, hi = tab["tpr_ci95"]
    assert f"| test | {tab['tpr']:.2f} [{lo:.2f}, {hi:.2f}] ({tab['n_fail']})" in readme
    tlo, thi = tab["tnr_ci95"]
    assert f"{tab['tnr']:.2f} [{tlo:.2f}, {thi:.2f}] ({tab['n_pass']})" in readme


def test_cli_baseline_is_free_and_live_test_needs_once(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from jobpilot.cli import app
    from jobpilot.recruiting import cli as rcli

    def no_spend(*a, **k):
        raise AssertionError("no transport for a baseline or a refused run")

    monkeypatch.setattr(rcli, "practice_transport", no_spend)
    r = CliRunner()
    out = r.invoke(app, ["recruit", "taste-calibrate", "--split", "test", "--baseline"])
    assert out.exit_code == 0, out.output
    assert "0.84" in out.output and "1.00" in out.output
    out = r.invoke(app, ["recruit", "taste-calibrate", "--split", "test", "--mode", "live"])
    assert out.exit_code != 0 and "--once" in out.output
    out = r.invoke(app, ["recruit", "taste-calibrate", "--split", "dev", "--once"])
    assert out.exit_code != 0


def test_cli_replay_without_cassettes_is_loud(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from jobpilot.cli import app
    from jobpilot.recruiting.practice import runner

    monkeypatch.setattr(runner, "CASSETTES", tmp_path / "none")
    out = CliRunner().invoke(app, ["recruit", "taste-calibrate", "--split", "dev"])
    assert out.exit_code != 0
