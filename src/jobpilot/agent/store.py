"""Persistence for Phase 2: runs, LLM traces, triage results, suggestions, agent tasks.

Lives in the tracker DB (same connection as :class:`~jobpilot.tracker.repo.Tracker`).
Every write that can be repeated by an at-least-once retry is keyed so that repeating
it is a no-op (UNIQUE constraints + ``ON CONFLICT DO NOTHING``).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta

from jobpilot.tracker import db


def now_s(at: datetime | None = None) -> str:
    return (at or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")


def new_run_id(at: datetime | None = None) -> str:
    return f"{(at or datetime.now(UTC)).astimezone(UTC):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"


@dataclass(frozen=True)
class TriageRecord:
    id: int
    message_id: str
    source: str
    thread_id: str | None
    run_id: str | None
    status: str
    skip_reason: str | None
    sender_class: str | None
    sender_auth: str | None
    label: str | None
    company: str | None
    role: str | None
    confidence: float | None
    evidence: list[str]
    evidence_failures: list[str]
    action_needed: str | None
    deadline: str | None
    interview_at: str | None
    contact_name: str | None
    contact_email: str | None
    summary: str | None
    llm_call_id: int | None
    decision: str | None
    decision_reason: str | None
    application_id: int | None
    action_state: str
    message_date: str | None
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> TriageRecord:
        d = dict(row)
        for k in ("evidence", "evidence_failures"):
            d[k] = json.loads(d[k]) if d[k] else []
        return cls(**{f.name: d[f.name] for f in fields(cls)})


TRIAGE_COLUMNS = (
    "thread_id", "run_id", "status", "skip_reason", "sender_class", "sender_auth", "label",
    "company", "role", "confidence", "evidence", "evidence_failures", "action_needed",
    "deadline", "interview_at", "contact_name", "contact_email", "summary", "llm_call_id",
    "message_date",
)  # fmt: skip


@dataclass(frozen=True)
class Suggestion:
    id: int
    application_id: int | None
    triage_id: int | None
    message_id: str | None
    kind: str
    proposed: dict
    reason: str
    status: str
    run_id: str | None
    created_at: str
    decided_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Suggestion:
        d = dict(row)
        d["proposed"] = json.loads(d["proposed"])
        return cls(**{f.name: d[f.name] for f in fields(cls)})


@dataclass(frozen=True)
class AgentTask:
    id: int
    task_key: str
    kind: str
    triage_id: int | None
    application_id: int | None
    thread_id: str | None
    message_id: str | None
    state: str
    attempts: int
    outcome: str | None
    draft_id: str | None
    run_id: str | None
    claimed_at: str | None
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> AgentTask:
        return cls(**{f.name: row[f.name] for f in fields(cls)})


def create_key(company: str | None, role: str | None) -> tuple[str, str] | None:
    """Dedupe key for create suggestions: core company name + normalized role."""
    from jobpilot.tracker.companies import company_core

    if not company:
        return None
    return company_core(company), " ".join((role or "").lower().split())


@dataclass(frozen=True)
class UserQuestion:
    id: int
    task_id: int | None
    application_id: int | None
    thread_id: str | None
    question: str
    options: list[str] | None
    why: str | None
    status: str  # open | answered | cancelled
    answer: str | None
    transcript: dict | None  # {"messages": [...], "pending_results": [...], "tool_use_id", "step"}
    run_id: str | None
    created_at: str
    answered_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> UserQuestion:
        d = dict(row)
        d["options"] = json.loads(d["options"]) if d["options"] else None
        d["transcript"] = json.loads(d["transcript"]) if d["transcript"] else None
        return cls(**{f.name: d[f.name] for f in fields(cls)})


TASK_LEASE = timedelta(minutes=10)
MAX_TASK_ATTEMPTS = 3


class Store:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        db.migrate(conn)

    # -- runs ----------------------------------------------------------------------------

    def start_run(self, run_id: str, command: str, *, dry_run: bool, at=None) -> None:
        self.conn.execute(
            "INSERT INTO runs (run_id, command, dry_run, started_at) VALUES (?, ?, ?, ?)",
            (run_id, command, int(dry_run), now_s(at)),
        )

    def finish_run(self, run_id: str, status: str, stats: dict, at=None) -> None:
        self.conn.execute(
            "UPDATE runs SET finished_at = ?, status = ?, stats = ? WHERE run_id = ?",
            (now_s(at), status, json.dumps(stats, sort_keys=True, default=str), run_id),
        )

    def get_run(self, run_id: str) -> sqlite3.Row | None:
        """Exact id, or a unique prefix of one."""
        rows = self.conn.execute(
            "SELECT * FROM runs WHERE run_id = ? OR run_id LIKE ? ESCAPE '\\' ORDER BY started_at",
            (run_id, run_id.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"),
        ).fetchall()
        exact = [r for r in rows if r["run_id"] == run_id]
        if exact:
            return exact[0]
        return rows[0] if len(rows) == 1 else None

    def latest_run(self) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT 1").fetchone()

    def run_cost(self, run_id: str) -> float:
        row = self.conn.execute(
            "SELECT ifnull(sum(cost_usd), 0) FROM llm_calls WHERE run_id = ?", (run_id,)
        ).fetchone()
        return float(row[0])

    # -- llm traces ----------------------------------------------------------------------

    def record_llm_call(self, **f) -> int:
        cols = ", ".join(f)
        cur = self.conn.execute(
            f"INSERT INTO llm_calls ({cols}) VALUES ({', '.join('?' * len(f))})",
            tuple(f.values()),
        )
        return cur.lastrowid

    def llm_calls(self, run_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM llm_calls WHERE run_id = ? ORDER BY id", (run_id,)
        ).fetchall()

    # -- triage --------------------------------------------------------------------------

    def get_triage(self, message_id: str, source: str = "inbox") -> TriageRecord | None:
        row = self.conn.execute(
            "SELECT * FROM triage_results WHERE message_id = ? AND source = ?",
            (message_id, source),
        ).fetchone()
        return TriageRecord.from_row(row) if row else None

    def triage_by_id(self, triage_id: int) -> TriageRecord:
        row = self.conn.execute(
            "SELECT * FROM triage_results WHERE id = ?", (triage_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"no triage {triage_id}")
        return TriageRecord.from_row(row)

    def save_triage(self, message_id: str, source: str, values: dict, at=None) -> TriageRecord:
        """Insert once; a repeat (at-least-once retry) returns the stored row unchanged."""
        unknown = set(values) - set(TRIAGE_COLUMNS)
        if unknown:
            raise TypeError(f"unknown triage fields: {sorted(unknown)}")
        v = dict(values)
        for k in ("evidence", "evidence_failures"):
            if k in v:
                v[k] = json.dumps(v[k] or [])
        cols = ["message_id", "source", *v, "created_at"]
        self.conn.execute(
            f"""INSERT INTO triage_results ({", ".join(cols)})
                VALUES ({", ".join("?" * len(cols))})
                ON CONFLICT (message_id, source) DO NOTHING""",
            (message_id, source, *v.values(), now_s(at)),
        )
        rec = self.get_triage(message_id, source)
        assert rec is not None
        return rec

    def set_decision(
        self,
        triage_id: int,
        decision: str,
        reason: str,
        *,
        application_id: int | None,
        action_state: str,
    ) -> None:
        self.conn.execute(
            """UPDATE triage_results SET decision = ?, decision_reason = ?,
               application_id = ifnull(?, application_id), action_state = ? WHERE id = ?""",
            (decision, reason, application_id, action_state, triage_id),
        )

    def set_action_state(self, triage_id: int, state: str, application_id=None) -> None:
        self.conn.execute(
            """UPDATE triage_results SET action_state = ?,
               application_id = ifnull(?, application_id) WHERE id = ?""",
            (state, application_id, triage_id),
        )

    def triage_for_run(self, run_id: str) -> list[TriageRecord]:
        rows = self.conn.execute(
            "SELECT * FROM triage_results WHERE run_id = ? ORDER BY id", (run_id,)
        ).fetchall()
        return [TriageRecord.from_row(r) for r in rows]

    def pending_actions(self) -> list[TriageRecord]:
        """Triage items whose reply is still to be drafted (not those whose task is
        parked on a question for the user)."""
        rows = self.conn.execute(
            """SELECT * FROM triage_results t WHERE action_state = 'pending'
               AND application_id IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM agent_tasks k WHERE k.triage_id = t.id
                               AND k.state = 'waiting_user')
               ORDER BY id"""
        ).fetchall()
        return [TriageRecord.from_row(r) for r in rows]

    def upcoming(self, now: datetime) -> list[TriageRecord]:
        """Verified triage with a future interview time or deadline."""
        rows = self.conn.execute(
            """SELECT * FROM triage_results WHERE status = 'verified'
               AND (interview_at > ? OR deadline > ?) ORDER BY ifnull(interview_at, deadline)""",
            (now_s(now), now_s(now)),
        ).fetchall()
        return [TriageRecord.from_row(r) for r in rows]

    def recently_past(self, now: datetime, days: int = 7) -> list[TriageRecord]:
        """Verified interview times / deadlines that passed in the last ``days``."""
        lo, hi = now_s(now - timedelta(days=days)), now_s(now)
        rows = self.conn.execute(
            """SELECT * FROM triage_results WHERE status = 'verified' AND (
                   (interview_at >= ? AND interview_at < ?) OR (deadline >= ? AND deadline < ?))
               ORDER BY ifnull(interview_at, deadline)""",
            (lo, hi, lo, hi),
        ).fetchall()
        return [TriageRecord.from_row(r) for r in rows]

    def bounces(self, run_id: str | None, since: datetime) -> list[TriageRecord]:
        rows = self.conn.execute(
            """SELECT * FROM triage_results WHERE label = 'delivery_failure'
               AND (run_id = ? OR created_at >= ?) ORDER BY id""",
            (run_id, now_s(since)),
        ).fetchall()
        return [TriageRecord.from_row(r) for r in rows]

    def triage_needing_eyes(self, run_id: str | None, since: datetime) -> list[TriageRecord]:
        """Refused/invalid triage and abandoned actions, from this run or recently."""
        rows = self.conn.execute(
            """SELECT * FROM triage_results t
               WHERE (t.status IN ('refused', 'invalid') AND (t.run_id = ? OR t.created_at >= ?))
                  OR (t.action_state = 'failed' AND EXISTS (
                      SELECT 1 FROM agent_tasks k WHERE k.triage_id = t.id
                        AND (k.run_id = ? OR k.updated_at >= ?)))
               ORDER BY t.id""",
            (run_id, now_s(since), run_id, now_s(since)),
        ).fetchall()
        return [TriageRecord.from_row(r) for r in rows]

    # -- suggestions ---------------------------------------------------------------------

    def add_suggestion(
        self,
        *,
        triage_id: int | None,
        message_id: str | None,
        application_id: int | None,
        kind: str,
        proposed: dict,
        reason: str,
        run_id: str | None,
        at=None,
        thread_id: str | None = None,
        occurred_at: datetime | None = None,
    ) -> int | None:
        """Insert a suggestion. A 'create' for a company/role that already has a pending
        create suggestion is merged into it (the extra email is attached as an event
        when that suggestion is accepted) instead of suggesting the same thing twice."""
        if kind == "create" and (dup := self.pending_create_for(proposed, triage_id)):
            extra = {"message_id": message_id, "triage_id": triage_id, "thread_id": thread_id,
                     "at": now_s(occurred_at or at)}  # fmt: skip
            merged = dict(dup.proposed)
            merged["also"] = [*merged.get("also", []), extra]
            self.conn.execute("UPDATE suggestions SET proposed = ? WHERE id = ?",
                              (json.dumps(merged, sort_keys=True), dup.id))  # fmt: skip
            return dup.id
        cur = self.conn.execute(
            """INSERT INTO suggestions (application_id, triage_id, message_id, kind, proposed,
                                        reason, run_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
            (application_id, triage_id, message_id, kind,
             json.dumps(proposed, sort_keys=True), reason, run_id, now_s(at)),
        )  # fmt: skip
        return cur.lastrowid if cur.rowcount else None

    def pending_create_for(self, proposed: dict, triage_id: int | None) -> Suggestion | None:
        key = create_key(proposed.get("company"), proposed.get("role"))
        if key is None:
            return None
        for s in self.suggestions("pending"):
            if (
                s.kind == "create"
                and s.triage_id != triage_id
                and create_key(s.proposed.get("company"), s.proposed.get("role")) == key
            ):
                return s  # fmt: skip
        return None

    def suggestions(self, status: str | None = "pending") -> list[Suggestion]:
        sql, params = "SELECT * FROM suggestions", []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        rows = self.conn.execute(sql + " ORDER BY id", params).fetchall()
        return [Suggestion.from_row(r) for r in rows]

    def domain_suggested(self, application_id: int, domain: str) -> bool:
        """Was this domain already proposed for this application (pending, accepted or
        rejected)? A rejected domain is not proposed again by every later email."""
        for (proposed,) in self.conn.execute(
            "SELECT proposed FROM suggestions WHERE kind = 'domain' AND application_id = ?",
            (application_id,),
        ):
            ops = json.loads(proposed).get("ops", [])
            if any(o.get("company_domain") == domain for o in ops):
                return True
        return False

    def get_suggestion(self, suggestion_id: int) -> Suggestion | None:
        row = self.conn.execute(
            "SELECT * FROM suggestions WHERE id = ?", (suggestion_id,)
        ).fetchone()
        return Suggestion.from_row(row) if row else None

    def decide_suggestion(self, suggestion_id: int, status: str, at=None) -> bool:
        cur = self.conn.execute(
            """UPDATE suggestions SET status = ?, decided_at = ?
               WHERE id = ? AND status = 'pending'""",
            (status, now_s(at), suggestion_id),
        )
        return cur.rowcount == 1

    # -- agent tasks ---------------------------------------------------------------------

    def ensure_task(
        self,
        task_key: str,
        *,
        kind: str,
        application_id: int,
        thread_id: str | None,
        message_id: str | None,
        triage_id: int | None = None,
        at=None,
    ) -> AgentTask:
        self.conn.execute(
            """INSERT INTO agent_tasks (task_key, kind, triage_id, application_id, thread_id,
                                        message_id, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (task_key) DO NOTHING""",
            (task_key, kind, triage_id, application_id, thread_id, message_id, now_s(at)),
        )
        return self.get_task(task_key)

    def get_task(self, task_key: str) -> AgentTask:
        row = self.conn.execute(
            "SELECT * FROM agent_tasks WHERE task_key = ?", (task_key,)
        ).fetchone()
        if row is None:
            raise KeyError(task_key)
        return AgentTask.from_row(row)

    def claim_task(self, task_key: str, run_id: str, now: datetime) -> bool:
        """pending, or failed with attempts left, or running with an expired lease."""
        stale = now_s(now - TASK_LEASE)
        with db.transaction(self.conn):
            cur = self.conn.execute(
                """UPDATE agent_tasks SET state = 'running', run_id = ?, claimed_at = ?,
                       attempts = attempts + 1, updated_at = ?
                   WHERE task_key = ? AND (
                       state = 'pending'
                       OR (state = 'failed' AND attempts < ?)
                       OR (state = 'running' AND claimed_at < ?))""",
                (run_id, now_s(now), now_s(now), task_key, MAX_TASK_ATTEMPTS, stale),
            )
        return cur.rowcount == 1

    def release_task(self, task_key: str, outcome: str, at=None) -> None:
        """Undo a claim without counting the attempt (the LLM was unavailable)."""
        self.conn.execute(
            """UPDATE agent_tasks SET state = 'pending', attempts = max(attempts - 1, 0),
               outcome = ?, updated_at = ? WHERE task_key = ? AND state = 'running'""",
            (outcome[:2000], now_s(at), task_key),
        )

    def finish_task(self, task_key: str, state: str, outcome: str, draft_id=None, at=None):
        self.conn.execute(
            """UPDATE agent_tasks SET state = ?, outcome = ?, draft_id = ifnull(?, draft_id),
               updated_at = ? WHERE task_key = ?""",
            (state, outcome[:2000], draft_id, now_s(at), task_key),
        )

    def park_task(self, task_key: str, outcome: str, at=None) -> None:
        """The agent asked the user a question: the task waits for the answer (it is
        not claimable until :meth:`answer_question` makes it pending again)."""
        self.conn.execute(
            """UPDATE agent_tasks SET state = 'waiting_user', outcome = ?, updated_at = ?
               WHERE task_key = ?""",
            (outcome[:2000], now_s(at), task_key),
        )

    def resumable_tasks(self) -> list[AgentTask]:
        """Claimable tasks whose latest question has been answered (they continue from
        the saved conversation)."""
        rows = self.conn.execute(
            """SELECT k.* FROM agent_tasks k JOIN user_questions q ON q.task_id = k.id
               WHERE q.id = (SELECT max(id) FROM user_questions WHERE task_id = k.id)
                 AND q.status = 'answered' AND k.state IN ('pending', 'failed', 'running')
               ORDER BY k.id"""
        ).fetchall()
        return [AgentTask.from_row(r) for r in rows]

    # -- questions for the user ------------------------------------------------------

    def add_question(
        self,
        *,
        task_id: int | None,
        application_id: int | None,
        thread_id: str | None,
        question: str,
        options: list[str] | None,
        why: str | None,
        transcript: dict | None,
        run_id: str | None,
        at=None,
    ) -> UserQuestion:
        """One open question per task at a time: asking again while one is open returns
        the open one (an at-least-once retry never asks twice)."""
        if task_id is not None and (q := self.latest_question(task_id)) and q.status == "open":
            return q
        cur = self.conn.execute(
            """INSERT INTO user_questions (task_id, application_id, thread_id, question,
                   options, why, transcript, run_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (task_id, application_id, thread_id, question,
             json.dumps(options) if options is not None else None, why,
             json.dumps(transcript, default=str) if transcript is not None else None,
             run_id, now_s(at)),
        )  # fmt: skip
        return self.get_question(cur.lastrowid)

    def get_question(self, question_id: int) -> UserQuestion | None:
        row = self.conn.execute(
            "SELECT * FROM user_questions WHERE id = ?", (question_id,)
        ).fetchone()
        return UserQuestion.from_row(row) if row else None

    def latest_question(self, task_id: int) -> UserQuestion | None:
        row = self.conn.execute(
            "SELECT * FROM user_questions WHERE task_id = ? ORDER BY id DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        return UserQuestion.from_row(row) if row else None

    def questions(self, status: str | None = "open") -> list[UserQuestion]:
        sql, params = "SELECT * FROM user_questions", []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        rows = self.conn.execute(sql + " ORDER BY id", params).fetchall()
        return [UserQuestion.from_row(r) for r in rows]

    def questions_for_task(self, task_id: int) -> list[UserQuestion]:
        rows = self.conn.execute(
            "SELECT * FROM user_questions WHERE task_id = ? ORDER BY id", (task_id,)
        ).fetchall()
        return [UserQuestion.from_row(r) for r in rows]

    def decide_question(self, question_id: int, status: str, answer: str | None,
                        at=None) -> bool:  # fmt: skip
        """open -> answered | cancelled, and the task follows: an answer makes it pending
        again (the parked attempt is not counted), a cancel ends it without a draft."""
        q = self.get_question(question_id)
        if q is None or q.status != "open":
            return False
        with db.transaction(self.conn):
            cur = self.conn.execute(
                """UPDATE user_questions SET status = ?, answer = ?, answered_at = ?
                   WHERE id = ? AND status = 'open'""",
                (status, answer, now_s(at), question_id),
            )
            if cur.rowcount != 1:
                return False
            if q.task_id is not None and status == "answered":
                self.conn.execute(
                    """UPDATE agent_tasks SET state = 'pending',
                       attempts = max(attempts - 1, 0), updated_at = ?
                       WHERE id = ? AND state = 'waiting_user'""",
                    (now_s(at), q.task_id),
                )
            elif q.task_id is not None:
                self.conn.execute(
                    """UPDATE agent_tasks SET state = 'done', outcome = ?, updated_at = ?
                       WHERE id = ? AND state = 'waiting_user'""",
                    ("question cancelled by the user; no draft", now_s(at), q.task_id),
                )
                self.conn.execute(
                    """UPDATE triage_results SET action_state = 'done' WHERE id =
                       (SELECT triage_id FROM agent_tasks WHERE id = ?)
                       AND action_state = 'pending'""",
                    (q.task_id,),
                )
        return True

    def tasks_for_run(self, run_id: str) -> list[AgentTask]:
        rows = self.conn.execute(
            "SELECT * FROM agent_tasks WHERE run_id = ? ORDER BY id", (run_id,)
        ).fetchall()
        return [AgentTask.from_row(r) for r in rows]

    def record_step(self, run_id, task_key, step, kind, *, tool_name=None, payload=None,
                    is_error=False) -> None:  # fmt: skip
        self.conn.execute(
            """INSERT INTO agent_steps (run_id, task_key, step, kind, tool_name, payload,
                                        is_error, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, task_key, step, kind, tool_name,
             json.dumps(payload, sort_keys=True, default=str), int(is_error), now_s()),
        )  # fmt: skip

    def agent_steps(self, run_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM agent_steps WHERE run_id = ? ORDER BY id", (run_id,)
        ).fetchall()
