"""Every API endpoint, against fixture DBs written by the real tracker/eval code."""

from __future__ import annotations

import json
import sqlite3

import pytest
from django.test import Client, override_settings

from dashboard_tests.fixtures import BODY_SECRET, add_monitor_tables


def get(client, url, status=200):
    r = client.get(url)
    assert r.status_code == status, (url, r.status_code, r.content[:500])
    return r.json()


# -- empty state: no DBs at all ---------------------------------------------------------


def test_everything_has_an_empty_state_without_any_db(client, jobpilot_home):
    meta = get(client, "/api/meta")
    assert meta == {"allow_actions": False, "product_db": False, "evals_db": False,
                    "monitor_tables": False, "user_email": None,
                    "timezone": "America/Los_Angeles", "demo": False,
                    "demo_as_of": None}  # fmt: skip
    assert get(client, "/api/today")["empty"] is True
    assert get(client, "/api/pipeline")["empty"] is True
    assert get(client, "/api/evals/runs") == {"empty": True, "runs": [], "baselines": {}}
    assert get(client, "/api/traces/runs") == {"empty": True, "runs": []}
    m = get(client, "/api/monitor")
    assert m["findings_table"] is False and m["findings"] == [] and m["clusters"] == []
    get(client, "/api/applications/1", 404)
    get(client, "/api/evals/runs/x", 404)
    # nothing was created in JOBPILOT_HOME by reading
    assert not (jobpilot_home / "jobpilot.db").exists()
    assert not (jobpilot_home / "config.toml").exists()


# -- Today ------------------------------------------------------------------------------


def test_today_is_the_digest_with_structured_suggestions_and_health(client, world):
    d = get(client, "/api/today")
    keys = [s["key"] for s in d["sections"]]
    assert keys[:3] == ["needs_eyes", "suggestions", "to_confirm"]
    assert {"drafts", "upcoming", "went_quiet", "bounced"} <= set(keys)
    sec = {s["key"]: s for s in d["sections"]}
    drafts = sec["drafts"]["items"]
    assert len(drafts) == 1 and "Globex" in drafts[0]["text"]
    assert drafts[0]["link"].startswith("https://mail.google.com/mail/?authuser=me%40example.com")
    assert any("Hooli" in i["text"] for i in sec["went_quiet"]["items"])
    assert any("Globex" in i["text"] for i in sec["upcoming"]["items"])
    sug = {s["kind"]: s for s in d["suggestions"]}
    assert sug["transition"]["target"] == "Acme / Backend Engineer"
    assert sug["transition"]["summary"] == "Acme sent an online assessment."
    assert sug["create"]["domain"] == "vandelay.com"
    assert [a["company"] for a in d["to_confirm"]] == ["Umbrella"]
    h = d["health"]
    assert h["latest_run"]["run_id"] == world.run_id and h["latest_run"]["status"] == "ok"
    assert h["latest_run"]["cost_usd"] == pytest.approx(0.045)
    assert h["dead_letters"] == 0 and h["monitor_open"] is None
    get(client, "/api/today?hours=0", 400)
    get(client, "/api/today?hours=abc", 400)


def test_a_task_waiting_on_the_user_is_healthy(client, world):
    """ask_user parks a task as 'waiting_user': waiting on you, not a problem."""
    from jobpilot.agent.store import Store
    from jobpilot.config import load_config
    from jobpilot.tracker.repo import Tracker

    before = get(client, "/api/today")["health"]["agent_tasks_needing_attention"]
    tracker = Tracker.open(load_config(world.home).db_path)
    try:
        store = Store(tracker.conn)
        store.ensure_task("reply:waiting", kind="reply_general", application_id=None,
                          thread_id="t9", message_id="m9")  # fmt: skip
        store.park_task("reply:waiting", "asked the user: start date?")
        store.ensure_task("reply:broken", kind="reply_general", application_id=None,
                          thread_id="t8", message_id="m8")  # fmt: skip
        store.finish_task("reply:broken", "step_limit", "stopped")
    finally:
        tracker.close()
    after = get(client, "/api/today")["health"]["agent_tasks_needing_attention"]
    assert after == before + 1  # only the step_limit task


# -- Pipeline ---------------------------------------------------------------------------


