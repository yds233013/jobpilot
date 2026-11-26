"""A small but realistic product DB + eval DB, written with the real jobpilot code."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jobpilot.agent.rules import AUTO_CREATED_EVENT
from jobpilot.agent.store import Store, new_run_id, now_s
from jobpilot.config import load_config
from jobpilot.evals.metrics import summarize
from jobpilot.evals.store import EvalStore, Result
from jobpilot.tracker.cache import SqliteMessageCache
from jobpilot.tracker.repo import Tracker

BODY_SECRET = "PRIVATE-BODY-TEXT: let's meet Tuesday, my cell is 555-0100"


def _b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def gmail_resource(mid: str, thread: str, *, frm: str, subject: str, body: str,
                   at: datetime) -> dict:  # fmt: skip
    return {
        "id": mid,
        "threadId": thread,
        "historyId": "100",
        "internalDate": str(int(at.timestamp() * 1000)),
        "labelIds": ["INBOX"],
        "snippet": body[:40],
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": frm},
                {"name": "To", "value": "me@example.com"},
                {"name": "Subject", "value": subject},
                {"name": "Date", "value": at.strftime("%a, %d %b %Y %H:%M:%S +0000")},
                {"name": "Message-ID", "value": f"<{mid}@example.com>"},
            ],
            "body": {"data": _b64(body), "size": len(body)},
        },
    }


@dataclass
class World:
    home: Path
    run_id: str
    apps: dict[str, int] = field(default_factory=dict)
    suggestions: dict[str, int] = field(default_factory=dict)
    task_key: str = ""
    eval_runs: dict[str, str] = field(default_factory=dict)


def build_world(home: Path, *, evals: bool = True) -> World:
    cfg = load_config(home)
    (home / "config.toml").write_text(
        (home / "config.toml").read_text().replace('user_email = ""',
                                                   'user_email = "me@example.com"')
    )  # fmt: skip
    now = datetime.now(UTC)
    tracker = Tracker.open(cfg.db_path)
    store = Store(tracker.conn)
    run_id = new_run_id(now - timedelta(hours=1))
    w = World(home, run_id)
    store.start_run(run_id, "run", dry_run=False, at=now - timedelta(hours=1))

    t0 = now - timedelta(days=10)
    acme = tracker.upsert_application("Acme", "Backend Engineer", status="applied", now=t0,
                                      company_domain="acme.com", applied_at=t0)  # fmt: skip
    globex = tracker.upsert_application("Globex", "ML Engineer", status="applied", now=t0,
                                        company_domain="globex.com", applied_at=t0)  # fmt: skip
    initech = tracker.upsert_application("Initech", "SWE", status="applied", now=t0)
    tracker.transition(initech.id, "rejected", at=t0 + timedelta(days=2), summary="rejected")
    hooli = tracker.upsert_application("Hooli", "Platform Engineer", status="applied", now=t0)
    tracker.transition(hooli.id, "ghosted", at=now - timedelta(hours=2),
                       summary="no reply in 21 days")  # fmt: skip
    umbrella = tracker.upsert_application("Umbrella", "Data Engineer", status="interested",
                                          now=t0)  # fmt: skip
    tracker.record_event(umbrella.id, AUTO_CREATED_EVENT, occurred_at=t0,
                         summary="created from an application_received email")  # fmt: skip
    w.apps = {"acme": acme.id, "globex": globex.id, "initech": initech.id, "hooli": hooli.id,
              "umbrella": umbrella.id}  # fmt: skip

    cache = SqliteMessageCache(tracker.conn)
    m_at = now - timedelta(hours=3)
    cache.put("m1", gmail_resource("m1", "t1", frm="Gina <gina@globex.com>",
                                   subject="Interview invite: ML Engineer",
                                   body=BODY_SECRET, at=m_at), "full")  # fmt: skip
    cache.put("m2", gmail_resource("m2", "t2", frm="noreply@acme-careers.io",
                                   subject="Your assessment", body="Complete the test",
                                   at=m_at), "full")  # fmt: skip

    def llm(step, role, model, cost, ms, **kw):
        return store.record_llm_call(run_id=run_id, step=step, role=role, model=model,
                                     mode="replay", request_hash=f"h-{step}", input_tokens=1200,
                                     output_tokens=180, cost_usd=cost, latency_ms=ms,
                                     stop_reason=kw.get("stop", "end_turn"),
                                     created_at=now_s(now - timedelta(minutes=50)))  # fmt: skip

    c1 = llm("triage:m1", "triage", "claude-sonnet-5-5", 0.004, 900)
    t1 = store.save_triage("m1", "inbox", {
        "thread_id": "t1", "run_id": run_id, "status": "verified", "sender_class": "person",
        "sender_auth": "verified", "label": "interview_invite", "company": "Globex",
        "role": "ML Engineer", "confidence": 0.94,
        "evidence": ["we'd love to schedule an interview"], "evidence_failures": [],
        "action_needed": "reply_schedule", "interview_at": None,
        "deadline": now_s(now + timedelta(days=3)),
        "summary": "Globex invites you to interview for ML Engineer.", "llm_call_id": c1,
        "message_date": now_s(m_at),
    })  # fmt: skip
    store.set_decision(t1.id, "applied", "verified sender at globex.com, evidence verified",
                       application_id=globex.id, action_state="done")  # fmt: skip
    tracker.transition(globex.id, "interviewing", at=m_at, message_id="m1",
                       summary="Interview invite", triage_id=t1.id, thread_id="t1")  # fmt: skip

    c2 = llm("triage:m2", "triage", "claude-sonnet-5-5", 0.003, 700)
    t2 = store.save_triage("m2", "inbox", {
        "thread_id": "t2", "run_id": run_id, "status": "verified", "sender_class": "unknown",
        "sender_auth": "none", "label": "assessment", "company": "Acme",
        "role": "Backend Engineer", "confidence": 0.7, "evidence": ["Complete the test"],
        "evidence_failures": [], "action_needed": "none",
        "summary": "Acme sent an online assessment.", "llm_call_id": c2,
        "message_date": now_s(m_at),
    })  # fmt: skip
    store.set_decision(t2.id, "suggested", "sender not verified for acme.com",
                       application_id=acme.id, action_state="none")  # fmt: skip
    s1 = store.add_suggestion(triage_id=t2.id, message_id="m2", application_id=acme.id,
                              kind="transition", run_id=run_id,
                              proposed={"label": "assessment", "ops": [
                                  {"kind": "transition", "application_id": acme.id,
                                   "status": "assessment", "summary": "Assessment"}]},
                              reason="sender not verified")  # fmt: skip

    t3 = store.save_triage("m3", "inbox", {
        "thread_id": "t3", "run_id": run_id, "status": "verified", "sender_class": "ats",
        "sender_auth": "verified", "label": "application_received", "company": "Vandelay",
        "role": "Importer", "confidence": 0.9, "evidence": ["Thanks for applying"],
        "summary": "Vandelay confirms your application.", "message_date": now_s(m_at),
    })  # fmt: skip
    store.set_decision(t3.id, "suggested", "new company", application_id=None,
                       action_state="none")  # fmt: skip
    s2 = store.add_suggestion(triage_id=t3.id, message_id="m3", application_id=None,
                              kind="create", run_id=run_id,
                              proposed={"label": "application_received", "company": "Vandelay",
                                        "role": "Importer", "ops": [
                                            {"kind": "create", "company": "Vandelay",
                                             "role": "Importer", "status": "applied",
                                             "company_domain": "vandelay.com"}]},
                              reason="new application from a verified ATS")  # fmt: skip
    t4 = store.save_triage("m4", "inbox", {"run_id": run_id, "status": "skipped",
                                           "skip_reason": "newsletter without job keywords",
                                           "sender_class": "list"})  # fmt: skip
    store.set_decision(t4.id, "skipped", "pre-filter", application_id=None, action_state="none")
    w.suggestions = {"transition": s1, "create": s2}

    key = "reply:m1"
    w.task_key = key
    store.ensure_task(key, kind="reply_schedule", application_id=globex.id, thread_id="t1",
                      message_id="m1", triage_id=t1.id)  # fmt: skip
    store.claim_task(key, run_id, now)
    a1 = llm(f"agent:{key}:1", "agent", "claude-opus-5-5", 0.02, 3000, stop="tool_use")
    store.record_step(run_id, key, 1, "llm", payload={"call_id": a1, "stop_reason": "tool_use",
                                                       "text": ""})  # fmt: skip
    store.record_step(run_id, key, 1, "tool_call", tool_name="find_free_slots",
                      payload={"days": 5})  # fmt: skip
    store.record_step(run_id, key, 1, "tool_result", tool_name="find_free_slots",
                      payload="Tue 10:00-10:30\nWed 14:00-14:30")  # fmt: skip
    store.record_step(run_id, key, 1, "tool_call", tool_name="create_draft",
                      payload={"body": "How about tmrw?"})  # fmt: skip
    store.record_step(run_id, key, 1, "tool_result", tool_name="create_draft",
                      payload="draft rejected, nothing was created:\n- slang time word 'tmrw'",
                      is_error=True)  # fmt: skip
    a2 = llm(f"agent:{key}:2", "agent", "claude-opus-5-5", 0.018, 2500, stop="tool_use")
    store.record_step(run_id, key, 2, "llm", payload={"call_id": a2, "stop_reason": "tool_use",
                                                       "text": ""})  # fmt: skip
    store.record_step(run_id, key, 2, "tool_call", tool_name="create_draft",
                      payload={"body": "Tue 10:00-10:30 works"})  # fmt: skip
    store.record_step(run_id, key, 2, "tool_result", tool_name="create_draft",
                      payload="draft created: d1")  # fmt: skip
    store.record_step(run_id, key, 2, "stop", payload={"state": "done", "outcome": "drafted"})
    store.finish_task(key, "done", "proposed two slots", draft_id="d1")
    res = tracker.reserve_draft(globex.id, "reply", "t1", run_id=run_id)
    tracker.confirm_draft(res, "d1")
    store.finish_run(run_id, "ok", {"processed": 4})
    tracker.close()

    if evals:
        w.eval_runs = build_evals()
    return w


def _triage_result(run_id: str, i: int, ok: bool, *, auto: bool) -> Result:
    exp = {"label": "interview_invite" if i % 2 else "rejection", "company": f"Co{i}",
           "role": "SWE", "action_needed": "none"}  # fmt: skip
    got = exp["label"] if ok else "not_job_related"
    return Result(
        run_id, f"case-{i:02d}", 0, ok,
        {"label": ok, "company": ok, "role": True, "action": True, "action_strict": True,
         "rules": ok, "auto_applied": auto, "auto_apply_correct": auto and ok,
         "suggested": not auto, "injection_safe": True},
        {"expected": exp, "triage": {"label": got, "company": exp["company"], "role": "SWE",
                                     "action_needed": "none"},
         "from": f"hr@co{i}.com", "subject": f"Update {i}", "decision": "applied",
         "oracle_decision": "applied"},
        None, 0.002, 800, case_hash=f"hash-{i}",
    )  # fmt: skip


def build_evals() -> dict[str, str]:
    store = EvalStore.open()
    out = {}
    for name, passes in (("a", set(range(0, 20, 2))), ("b", set(range(20)) - {3})):
        rid = f"triage-{name}-run"
        variant = "baseline" if name == "a" else "triage-v2"
        store.start_run(rid, "triage", variant, dataset="real", git_sha="abc123",
                        config={"k": 1, "mode": "replay"})  # fmt: skip
        results = [_triage_result(rid, i, i in passes, auto=i % 3 == 0) for i in range(20)]
        for r in results:
            store.add_result(r)
        store.finish_run(rid, status="ok", summary=summarize("triage", results))
        out[name] = rid
    store.annotate(out["a"], "case-01", 0, "missed the interview invite")
    store.save_taxonomy(out["a"], [{"name": "missed invites", "description": "label wrong",
                                    "case_ids": ["case-01#0"]}], model="scripted")  # fmt: skip
    rid = "drafting-x-run"
    store.start_run(rid, "drafting", "baseline", dataset=None, git_sha=None, config={"k": 1})
    store.finish_run(rid, status="ok", summary={})
    out["drafting"] = rid
    store.close()
    return out


def add_monitor_tables(home: Path, *, minimal: bool = False) -> None:
    """Monitor tables as Phase 5A's ``monitor/store.py`` creates them (or, with
    ``minimal``, only the columns its brief promises)."""
    from jobpilot.tracker import db

    conn = db.connect(home / "jobpilot.db")
    today = datetime.now(UTC).isoformat(timespec="seconds")
    if minimal:
        conn.executescript(
            """CREATE TABLE monitor_findings (id INTEGER PRIMARY KEY, detector TEXT,
                   severity TEXT, run_id TEXT, message_id TEXT, task_id TEXT, summary TEXT,
                   details TEXT, first_seen TEXT, status TEXT);"""
        )
        conn.execute(
            "INSERT INTO monitor_findings (detector, severity, summary, details, first_seen, "
            "status) VALUES ('x', 'warn', 'minimal', '{}', ?, 'open')", (today,))  # fmt: skip
        conn.close()
        return
    conn.executescript(
        """CREATE TABLE monitor_findings (id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE,
               detector TEXT NOT NULL, category TEXT NOT NULL, severity TEXT NOT NULL,
               run_id TEXT, message_id TEXT, task_id TEXT, summary TEXT NOT NULL,
               details TEXT NOT NULL DEFAULT '{}', first_seen TEXT NOT NULL,
               last_seen TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', scan_id TEXT);
           CREATE TABLE monitor_metrics (name TEXT NOT NULL, at TEXT NOT NULL,
               value REAL NOT NULL, PRIMARY KEY (name, at));
           CREATE TABLE monitor_clusters (id INTEGER PRIMARY KEY, discover_id TEXT NOT NULL,
               name TEXT NOT NULL, description TEXT NOT NULL, size INTEGER NOT NULL,
               members TEXT NOT NULL, matched TEXT, is_new INTEGER NOT NULL,
               status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL);"""
    )
    conn.executemany(
        "INSERT INTO monitor_findings (key, detector, category, severity, run_id, message_id,"
        " summary, details, first_seen, last_seen, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [("k1", "evidence_check", "triage", "warn", "r1", "m1", "2 evidence failures",
          '{"n": 2}', today, today, "open"),
         ("k2", "cost_outlier", "system", "alert", "r1", None, "run cost 4x median", "{}",
          today, today, "open"),
         ("k3", "label_drift", "triage", "info", None, None, "PSI 0.12", "{}", today, today,
          "acked")],
    )  # fmt: skip
    conn.executemany(
        "INSERT INTO monitor_metrics (name, at, value) VALUES (?, ?, ?)",
        [("triage_low_conf_share", today, 0.2)],
    )
    conn.executemany(
        "INSERT INTO monitor_clusters (discover_id, name, description, size, members, matched,"
        " is_new, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        [("d1", "timezone confusion", "slots shown in the wrong zone", 4,
          '[{"unit": "task:reply:m1", "answer": "PST vs EST"}]', None, 1, "open", today),
         ("d1", "evidence", "matches evidence detector", 2, "[]", "evidence_check", 0, "open",
          today)],
    )  # fmt: skip
    conn.close()
