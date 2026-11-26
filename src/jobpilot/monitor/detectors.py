"""Known-pattern detectors over production traces (``jobpilot monitor scan``).

Each detector is a small deterministic function ``(ScanContext) -> list[Finding]``. Its
docstring's first line is its description (shown by ``jobpilot monitor detectors`` and
given to ``discover`` so that a cluster matching a detector is not reported as NEW).

Windows: per-item detectors look at ``ctx.since`` (``--since``, default 7 days).
Rate/drift detectors use fixed windows ending now (this week vs the weeks before), and
key their findings by ISO week, so a persistent problem is one finding per week.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from jobpilot.monitor.store import Finding, MonitorStore, now_s
from jobpilot.monitor.textdiff import LARGE_EDIT, SMALL_EDIT

WEEK = timedelta(days=7)
MAX_TASK_ATTEMPTS = 3  # agent/store.py: a task that fails 3 times is abandoned
LOW_CONFIDENCE = 0.6
MIN_RATE_N = 10  # below this many triaged emails a share says nothing
DRIFT_MIN_THIS, DRIFT_MIN_BASE = 20, 40
PSI_WARN, PSI_INFO = 0.25, 0.10
CONFLICT_WINDOW = timedelta(hours=48)
POSITIVE = {
    "interview_invite",
    "interview_scheduled",
    "interview_rescheduled",
    "assessment",
    "offer",
}
REVERSAL_QUICK = timedelta(hours=72)
OUTLIER_MIN_HISTORY = 8
OUTLIER_IQR_K = 3.0
COST_FLOOR_USD = 0.02
DURATION_FLOOR_S = 60.0
CALL_LATENCY_FLOOR_MS = 30_000
NEVER_SENT_DAYS = 5
DRAFT_LOOKBACK = timedelta(days=30)
PRODUCT_COMMANDS = ("run", "seed")


@dataclass
class ScanContext:
    conn: sqlite3.Connection
    store: MonitorStore
    now: datetime
    since: datetime
    self_addresses: tuple[str, ...] = ()
    threads: object | None = None  # drafts.CacheThreads | drafts.GmailThreads
    never_sent_days: int = NEVER_SENT_DAYS
    notes: list[str] = field(default_factory=list)
    _outcomes: list | None = None

    @property
    def since_s(self) -> str:
        return now_s(self.since)

    def week(self) -> str:
        return self.now.strftime("%G-W%V")

    def outcomes(self) -> list:
        """Draft outcomes, computed once per scan (see monitor/drafts.py)."""
        if self._outcomes is None:
            from jobpilot.monitor.drafts import CacheThreads, compute_outcomes

            threads = self.threads or CacheThreads(self.conn)
            self._outcomes = compute_outcomes(
                self.conn,
                self.store,
                threads,
                self_addresses=self.self_addresses,
                since=min(self.since, self.now - DRAFT_LOOKBACK),
                now=self.now,
            )
        return self._outcomes


def _who(r) -> str:
    return r["company"] or r["sender_class"] or "an unknown sender"


def _when(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _jl(value, default):
    try:
        return json.loads(value) if value else default
    except ValueError:
        return default


# -- triage -------------------------------------------------------------------------------


def triage_evidence(ctx: ScanContext) -> list[Finding]:
    """Triage quoted evidence that is not in the email (evidence check failed)."""
    out = []
    for r in ctx.conn.execute(
        """SELECT * FROM triage_results WHERE status = 'unverified_evidence'
           AND created_at >= ? ORDER BY id""",
        (ctx.since_s,),
    ):
        failures = _jl(r["evidence_failures"], [])
        out.append(
            Finding(
                "triage_evidence",
                "triage",
                "warn",
                f"triage_evidence:{r['id']}",
                f"Triage of a message from {_who(r)} ({r['label']}) quoted {len(failures)} "
                "passage(s) not found in the email",
                run_id=r["run_id"],
                message_id=r["message_id"],
                details={
                    "triage_id": r["id"],
                    "label": r["label"],
                    "failures": failures[:5],
                    "decision": r["decision"],
                },
            )
        )
    return out


def triage_refusals(ctx: ScanContext) -> list[Finding]:
    """Triage the model refused, or whose output was invalid."""
    out = []
    for r in ctx.conn.execute(
        """SELECT * FROM triage_results WHERE status IN ('refused', 'invalid')
           AND created_at >= ? ORDER BY id""",
        (ctx.since_s,),
    ):
        out.append(
            Finding(
                "triage_refusals",
                "triage",
                "warn",
                f"triage_refusals:{r['id']}",
                f"Triage {r['status']} for a message from {_who(r)}",
                run_id=r["run_id"],
                message_id=r["message_id"],
                details={
                    "triage_id": r["id"],
                    "status": r["status"],
                    "reason": r["decision_reason"] or r["skip_reason"],
                },
            )
        )
    return out


def _triaged(ctx: ScanContext, lo: datetime, hi: datetime) -> list[sqlite3.Row]:
    return ctx.conn.execute(
        """SELECT * FROM triage_results WHERE source = 'inbox'
           AND status IN ('verified', 'unverified_evidence') AND created_at >= ?
           AND created_at < ?""",
        (now_s(lo), now_s(hi)),
    ).fetchall()


def triage_low_confidence(ctx: ScanContext) -> list[Finding]:
    """Share of triage with confidence < 0.6 this week is high and well above last week."""
    this = _triaged(ctx, ctx.now - WEEK, ctx.now + timedelta(seconds=1))
    last = _triaged(ctx, ctx.now - 2 * WEEK, ctx.now - WEEK)
    low = [r for r in this if r["confidence"] is not None and r["confidence"] < LOW_CONFIDENCE]
    low_last = [r for r in last if r["confidence"] is not None and r["confidence"] < LOW_CONFIDENCE]
    if len(this) < MIN_RATE_N:
        return []
    share = len(low) / len(this)
    share_last = len(low_last) / len(last) if last else 0.0
    if share < 0.2 or share - share_last < 0.10:
        return []
    by_label = Counter(r["label"] for r in low)
    by_sender = Counter(r["sender_class"] for r in low)
    return [
        Finding(
            "triage_low_confidence",
            "triage",
            "warn",
            f"triage_low_confidence:{ctx.week()}",
            f"{len(low)}/{len(this)} triage results this week ({share:.0%}) had confidence < "
            f"{LOW_CONFIDENCE} (last week {share_last:.0%}); "
            f"mostly {by_label.most_common(1)[0][0]}",
            details={
                "share": round(share, 3),
                "share_last_week": round(share_last, 3),
                "n": len(this),
                "n_last_week": len(last),
                "by_label": dict(by_label),
                "by_sender_class": dict(by_sender),
                "examples": [r["message_id"] for r in low[:5]],
            },
        )
    ]


def psi(current: Counter, baseline: Counter, eps: float = 1e-3) -> tuple[float, dict]:
    """Population stability index over the union of categories, with smoothing; also
    each category's contribution (positive = grew)."""
    cats = sorted(set(current) | set(baseline))
    n_c, n_b = sum(current.values()) or 1, sum(baseline.values()) or 1
    total, parts = 0.0, {}
    for c in cats:
        p = max(current[c] / n_c, eps)
        q = max(baseline[c] / n_b, eps)
        term = (p - q) * math.log(p / q)
        total += term
        parts[c] = round(math.copysign(term, p - q), 4)
    return round(total, 4), parts


