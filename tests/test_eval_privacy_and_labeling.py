"""Real mail never reaches the repo; the labeling tools; judge calibration."""

import json
import os
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest
from eval_fakes import FakeLLM
from phase2_helpers import msg

from jobpilot.agent.store import Store
from jobpilot.errors import JobPilotError
from jobpilot.evals import datasets, gate
from jobpilot.evals.judge import calibrate
from jobpilot.evals.labeling import TriageLabeler, calibration_pairs, label_judge, label_real
from jobpilot.evals.llm import eval_roles, make_eval_llm
from jobpilot.evals.store import EvalStore, Result
from jobpilot.evals.world import is_synthetic_domain
from jobpilot.tracker.cache import SqliteMessageCache
from jobpilot.tracker.repo import Tracker

REPO = Path(__file__).resolve().parents[1]
ADDRESS = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
GMAIL_ID = re.compile(r"\b[0-9a-f]{16}\b")  # Gmail API message ids


FAKE_ID = "18c2f00a" + "a1b2c3d4"  # built at runtime so this file has no Gmail-like id
# The user's real addresses/domains. Defaults: the repo's own git identity and the
# university domain; set JOBPILOT_PRIVATE_ADDRESSES / JOBPILOT_PRIVATE_DOMAINS (comma
# separated) to your Gmail address and any other domain. Tests never read ~/.jobpilot.
PRIVATE_DOMAINS = {"berkeley.edu"}
# Addresses at a private domain that are allowed, each with a reason.
# pyproject.toml carries the owner's git identity as package author metadata.
OWNER_METADATA = {"pyproject.toml"}
ALLOWED = {
    ("tests/test_companies.py", "pi@berkeley.edu"),  # generic role addresses, Phase 1 tests
    ("tests/test_companies.py", "mailer-daemon@berkeley.edu"),
    ("tests/test_tracker.py", "pi@berkeley.edu"),
}


def _tracked_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout.split()
    return [REPO / f for f in out if (REPO / f).is_file()]


def _private() -> tuple[set[str], set[str]]:
    env = lambda k: {x.strip().lower() for x in os.environ.get(k, "").split(",") if x.strip()}  # noqa: E731
    addresses = env("JOBPILOT_PRIVATE_ADDRESSES")
    git = (
        subprocess.run(["git", "config", "user.email"], cwd=REPO, capture_output=True, text=True)
        .stdout.strip()
        .lower()
    )
    if git:
        addresses.add(git)
    domains = PRIVATE_DOMAINS | env("JOBPILOT_PRIVATE_DOMAINS")
    domains |= {a.rpartition("@")[2] for a in addresses} - {"gmail.com", "users.noreply.github.com"}
    return addresses, domains


def test_whole_repo_has_no_private_addresses_or_message_ids():
    """S7: every tracked file. No address of the user's (except reviewed metadata), no
    address at a private domain outside the allow-list, no Gmail-style message id."""
    addresses, domains = _private()
    for path in _tracked_files():
        rel = str(path.relative_to(REPO))
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for m in ADDRESS.finditer(text):
            addr, dom = m.group(0).lower(), m.group(1).lower()
            if (rel, addr) in ALLOWED or rel in OWNER_METADATA:
                continue
            if rel == "tests/test_eval_privacy_and_labeling.py" and addr in {a for _, a in ALLOWED}:
                continue  # this file lists the allowed addresses
            assert addr not in addresses, f"{rel}: {addr}"
            assert dom not in domains, f"{rel}: {addr}"
        assert not GMAIL_ID.search(text), f"{rel} contains a Gmail-style message id"


