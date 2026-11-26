"""``jobpilot demo build``: a complete, fictional JOBPILOT_HOME, built offline for $0.

Everything runs in tmp dirs; ~/.jobpilot is never read (the "real" home in the privacy
test is a tmp directory with its own config.toml and evals.db).
"""

from __future__ import annotations

import json
import socket
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from jobpilot.cli import app
from jobpilot.demo import DEMO_MARKER, demo_clock, demo_info
from jobpilot.demo import build as demo
from jobpilot.demo.llm import DemoFakeLLM, DemoLLMClient, index_cassettes
from jobpilot.evals.llm import eval_roles
from jobpilot.evals.store import EvalStore
from jobpilot.llm import request_hash
from jobpilot.tracker.db import STATUSES

REAL_EMAIL = "pat.doe@school.edu"
REAL_ALIAS = "patdoe.jobs@gmail.com"


def _blocked(*a, **k):
    raise RuntimeError(f"network access attempted while building the demo: {a!r}")


@pytest.fixture(scope="module")
def real_home(tmp_path_factory) -> Path:
    """A stand-in for the user's real home: real-looking config and an evals.db with
    runs on synthetic, sim, real and mixed data."""
    home = tmp_path_factory.mktemp("real-home")
    (home / "config.toml").write_text(
        f'user_name = "Pat Doe"\nuser_email = "{REAL_EMAIL}"\nuser_aliases = ["{REAL_ALIAS}"]\n'
    )
    (home / "evals").mkdir()
    store = EvalStore.open(home / "evals" / "evals.db")
    runs = [
        ("triage-syn", "triage", None, {"auto_apply": {"n": 12}}, "clean synthetic email"),
        ("triage-syn2", "triage", "synthetic", {}, "clean"),
        ("drafting-sc", "drafting", None, {"pass_hat_k": 0.9}, "clean draft"),
        ("sim-1", "sim", None, {"status_accuracy": 1.0}, "clean"),
        ("triage-real", "triage", "real", {}, f"from {REAL_EMAIL}"),
        ("triage-real-clean", "triage", "real", {}, "no address, still real mail"),
        ("triage-all", "triage", "all", {}, "mixed"),
        ("triage-gate", "triage", "gate", {}, "gate mixes in real mail"),
        ("triage-leaky", "triage", "synthetic", {}, f"cc {REAL_ALIAS}"),
    ]
    from jobpilot.evals.store import Result

    for rid, suite, dataset, summary, text in runs:
        store.start_run(rid, suite, "baseline", dataset=dataset, git_sha=None, config={"k": 1})
        store.add_result(Result(rid, "c1", 0, True, {"label": True}, {"note": text}, None, 0.0, 1))
        store.finish_run(rid, status="ok", summary=summary)
        store.annotate(rid, "c1", 0, f"note on {rid}")
    store.set_baseline("triage", "triage-syn")
    store.set_baseline("sim", "sim-1")
    store.close()
    return home


@pytest.fixture(scope="module")
def built(tmp_path_factory, real_home):
    home = tmp_path_factory.mktemp("demo") / "jobpilot-demo"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(socket.socket, "connect", _blocked)
        mp.setattr(socket, "create_connection", _blocked)
        mp.setattr(socket, "getaddrinfo", _blocked)
        report = demo.build_demo(home, copy_evals_from=real_home / "evals" / "evals.db")
    return home, report


