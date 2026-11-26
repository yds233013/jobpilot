"""Read models for the dashboard, built on the existing ``jobpilot`` modules.

Both databases are opened read-only (SQLite ``mode=ro``): the dashboard can never change
the tracker or the eval results unless the server runs with ``--allow-actions``, and then
only through the same functions the CLI uses (``accept_suggestion`` & co.). Nothing here
re-implements tracker or eval logic; it only reshapes what those modules return into
JSON-friendly dicts. Monitor tables are optional (another package creates them).
"""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jobpilot.config import Config, jobpilot_home, load_config
from jobpilot.errors import JobPilotError
from jobpilot.tracker.db import STATUSES


class DashboardError(Exception):
    """A user-facing problem (shown in the UI); ``status`` is the HTTP status."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def now() -> datetime:
    """Current time; module-level so tests can freeze it. A demo home (``DEMO`` marker)
    is frozen at the moment its data was built "as of", so its Today page stays current."""
    from jobpilot.demo import demo_clock

    return demo_clock(jobpilot_home()) or datetime.now(UTC)


def demo() -> dict | None:
    """The demo marker of the served home (None for a real home)."""
    from jobpilot.demo import demo_info

    return demo_info(jobpilot_home())


def config() -> Config:
    """The user's config without creating anything: a missing config.toml means
    defaults (``load_config`` would write a default file)."""
    home = jobpilot_home()
    if (home / "config.toml").exists():
        try:
            return load_config(home)
        except JobPilotError as e:
            raise DashboardError(f"config: {e}", 500) from e
    return Config(home=home)


def _ro_connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, autocommit=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


@dataclass
class Product:
    cfg: Config
    tracker: object  # jobpilot.tracker.repo.Tracker
    store: object  # jobpilot.agent.store.Store

    @property
    def conn(self) -> sqlite3.Connection:
        return self.tracker.conn


@contextmanager
def product(*, writable: bool = False) -> Iterator[Product | None]:
    """The product DB through Tracker/Store, or None when it does not exist yet."""
    from jobpilot.agent.store import Store
    from jobpilot.tracker.repo import Tracker

    cfg = config()
    if not cfg.db_path.exists():
        if writable:
            raise DashboardError("no JobPilot database yet; run `jobpilot run` first", 404)
        yield None
        return
    if writable:
        tracker = Tracker.open(cfg.db_path)
    else:
        conn = _ro_connect(cfg.db_path)
        try:
            tracker = Tracker(conn)  # migrate() is a read-only no-op on a current DB
        except sqlite3.OperationalError as e:
            conn.close()
            raise DashboardError(
                f"the database needs an upgrade ({e}); run `jobpilot doctor` once", 500
            ) from e
    try:
        yield Product(cfg, tracker, Store(tracker.conn))
    finally:
        tracker.close()


@contextmanager
def evals() -> Iterator[object | None]:
    """The eval store (``$JOBPILOT_HOME/evals/evals.db``), read-only, or None."""
    from jobpilot.evals.store import EvalStore, evals_home

    path = evals_home() / "evals.db"
    if not path.exists():
        yield None
        return
    conn = _ro_connect(path)
    try:
        store = EvalStore(conn)
    except sqlite3.OperationalError as e:
        conn.close()
        raise DashboardError(f"the eval database needs an upgrade ({e})", 500) from e
    try:
        yield store
    finally:
        store.close()


# -- helpers ---------------------------------------------------------------------------


def _iso(d: datetime | str | None) -> str | None:
    if d is None:
        return None
    return d if isinstance(d, str) else d.astimezone(UTC).isoformat(timespec="seconds")


def _json(s: str | None, default=None):
    if not s:
        return default
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default


def _link(cfg: Config, thread_id: str | None) -> str | None:
    from jobpilot.agent.digest import gmail_link

    return gmail_link(cfg, thread_id) if thread_id else None


def app_dict(a) -> dict:
    return {
        "id": a.id,
        "company": a.company,
        "role": a.role,
        "status": a.status.value,
        "company_domain": a.company_domain,
        "applied_at": _iso(a.applied_at),
        "last_contact_at": _iso(a.last_contact_at),
        "next_action": a.next_action,
        "next_action_due": _iso(a.next_action_due),
        "source": a.source,
        "job_url": a.job_url,
        "notes": a.notes,
        "created_at": _iso(a.created_at),
        "updated_at": _iso(a.updated_at),
    }


def triage_dict(t, cfg: Config) -> dict:
    return {
        "id": t.id,
        "message_id": t.message_id,
        "thread_id": t.thread_id,
        "source": t.source,
        "run_id": t.run_id,
        "status": t.status,
        "skip_reason": t.skip_reason,
        "sender_class": t.sender_class,
        "sender_auth": t.sender_auth,
        "label": t.label,
        "company": t.company,
        "role": t.role,
        "confidence": t.confidence,
        "evidence": t.evidence,
        "evidence_failures": t.evidence_failures,
        "action_needed": t.action_needed,
        "deadline": t.deadline,
        "interview_at": t.interview_at,
        "summary": t.summary,
        "decision": t.decision,
        "decision_reason": t.decision_reason,
        "application_id": t.application_id,
        "action_state": t.action_state,
        "message_date": t.message_date,
        "gmail_link": _link(cfg, t.thread_id),
    }


def _app_name(tracker, app_id: int | None) -> str | None:
    if not app_id:
        return None
    try:
        a = tracker.get(app_id)
    except KeyError:
        return f"application {app_id}"
    return f"{a.company} / {a.role}"


def suggestion_dict(p: Product, s) -> dict:
    from jobpilot.agent.pipeline import proposed_domain_of

    triage = None
    if s.triage_id:
        try:
            triage = p.store.triage_by_id(s.triage_id)
        except KeyError:
            triage = None
    from jobpilot.tracker.events import describe_ops

    change = describe_ops(s.proposed.get("ops", []))
    return {
        "id": s.id,
        "kind": s.kind,
        "status": s.status,
        "application_id": s.application_id,
        "target": _app_name(p.tracker, s.application_id)
        or f"new: {s.proposed.get('company') or '?'} / {s.proposed.get('role') or '?'}",
        "label": s.proposed.get("label"),
        "change": change,
        "domain": proposed_domain_of(s.proposed),
        "reason": s.reason,
        "created_at": s.created_at,
        "decided_at": s.decided_at,
        "summary": triage.summary if triage else None,
        "evidence": triage.evidence if triage else [],
        "gmail_link": _link(p.cfg, triage.thread_id) if triage else None,
    }


# -- Today -----------------------------------------------------------------------------

# Digest section titles (agent/digest.py) -> stable keys, in the order the page shows them.
DIGEST_KEYS = {
    "Needs your eyes": "needs_eyes",
    "Suggestions needing confirmation": "suggestions",
    "New applications to confirm": "to_confirm",
    "Drafts created (review and deliver them yourself)": "drafts",
    "Questions for you (a reply is waiting on your answer)": "questions",
    "Upcoming interviews and deadlines": "upcoming",
    "Unconfirmed interviews and deadlines (from suggestions, not yet accepted)": "unconfirmed",
    "Follow-ups due": "follow_ups",
    "Went quiet": "went_quiet",
    "Bounced": "bounced",
    "Recently past (last 7 days)": "recently_past",
    "New events": "events",
    "Run": "run",
}


def monitor_open_counts(conn: sqlite3.Connection) -> dict[str, int] | None:
    if not table_exists(conn, "monitor_findings"):
        return None
    cols = _columns(conn, "monitor_findings")
    if "severity" not in cols:
        return None
    where = " WHERE status = 'open'" if "status" in cols else ""
    rows = conn.execute(
        f"SELECT severity, count(*) FROM monitor_findings{where} GROUP BY severity"
    ).fetchall()
    return {str(r[0]): r[1] for r in rows}


def health(p: Product, at: datetime) -> dict:
    from jobpilot.agent.store import now_s

    latest = p.store.latest_run()
    queued = p.conn.execute(
        "SELECT count(*) FROM pending_messages WHERE state = 'queued'"
    ).fetchone()[0]
    week_cost = p.conn.execute(
        "SELECT ifnull(sum(cost_usd), 0) FROM llm_calls WHERE created_at >= ?",
        (now_s(at - timedelta(days=7)),),
    ).fetchone()[0]
    failed_tasks = p.conn.execute(
        "SELECT count(*) FROM agent_tasks WHERE state NOT IN ('pending', 'running', 'done', 'waiting_user')"  # noqa: E501 - waiting on you is healthy
    ).fetchone()[0]
    return {
        "latest_run": None
        if latest is None
        else {
            "run_id": latest["run_id"],
            "command": latest["command"],
            "status": latest["status"],
            "dry_run": bool(latest["dry_run"]),
            "started_at": latest["started_at"],
            "finished_at": latest["finished_at"],
            "cost_usd": p.store.run_cost(latest["run_id"]),
        },
        "queued_messages": queued,
        "dead_letters": len(p.tracker.dead_letters()),
        "drafts_needing_review": len(p.tracker.draft_records(needs_review=True)),
        "agent_tasks_needing_attention": failed_tasks,
        "llm_cost_7d": round(float(week_cost), 6),
        "monitor_open": monitor_open_counts(p.conn),
    }


def today(p: Product | None, *, hours: int = 24) -> dict:
    if p is None:
        return {"empty": True, "sections": [], "suggestions": [], "to_confirm": [],
                "health": None}  # fmt: skip
    from jobpilot.agent.digest import build_digest
    from jobpilot.agent.pipeline import unconfirmed_applications

    at = now()
    latest = p.store.latest_run()
    digest = build_digest(p.tracker, p.store, p.cfg, now=at,
                          run_id=latest["run_id"] if latest is not None else None,
                          since=at - timedelta(hours=hours))  # fmt: skip
    by_key = {DIGEST_KEYS.get(s.title, s.title): s for s in digest.sections}
    order = [*DIGEST_KEYS.values(), *(k for k in by_key if k not in DIGEST_KEYS.values())]
    sections = [
        {
            "key": k,
            "title": by_key[k].title,
            "empty": by_key[k].empty,
            "items": [
                {"text": " ".join(str(t).split()), "link": link} for t, link in by_key[k].items
            ],  # fmt: skip
        }
        for k in order
        if k in by_key
    ]
    return {
        "empty": False,
        "title": digest.title,
        "generated_at": _iso(at),
        "hours": hours,
        "sections": sections,
        "questions": open_questions(p),
        "drafts": drafts_ready(p, since=at - timedelta(hours=hours)),
        "gmail_drafts_link": _gmail_drafts(p.cfg),
        "suggestions": [suggestion_dict(p, s) for s in p.store.suggestions("pending")],
        "to_confirm": [app_dict(a) for a in unconfirmed_applications(p.tracker)],
        "health": health(p, at),
    }


def _gmail_drafts(cfg: Config) -> str:
    from jobpilot.agent.digest import gmail_link

    return gmail_link(cfg)  # the drafts folder, authuser-pinned


def open_questions(p: Product) -> list[dict]:
    """Questions the drafting agent is waiting on (``jobpilot questions``)."""
    from jobpilot.agent.questions import list_open_questions

    return [
        {"id": q.id, "question": q.question, "options": q.options or [], "why": q.why,
         "application_id": q.application_id,
         "target": f"{q.company} / {q.role}" if q.company else None,
         "created_at": q.created_at, "gmail_link": _link(p.cfg, q.thread_id)}
        for q in list_open_questions(p.conn)
    ]  # fmt: skip


def drafts_ready(p: Product, *, since: datetime) -> list[dict]:
    """Drafts JobPilot created in Gmail since ``since``, newest first (they wait there
    for you to review and send yourself)."""
    from jobpilot.tracker.events import TASK_TEXT

    tasks = {
        r["draft_id"]: r
        for r in p.conn.execute("SELECT * FROM agent_tasks WHERE draft_id IS NOT NULL")
    }
    out = []
    for d in reversed(p.tracker.draft_records()):
        if d.gmail_draft_id is None or d.created_at < since:
            continue
        t = tasks.get(d.gmail_draft_id)
        kind = (t["kind"] if t else None) or d.kind
        title = TASK_TEXT.get(kind, kind.replace("_", " ").capitalize())
        out.append(
            {"id": d.id, "application_id": d.application_id,
             "target": _app_name(p.tracker, d.application_id),
             "kind": kind, "title": f"{title} draft",
             "created_at": _iso(d.created_at), "gmail_link": _link(p.cfg, d.thread_id)}
        )  # fmt: skip
    return out


# -- Pipeline --------------------------------------------------------------------------

BOARD_STATUSES = ("interested", "applied", "assessment", "interviewing", "offer", "rejected",
                  "ghosted")  # fmt: skip


def pipeline(p: Product | None) -> dict:
    if p is None:
        return {"empty": True, "statuses": list(BOARD_STATUSES), "applications": [],
                "counts": {}}  # fmt: skip
    from jobpilot.agent.pipeline import unconfirmed_applications
    from jobpilot.tracker.events import describe_event, task_index

    unconfirmed = {a.id for a in unconfirmed_applications(p.tracker)}
    pending = Counter(s.application_id for s in p.store.suggestions("pending") if s.application_id)
    tasks = task_index(p.conn)
    apps = []
    for a in p.tracker.list_applications():
        ev = p.tracker.events(a.id)
        d = app_dict(a)
        d.update(
            latest_event=ev[-1]["event_type"] if ev else None,
            latest_event_text=describe_event(ev[-1]["event_type"], tasks=tasks) if ev else None,
            latest_event_at=ev[-1]["occurred_at"] if ev else None,
            pending_suggestions=pending.get(a.id, 0),
            unconfirmed=a.id in unconfirmed,
        )
        apps.append(d)
    counts = Counter(a["status"] for a in apps)
    statuses = [*BOARD_STATUSES, *(s for s in STATUSES if s not in BOARD_STATUSES and counts[s])]
    return {
        "empty": False,
        "statuses": statuses,
        "applications": apps,
        "counts": {s: counts.get(s, 0) for s in statuses},
    }


def application(p: Product | None, app_id: int) -> dict:
    if p is None:
        raise DashboardError("no JobPilot database yet", 404)
    try:
        a = p.tracker.get(app_id)
    except KeyError as e:
        raise DashboardError(f"no application {app_id}", 404) from e
    from jobpilot.agent.pipeline import unconfirmed_applications
    from jobpilot.tracker.events import TASK_TEXT, describe_event, task_index

    tasks_by_key = task_index(p.conn)
    timeline = []
    for e in p.tracker.events(app_id):
        t = None
        if e["triage_id"]:
            try:
                t = p.store.triage_by_id(e["triage_id"])
            except KeyError:
                t = None
        elif e["message_id"]:
            t = p.store.get_triage(e["message_id"])
        timeline.append(
            {
                "id": e["id"],
                "event_type": e["event_type"],
                "text": describe_event(e["event_type"], tasks=tasks_by_key),
                "occurred_at": e["occurred_at"],
                "summary": e["summary"],
                "message_id": e["message_id"],
                "thread_id": e["thread_id"],
                "gmail_link": _link(p.cfg, e["thread_id"]),
                "triage": triage_dict(t, p.cfg) if t else None,
            }
        )
    suggestions = [suggestion_dict(p, s) for s in p.store.suggestions(None)
                   if s.application_id == app_id]  # fmt: skip
    drafts = [
        {"id": d.id, "kind": d.kind, "thread_id": d.thread_id, "created_at": _iso(d.created_at),
         "state": "needs review" if d.failed else ("reserved" if d.pending else "created"),
         "gmail_link": _link(p.cfg, d.thread_id)}
        for d in p.tracker.draft_records() if d.application_id == app_id
    ]  # fmt: skip
    tasks = [
        {"task_key": r["task_key"], "kind": r["kind"], "state": r["state"],
         "title": TASK_TEXT.get(r["kind"], r["kind"].replace("_", " ").capitalize()),
         "attempts": r["attempts"], "outcome": r["outcome"], "run_id": r["run_id"],
         "updated_at": r["updated_at"]}
        for r in p.conn.execute(
            "SELECT * FROM agent_tasks WHERE application_id = ? ORDER BY id", (app_id,))
    ]  # fmt: skip
    return {
        "application": app_dict(a),
        "unconfirmed": a.id in {u.id for u in unconfirmed_applications(p.tracker)},
        "timeline": timeline,
        "suggestions": suggestions,
        "drafts": drafts,
        "tasks": tasks,
    }


# -- Evals -----------------------------------------------------------------------------

# The one metric per suite that gets a verdict (jobpilot.evals.compare.PRIMARY), as the
# key it has in a run's stored summary.
PRIMARY_KEY = {"triage": "pass_rate", "drafting": "pass_hat_k", "sim": "status_accuracy",
               "assistant": "pass_hat_k"}  # fmt: skip


def eval_run_row(r) -> dict:
    from jobpilot.evals.compare import PRIMARY, dataset_kind

    summary = _json(r["summary"], {}) or {}
    cfg = _json(r["config"], {}) or {}
    aa = summary.get("auto_apply") if r["suite"] == "triage" else None
    return {
        "id": r["id"],
        "suite": r["suite"],
        "variant": r["variant"],
        "dataset": r["dataset"],
        "dataset_kind": dataset_kind(r["suite"], r["dataset"]),
        "status": r["status"],
        "started_at": r["started_at"],
        "finished_at": r["finished_at"],
        "n": r["n"],
        "k": cfg.get("k") or summary.get("k") or 1,
        "mode": cfg.get("mode"),
        "cost_usd": r["cost_usd"],
        "primary_metric": PRIMARY.get(r["suite"]),
        "primary_value": summary.get(PRIMARY_KEY.get(r["suite"], "")),
        "auto_apply": aa,
        "n_errors": summary.get("n_errors"),
    }


def eval_runs(store) -> dict:
    if store is None:
        return {"empty": True, "runs": [], "baselines": {}}
    baselines = {s: store.baseline(s) for s in PRIMARY_KEY}
    return {
        "empty": False,
        "runs": [eval_run_row(r) for r in store.runs(500)],
        "baselines": {k: v for k, v in baselines.items() if v},
    }


def _run_or_404(store, run_id: str):
    if store is None:
        raise DashboardError("no eval database yet", 404)
    run = store.get_run(run_id)
    if run is None:
        raise DashboardError(f"no eval run {run_id!r} (or the prefix is ambiguous)", 404)
    return run


def taxonomy_rows(store, run_id: str) -> list[dict]:
    return [
        {"category": t["category"], "description": t["description"], "count": t["count"],
         "case_ids": _json(t["case_ids"], []), "model": t["model"]}
        for t in store.taxonomy(run_id)
    ]  # fmt: skip


def eval_run(store, run_id: str) -> dict:
    from jobpilot.evals.analysis import case_summary
    from jobpilot.evals.report import headline

    run = _run_or_404(store, run_id)
    summary = _json(run["summary"], {}) or {}
    notes = store.annotations(run["id"])
    failures = []
    for r in store.failures(run["id"]):
        inp, exp, act = case_summary(r)
        failures.append(
            {"key": r.key, "case_id": r.case_id, "trial": r.trial, "input": inp,
             "expected": exp, "actual": act, "error": r.error, "note": notes.get(r.key)}
        )  # fmt: skip
    return {
        "run": eval_run_row(run),
        "config": _json(run["config"], {}),
        "git_sha": run["git_sha"],
        "headline": [
            {"metric": m, "value": v, "fraction": f} for m, v, f in headline(run["suite"], summary)
        ],  # fmt: skip
        "per_label": summary.get("per_label"),
        "confusion": summary.get("confusion"),
        "failures": failures,
        "taxonomy": taxonomy_rows(store, run["id"]),
        "summary": summary,
    }


def _comparison(c) -> dict:
    d = dataclasses.asdict(c)
    d["ci"] = list(c.ci)
    d["improved"] = c.improved
    return d


def eval_compare(store, run_a: str, run_b: str) -> dict:
    from jobpilot.evals.compare import compare_runs
    from jobpilot.evals.report import compare_header

    ra, rb = _run_or_404(store, run_a), _run_or_404(store, run_b)
    try:
        rep = compare_runs(store, ra["id"], rb["id"])
    except JobPilotError as e:
        raise DashboardError(str(e), 422) from e
    return {
        "suite": rep.suite,
        "run_a": eval_run_row(ra),
        "run_b": eval_run_row(rb),
        "verdict": rep.verdict,
        "primary": _comparison(rep.primary),
        "secondary": [_comparison(c) for c in rep.secondary],
        "unpaired": rep.unpaired,
        "only_in_one": rep.only_in_one,
        "datasets": list(rep.datasets),
        "warnings": rep.warnings,
        "header": compare_header(rep),
        "taxonomy": {"a": taxonomy_rows(store, ra["id"]), "b": taxonomy_rows(store, rb["id"])},
    }


# -- Monitor ---------------------------------------------------------------------------

SEVERITY_ORDER = {"alert": 0, "warn": 1, "info": 2}


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _first(d: dict, *keys, default=None):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return default


def monitor(p: Product | None, *, days: int = 14) -> dict:
    out = {"findings_table": False, "clusters_table": False, "findings": [], "counts": {},
           "trends": {}, "days": [], "clusters": [], "metrics": {}}  # fmt: skip
    if p is None:
        return out
    conn = p.conn
    at = now()
    day_keys = [(at - timedelta(days=i)).date().isoformat() for i in range(days - 1, -1, -1)]
    out["days"] = day_keys
    if table_exists(conn, "monitor_findings"):
        out["findings_table"] = True
        rows = [dict(r) for r in conn.execute("SELECT * FROM monitor_findings")]
        trends: dict[str, list[int]] = defaultdict(lambda: [0] * days)
        index = {d: i for i, d in enumerate(day_keys)}
        findings = []
        for r in rows:
            seen = str(_first(r, "first_seen", "created_at", "last_seen", default="") or "")
            sev = str(r.get("severity") or "info")
            i = index.get(seen[:10])
            if i is not None:
                trends[sev][i] += 1
                trends[f"detector:{r.get('detector')}"][i] += 1
            if (r.get("status") or "open") != "open":
                continue
            details = r.get("details")
            findings.append(
                {
                    "id": r.get("id"),
                    "detector": r.get("detector"),
                    "severity": sev,
                    "status": r.get("status") or "open",
                    "run_id": r.get("run_id"),
                    "message_id": r.get("message_id"),
                    "task_id": _first(r, "task_id", "task_key"),
                    "summary": _first(r, "summary", "message", "title", default=""),
                    "details": _json(details, details) if isinstance(details, str) else details,
                    "first_seen": seen or None,
                }
            )
        findings.sort(key=lambda f: (SEVERITY_ORDER.get(f["severity"], 9),
                                     f["first_seen"] or ""), reverse=False)  # fmt: skip
        out["findings"] = findings
        out["counts"] = dict(Counter(f["severity"] for f in findings))
        out["trends"] = dict(trends)
    if table_exists(conn, "monitor_clusters"):
        out["clusters_table"] = True
        clusters = []
        for r in (dict(x) for x in conn.execute("SELECT * FROM monitor_clusters")):
            examples = _first(r, "examples", "sentences", "members", "sample", default=[])
            if isinstance(examples, str):
                examples = _json(examples, [examples])
            examples = [
                (e.get("answer") or e.get("summary") or json.dumps(e)) if isinstance(e, dict) else e
                for e in (examples or [])
            ]
            is_new = _first(r, "is_new", "new", default=None)
            if is_new is None:
                is_new = str(r.get("status") or "").lower() == "new"
            clusters.append(
                {
                    "id": r.get("id"),
                    "name": _first(r, "name", "label", "title", default=f"cluster {r.get('id')}"),
                    "description": _first(r, "description", "summary", default=""),
                    "size": _first(r, "size", "count", "n", default=len(examples)),
                    "is_new": bool(is_new),
                    "matched": r.get("matched"),
                    "status": r.get("status"),
                    "examples": [str(e) for e in examples][:5],
                    "created_at": _first(r, "created_at", "first_seen", default=None),
                }
            )
        clusters.sort(key=lambda c: (not c["is_new"], -(c["size"] or 0)))
        out["clusters"] = clusters
    if table_exists(conn, "monitor_metrics"):
        series: dict[str, list[dict]] = defaultdict(list)
        for r in conn.execute(
            "SELECT name, at, value FROM monitor_metrics WHERE at >= ? ORDER BY name, at",
            ((at - timedelta(days=days)).isoformat(timespec="seconds"),),
        ):
            series[r["name"]].append({"at": r["at"], "value": r["value"]})
        out["metrics"] = dict(series)
    return out


# -- Traces ----------------------------------------------------------------------------


def _subject_from(conn: sqlite3.Connection, message_id: str) -> dict:
    from jobpilot.mail.mime import header_value
    from jobpilot.tracker.cache import SqliteMessageCache

    cached = SqliteMessageCache(conn).get(message_id)
    if not cached:
        return {"subject": None, "from": None, "cached": False}
    _, res = cached
    return {"subject": header_value(res, "Subject"), "from": header_value(res, "From"),
            "cached": True}  # fmt: skip


def trace_runs(p: Product | None) -> dict:
    if p is None:
        return {"empty": True, "runs": []}
    rows = p.conn.execute(
        """SELECT r.*,
                  (SELECT count(*) FROM triage_results t WHERE t.run_id = r.run_id) AS n_triage,
                  (SELECT ifnull(sum(cost_usd), 0) FROM llm_calls c WHERE c.run_id = r.run_id)
                  AS cost_usd
           FROM runs r ORDER BY started_at DESC LIMIT 200"""
    ).fetchall()
    return {
        "empty": False,
        "runs": [
            {"run_id": r["run_id"], "command": r["command"], "dry_run": bool(r["dry_run"]),
             "status": r["status"], "started_at": r["started_at"],
             "finished_at": r["finished_at"], "stats": _json(r["stats"], {}),
             "n_triage": r["n_triage"], "cost_usd": r["cost_usd"]}
            for r in rows
        ],
    }  # fmt: skip


def _get_run(p: Product | None, run_id: str):
    if p is None:
        raise DashboardError("no JobPilot database yet", 404)
    run = p.store.get_run(run_id)
    if run is None:
        raise DashboardError(f"no run {run_id!r} (or the prefix is ambiguous)", 404)
    return run


def _call(c) -> dict:
    return {
        "id": c["id"], "step": c["step"], "role": c["role"], "model": c["model"],
        "mode": c["mode"], "attempt": c["attempt"], "input_tokens": c["input_tokens"],
        "output_tokens": c["output_tokens"], "cache_read_tokens": c["cache_read_tokens"],
        "cache_write_tokens": c["cache_write_tokens"], "cost_usd": c["cost_usd"],
        "latency_ms": c["latency_ms"], "stop_reason": c["stop_reason"], "error": c["error"],
        "created_at": c["created_at"],
    }  # fmt: skip


def trace_run(p: Product | None, run_id: str) -> dict:
    run = _get_run(p, run_id)
    rid = run["run_id"]
    calls = p.store.llm_calls(rid)
    messages = []
    for t in p.store.triage_for_run(rid):
        mine = [c for c in calls if c["step"] in (f"triage:{t.message_id}", f"seed:{t.message_id}")]
        messages.append(
            {
                **_subject_from(p.conn, t.message_id),
                "message_id": t.message_id,
                "source": t.source,
                "status": t.status,
                "label": t.label,
                "decision": t.decision,
                "confidence": t.confidence,
                "cost_usd": sum(c["cost_usd"] for c in mine),
                "reason": t.skip_reason or t.decision_reason,
            }
        )
    keys = [t.task_key for t in p.store.tasks_for_run(rid)]
    for st in p.store.agent_steps(rid):
        if st["task_key"] not in keys:
            keys.append(st["task_key"])
    tasks = []
    for key in keys:
        try:
            task = p.store.get_task(key)
        except KeyError:
            task = None
        mine = [c for c in calls if c["step"].startswith(f"agent:{key}:")]
        tasks.append(
            {
                "task_key": key,
                "kind": task.kind if task else None,
                "state": task.state if task else None,
                "outcome": task.outcome if task else None,
                "application": _app_name(p.tracker, task.application_id) if task else None,
                "cost_usd": sum(c["cost_usd"] for c in mine),
                "llm_calls": len(mine),
            }
        )
    return {
        "run": {"run_id": rid, "command": run["command"], "dry_run": bool(run["dry_run"]),
                "status": run["status"], "started_at": run["started_at"],
                "finished_at": run["finished_at"], "stats": _json(run["stats"], {}),
                "cost_usd": p.store.run_cost(rid)},
        "messages": messages,
        "tasks": tasks,
        "other_calls": [_call(c) for c in calls
                        if not c["step"].startswith(("triage:", "seed:", "agent:"))],
    }  # fmt: skip


def trace_message(p: Product | None, run_id: str, message_id: str) -> dict:
    run = _get_run(p, run_id)
    rid = run["run_id"]
    t = next((x for x in p.store.triage_for_run(rid) if x.message_id == message_id), None)
    if t is None:
        raise DashboardError(f"message {message_id!r} was not triaged in run {rid}", 404)
    head = _subject_from(p.conn, message_id)
    calls = [c for c in p.store.llm_calls(rid)
             if c["step"] in (f"triage:{message_id}", f"seed:{message_id}")]  # fmt: skip
    steps = [
        {"kind": "input", "title": "Email (summary only)",
         "detail": {"subject": head["subject"], "from": head["from"],
                    "sender_class": t.sender_class, "sender_auth": t.sender_auth,
                    "message_date": t.message_date, "cached_body": head["cached"]}},
    ]  # fmt: skip
    if t.status == "skipped":
        steps.append({"kind": "prefilter", "title": "Pre-filter skipped it (free, no LLM)",
                      "detail": {"reason": t.skip_reason}})  # fmt: skip
    for c in calls:
        prompt = (
            f"{c['role']} prompt over the email "
            f"{head['subject']!r} (email fenced as untrusted data; structured output)"
            if head["subject"]
            else f"{c['role']} prompt over message {message_id} (structured output)"
        )
        steps.append({"kind": "llm", "title": f"LLM call: {c['step']}",
                      "detail": {**_call(c), "prompt_summary": prompt}})  # fmt: skip
    if t.status != "skipped":
        steps.append(
            {"kind": "triage", "title": f"Triage: {t.status}",
             "detail": {"label": t.label, "company": t.company, "role": t.role,
                        "confidence": t.confidence, "summary": t.summary,
                        "evidence": t.evidence, "evidence_failures": t.evidence_failures,
                        "action_needed": t.action_needed, "deadline": t.deadline,
                        "interview_at": t.interview_at}}
        )  # fmt: skip
    steps.append(
        {"kind": "decision", "title": f"Rules decision: {t.decision or '-'}",
         "detail": {"decision": t.decision, "reason": t.decision_reason,
                    "application": _app_name(p.tracker, t.application_id),
                    "application_id": t.application_id, "action_state": t.action_state}}
    )  # fmt: skip
    return {"run_id": rid, "message_id": message_id, "triage": triage_dict(t, p.cfg),
            "steps": steps}  # fmt: skip


def _draft_check(tool_name: str | None, payload, is_error: bool) -> dict | None:
    """create_draft results carry the deterministic draft checks' verdict."""
    if tool_name != "create_draft":
        return None
    text = payload if isinstance(payload, str) else json.dumps(payload)
    reasons = [ln[2:].strip() for ln in text.splitlines() if ln.startswith("- ")]
    return {"passed": not is_error, "reasons": reasons if is_error else []}


