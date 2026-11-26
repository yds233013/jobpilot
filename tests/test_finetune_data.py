"""Fine-tune data builder: refusals and leakage exclusions (review changes 20, 21, 28), the
spend cap, and the report. Everything runs on a fixture product DB in a temp home."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from phase2_helpers import msg
from test_eval_privacy_and_labeling import _gmail_resource

from jobpilot.agent.store import Store
from jobpilot.errors import JobPilotError
from jobpilot.evals.finetune import budget, data, evaluate, train
from jobpilot.tracker.cache import SqliteMessageCache
from jobpilot.tracker.repo import Tracker

LABELS = ["job_alert", "not_job_related", "interview_invite", "rejection"]
T0 = datetime(2026, 10, 1, 16, tzinfo=UTC)


@pytest.fixture
def founder(jobpilot_home):
    """60 cached, triaged emails in 40 threads; the golden set names 4 of them."""
    jobpilot_home.mkdir(parents=True, exist_ok=True)
    db_path = jobpilot_home / "jobpilot.db"
    tracker = Tracker.open(db_path)
    store, cache = Store(tracker.conn), SqliteMessageCache(tracker.conn)
    for i in range(60):
        m = msg(f"f{i}", thread_id=f"th{i % 40}", subject=f"Subject {i}",
                body=f"Body number {i} about the role.", date=T0 + timedelta(hours=i))  # fmt: skip
        cache.put(m.id, _gmail_resource(m), "full")
        store.save_triage(m.id, "inbox", {"status": "verified", "label": LABELS[i % 4],
                                          "thread_id": m.thread_id, "action_needed": "none",
                                          "confidence": 0.9,
                                          "evidence": json.dumps([f"Body number {i}"])})  # fmt: skip
    tracker.close()
    golden = jobpilot_home / "evals" / "triage_real.jsonl"
    golden.parent.mkdir(parents=True, exist_ok=True)
    strata = ["human adjudication: production label chosen over annotator",
              "opus-5.5-annotator; agreed with production",
              "annotator; disagreement was equivalent, auto-resolved",
              "opus-5.5-annotator; agreed with production"]  # fmt: skip
    rows = []
    for k, i in enumerate((3, 7, 11, 44)):
        rows.append({"id": f"real-f{i}", "source": "real", "message_id": f"f{i}",
                     "now": (T0 + timedelta(hours=i)).isoformat(),
                     "email": {"from_name": "Riley", "from_email": "riley@acme.com",
                               "to": ["casey@example.com"], "subject": "s",
                               "date": (T0 + timedelta(hours=i)).isoformat(), "body": "b"},
                     "thread": [], "expected": {"label": LABELS[i % 4]},
                     "model_triage": {"label": LABELS[i % 4]}, "labeled_by": strata[k]})  # fmt: skip
    golden.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return db_path, golden


def _build(tmp_path, db_path, golden, **kw):
    from zoneinfo import ZoneInfo

    return data.build_dataset(tmp_path / "ft" / "data", db_path=db_path, golden_path=golden,
                      synthetic_path=None, tz=ZoneInfo("America/Los_Angeles"), heldout_n=10,
                      **kw)  # fmt: skip


def test_refuses_hosted_mode(founder, tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    with pytest.raises(JobPilotError, match="hosted"):
        _build(tmp_path, *founder)
    monkeypatch.delenv("JOBPILOT_HOSTED")

    class Cfg:
        hosted_mode = True

    with pytest.raises(JobPilotError, match="hosted"):
        _build(tmp_path, *founder, cfg=Cfg())


@pytest.mark.parametrize("bad", ["/data/users/42/jobpilot.db", "/data/users/../users/7/x.db",
                                 "/data/users"])  # fmt: skip
def test_refuses_tenant_paths(bad, tmp_path):
    with pytest.raises(JobPilotError, match="hosted tenant"):
        data.refuse_unsafe(inputs=[Path(bad)], output=tmp_path / "out")
    with pytest.raises(JobPilotError, match="hosted tenant"):
        data.refuse_unsafe(inputs=[tmp_path / "x.db"], output=Path(bad))


def test_refuses_output_inside_the_repo(tmp_path):
    with pytest.raises(JobPilotError, match="inside the repo"):
        data.refuse_unsafe(inputs=[tmp_path / "x.db"], output=data.REPO_ROOT / "ft-data")


def test_zero_overlap_with_golden_and_heldout_threads(founder, tmp_path):
    m = _build(tmp_path, *founder)
    out = tmp_path / "ft" / "data"
    assert m["overlap"] == {k: 0 for k in m["overlap"]} and m["heldout"] == 10
    train_rows = [*data.read_rows(out / "train.jsonl"), *data.read_rows(out / "valid.jsonl")]
    held = data.read_rows(out / "heldout.jsonl")
    golden_threads = {"th3", "th7", "th11", "th4"}  # f44 is in thread th4
    t_threads = {r["thread_id"] for r in train_rows}
    assert not t_threads & golden_threads
    assert not t_threads & {r["thread_id"] for r in held}
    assert len({r["thread_id"] for r in held}) == len(held)  # one message per thread
    assert set(m["golden_threads"]) == golden_threads
    # every founder email is accounted for: train + held-out + golden threads
    golden_msgs = sum(1 for i in range(60) if f"th{i % 40}" in golden_threads)
    held_threads = {r["thread_id"] for r in held}
    held_thread_msgs = sum(1 for i in range(60) if f"th{i % 40}" in held_threads)
    assert len(train_rows) + held_thread_msgs + golden_msgs == 60
    ex = train_rows[0]
    assert [x["role"] for x in ex["messages"]] == ["system", "user", "assistant"]
    assert json.loads(ex["messages"][2]["content"])["label"] in LABELS
    assert m["golden_strata"] == {"human": 1, "annotator_agreed": 2, "auto_resolved": 1}


def test_overlap_is_rechecked_and_fails_the_build(founder, tmp_path, monkeypatch):
    real = data.split_founder

    def leaky(msgs, **kw):
        held, tr = real(msgs, **kw)
        return held, [*tr, held[0]]

    monkeypatch.setattr(data, "split_founder", leaky)
    with pytest.raises(data.LeakageError):
        _build(tmp_path, *founder)


def _req(max_tokens=1000, model="claude-sonnet-5-5"):
    return {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": "x"}]}


def test_worst_case_bounds_the_real_cost():
    from jobpilot.llm import cost_usd

    req = _req(8000, "claude-opus-5-5")
    worst = budget.worst_case_usd(req)
    chars = len(__import__("json").dumps({k: v for k, v in req.items() if k != "max_tokens"}))
    # the most a response can bill: every char a token, all written to the cache, max output
    real = cost_usd("claude-opus-5-5", {"cache_creation_input_tokens": chars, "output_tokens": 8000})
    assert worst >= real and worst < 0.2


def test_hard_cap_under_parallel_calls(tmp_path):
    """Approver probe: cap $0.10, many threads at once. Reserve-then-settle means the
    total can never pass the cap, however the calls interleave."""
    import threading
    import time

    b = budget.Budget(tmp_path / "spend.json", cap_usd=0.10)
    worst = budget.worst_case_usd(_req(3000))
    assert 0.03 < worst < 0.05  # so at most 2-3 calls fit at once

    def inner(req):
        time.sleep(0.05)  # all threads in flight together
        return {"model": req["model"], "usage": {"input_tokens": 10, "output_tokens": 3000}}

    t = budget.MeteredTransport(b, step="probe", inner=inner)
    refused = []

    def one():
        try:
            t(_req(3000))
        except budget.BudgetExceeded:
            refused.append(1)

    threads = [threading.Thread(target=one) for _ in range(12)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert b.total() <= 0.10 and b.spent() <= 0.10 and refused
    assert budget.Budget(tmp_path / "spend.json", cap_usd=0.10).total() == b.spent()  # no stuck reserve


def test_cap_covers_every_ledger_and_failed_calls_release(tmp_path):
    exp = budget.Budget(tmp_path / "spend.json", cap_usd=0.10)
    ev = budget.Budget(tmp_path / "eval_spend.json", cap_usd=0.10)
    ok = budget.MeteredTransport(ev, step="eval", inner=lambda r: {
        "model": r["model"], "usage": {"output_tokens": 6000}})  # $0.06
    ok(_req(6000))
    with pytest.raises(budget.BudgetExceeded):  # the experiment sees the eval spend
        budget.MeteredTransport(exp, step="x", inner=ok.inner)(_req(6000))

    def boom(req):
        raise RuntimeError("API down")

    with pytest.raises(RuntimeError):
        budget.MeteredTransport(exp, step="x", inner=boom)(_req(1000))
    assert exp.total() == pytest.approx(0.06)  # the failed call's reservation was released
    hist = __import__("json").loads((tmp_path / "eval_spend.json").read_text())["cap_history"]
    assert hist[-1]["cap_usd"] == 0.10


def test_cassette_hits_never_reach_the_meter(tmp_path):
    from jobpilot.evals.llm import make_eval_llm
    from jobpilot.llm import RoleConfig

    b = budget.Budget(tmp_path / "spend.json", cap_usd=1.0)
    calls = []

    def inner(req):
        calls.append(req)
        return {"id": "m", "model": req["model"], "type": "message", "role": "assistant",
                "content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 5}}  # fmt: skip

    llm = make_eval_llm({"r": RoleConfig("claude-sonnet-5-5", "low", 100)}, mode="live",
                        cassette_dir=tmp_path / "c",
                        transport=budget.MeteredTransport(b, step="s", inner=inner))  # fmt: skip
    for _ in range(3):
        llm.complete("r", step="s", system_prompt="p", messages=[{"role": "user", "content": "q"}])
    assert len(calls) == 1 and b.spent() == pytest.approx(0.00007)


def test_smoke_decision():
    ok = {"it_per_s": 0.8, "peak_mem_gb": 4.0}
    assert train.choose({"1.5b": ok}, 1400, 16)[0] == "1.5b"
    assert train.choose({"1.5b": ok}, 1400, 8)[0] == "0.5b"
    assert train.choose({"1.5b": {**ok, "it_per_s": 0.02}}, 1400, 16)[0] == "0.5b"
    assert train.choose({"1.5b": {"error": "OOM"}}, 1400, 16)[0] == "0.5b"
    assert train.choose({"1.5b": {**ok, "peak_mem_gb": 12}}, 1400, 16)[0] == "0.5b"
    args = train.lora_args("m", Path("d"), Path("a"), 50)
    assert "--mask-prompt" in args and args[args.index("--max-seq-length") + 1] == "768"
    assert args[args.index("--num-layers") + 1] == "16"


def test_lora_args_parse_with_mlx_lm_s_own_parser():
    lora = pytest.importorskip("mlx_lm.lora")  # the darwin-only finetune group
    ns = lora.build_parser().parse_args(train.lora_args("m", Path("d"), Path("a"), 50))
    assert ns.mask_prompt and ns.iters == 50 and ns.num_layers == 16


def test_no_test_module_imports_optional_groups_unguarded():
    """Regression (review 1): the suite must be green without the finetune/voice groups."""
    import ast

    for path in Path(__file__).parent.glob("test_*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.split(".")[0] in ("mlx_lm", "faster_whisper", "mlx"), \
                    f"{path.name}:{node.lineno} imports {node.module}; use pytest.importorskip"
            if isinstance(node, ast.Import):
                for a in node.names:
                    assert a.name.split(".")[0] not in ("mlx_lm", "faster_whisper", "mlx"), \
                        f"{path.name}:{node.lineno} imports {a.name}; use pytest.importorskip"


def test_report_lists_strata_and_disagreements(founder, tmp_path):
    _build(tmp_path, *founder)
    home = tmp_path / "ft"
    held = data.read_rows(home / "data" / "heldout.jsonl")
    with open(home / "annotator.jsonl", "w") as f:
        for i, r in enumerate(held):
            lab = r["production"]["label"] if i % 3 else "offer"
            f.write(json.dumps({"message_id": r["message_id"], "annotation": {"label": lab}}) + "\n")
    with open(home / "predictions-s.jsonl", "w") as f:
        for r in held:
            f.write(json.dumps({"message_id": r["message_id"], "latency_ms": 900,
                                "text": json.dumps({"label": r["production"]["label"],
                                                    "evidence": ["not in the email"]})}) + "\n")  # fmt: skip
    rep = evaluate.evaluate(home, student="s")
    path = evaluate.write_report(home, rep)
    text = path.read_text()
    assert "human" in text and "annotator_agreed" in text and "auto_resolved" in text
    assert "Disagreements by label pair" in text and "offer -> " in text
    assert "not a human" in text.lower() or "not human" in text.lower()
    assert rep["golden_strata"]["human"]["production_sonnet"] in ("0/1", "1/1")
    h = rep["heldout"]
    assert h["agreement_with_opus"]["student"]["k"] == h["agreement_with_opus"][
        "production_sonnet"]["k"]  # fmt: skip
    assert rep["student_validity"]["evidence_substring_valid"]["k"] == 0
    assert rep["student_latency"]["p50_ms"] == 900


def test_keyword_baseline():
    p = "<untrusted_email>\nSubject: Delivery Status Notification (Failure)\n</untrusted_email>"
    assert evaluate.keyword_label(p) == "delivery_failure"
    assert evaluate.keyword_label("<untrusted_email>hi there</untrusted_email>") == "not_job_related"
    assert evaluate.parse_student('noise {"label": "offer"} tail') == {"label": "offer"}
    assert evaluate.parse_student("not json") is None


# -- approver findings 6 and 7: relocated tenant roots, git work trees, file modes ---------


def test_refuses_a_relocated_hosted_root(tmp_path, monkeypatch):
    root = tmp_path / "jpdata"
    (root / "users" / "u_alice").mkdir(parents=True)
    (root / "control.db").write_bytes(b"")
    db = root / "users" / "u_alice" / "jobpilot.db"
    monkeypatch.setenv("JOBPILOT_DATA", str(root))
    with pytest.raises(JobPilotError, match="JOBPILOT_DATA"):
        data.refuse_unsafe(inputs=[db], output=tmp_path / "out")
    monkeypatch.delenv("JOBPILOT_DATA")
    with pytest.raises(JobPilotError, match="control.db"):  # a copy of the volume, env unset
        data.refuse_unsafe(inputs=[db], output=tmp_path / "out")
    with pytest.raises(JobPilotError, match="control.db"):
        data.refuse_unsafe(inputs=[tmp_path / "ok.db"], output=root / "users" / "out")


def test_refuses_output_in_a_git_tree_unless_ignored(tmp_path):
    repo = tmp_path / "home"
    (repo / ".git" / "info").mkdir(parents=True)
    with pytest.raises(JobPilotError, match="git work tree"):
        data.refuse_unsafe(inputs=[], output=repo / "jobpilot-finetune")
    (repo / ".git" / "info" / "exclude").write_text("jobpilot-finetune/\n")
    data.refuse_unsafe(inputs=[], output=repo / "jobpilot-finetune" / "data")
    with pytest.raises(JobPilotError, match="git work tree"):
        data.refuse_unsafe(inputs=[], output=repo / "other")
    home = data.private_home(repo / "other")  # its own .gitignore of "*" makes it safe
    data.refuse_unsafe(inputs=[], output=home / "data")


def test_private_home_and_appends_are_owner_only(tmp_path):
    import stat

    home = data.private_home(tmp_path / "ft")
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    assert "*" in (home / ".gitignore").read_text().split()
    data.append_private(home / "rows.jsonl", "{}\n")
    data.append_private(home / "rows.jsonl", "{}\n")
    assert stat.S_IMODE((home / "rows.jsonl").stat().st_mode) == 0o600
    assert (home / "rows.jsonl").read_text() == "{}\n{}\n"


def test_every_spending_entry_point_refuses_hosted(tmp_path, monkeypatch):
    from jobpilot.evals.finetune import gen

    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    b = budget.Budget(tmp_path / "spend.json")
    for call in (lambda: gen.generate(None, tmp_path, b, n=1),
                 lambda: gen.teach(None, tmp_path, b),
                 lambda: gen.annotate(None, tmp_path, b, data_dir=tmp_path),
                 lambda: evaluate.evaluate(tmp_path)):  # fmt: skip
        with pytest.raises(JobPilotError, match="hosted"):
            call()


def test_a_run_limit_waits_for_in_flight_calls_then_refuses(tmp_path):
    import threading
    import time

    b = budget.Budget(tmp_path / "eval_spend.json", cap_usd=15.0)
    worst = budget.worst_case_usd(_req(3000))

    def inner(req):
        time.sleep(0.02)
        return {"model": req["model"], "usage": {"output_tokens": 1000}}  # a third of worst

    t = budget.MeteredTransport(b, step="run", inner=inner, max_usd=worst * 2.5)
    errors = []

    def one():
        try:
            t(_req(3000))
        except budget.BudgetExceeded:
            errors.append(1)

    threads = [threading.Thread(target=one) for _ in range(10)]
    [th.start() for th in threads]
    [th.join() for th in threads]
    assert t.cost <= worst * 2.5 and t.calls >= 3  # waited instead of failing at once
    assert b.spent() == pytest.approx(t.cost)


def test_finetune_home_follows_a_temp_jobpilot_home(tmp_path, monkeypatch):
    from jobpilot.evals.finetune import finetune_home

    monkeypatch.delenv("JOBPILOT_FINETUNE_HOME", raising=False)
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path / "jp"))
    assert finetune_home() == tmp_path / "jobpilot-finetune"


def test_report_baselines_ni_and_partial_predictions(founder, tmp_path):
    _build(tmp_path, *founder)
    home = tmp_path / "ft"
    held = data.read_rows(home / "data" / "heldout.jsonl")
    with open(home / "annotator.jsonl", "w") as f:
        for r in held:
            f.write(json.dumps({"message_id": r["message_id"],
                                "annotation": {"label": r["production"]["label"]}}) + "\n")  # fmt: skip
    with open(home / "predictions-s.jsonl", "w") as f:  # half the rows only: no crash
        for r in held[: len(held) // 2]:
            f.write(json.dumps({"message_id": r["message_id"], "latency_ms": 5,
                                "text": json.dumps({"label": "offer"})}) + "\n")  # fmt: skip
    rep = evaluate.evaluate(home, student="s")
    text = evaluate.markdown(rep)
    assert "majority_class" in rep["heldout"]["agreement_with_opus"]
    assert rep["student_validity"]["missing_predictions"] == len(held) - len(held) // 2
    assert rep["heldout"]["vs_production"]["student"]["ni_pass"] is False
    assert "**fails** the non-inferiority bar" in text and "two labels are" in text
    assert "own triage prompt" in text and "any system trained on production" in text


def test_golden_thread_found_by_header_when_the_cache_lacks_it(founder, tmp_path):
    """Approver 9: a golden message missing from the cache still excludes its thread,
    matched by sender + subject + date; a golden body chunk in training fails the build."""
    db, golden = founder
    rows = [json.loads(x) for x in golden.read_text().splitlines()]
    m = msg("f20", thread_id="th20", subject="Subject 20", date=T0 + timedelta(hours=20))
    rows.append({**rows[0], "id": "real-gone", "message_id": "not-in-cache",
                 "email": {**rows[0]["email"], "from_email": m.from_email,
                           "subject": "Re: Subject 20", "date": (T0 + timedelta(hours=20, minutes=5)).isoformat()}})  # fmt: skip
    golden.write_text("".join(json.dumps(r) + "\n" for r in rows))
    mani = _build(tmp_path, db, golden)
    assert "th20" in mani["golden_threads"] or mani["overlap"]["golden_threads"] == 0
    train = data.read_rows(tmp_path / "ft" / "data" / "train.jsonl")
    assert not any(r["thread_id"] == "th20" for r in train)
    body = "Body number 21 about the role. " * 10  # a long golden body that is in training
    leak = [{**rows[0], "email": {**rows[0]["email"], "body": body}}]
    assert data.golden_text_leaks(leak, [{"prompt": "x " + body}]) == 1
    assert data.golden_text_leaks(leak, [{"prompt": "unrelated"}]) == 0