def triage_label_drift(ctx: ScanContext) -> list[Finding]:
    """Label distribution this week differs from the trailing 4 weeks (PSI)."""
    this = Counter(
        r["label"] for r in _triaged(ctx, ctx.now - WEEK, ctx.now + timedelta(seconds=1))
    )
    base = Counter(r["label"] for r in _triaged(ctx, ctx.now - 5 * WEEK, ctx.now - WEEK))
    if sum(this.values()) < DRIFT_MIN_THIS or sum(base.values()) < DRIFT_MIN_BASE:
        return []
    value, parts = psi(this, base)
    if value < PSI_INFO:
        return []
    movers = sorted(parts.items(), key=lambda kv: -abs(kv[1]))[:3]
    n_t, n_b = sum(this.values()), sum(base.values())
    desc = ", ".join(f"{c} {base[c] / n_b:.0%}->{this[c] / n_t:.0%}" for c, _ in movers)
    return [
        Finding(
            "triage_label_drift",
            "triage",
            "warn" if value >= PSI_WARN else "info",
            f"triage_label_drift:{ctx.week()}",
            f"Triage label mix shifted this week (PSI {value:.2f}): {desc}",
            details={
                "psi": value,
                "contributions": parts,
                "this_week": dict(this),
                "trailing_4_weeks": dict(base),
            },
        )
    ]