def test_eval_data_is_synthetic_only():
    """Committed eval data: every address at a synthetic domain, never gmail.com or a
    private domain, and no case from real mail."""
    _, domains = _private()
    data = [p for p in _tracked_files() if datasets.DATA_DIR in p.parents]
    assert data, "eval data is not tracked by git"
    for path in data:
        text = path.read_text(encoding="utf-8")
        for m in ADDRESS.finditer(text):
            assert is_synthetic_domain(m.group(1)), f"{path.name}: {m.group(0)}"
        assert '"source": "real"' not in text, path.name
        low = text.lower()
        assert "gmail.com" not in low and not any(d in low for d in domains), path.name


def test_real_cases_cannot_be_written_into_the_repo(tmp_path):
    with pytest.raises(JobPilotError):
        datasets.write_jsonl(datasets.DATA_DIR / "x.jsonl", [{"id": "r", "source": "real"}])
    assert not (datasets.DATA_DIR / "x.jsonl").exists()
    local = tmp_path / "evals" / "real.jsonl"
    datasets.write_jsonl(local, [{"id": "r", "source": "real"}])
    assert local.stat().st_mode & 0o777 == 0o600


def test_leaked_tokens_catches_names_and_phones_from_the_body():
    """S6: names and phone numbers inside the original body count too."""
    original = {
        "message_id": FAKE_ID,
        "expected": {"company": "Hooli"},
        "email": {
            "from_email": "hr@hooli.xyz",
            "from_name": "HR",
            "to": ["me@school.edu"],
            "subject": "Next steps",
            "body": "Hi, I spoke with Monica Hall today. Call her at "
            "(415) 555-0199 or see piedpiper.example/jobs.",
        },
    }
    anon = "Hi, I spoke with Monica today. Call her at 415.555.0199 or see piedpiper.example/jobs."
    leaks = gate.leaked_tokens(original, anon, user_name="Pat Doe", user_email="me@school.edu")
    assert {"Monica", "4155550199", "piedpiper.example/jobs"} <= set(leaks)
    clean = "Hi, I spoke with Riley Chen today. Call her at 555-0100 or see example.com/jobs."
    assert (
        gate.leaked_tokens(original, clean, user_name="Pat Doe", user_email="me@school.edu") == []
    )


def test_leaked_tokens_catches_leftovers():
    original = {
        "message_id": FAKE_ID,
        "expected": {"company": "Hooli"},
        "email": {
            "from_email": "gavin@hooli.xyz",
            "from_name": "Gavin Belson",
            "to": ["me@school.edu"],
        },
    }
    leaks = gate.leaked_tokens(
        original, "Hi from Gavin at hooli.xyz", user_name="Pat Doe", user_email="me@school.edu"
    )
    assert "Gavin" in leaks and "hooli.xyz" in leaks
    assert (
        gate.leaked_tokens(
            original,
            "Hi from Riley at Lumen Robotics",
            user_name="Pat Doe",
            user_email="me@school.edu",
        )
        == []
    )


def test_promote_real_mail_is_anonymized_and_confirmed(tmp_path, monkeypatch, jobpilot_home):
    monkeypatch.setattr(datasets, "REGRESSIONS", tmp_path / "regressions.jsonl")
    real = {
        "id": f"real-{FAKE_ID}",
        "source": "real",
        "message_id": FAKE_ID,
        "now": "2026-10-20T18:00:00+00:00",
        "email": {
            "from_name": "Gavin Belson",
            "from_email": "gavin@hooli.xyz",
            "to": ["pat@school.edu"],
            "subject": "Hooli update",
            "date": "2026-10-20T17:00:00+00:00",
            "sender_auth": "verified",
            "body": "We were impressed; however, Hooli will not move forward.",
        },
        "world": {
            "applications": [
                {"company": "Hooli", "role": "SWE", "status": "applied", "domain": "hooli.xyz"}
            ]
        },
        "expected": {
            "label": "rejection",
            "company": "Hooli",
            "role": "SWE",
            "action_needed": "none",
            "is_injection": False,
        },
    }
    datasets.write_jsonl(datasets.triage_real_path(), [real])
    llm = make_eval_llm(
        eval_roles(_cfg()), mode="live", cassette_dir=jobpilot_home / "c", transport=FakeLLM()
    )
    with pytest.raises(JobPilotError, match="not confirmed"):
        gate.promote(
            FAKE_ID,
            llm=llm,
            confirm=lambda s: False,
            user_name="Pat Doe",
            user_email="pat@school.edu",
        )
    row = gate.promote(
        FAKE_ID,
        llm=llm,
        confirm=lambda s: True,
        user_name="Pat Doe",
        user_email="pat@school.edu",
    )
    text = json.dumps(row)
    assert row["case"]["id"] == "reg-001" and row["case"]["source"] == "regression"
    assert "hooli" not in text.lower() and "gavin" not in text.lower()
    assert row["case"]["expected"]["label"] == "rejection"
    assert row["case"]["expected"]["company"] == row["case"]["world"]["applications"][0]["company"]