def test_pipeline_groups_by_status_with_counts(client, world):
    d = get(client, "/api/pipeline")
    assert d["statuses"] == ["interested", "applied", "assessment", "interviewing", "offer",
                             "rejected", "ghosted"]  # fmt: skip
    assert d["counts"] == {"interested": 1, "applied": 1, "assessment": 0, "interviewing": 1,
                           "offer": 0, "rejected": 1, "ghosted": 1}  # fmt: skip
    by = {a["company"]: a for a in d["applications"]}
    assert by["Acme"]["pending_suggestions"] == 1
    assert by["Umbrella"]["unconfirmed"] is True
    assert by["Globex"]["latest_event"] == "status:interviewing"


def test_application_detail_explains_why_the_tracker_changed(client, world):
    d = get(client, f"/api/applications/{world.apps['globex']}")
    assert d["application"]["status"] == "interviewing"
    ev = [e for e in d["timeline"] if e["triage"]]
    assert len(ev) == 1
    t = ev[0]["triage"]
    assert t["label"] == "interview_invite"
    assert t["evidence"] == ["we'd love to schedule an interview"]
    assert t["decision"] == "applied"
    assert t["decision_reason"].startswith("verified sender")
    assert t["summary"] == "Globex invites you to interview for ML Engineer."
    assert ev[0]["gmail_link"].endswith("#all/t1")
    assert d["drafts"][0]["state"] == "created"
    assert d["tasks"][0]["state"] == "done"
    assert BODY_SECRET not in json.dumps(d)  # never the raw email
    acme = get(client, f"/api/applications/{world.apps['acme']}")
    assert acme["suggestions"][0]["status"] == "pending"
    get(client, "/api/applications/999", 404)


# -- Evals ------------------------------------------------------------------------------


def test_eval_runs_table(client, world):
    d = get(client, "/api/evals/runs")
    rows = {r["id"]: r for r in d["runs"]}
    a = rows[world.eval_runs["a"]]
    assert a["suite"] == "triage" and a["variant"] == "baseline" and a["n"] == 20
    assert a["k"] == 1 and a["primary_metric"] == "pass rate"
    assert a["primary_value"] == pytest.approx(0.5)
    assert a["auto_apply"]["n"] == 7 and len(a["auto_apply"]["ci95"]) == 2
    assert a["cost_usd"] == pytest.approx(0.04)
    assert rows[world.eval_runs["drafting"]]["primary_metric"] == "pass^k"


def test_eval_run_detail(client, world):
    d = get(client, f"/api/evals/runs/{world.eval_runs['a']}")
    assert set(d["per_label"]) == {"interview_invite", "rejection", "not_job_related"}
    assert d["confusion"]["labels"] and len(d["confusion"]["matrix"]) == len(
        d["confusion"]["labels"]
    )
    assert len(d["failures"]) == 10
    f1 = next(f for f in d["failures"] if f["case_id"] == "case-01")
    assert f1["note"] == "missed the interview invite"
    assert "interview_invite" in f1["expected"]
    assert d["taxonomy"][0]["category"] == "missed invites"
    assert any(h["metric"] == "pass rate" for h in d["headline"])
    # a unique prefix works, like the CLI
    assert get(client, "/api/evals/runs/triage-a")["run"]["id"] == world.eval_runs["a"]


def test_eval_compare_verdict(client, world):
    a, b = world.eval_runs["a"], world.eval_runs["b"]
    d = get(client, f"/api/evals/compare?a={a}&b={b}")
    assert d["verdict"] == "better"
    p = d["primary"]
    assert p["metric"] == "pass rate" and p["n"] == 20
    assert p["diff"] == pytest.approx(0.45)
    assert p["ci"][0] > 0 and p["p_value"] < 0.05 and p["mde"] > 0
    assert all(c["verdict"] == "ci only" for c in d["secondary"])
    assert "auto_apply_precision" in d["unpaired"]
    assert d["taxonomy"]["a"][0]["category"] == "missed invites"
    reverse = get(client, f"/api/evals/compare?a={b}&b={a}")
    assert reverse["verdict"] == "worse"
    same = get(client, f"/api/evals/compare?a={a}&b={a}")
    assert same["verdict"] == "no detectable difference"


def test_eval_compare_errors(client, world):
    get(client, "/api/evals/compare?a=x", 400)
    err = get(client, f"/api/evals/compare?a={world.eval_runs['a']}&b=nope", 404)
    assert "nope" in err["error"]
    err = get(client, f"/api/evals/compare?a={world.eval_runs['a']}"
                      f"&b={world.eval_runs['drafting']}", 422)  # fmt: skip
    assert "cannot compare" in err["error"]


# -- Monitor ----------------------------------------------------------------------------


