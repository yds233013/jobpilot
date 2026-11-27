"""Local-model triage (SFT + GRPO): split, reward, metrics, ship rule and the offline CLI.
No model is loaded here: the CLI runs with the keyword FakeBackend."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from jobpilot.agent.prompts import TRIAGE_LABELS
from jobpilot.errors import JobPilotError
from jobpilot.evals.datasets import TRIAGE_SYNTHETIC, read_jsonl
from jobpilot.evals.rl_triage import data, report
from jobpilot.evals.rl_triage.cli import triage_local_app
from jobpilot.evals.rl_triage.metrics import summarize
from jobpilot.evals.rl_triage.reward import group_advantages, is_costly, reward

EXP = {"label": "interview_invite", "action_needed": "reply_general", "company": "Acme",
       "role": "Backend Engineer"}  # fmt: skip


def out(label, action="reply_general", company="Acme", role="Backend Engineer") -> str:
    return json.dumps({"label": label, "action_needed": action, "company": company, "role": role})


# -- reward -----------------------------------------------------------------------------------


def test_reward_exact_match_gets_label_action_and_fields():
    r, info = reward(out("interview_invite"), EXP)
    assert r == pytest.approx(1.4) and info["correct"] and info["format_ok"]


def test_reward_wrong_label_gets_nothing_for_other_fields():
    r, info = reward(out("rejection"), EXP)
    assert r == 0.0 and not info["correct"] and not info["costly"]


def test_reward_costly_miss_is_penalized_beyond_a_plain_miss():
    r, info = reward(out("not_job_related"), EXP)
    assert r == -1.0 and info["costly"]
    r, info = reward(out("job_alert"), EXP)
    assert info["costly"]


def test_reward_format_error_and_unknown_label():
    assert reward("I think it's an interview", {**EXP, "label": "rejection"})[0] == -1.0
    assert reward(out("interview"), {**EXP, "label": "rejection"})[0] == -1.0
    # a format error on an important email is also a costly miss
    r, info = reward("garbage", EXP)
    assert r == -2.0 and info["costly"] and not info["format_ok"]


def test_parse_tolerates_surrounding_text_and_bad_action():
    p = data.parse_output('Sure! {"label": "offer", "action_needed": "dance"} done')
    assert p["label"] == "offer" and p["action_needed"] == "none" and not p["action_ok"]
    assert data.parse_output("{not json}") is None
    assert data.parse_output("") is None


def test_costly_only_for_important_emails_filed_as_noise():
    assert is_costly("offer", "not_job_related") and is_costly("assessment", None)
    assert not is_costly("rejection", "not_job_related")
    assert not is_costly("offer", "application_followup_from_company")


def test_group_advantages():
    assert group_advantages([1.0, 1.0, 1.0, 1.0]) == [0.0] * 4
    a = group_advantages([1.0, 0.0, 0.0, -1.0])
    assert sum(a) == pytest.approx(0.0, abs=1e-6) and a[0] > 0 > a[3]


# -- split ------------------------------------------------------------------------------------


def test_frozen_split_is_disjoint_stratified_and_matches_the_dataset():
    s = data.load_split()
    syn = read_jsonl(TRIAGE_SYNTHETIC)
    assert not set(s["dev"]) & set(s["test"])
    assert set(s["dev"]) | set(s["test"]) == {c["id"] for c in syn}
    assert data.stratified_halves(syn) == (s["dev"], s["test"])  # deterministic
    for split in ("dev", "test"):
        labels = {c["expected"]["label"] for c in data.eval_cases(split, s)}
        assert labels == set(TRIAGE_LABELS)  # every label in both halves
    assert not any(i.startswith("syn-") for i in s["train_dropped_near_dup"])


def test_a_changed_case_is_refused():
    s = data.load_split()
    s = {**s, "eval_sha": {**s["eval_sha"], s["test"][0]: "0" * 20}}
    with pytest.raises(JobPilotError, match="changed"):
        data.eval_cases("test", s)


def test_build_split_drops_near_duplicates_and_refuses_id_overlap():
    syn = read_jsonl(TRIAGE_SYNTHETIC)[:6]
    copy = {**syn[0], "id": "ft-1"}
    email = {**syn[1]["email"], "subject": "x", "body": "completely different words here"}
    other = {**syn[1], "id": "ft-2", "email": email}
    s = data.build_split(syn, [copy, other])
    assert "ft-1" in s["train_dropped_near_dup"] and s["train_n"] == 1
    with pytest.raises(JobPilotError):
        data.build_split(syn, [syn[0]])


def test_prompt_and_target_shape():
    case = data.eval_cases("dev")[0]
    msgs = data.chat_messages(case)
    assert msgs[0]["content"] == data.LOCAL_SYSTEM and "<untrusted_email>" in msgs[1]["content"]
    assert data.parse_output(data.target_text(case))["label"] == case["expected"]["label"]


# -- metrics / Haiku / ship rule --------------------------------------------------------------


def test_summarize_counts_costly_over_important_emails():
    rows = [
        {"id": "a", "true": "offer", "pred": "offer", "latency_ms": 10, "via": "model"},
        {"id": "b", "true": "offer", "pred": "not_job_related", "latency_ms": 30, "via": "model"},
        {"id": "c", "true": "rejection", "pred": None, "latency_ms": 20, "via": "model"},
        {"id": "d", "true": "job_alert", "pred": "job_alert", "latency_ms": 0, "via": "front_end"},
    ]
    s = summarize(rows)
    assert s["accuracy"]["k"] == 2 and s["costly"]["k"] == 1 and s["costly"]["n"] == 2
    assert s["format_errors"]["k"] == 1 and s["latency_ms"]["n_model_calls"] == 3
    assert s["per_class_recall"]["offer"] == {"recall": 0.5, "k": 1, "n": 2}


def test_haiku_reference_covers_test_and_is_free():
    s = report.haiku_summary(data.eval_cases("test"))
    assert s["n"] == len(data.load_split()["test"]) and 0.8 < s["accuracy"]["rate"] <= 1.0


def test_ship_rule():
    def m(k, n, ck, cn):
        return summarize([{"id": str(i), "true": "offer", "pred": "offer" if i < k else
                           ("not_job_related" if i < k + ck else "rejection"),
                           "latency_ms": 1, "via": "model"} for i in range(n)])  # fmt: skip

    haiku = m(44, 46, 0, 0)
    assert report.ship_decision(m(40, 46, 0, 0), haiku)["ship"]
    assert not report.ship_decision(m(25, 46, 0, 0), haiku)["ship"]  # CI below Haiku's
    assert not report.ship_decision(m(44, 46, 1, 0), haiku)["ship"]  # one costly miss


def test_frozen_test_runs_once(tmp_path):
    p = report.guard_test_run(tmp_path, "sft")
    p.write_text("{}")
    with pytest.raises(JobPilotError, match="already run"):
        report.guard_test_run(tmp_path, "sft")


# -- CLI (offline, fake backend) --------------------------------------------------------------


@pytest.fixture
def rl_home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "rl"
    monkeypatch.setenv("JOBPILOT_RL_TRIAGE_HOME", str(home))
    return home


def test_cli_fake_run_on_dev_and_test_guard(rl_home):
    r = CliRunner().invoke(triage_local_app, ["run", "--backend", "fake", "--split", "dev"])
    assert r.exit_code == 0, r.output
    saved = json.loads((rl_home / "dev" / "fake.json").read_text())
    assert saved["summary"]["n"] == len(data.load_split()["dev"])
    assert "Accuracy" in r.output
    args = ["run", "--backend", "fake", "--split", "test", "--tag", "fake"]
    assert CliRunner().invoke(triage_local_app, args).exit_code == 0
    again = CliRunner().invoke(triage_local_app, args)
    assert again.exit_code == 1 and "already run" in again.output
    t = CliRunner().invoke(triage_local_app, ["table", "--tags", "fake"])
    assert t.exit_code == 0 and "haiku-v2" in t.output and "'ship': False" in t.output


def test_cli_haiku_and_split_refuses_overwrite(rl_home):
    assert "haiku-v2" in CliRunner().invoke(triage_local_app, ["haiku"]).output
    r = CliRunner().invoke(triage_local_app, ["split"])
    assert r.exit_code == 1 and "frozen" in r.output


def test_sft_lora_args_parse_with_mlx_lm_s_own_parser():
    lora = pytest.importorskip("mlx_lm.lora")
    from jobpilot.evals.rl_triage import sft

    ns = lora.build_parser().parse_args(sft.lora_args("m", Path("d"), Path("a"), 20))
    assert ns.mask_prompt and ns.iters == 20