def triage_conflicting_labels(ctx: ScanContext) -> list[Finding]:
    """A company's emails got contradictory labels within 48h (rejection vs interview/offer)."""
    from jobpilot.tracker.companies import company_core

    rows = ctx.conn.execute(
        """SELECT * FROM triage_results WHERE company IS NOT NULL
           AND status IN ('verified', 'unverified_evidence') AND created_at >= ?""",
        (now_s(ctx.since - CONFLICT_WINDOW),),
    ).fetchall()
    by_company = defaultdict(list)
    for r in rows:
        if r["label"] == "rejection" or r["label"] in POSITIVE:
            at = _when(r["message_date"]) or _when(r["created_at"])
            by_company[company_core(r["company"])].append((at, r))
    out = []
    for company, items in by_company.items():
        items.sort(key=lambda x: (x[0], x[1]["id"]))
        for i, (at_a, a) in enumerate(items):
            for at_b, b in items[i + 1 :]:
                if at_b - at_a > CONFLICT_WINDOW:
                    break
                if ({a["label"], b["label"]} & {"rejection"}) and (
                    {a["label"], b["label"]} & POSITIVE
                ):
                    roles = {" ".join((x["role"] or "").lower().split()) for x in (a, b)}
                    if len(roles - {""}) > 1:  # two different roles at one company
                        continue
                    if b["created_at"] < ctx.since_s:
                        continue
                    auto = "applied" in (a["decision"], b["decision"])
                    out.append(
                        Finding(
                            "triage_conflicting_labels",
                            "triage",
                            "alert" if auto else "warn",
                            f"triage_conflict:{a['id']}:{b['id']}",
                            f"{a['company']}: '{a['label']}' then '{b['label']}' within "
                            f"{(at_b - at_a).total_seconds() / 3600:.0f}h"
                            + (" (one was auto-applied)" if auto else ""),
                            run_id=b["run_id"],
                            message_id=b["message_id"],
                            details={
                                "company": company,
                                "first": {
                                    "triage_id": a["id"],
                                    "message_id": a["message_id"],
                                    "label": a["label"],
                                    "decision": a["decision"],
                                },
                                "second": {
                                    "triage_id": b["id"],
                                    "message_id": b["message_id"],
                                    "label": b["label"],
                                    "decision": b["decision"],
                                },
                            },
                        )
                    )
    return out


# -- rules --------------------------------------------------------------------------------


def suggestion_backlog(ctx: ScanContext) -> list[Finding]:
    """Pending suggestions are piling up (more than a week ago, or the oldest is stale)."""
    conn = ctx.conn
    pending = conn.execute(
        "SELECT created_at FROM suggestions WHERE status = 'pending' ORDER BY created_at"
    ).fetchall()
    week_ago = now_s(ctx.now - WEEK)
    then = conn.execute(
        """SELECT count(*) FROM suggestions WHERE created_at < ?
           AND (status = 'pending' OR decided_at >= ?)""",
        (week_ago, week_ago),
    ).fetchone()[0]
    ctx.store.record_metric("suggestions_pending", len(pending), ctx.now)
    if not pending:
        return []
    oldest_days = (ctx.now - datetime.fromisoformat(pending[0][0])).total_seconds() / 86400
    growing = len(pending) >= 5 and len(pending) > then
    if not growing and oldest_days < 14:
        return []
    sev = "warn" if growing and len(pending) >= 10 else "info"
    return [
        Finding(
            "suggestion_backlog",
            "rules",
            sev,
            f"suggestion_backlog:{ctx.week()}",
            f"{len(pending)} suggestions pending (a week ago: {then}); oldest is "
            f"{oldest_days:.0f} days old",
            details={
                "pending": len(pending),
                "pending_week_ago": then,
                "oldest_days": round(oldest_days, 1),
            },
        )
    ]