def test_monitor_without_tables_is_an_empty_state(client, world):
    d = get(client, "/api/monitor")
    assert d["findings_table"] is False and d["clusters_table"] is False
    assert d["findings"] == [] and d["clusters"] == [] and len(d["days"]) == 14


def test_monitor_findings_by_severity_trends_and_new_clusters(client, world):
    add_monitor_tables(world.home)
    d = get(client, "/api/monitor")
    assert [f["severity"] for f in d["findings"]] == ["alert", "warn"]  # acked one hidden
    assert d["counts"] == {"alert": 1, "warn": 1}
    assert d["trends"]["warn"][-1] == 1 and d["trends"]["info"][-1] == 1
    assert d["findings"][1]["details"] == {"n": 2}
    assert d["clusters"][0]["name"] == "timezone confusion" and d["clusters"][0]["is_new"]
    assert d["clusters"][0]["examples"] == ["PST vs EST"]
    assert d["clusters"][1]["matched"] == "evidence_check"
    assert d["metrics"]["triage_low_conf_share"][0]["value"] == 0.2
    assert get(client, "/api/meta")["monitor_tables"] is True
    assert get(client, "/api/today")["health"]["monitor_open"] == {"alert": 1, "warn": 1}


def test_monitor_with_only_the_promised_columns(client, world):
    add_monitor_tables(world.home, minimal=True)
    d = get(client, "/api/monitor")
    assert [f["summary"] for f in d["findings"]] == ["minimal"]
    assert d["clusters_table"] is False and d["metrics"] == {}


# -- Traces -----------------------------------------------------------------------------


def test_trace_runs_and_run(client, world):
    runs = get(client, "/api/traces/runs")["runs"]
    assert runs[0]["run_id"] == world.run_id and runs[0]["n_triage"] == 4
    d = get(client, f"/api/traces/runs/{world.run_id[:12]}")  # prefix
    assert d["run"]["run_id"] == world.run_id
    msgs = {m["message_id"]: m for m in d["messages"]}
    assert msgs["m1"]["subject"] == "Interview invite: ML Engineer"
    assert msgs["m1"]["cost_usd"] == pytest.approx(0.004)
    assert msgs["m4"]["status"] == "skipped" and msgs["m4"]["subject"] is None
    assert d["tasks"][0]["task_key"] == world.task_key and d["tasks"][0]["llm_calls"] == 2
    assert BODY_SECRET not in json.dumps(d)
    get(client, "/api/traces/runs/nope", 404)


def test_trace_message_steps(client, world):
    d = get(client, f"/api/traces/runs/{world.run_id}/messages/m1")
    kinds = [s["kind"] for s in d["steps"]]
    assert kinds == ["input", "llm", "triage", "decision"]
    llm = d["steps"][1]["detail"]
    assert llm["model"] == "claude-sonnet-5-5" and llm["input_tokens"] == 1200
    assert "Interview invite" in llm["prompt_summary"]
    assert d["steps"][2]["detail"]["evidence"] == ["we'd love to schedule an interview"]
    assert d["steps"][3]["detail"]["decision"] == "applied"
    assert BODY_SECRET not in json.dumps(d)
    skipped = get(client, f"/api/traces/runs/{world.run_id}/messages/m4")
    assert [s["kind"] for s in skipped["steps"]] == ["input", "prefilter", "decision"]
    get(client, f"/api/traces/runs/{world.run_id}/messages/zzz", 404)


def test_trace_task_steps_with_draft_check_verdicts(client, world):
    d = get(client, f"/api/traces/runs/{world.run_id}/tasks/{world.task_key}")
    assert d["task"]["state"] == "done" and d["task"]["application"] == "Globex / ML Engineer"
    assert d["totals"]["cost_usd"] == pytest.approx(0.038)
    checks = [s["draft_check"] for s in d["steps"] if s.get("draft_check")]
    assert checks == [{"passed": False, "reasons": ["slang time word 'tmrw'"]},
                      {"passed": True, "reasons": []}]  # fmt: skip
    assert d["steps"][0]["call"]["model"] == "claude-opus-5-5"
    assert d["final"] == {"state": "done", "outcome": "drafted"}
    get(client, f"/api/traces/runs/{world.run_id}/tasks/nope", 404)


def test_email_body_only_on_request(client, world):
    d = get(client, "/api/messages/m1/body")
    assert d["body"].strip() == BODY_SECRET and d["subject"] == "Interview invite: ML Engineer"
    get(client, "/api/messages/m4/body", 404)


# -- read-only by default; actions behind --allow-actions + CSRF ----------------------