def _db(home: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(home / "jobpilot.db")
    conn.row_factory = sqlite3.Row
    return conn


def _count(conn, sql, *params) -> int:
    return conn.execute(sql, params).fetchone()[0]


def test_demo_db_holds_the_whole_product(built):
    home, report = built
    conn = _db(home)
    statuses = {r[0] for r in conn.execute("SELECT status FROM applications")}
    assert statuses == set(STATUSES)  # every status, withdrawn and ghosted included
    assert _count(conn, "SELECT count(*) FROM triage_results WHERE evidence IS NOT NULL "
                        "AND evidence != '[]'") > 10  # fmt: skip
    assert _count(conn, "SELECT count(*) FROM suggestions WHERE status = 'pending'") >= 2
    assert _count(conn, "SELECT count(*) FROM suggestions WHERE status != 'pending'") >= 1
    assert _count(conn, "SELECT count(*) FROM drafts WHERE gmail_draft_id IS NOT NULL") >= 5
    assert _count(conn, "SELECT count(*) FROM agent_tasks") >= 5
    assert _count(conn, "SELECT count(*) FROM agent_steps") >= 10
    assert _count(conn, "SELECT count(*) FROM user_questions WHERE status = 'open'") == 1
    assert _count(conn, "SELECT count(*) FROM triage_results "
                        "WHERE label = 'delivery_failure'") >= 2  # fmt: skip
    assert _count(conn, "SELECT count(*) FROM application_events "
                        "WHERE event_type = 'status:ghosted'") >= 2  # fmt: skip
    assert _count(conn, "SELECT count(*) FROM runs") >= 20
    assert conn.execute("SELECT sum(cost_usd) FROM llm_calls").fetchone()[0] > 0
    assert _count(conn, "SELECT count(*) FROM monitor_findings") >= 1
    # one consistent clock: nothing is stamped after the demo's "as of" moment
    as_of = report.as_of.isoformat()
    for table, col in (("llm_calls", "created_at"), ("agent_steps", "created_at"),
                       ("runs", "finished_at"), ("triage_results", "created_at")):  # fmt: skip
        assert _count(conn, f"SELECT count(*) FROM {table} WHERE {col} > ?", as_of) == 0
    assert report.llm["cassette_hits"] == 0 and report.llm["fake_calls"] > 0
    assert list((home / "digests").glob("*.html"))


def test_demo_marker_and_config(built):
    home, report = built
    info = demo_info(home)
    assert info["demo"] is True and demo_clock(home) == report.as_of
    cfg = (home / "config.toml").read_text()
    assert 'user_name = "Casey Candidate"' in cfg and "casey.candidate@example.com" in cfg


def test_demo_contains_no_real_addresses(built):
    home, _ = built
    needles = ["berkeley.edu", "gmail.com", "school.edu", REAL_EMAIL, REAL_ALIAS, "pat doe"]
    assert demo.find_forbidden(home / "jobpilot.db", needles) == []
    assert demo.find_forbidden(home / "evals" / "evals.db", needles) == []
    # the people in it are the sim world's
    conn = _db(home)
    domains = {
        r[0].rpartition("@")[2]
        for r in conn.execute(
            "SELECT DISTINCT contact_email FROM triage_results WHERE contact_email IS NOT NULL"
        )  # fmt: skip
    }
    from jobpilot.evals.world import is_synthetic_domain

    assert domains and all(is_synthetic_domain(d) for d in domains)


def test_only_synthetic_and_sim_eval_runs_are_copied(built):
    home, report = built
    store = EvalStore.open(home / "evals" / "evals.db")
    ids = {r["id"] for r in store.runs(100)}
    store_baselines = {s: store.baseline(s) for s in ("triage", "sim", "drafting")}
    notes = store.annotations("triage-syn")
    store.close()
    assert ids == {"triage-syn", "triage-syn2", "drafting-sc", "sim-1"}
    assert report.evals_copied == 4 and any("triage-leaky" in s for s in report.evals_skipped)
    assert store_baselines == {"triage": "triage-syn", "sim": "sim-1", "drafting": None}
    assert notes  # annotations come along


def test_without_copy_flag_there_are_no_evals(tmp_path):
    report = demo.build_demo(tmp_path / "d")
    assert report.evals_copied == 0 and not (tmp_path / "d" / "evals" / "evals.db").exists()


def test_build_is_deterministic_and_rebuilds_a_demo_home(built, tmp_path):
    home, report = built
    again = demo.build_demo(tmp_path / "again")
    assert again.statuses == report.statuses
    assert {k: v for k, v in again.counts.items()} == report.counts
    rebuilt = demo.build_demo(tmp_path / "again")  # over its own earlier build: fine
    assert rebuilt.counts == again.counts


def test_refuses_a_real_or_foreign_home(tmp_path, monkeypatch):
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "jobpilot.db").write_text("not ours")
    with pytest.raises(demo.DemoBuildError, match="no DEMO marker"):
        demo.build_demo(foreign)
    assert (foreign / "jobpilot.db").read_text() == "not ours"
    fake_real = tmp_path / "pretend-real-home"
    monkeypatch.setattr(demo, "REAL_HOME", fake_real)
    with pytest.raises(demo.DemoBuildError, match="not a demo home"):
        demo.build_demo(fake_real)
    assert not fake_real.exists()


def test_copyable_datasets():
    assert demo.copyable("triage", None) and demo.copyable("triage", "synthetic")
    assert demo.copyable("drafting", "scenarios") and demo.copyable("sim", "gate")
    for ds in ("real", "all", "regressions", "gate", "feedback"):
        assert not demo.copyable("triage", ds) and not demo.copyable("drafting", ds)


def test_cassettes_are_replayed_read_only_and_misses_use_the_fake(tmp_path):
    from jobpilot.config import Config

    roles = eval_roles(Config(home=tmp_path))
    probe = DemoLLMClient(roles, mode="replay", cassette_dir=tmp_path, transport=DemoFakeLLM())
    req = probe.build_request("judge", system_prompt="You grade one email DRAFT.",
                              messages=[{"role": "user", "content": "<draft>hi"}])  # fmt: skip
    recorded = {"id": "msg_rec", "type": "message", "role": "assistant", "model": "claude-x",
                "content": [{"type": "text", "text": "RECORDED"}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 1}}  # fmt: skip
    cdir = tmp_path / "cassettes" / "sim" / "trial-0"
    cdir.mkdir(parents=True)
    (cdir / f"{request_hash(req)}.json").write_text(json.dumps({"request": req,
                                                               "response": recorded}))  # fmt: skip
    before = sorted(p.name for p in cdir.iterdir())
    llm = DemoLLMClient(roles, mode="replay", cassette_dir=tmp_path, transport=DemoFakeLLM(),
                        cassettes=index_cassettes(tmp_path / "cassettes"))  # fmt: skip
    hit = llm.complete("judge", step="x", system_prompt="You grade one email DRAFT.",
                       messages=[{"role": "user", "content": "<draft>hi"}])  # fmt: skip
    miss = llm.complete("judge", step="y", system_prompt="You grade one email DRAFT.",
                        messages=[{"role": "user", "content": "<draft>other"}])  # fmt: skip
    assert hit.text == "RECORDED" and '"verdict"' in miss.text
    assert llm.cassette_hits == 1 and llm.fake_calls == 1
    assert sorted(p.name for p in cdir.iterdir()) == before  # nothing recorded


def test_cli_build_and_dashboard_home(tmp_path, monkeypatch):
    r = CliRunner().invoke(app, ["demo", "build", "--home", str(tmp_path / "cli-demo")])
    assert r.exit_code == 0, r.output
    assert "Demo home ready" in r.output and (tmp_path / "cli-demo" / DEMO_MARKER).exists()
    r = CliRunner().invoke(app, ["demo", "build", "--home", str(tmp_path)])  # not empty
    assert r.exit_code == 1 and "no DEMO marker" in " ".join(r.output.split())