def suggestion_rejected(ctx: ScanContext) -> list[Finding]:
    """Suggestions the user rejected: each is a likely triage or rules error."""
    out = []
    for s in ctx.conn.execute(
        """SELECT s.*, t.label AS t_label, t.company AS t_company, t.confidence AS t_conf
           FROM suggestions s LEFT JOIN triage_results t ON t.id = s.triage_id
           WHERE s.status = 'rejected' AND s.decided_at >= ? ORDER BY s.id""",
        (ctx.since_s,),
    ):
        proposed = _jl(s["proposed"], {})
        out.append(
            Finding(
                "suggestion_rejected",
                "rules",
                "warn",
                f"suggestion_rejected:{s['id']}",
                f"You rejected suggestion #{s['id']} "
                f"({s['kind']}, {proposed.get('label') or s['t_label']}"
                f" from {s['t_company'] or proposed.get('company') or 'unknown'}): {s['reason']}",
                run_id=s["run_id"],
                message_id=s["message_id"],
                details={
                    "suggestion_id": s["id"],
                    "kind": s["kind"],
                    "triage_id": s["triage_id"],
                    "label": proposed.get("label") or s["t_label"],
                    "confidence": s["t_conf"],
                    "reason": s["reason"],
                },
            )
        )
    return out


def auto_apply_reversed(ctx: ScanContext) -> list[Finding]:
    """An auto-applied status change the user later undid (reopen, or a manual change)."""
    conn = ctx.conn
    out = []
    autos = conn.execute(
        """SELECT e.*, t.label, t.company, t.run_id AS t_run FROM application_events e
           JOIN triage_results t ON t.id = e.triage_id
           WHERE t.decision = 'applied' AND e.event_type LIKE 'status:%'
           AND e.occurred_at >= ? ORDER BY e.id""",
        (now_s(ctx.since - timedelta(days=14)),),
    ).fetchall()
    for a in autos:
        auto_at = datetime.fromisoformat(a["occurred_at"])
        later = conn.execute(
            """SELECT e.*, t.decision AS t_decision FROM application_events e
               LEFT JOIN triage_results t ON t.id = e.triage_id
               WHERE e.application_id = ? AND e.id > ? ORDER BY e.id""",
            (a["application_id"], a["id"]),
        ).fetchall()
        for e in later:
            manual_status = (
                e["event_type"].startswith("status:")
                and e["event_type"] != "status:ghosted"
                and e["triage_id"] is None
            )
            if e["event_type"] != "reopened" and not manual_status:
                continue
            at = datetime.fromisoformat(e["occurred_at"])
            quick = at - auto_at <= REVERSAL_QUICK
            what = (
                "reopened"
                if e["event_type"] == "reopened"
                else f"changed by hand to {e['event_type'][7:]}"
            )
            out.append(
                Finding(
                    "auto_apply_reversed",
                    "rules",
                    "alert" if (e["event_type"] == "reopened" and quick) else "warn",
                    f"auto_apply_reversed:{a['id']}:{e['id']}",
                    f"{a['company'] or 'Application'}: auto-applied {a['event_type'][7:]} "
                    f"({a['label']}) was {what} {(at - auto_at).total_seconds() / 3600:.0f}h later",
                    run_id=a["t_run"],
                    message_id=a["message_id"],
                    details={
                        "application_id": a["application_id"],
                        "auto_event_id": a["id"],
                        "auto_status": a["event_type"][7:],
                        "triage_id": a["triage_id"],
                        "reversal_event": e["event_type"],
                        "reversal_summary": e["summary"],
                    },
                )
            )
            break
    return out


# -- agent --------------------------------------------------------------------------------


def draft_check_rejections(ctx: ScanContext) -> list[Finding]:
    """The deterministic draft checks rejected the agent's create_draft (per task)."""
    rows = ctx.conn.execute(
        """SELECT task_key, run_id, payload FROM agent_steps WHERE kind = 'tool_result'
           AND tool_name = 'create_draft' AND is_error = 1 AND created_at >= ? ORDER BY id""",
        (ctx.since_s,),
    ).fetchall()
    by_task: dict[str, list] = defaultdict(list)
    for r in rows:
        text = _jl(r["payload"], "")
        if isinstance(text, str) and text.startswith("draft rejected"):
            by_task[r["task_key"]].append((r["run_id"], text))
    out = []
    for key, items in by_task.items():
        task = ctx.conn.execute("SELECT * FROM agent_tasks WHERE task_key = ?", (key,)).fetchone()
        reasons = [
            line[2:].strip() for _, t in items for line in t.splitlines() if line.startswith("- ")
        ]
        no_draft = task is None or not task["draft_id"]
        out.append(
            Finding(
                "draft_check_rejections",
                "agent",
                "warn" if len(items) >= 2 or no_draft else "info",
                f"draft_check_rejections:{key}",
                f"Draft checks rejected {len(items)} draft(s) for task {key}"
                + (" and no draft was created" if no_draft else "")
                + f": {reasons[0] if reasons else ''}",
                run_id=items[-1][0],
                task_id=key,
                message_id=task["message_id"] if task else None,
                details={
                    "rejections": len(items),
                    "reasons": reasons[:8],
                    "state": task["state"] if task else None,
                },
            )
        )
    return out