def trace_task(p: Product | None, run_id: str, task_key: str) -> dict:
    run = _get_run(p, run_id)
    rid = run["run_id"]
    calls = {
        c["id"]: c for c in p.store.llm_calls(rid) if c["step"].startswith(f"agent:{task_key}:")
    }
    rows = [st for st in p.store.agent_steps(rid) if st["task_key"] == task_key]
    if not rows and not calls:
        raise DashboardError(f"task {task_key!r} has no trace in run {rid}", 404)
    try:
        task = p.store.get_task(task_key)
    except KeyError:
        task = None
    steps = []
    for st in rows:
        payload = _json(st["payload"], st["payload"])
        item = {"step": st["step"], "kind": st["kind"], "tool_name": st["tool_name"],
                "is_error": bool(st["is_error"]), "payload": payload,
                "created_at": st["created_at"]}  # fmt: skip
        if st["kind"] == "llm" and isinstance(payload, dict) and payload.get("call_id") in calls:
            item["call"] = _call(calls[payload["call_id"]])
        if st["kind"] == "tool_result":
            item["draft_check"] = _draft_check(st["tool_name"], payload, bool(st["is_error"]))
        steps.append(item)
    final = next((s["payload"] for s in reversed(steps) if s["kind"] == "stop"), None)
    return {
        "run_id": rid,
        "task_key": task_key,
        "task": None if task is None else {
            "kind": task.kind, "state": task.state, "attempts": task.attempts,
            "outcome": task.outcome, "draft_id": task.draft_id,
            "application": _app_name(p.tracker, task.application_id),
            "application_id": task.application_id, "thread_id": task.thread_id,
            "message_id": task.message_id, "gmail_link": _link(p.cfg, task.thread_id)},
        "prompt_summary": (
            f"agent task {task.kind.replace('_', ' ')} for "
            f"{_app_name(p.tracker, task.application_id)} (7 tools; create_draft is the only "
            "write and is checked deterministically)" if task else None),
        "llm_calls": [_call(c) for c in calls.values()],
        "totals": {
            "input_tokens": sum(c["input_tokens"] for c in calls.values()),
            "output_tokens": sum(c["output_tokens"] for c in calls.values()),
            "cost_usd": sum(c["cost_usd"] for c in calls.values()),
            "latency_ms": sum(c["latency_ms"] for c in calls.values()),
        },
        "steps": steps,
        "final": final,
    }  # fmt: skip