def _cfg():
    from jobpilot.config import load_config

    return load_config()


# -- the real-mail labeler ------------------------------------------------------------------


def _gmail_resource(m) -> dict:
    from conftest import b64

    headers = [
        {"name": "From", "value": f"{m.from_name} <{m.from_email}>"},
        {"name": "To", "value": ", ".join(m.to)},
        {"name": "Subject", "value": m.subject},
        {"name": "Date", "value": m.date.strftime("%a, %d %b %Y %H:%M:%S +0000")},
    ]
    return {
        "id": m.id,
        "threadId": m.thread_id,
        "labelIds": ["INBOX"],
        "snippet": "",
        "internalDate": str(int(m.date.timestamp() * 1000)),
        "payload": {
            "mimeType": "text/plain",
            "headers": headers,
            "filename": "",
            "body": {"data": b64(m.body_text), "size": len(m.body_text)},
        },
    }


@pytest.fixture
def product_db(jobpilot_home):
    """A product DB with three cached, triaged emails (two labels)."""
    db_path = jobpilot_home / "jobpilot.db"
    jobpilot_home.mkdir(parents=True, exist_ok=True)
    tracker = Tracker.open(db_path)
    store, cache = Store(tracker.conn), SqliteMessageCache(tracker.conn)
    tracker.upsert_application(
        "Acme", "Backend Engineer", status="applied", company_domain="acme.com"
    )
    for i, label in enumerate(["rejection", "rejection", "interview_invite"]):
        m = msg(f"real{i}", subject=f"Subject {i}")
        cache.put(m.id, _gmail_resource(m), "full")
        store.save_triage(
            m.id,
            "inbox",
            {
                "status": "verified",
                "label": label,
                "company": "Acme",
                "role": "Backend Engineer",
                "action_needed": "none",
                "confidence": 0.9,
            },
        )
    tracker.close()
    return db_path


def test_labeler_is_one_key_per_decision(product_db, tmp_path):
    keys = iter(
        [
            "\r",  # 1: accept as is
            "l",
            "7",
            "\r",  # 2: relabel to offer (7th label), save
            "q",
        ]
    )
    shown = []
    labeler = TriageLabeler(
        getkey=lambda: next(keys),
        ask=lambda q: "",
        show=shown.append,
        user={"name": "Pat", "email": "pat@example.com"},
    )
    out = tmp_path / "evals" / "real.jsonl"
    assert label_real(product_db, 3, labeler, out) == 2
    rows = datasets.read_jsonl(out)
    assert [r["expected"]["label"] for r in rows] == ["interview_invite", "offer"]  # round-robin
    assert rows[0]["world"]["applications"][0]["company"] == "Acme"
    assert rows[0]["source"] == "real" and rows[0]["email"]["subject"].startswith("Subject")
    # already-labeled emails are not shown again
    keys = iter(["s"])
    labeler.getkey = lambda: next(keys)
    assert label_real(product_db, 3, labeler, out) == 0
    assert out.stat().st_mode & 0o777 == 0o600