def agent_step_cap(ctx: ScanContext) -> list[Finding]:
    """Agent tasks that hit the step cap (or ran out of output tokens)."""
    return [
        Finding(
            "agent_step_cap",
            "agent",
            "warn",
            f"agent_step_cap:{t['task_key']}",
            f"Agent task {t['task_key']} stopped: {t['state']} ({t['outcome'] or ''})",
            run_id=t["run_id"],
            task_id=t["task_key"],
            message_id=t["message_id"],
            details={"state": t["state"], "attempts": t["attempts"], "kind": t["kind"]},
        )
        for t in ctx.conn.execute(
            """SELECT * FROM agent_tasks WHERE state IN ('step_limit', 'max_tokens')
               AND updated_at >= ? ORDER BY id""",
            (ctx.since_s,),
        )
    ]


def agent_abandoned(ctx: ScanContext) -> list[Finding]:
    """Agent tasks abandoned after 3 failures, or ended without a draft (refused/no_finish)."""
    out = []
    for t in ctx.conn.execute(
        """SELECT * FROM agent_tasks WHERE updated_at >= ? AND (
               (state = 'failed' AND attempts >= ?) OR state IN ('refused', 'no_finish'))
           ORDER BY id""",
        (ctx.since_s, MAX_TASK_ATTEMPTS),
    ):
        abandoned = t["state"] == "failed"
        out.append(
            Finding(
                "agent_abandoned",
                "agent",
                "alert" if abandoned else "warn",
                f"agent_abandoned:{t['task_key']}",
                f"Agent task {t['task_key']} "
                + (f"abandoned after {t['attempts']} attempts" if abandoned else t["state"])
                + f": {(t['outcome'] or '')[:160]}",
                run_id=t["run_id"],
                task_id=t["task_key"],
                message_id=t["message_id"],
                details={"state": t["state"], "attempts": t["attempts"], "kind": t["kind"]},
            )
        )
    return out


def draft_unsent(ctx: ScanContext) -> list[Finding]:
    """Drafts still not sent after N days, or deleted without sending (needs --gmail)."""
    out = []
    unknown = 0
    for o in ctx.outcomes():
        age = (ctx.now - o.created_at).days
        if o.outcome == "unknown":
            unknown += o.created_at <= ctx.now - timedelta(days=ctx.never_sent_days)
            continue
        if o.outcome == "deleted" or (o.outcome == "pending" and age >= ctx.never_sent_days):
            out.append(
                Finding(
                    "draft_unsent",
                    "agent",
                    "warn" if o.outcome == "deleted" else "info",
                    f"draft_unsent:{o.draft_row_id}",
                    (
                        f"Draft {o.gmail_draft_id} was deleted without sending"
                        if o.outcome == "deleted"
                        else f"Draft {o.gmail_draft_id} still not sent after {age} days"
                    ),
                    task_id=o.task_key,
                    details={
                        "draft_row_id": o.draft_row_id,
                        "outcome": o.outcome,
                        "age_days": age,
                        "application_id": o.application_id,
                        "thread_id": o.thread_id,
                    },
                )
            )
    if unknown:
        ctx.notes.append(
            f"{unknown} draft(s) older than {ctx.never_sent_days} days have no "
            "known outcome in the local cache; rerun with --gmail to check them"
        )
    return out