def _db_snapshot(home):
    conn = sqlite3.connect(home / "jobpilot.db")
    try:
        return [conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                for t in ("applications", "suggestions", "application_events")]  # fmt: skip
    finally:
        conn.close()


def test_reads_never_write_and_actions_are_off_by_default(client, world):
    before = _db_snapshot(world.home)
    for url in ("/api/today", "/api/pipeline", "/api/monitor", "/api/traces/runs",
                f"/api/applications/{world.apps['acme']}"):  # fmt: skip
        get(client, url)
    r = client.post(f"/api/actions/suggestions/{world.suggestions['transition']}/accept")
    assert r.status_code == 403 and "read-only" in r.json()["error"]
    assert client.post(f"/api/actions/applications/{world.apps['umbrella']}/confirm"
                       ).status_code == 403  # fmt: skip
    assert _db_snapshot(world.home) == before
    assert client.get("/api/actions/suggestions/1/accept").status_code == 405
    assert client.post("/api/today").status_code == 405


@override_settings(JOBPILOT_ALLOW_ACTIONS=True)
def test_actions_need_the_csrf_token(world):
    c = Client(enforce_csrf_checks=True)
    url = f"/api/actions/suggestions/{world.suggestions['transition']}/reject"
    assert c.post(url).status_code == 403  # no token
    c.get("/api/meta")  # sets the csrftoken cookie
    token = c.cookies["csrftoken"].value
    r = c.post(url, HTTP_X_CSRFTOKEN=token, content_type="application/json", data="{}")
    assert r.status_code == 200, r.content
    assert get(c, "/api/today")["suggestions"][0]["kind"] == "create"  # the other one left


@override_settings(JOBPILOT_ALLOW_ACTIONS=True)
def test_accept_reject_confirm_use_the_tracker_functions(client, world):
    sid = world.suggestions["transition"]
    r = client.post(f"/api/actions/suggestions/{sid}/accept", content_type="application/json",
                    data="{}")  # fmt: skip
    assert r.status_code == 200, r.content
    assert r.json()["application"]["status"] == "assessment"
    again = client.post(f"/api/actions/suggestions/{sid}/accept")
    assert again.status_code == 409
    # a create that records a domain needs the domain repeated
    cid = world.suggestions["create"]
    r = client.post(f"/api/actions/suggestions/{cid}/accept", content_type="application/json",
                    data="{}")  # fmt: skip
    assert r.status_code == 409 and "vandelay.com" in r.json()["error"]
    r = client.post(f"/api/actions/suggestions/{cid}/accept", content_type="application/json",
                    data=json.dumps({"confirm_domain": "vandelay.com"}))  # fmt: skip
    assert r.status_code == 200 and r.json()["application"]["company_domain"] == "vandelay.com"
    r = client.post(f"/api/actions/applications/{world.apps['umbrella']}/confirm")
    assert r.status_code == 200 and r.json()["ok"]
    assert client.post(f"/api/actions/applications/{world.apps['umbrella']}/confirm"
                       ).status_code == 409  # fmt: skip
    assert client.post(f"/api/actions/suggestions/{cid}/accept", content_type="application/json",
                       data="[1]").status_code == 400  # fmt: skip


# -- security headers, hosts, frontend --------------------------------------------------


def test_security_headers_and_no_cors(client, world):
    r = client.get("/api/meta", HTTP_ORIGIN="https://evil.example")
    assert "default-src 'self'" in r["Content-Security-Policy"]
    assert r["X-Frame-Options"] == "DENY"
    assert "Access-Control-Allow-Origin" not in r


def test_foreign_host_header_is_refused(world):
    assert Client().get("/api/meta", HTTP_HOST="evil.example").status_code == 400


def test_unknown_api_path_is_json_404(client):
    assert get(client, "/api/nope", 404) == {"error": "no such endpoint"}


def test_frontend_is_served_from_dist(client, tmp_path):
    with override_settings(WEB_DIST=tmp_path / "dist"):
        _frontend_checks(client, tmp_path)


def _frontend_checks(client, tmp_path):
    assert client.get("/").status_code == 503  # not built: says how to build
    (tmp_path / "dist" / "assets").mkdir(parents=True)
    (tmp_path / "dist" / "index.html").write_text("<!doctype html><div id=root></div>")
    (tmp_path / "dist" / "assets" / "app.js").write_text("console.log(1)")
    r = client.get("/pipeline")  # client-side route -> index.html
    assert r.status_code == 200 and b"root" in b"".join(r.streaming_content)
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/assets/../index.html").status_code in (400, 404)  # traversal refused