def message_body(p: Product | None, message_id: str) -> dict:
    """The cached email, only when the user asks for it ("show email")."""
    from jobpilot.mail.mime import parse_message
    from jobpilot.tracker.cache import SqliteMessageCache

    if p is None:
        raise DashboardError("no JobPilot database yet", 404)
    cached = SqliteMessageCache(p.conn).get(message_id)
    if not cached:
        raise DashboardError("this email is not in the local cache", 404)
    fmt, res = cached
    m = parse_message(res, is_full=fmt == "full")
    return {
        "message_id": message_id,
        "format": fmt,
        "from": f"{m.from_name} <{m.from_email}>" if m.from_name else m.from_email,
        "to": m.to,
        "subject": m.subject,
        "date": _iso(m.date),
        "body": m.body_text if fmt == "full" else None,
        "snippet": m.snippet,
        "gmail_link": _link(p.cfg, m.thread_id),
    }


# -- write actions (only with --allow-actions) -----------------------------------------


def accept(suggestion_id: int, *, company=None, role=None, confirm_domain=None,
           no_domain=False) -> dict:  # fmt: skip
    from jobpilot.agent.pipeline import accept_suggestion

    with product(writable=True) as p:
        try:
            app_id = accept_suggestion(
                p.tracker, p.store, suggestion_id, now=now(), company=company, role=role,
                confirm_domain=confirm_domain, no_domain=no_domain,
            )  # fmt: skip
        except JobPilotError as e:
            raise DashboardError(str(e), 409) from e
        a = p.tracker.get(app_id) if app_id else None
        return {"ok": True, "application": app_dict(a) if a else None}