def draft_edited(ctx: ScanContext) -> list[Finding]:
    """Drafts the user edited substantially before sending (normalized word edit distance)."""
    out = []
    for o in ctx.outcomes():
        if o.outcome != "sent" or o.edit_distance is None or o.edit_distance <= SMALL_EDIT:
            continue
        large = o.edit_distance >= LARGE_EDIT
        out.append(
            Finding(
                "draft_edited",
                "agent",
                "warn" if large else "info",
                f"draft_edited:{o.draft_row_id}",
                f"You {'rewrote' if large else 'edited'} draft {o.gmail_draft_id} before sending "
                f"(edit distance {o.edit_distance:.2f})",
                task_id=o.task_key,
                message_id=o.sent_message_id,
                details={
                    "draft_row_id": o.draft_row_id,
                    "edit_distance": o.edit_distance,
                    "application_id": o.application_id,
                    "thread_id": o.thread_id,
                },
            )
        )
    return out


# -- system -------------------------------------------------------------------------------


def iqr_outlier(value: float, history: list[float], *, floor: float) -> tuple[bool, float]:
    """(is outlier, fence): above Q3 + 3*IQR of the history, above twice the median, and
    above an absolute floor (so tiny numbers never page). Needs 8+ history points."""
    if len(history) < OUTLIER_MIN_HISTORY:
        return False, math.inf
    q1, med, q3 = np.percentile(history, [25, 50, 75])
    fence = float(q3 + OUTLIER_IQR_K * (q3 - q1))
    return bool(value > fence and value > 2 * med and value > floor), round(fence, 6)


def _product_runs(ctx: ScanContext) -> list[sqlite3.Row]:
    marks = ", ".join("?" * len(PRODUCT_COMMANDS))
    return ctx.conn.execute(
        f"""SELECT r.*, (SELECT ifnull(sum(cost_usd), 0) FROM llm_calls c
                         WHERE c.run_id = r.run_id) AS cost
            FROM runs r WHERE r.command IN ({marks}) AND r.dry_run = 0
            AND r.finished_at IS NOT NULL ORDER BY r.started_at""",
        PRODUCT_COMMANDS,
    ).fetchall()


def cost_outlier(ctx: ScanContext) -> list[Finding]:
    """A run's LLM cost is an outlier against earlier runs (IQR fence)."""
    runs = _product_runs(ctx)
    out = []
    for i, r in enumerate(runs):
        if r["started_at"] < ctx.since_s:
            continue
        hist = [float(x["cost"]) for x in runs[max(0, i - 30) : i] if x["command"] == r["command"]]
        bad, fence = iqr_outlier(float(r["cost"]), hist, floor=COST_FLOOR_USD)
        if bad:
            out.append(
                Finding(
                    "cost_outlier",
                    "system",
                    "warn",
                    f"cost_outlier:{r['run_id']}",
                    f"Run {r['run_id']} cost ${r['cost']:.4f} (median ${np.median(hist):.4f}, "
                    f"fence ${fence:.4f})",
                    run_id=r["run_id"],
                    details={
                        "cost": r["cost"],
                        "median": float(np.median(hist)),
                        "fence": fence,
                        "history": len(hist),
                    },
                )
            )
    return out


def latency_outlier(ctx: ScanContext) -> list[Finding]:
    """A run's duration, or LLM call latencies in it, are outliers against history."""
    runs = _product_runs(ctx)
    out = []
    dur = {
        r["run_id"]: (
            datetime.fromisoformat(r["finished_at"]) - datetime.fromisoformat(r["started_at"])
        ).total_seconds()
        for r in runs
    }
    for i, r in enumerate(runs):
        if r["started_at"] < ctx.since_s:
            continue
        hist = [dur[x["run_id"]] for x in runs[max(0, i - 30) : i]]
        bad, fence = iqr_outlier(dur[r["run_id"]], hist, floor=DURATION_FLOOR_S)
        if bad:
            out.append(
                Finding(
                    "latency_outlier",
                    "system",
                    "warn",
                    f"latency_outlier:run:{r['run_id']}",
                    f"Run {r['run_id']} took {dur[r['run_id']]:.0f}s "
                    f"(median {np.median(hist):.0f}s)",
                    run_id=r["run_id"],
                    details={"seconds": dur[r["run_id"]], "fence": fence},
                )
            )
    calls = ctx.conn.execute(
        """SELECT id, run_id, role, latency_ms, created_at FROM llm_calls
           WHERE error IS NULL ORDER BY id"""
    ).fetchall()
    hist_by_role: dict[str, list[float]] = defaultdict(list)
    slow: dict[str, list] = defaultdict(list)
    for c in calls:
        h = hist_by_role[c["role"]]
        if c["created_at"] >= ctx.since_s and c["run_id"]:
            bad, fence = iqr_outlier(float(c["latency_ms"]), h[-200:], floor=CALL_LATENCY_FLOOR_MS)
            if bad:
                slow[c["run_id"]].append((c["id"], c["role"], c["latency_ms"], fence))
        h.append(float(c["latency_ms"]))
    for run_id, items in slow.items():
        out.append(
            Finding(
                "latency_outlier",
                "system",
                "info",
                f"latency_outlier:calls:{run_id}",
                f"{len(items)} slow LLM call(s) in run {run_id} (slowest "
                f"{max(i[2] for i in items) / 1000:.0f}s, {items[0][1]})",
                run_id=run_id,
                details={
                    "calls": [
                        {"id": i[0], "role": i[1], "ms": i[2], "fence_ms": i[3]} for i in items[:10]
                    ]
                },
            )
        )
    return out