# -- judge labels + calibration -------------------------------------------------------------


def _judged_run(
    store,
    run_id="d1",
    judge_says=(True, True, False, True, False, True),
    rubric="v2",
    model="claude-sonnet-5-5",
):
    store.start_run(
        run_id, "drafting", "baseline", dataset=None, git_sha=None, config={"judge_model": model}
    )
    for i, j in enumerate(judge_says):
        verdicts = {
            c: {"pass": j, "critique": "x", "rubric": rubric, "model": model}
            for c in ("answers_the_ask", "concise", "tone_appropriate", "no_overcommitment")
        }
        outputs = {
            "draft": {"body": "b"},
            "judge": verdicts,
            "judge_inputs": {
                "task": "reply_general",
                "thread": f"THREAD-{i}",
                "facts": f"SLOTS-{i}",
                "draft": "b",
            },
        }
        store.add_result(Result(run_id, f"s{i}", 0, True, {}, outputs, None, 0, 0))


def test_label_judge_and_calibrate(jobpilot_home):
    store = EvalStore.open()
    _judged_run(store)
    # the human says fail on s3 and s4; the judge said fail on s2 and s4
    shown: list[str] = []
    current = {"case": None}

    def show(text):
        shown.append(text)
        if m := re.search(r"=== \d+/\d+: (s\d)#0", text):
            current["case"] = m.group(1)

    def getkey():
        return "f" if current["case"] in {"s3", "s4"} else "p"

    n = label_judge(store, "d1", 10, {}, getkey=getkey, show=show)
    assert n == 6
    # the human saw exactly the thread and slots the judge saw
    assert any("THREAD-2" in t and "SLOTS-2" in t for t in shown)
    cal = {c.criterion: c for c in calibrate(calibration_pairs(store), n_boot=200)}
    c = cal["concise"]
    assert c.n == 6 and c.tpr == pytest.approx(3 / 4) and c.tnr == pytest.approx(1 / 2)
    assert {k.split(":")[1] for k, _, _ in c.disagreements} == {"s2#0", "s3#0"}
    assert c.corrected_pass_rate is not None


def test_calibration_uses_only_this_judge_and_rubric(jobpilot_home):
    store = EvalStore.open()
    _judged_run(store, "old", rubric="v1")
    _judged_run(store, "haiku", model="claude-haiku-5-5")
    for run in ("old", "haiku"):
        for i in range(6):
            store.add_judge_label(run, f"s{i}", 0, "concise", True)
    assert calibration_pairs(store, judge_model="claude-sonnet-5-5") == {}
    assert len(calibration_pairs(store, judge_model="claude-haiku-5-5")["concise"]) == 6
    assert len(calibration_pairs(store, rubric="v1")["concise"]) == 6


def test_judge_sample_is_seeded_and_stratified(jobpilot_home):
    from jobpilot.evals.labeling import judge_sample

    rs = [Result("r", f"s{i % 4}", i // 4, True, {}, {}, None, 0, 0) for i in range(20)]
    one = [r.key for r in judge_sample(rs, 8, seed=3)]
    assert one == [r.key for r in judge_sample(rs, 8, seed=3)]
    assert one != [r.key for r in judge_sample(rs, 8, seed=4)]
    assert sorted(k.split("#")[0] for k in one) == ["s0", "s0", "s1", "s1", "s2", "s2", "s3", "s3"]


def test_one_class_kappa_is_shown_as_na(jobpilot_home):
    store = EvalStore.open()
    _judged_run(store, judge_says=(True,) * 6)
    for i in range(6):
        store.add_judge_label("d1", f"s{i}", 0, "concise", True)
    (c,) = calibrate(calibration_pairs(store), n_boot=50)
    assert np.isnan(c.kappa)
    from typer.testing import CliRunner

    from jobpilot.cli import app

    out = CliRunner().invoke(app, ["eval", "calibrate"]).output
    assert "n/a" in out