def accept_all(app_id: int, *, confirm_domain=None) -> dict:
    """Bulk accept for one application (``jobpilot suggestions --accept-company``)."""
    from jobpilot.agent.pipeline import accept_all_for_application

    with product(writable=True) as p:
        try:
            res = accept_all_for_application(p.tracker, p.store, app_id, now=now(),
                                             confirm_domain=confirm_domain)  # fmt: skip
        except KeyError as e:
            raise DashboardError(f"no application {app_id}", 404) from e
        return {
            "ok": res.error is None,
            "accepted": res.accepted,
            "also_applied": res.also_applied,
            "stopped_at": res.stopped_at,
            "needs_domain": res.needs_domain,
            "error": res.error,
            "remaining": res.remaining,
            "application": app_dict(p.tracker.get(app_id)),
        }


def reject(suggestion_id: int) -> dict:
    from jobpilot.agent.pipeline import reject_suggestion

    with product(writable=True) as p:
        try:
            reject_suggestion(p.store, suggestion_id, now=now())
        except JobPilotError as e:
            raise DashboardError(str(e), 409) from e
        return {"ok": True}


def answer(question_id: int, *, text: str | None, cancel: bool = False) -> dict:
    """``jobpilot answer <id> "<text>"`` / ``--cancel``; the next run drafts from it."""
    from jobpilot.agent.questions import answer_question, cancel_question

    with product(writable=True) as p:
        try:
            if cancel:
                q = cancel_question(question_id, conn=p.conn, now=now())
            else:
                q = answer_question(question_id, text or "", conn=p.conn, now=now())
        except JobPilotError as e:
            raise DashboardError(str(e), 409) from e
        return {"ok": True, "id": q.id, "status": q.status, "answer": q.answer}


def confirm(app_id: int) -> dict:
    from jobpilot.agent.pipeline import confirm_application

    with product(writable=True) as p:
        try:
            released = confirm_application(p.tracker, p.store, app_id, now=now())
        except JobPilotError as e:
            raise DashboardError(str(e), 409) from e
        return {"ok": True, "released": released}