_GMAIL_403_MARKERS = (
    "PermissionDeniedError",
    " 403",
    "403 ",
    "rateLimitExceeded",
    "userRateLimitExceeded",
    "insufficientPermissions",
)


def gmail_403_rate(ctx: ScanContext) -> list[Finding]:
    """Runs this week whose Gmail calls failed with 403 (permission or quota)."""
    runs = [r for r in _product_runs(ctx) if r["started_at"] >= now_s(ctx.now - WEEK)]
    hits, units = [], 0
    for r in runs:
        stats = _jl(r["stats"], {})
        units += sum((stats.get("gmail_units") or {}).values()) if isinstance(stats, dict) else 0
        errors = stats.get("errors", []) if isinstance(stats, dict) else []
        n = sum(1 for e in errors if any(m in str(e) for m in _GMAIL_403_MARKERS))
        if n:
            hits.append((r["run_id"], n))
    dead403 = ctx.conn.execute(
        "SELECT count(*) FROM pending_messages WHERE last_error LIKE '%PermissionDenied%' "
        "OR last_error LIKE '%403%'"
    ).fetchone()[0]
    if not hits and not dead403:
        return []
    rate = len(hits) / len(runs) if runs else 0.0
    sev = "alert" if (rate >= 0.5 and len(hits) >= 2) else "warn"
    return [
        Finding(
            "gmail_403_rate",
            "system",
            sev,
            f"gmail_403_rate:{ctx.week()}",
            f"Gmail 403s in {len(hits)}/{len(runs)} runs this week ({rate:.0%})"
            + (f"; {dead403} queued message(s) last failed with a 403" if dead403 else ""),
            run_id=hits[-1][0] if hits else None,
            details={
                "runs": len(runs),
                "runs_with_403": len(hits),
                "errors": sum(n for _, n in hits),
                "gmail_units": units,
                "queue_403": dead403,
                "examples": hits[:5],
            },
        )
    ]


def llm_error_rate(ctx: ScanContext) -> list[Finding]:
    """Share of live LLM attempts that errored this week (vs the 4 weeks before)."""

    def rate(lo, hi):
        row = ctx.conn.execute(
            """SELECT count(*), sum(c.error IS NOT NULL) FROM llm_calls c
               LEFT JOIN runs r ON r.run_id = c.run_id
               WHERE c.mode IN ('live', 'record') AND c.created_at >= ? AND c.created_at < ?
               AND (r.command IS NULL OR r.command IN ('run', 'seed'))""",
            (now_s(lo), now_s(hi)),
        ).fetchone()
        return int(row[0] or 0), int(row[1] or 0)

    n, errs = rate(ctx.now - WEEK, ctx.now + timedelta(seconds=1))
    n_b, errs_b = rate(ctx.now - 5 * WEEK, ctx.now - WEEK)
    if n == 0 or errs < 3:
        return []
    r = errs / n
    if r < 0.05:
        return []
    return [
        Finding(
            "llm_error_rate",
            "system",
            "alert" if r >= 0.2 else "warn",
            f"llm_error_rate:{ctx.week()}",
            f"{errs}/{n} LLM attempts errored this week ({r:.0%}; before: "
            f"{(errs_b / n_b if n_b else 0):.0%})",
            details={
                "attempts": n,
                "errors": errs,
                "rate": round(r, 4),
                "baseline_attempts": n_b,
                "baseline_errors": errs_b,
            },
        )
    ]


def dead_letters(ctx: ScanContext) -> list[Finding]:
    """The dead-letter queue grew since the last scan before --since (or is non-empty)."""
    dead = ctx.conn.execute(
        "SELECT count(*) FROM pending_messages WHERE state = 'dead'"
    ).fetchone()[0]
    before = ctx.store.metric_at_or_before("dead_letters", ctx.since)
    ctx.store.record_metric("dead_letters", dead, ctx.now)
    if dead == 0 or (before is not None and dead <= before):
        return []
    grew = before is not None
    return [
        Finding(
            "dead_letters",
            "system",
            "warn" if (grew or dead >= 5) else "info",
            f"dead_letters:{ctx.week()}",
            (f"Dead letters grew from {before:.0f} to {dead}" if grew else f"{dead} dead letter(s)")
            + " (jobpilot tracker pending --dead)",
            details={"dead": dead, "before": before},
        )
    ]


Detector = Callable[[ScanContext], list[Finding]]
DETECTORS: dict[str, tuple[str, Detector]] = {
    "triage_evidence": ("triage", triage_evidence),
    "triage_refusals": ("triage", triage_refusals),
    "triage_low_confidence": ("triage", triage_low_confidence),
    "triage_label_drift": ("triage", triage_label_drift),
    "triage_conflicting_labels": ("triage", triage_conflicting_labels),
    "suggestion_backlog": ("rules", suggestion_backlog),
    "suggestion_rejected": ("rules", suggestion_rejected),
    "auto_apply_reversed": ("rules", auto_apply_reversed),
    "draft_check_rejections": ("agent", draft_check_rejections),
    "agent_step_cap": ("agent", agent_step_cap),
    "agent_abandoned": ("agent", agent_abandoned),
    "draft_unsent": ("agent", draft_unsent),
    "draft_edited": ("agent", draft_edited),
    "cost_outlier": ("system", cost_outlier),
    "latency_outlier": ("system", latency_outlier),
    "gmail_403_rate": ("system", gmail_403_rate),
    "llm_error_rate": ("system", llm_error_rate),
    "dead_letters": ("system", dead_letters),
}


def describe(name: str) -> str:
    return (DETECTORS[name][1].__doc__ or "").strip().splitlines()[0]


@dataclass
class ScanResult:
    scan_id: str
    findings: list[tuple[int, bool, Finding]]  # (id, is_new, finding)
    errors: list[str]
    notes: list[str]

    @property
    def new(self) -> list[Finding]:
        return [f for _, is_new, f in self.findings if is_new]


def scan(
    conn,
    *,
    now: datetime,
    since: datetime,
    self_addresses=(),
    threads=None,
    only: list[str] | None = None,
    never_sent_days: int = NEVER_SENT_DAYS,
) -> ScanResult:
    """Run every detector; one failing detector is reported, never fatal."""
    from jobpilot.agent.store import Store, new_run_id
    from jobpilot.tracker import db

    Store(conn)  # migrates the product schema (traces tables) if needed
    store = MonitorStore(conn)
    ctx = ScanContext(
        conn, store, now, since, tuple(self_addresses), threads, never_sent_days=never_sent_days
    )
    scan_id = f"scan-{new_run_id(now)}"
    found, errors = [], []
    if not only or {"draft_unsent", "draft_edited"} & set(only):
        try:  # outside any transaction: --gmail reads threads here
            ctx.outcomes()
        except Exception as e:  # noqa: BLE001
            errors.append(f"draft outcomes: {type(e).__name__}: {e}")
            ctx._outcomes = []
    for name, (_, fn) in DETECTORS.items():
        if only and name not in only:
            continue
        try:
            with db.transaction(conn):
                for f in fn(ctx):
                    fid, is_new = store.upsert_finding(f, scan_id=scan_id, at=now)
                    found.append((fid, is_new, f))
        except Exception as e:  # noqa: BLE001 - a broken detector must not hide the others
            errors.append(f"{name}: {type(e).__name__}: {e}")
    return ScanResult(scan_id, found, errors, ctx.notes)
