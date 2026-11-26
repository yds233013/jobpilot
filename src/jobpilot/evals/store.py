"""Eval results in their own SQLite file, ``~/.jobpilot/evals/evals.db``.

Kept apart from the product DB on purpose: an experiment never touches the real
tracker, and the product never reads eval tables. Every case runs in a throwaway
in-memory tracker; its compact trace (LLM calls, agent steps) is stored with the
result, so ``jobpilot eval trace`` works without the case's DB.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from jobpilot.config import ensure_private_dir, jobpilot_home
from jobpilot.tracker import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS eval_runs (
    id          TEXT PRIMARY KEY,
    suite       TEXT NOT NULL,
    variant     TEXT NOT NULL,
    dataset     TEXT,
    git_sha     TEXT,
    config      TEXT NOT NULL,      -- JSON: variant, models, prompts, mode, k, limit
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL DEFAULT 'running',
    cost_usd    REAL NOT NULL DEFAULT 0,
    n           INTEGER NOT NULL DEFAULT 0,
    summary     TEXT                -- JSON: suite-level metrics computed at the end
);
CREATE TABLE IF NOT EXISTS eval_results (
    id         INTEGER PRIMARY KEY,
    run_id     TEXT NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
    case_id    TEXT NOT NULL,
    trial      INTEGER NOT NULL DEFAULT 0,
    passed     INTEGER,             -- NULL = errored, not graded
    scores     TEXT NOT NULL,       -- JSON: every grader's verdict
    outputs    TEXT NOT NULL,       -- JSON: what the system produced + compact trace
    error      TEXT,
    cost_usd   REAL NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    UNIQUE (run_id, case_id, trial)
);
CREATE TABLE IF NOT EXISTS eval_annotations (
    id         INTEGER PRIMARY KEY,
    run_id     TEXT NOT NULL,
    case_id    TEXT NOT NULL,
    trial      INTEGER NOT NULL DEFAULT 0,
    note       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (run_id, case_id, trial)
);
CREATE TABLE IF NOT EXISTS eval_taxonomy (
    id          INTEGER PRIMARY KEY,
    run_id      TEXT NOT NULL,
    category    TEXT NOT NULL,
    description TEXT NOT NULL,
    count       INTEGER NOT NULL,
    case_ids    TEXT NOT NULL,      -- JSON list of "case_id#trial"
    model       TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS judge_labels (
    id         INTEGER PRIMARY KEY,
    run_id     TEXT NOT NULL,
    case_id    TEXT NOT NULL,
    trial      INTEGER NOT NULL DEFAULT 0,
    criterion  TEXT NOT NULL,
    human_pass INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (run_id, case_id, trial, criterion)
);
CREATE TABLE IF NOT EXISTS eval_baselines (
    suite  TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    set_at TEXT NOT NULL
);
-- error analysis (evals/errors.py): every item a human looked at, failing or not, so a
-- failure mode's share is "of what was reviewed", not "of what was flagged".
CREATE TABLE IF NOT EXISTS error_reviews (
    id         INTEGER PRIMARY KEY,
    source     TEXT NOT NULL,       -- an eval run id, or "app" (the product's own traces)
    item       TEXT NOT NULL,       -- "case_id#trial" (runs) | "triage:<id>" / "task:<key>"
    failed     INTEGER NOT NULL,    -- 1 = the human wrote a failure note
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (source, item)
);
CREATE TABLE IF NOT EXISTS failure_modes (
    name        TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    proposed_by TEXT NOT NULL,      -- human | tfidf | <model>: who suggested the grouping
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS failure_mode_items (
    review_id INTEGER PRIMARY KEY REFERENCES error_reviews(id) ON DELETE CASCADE,
    mode      TEXT NOT NULL REFERENCES failure_modes(name),
    coded_at  TEXT NOT NULL
);
"""


def evals_home() -> Path:
    """``$JOBPILOT_HOME/evals``: everything derived from real mail lives here."""
    return jobpilot_home() / "evals"


def reports_home() -> Path:
    return jobpilot_home() / "reports"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_eval_run_id(suite: str, variant: str) -> str:
    return f"{suite}-{variant}-{datetime.now(UTC):%m%d%H%M%S}-{uuid.uuid4().hex[:4]}"


@dataclass(frozen=True)
class Result:
    run_id: str
    case_id: str
    trial: int
    passed: bool | None
    scores: dict
    outputs: dict
    error: str | None
    cost_usd: float
    latency_ms: int
    case_hash: str | None = None  # content hash of the case (sim: of its config)

    @property
    def key(self) -> str:
        return f"{self.case_id}#{self.trial}"

    @property
    def is_summary(self) -> bool:
        """A suite-level row (the simulation's per-trial summary), not a case."""
        return self.scores.get("kind") == "summary"

    @property
    def skipped(self) -> bool:
        """Never run: the runner stopped (LLM unusable) before this case started."""
        return bool(self.error) and self.error.startswith("skipped:")

    @property
    def is_case(self) -> bool:
        """Counts in metrics and pairing: every case that ran, errored ones included."""
        return not self.is_summary and not self.skipped

    @property
    def outcome(self) -> bool:
        """Pass/fail for metrics. An error is a failure: a variant that crashes must
        never look better than one that answers wrongly."""
        return self.error is None and bool(self.passed)


class EvalStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        for statement in SCHEMA.split(";"):
            if statement.strip():
                conn.execute(statement)
        # columns added after the first release (an older evals.db gets them in place)
        from jobpilot.tracker.db import add_column

        add_column(conn, "eval_results", "case_hash", "TEXT")
        add_column(conn, "eval_baselines", "config", "TEXT")

    @classmethod
    def open(cls, path: Path | None = None) -> EvalStore:
        if path is None:
            ensure_private_dir(jobpilot_home(), dedicated=True)
            path = ensure_private_dir(evals_home(), dedicated=True) / "evals.db"
        return cls(db.connect(path))

    def close(self) -> None:
        self.conn.close()

    # -- runs ----------------------------------------------------------------------------

    def start_run(
        self,
        run_id: str,
        suite: str,
        variant: str,
        *,
        dataset: str | None,
        git_sha: str | None,
        config: dict,
    ) -> None:
        self.conn.execute(
            """INSERT INTO eval_runs (id, suite, variant, dataset, git_sha, config, started_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (run_id, suite, variant, dataset, git_sha, json.dumps(config, sort_keys=True), _now()),
        )

    def finish_run(self, run_id: str, *, status: str, summary: dict) -> None:
        cost, n = self.conn.execute(
            "SELECT ifnull(sum(cost_usd), 0), count(*) FROM eval_results WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        self.conn.execute(
            """UPDATE eval_runs SET finished_at = ?, status = ?, cost_usd = ?, n = ?, summary = ?
               WHERE id = ?""",
            (_now(), status, cost, n, json.dumps(summary, sort_keys=True, default=str), run_id),
        )

    def get_run(self, run_id: str) -> sqlite3.Row | None:
        """Exact id, a unique prefix, or ``latest`` / ``latest:<suite>``."""
        if run_id == "latest" or run_id.startswith("latest:"):
            suite = run_id.partition(":")[2]
            return self.conn.execute(
                "SELECT * FROM eval_runs WHERE (? = '' OR suite = ?) "
                "ORDER BY started_at DESC, rowid DESC LIMIT 1",
                (suite, suite),
            ).fetchone()
        rows = self.conn.execute(
            "SELECT * FROM eval_runs WHERE id = ? OR substr(id, 1, ?) = ?",
            (run_id, len(run_id), run_id),
        ).fetchall()
        exact = [r for r in rows if r["id"] == run_id]
        return exact[0] if exact else (rows[0] if len(rows) == 1 else None)

    def runs(self, limit: int = 20) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM eval_runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (limit,)
        ).fetchall()

    # -- results -------------------------------------------------------------------------

    def add_result(self, r: Result) -> None:
        self.conn.execute(
            """INSERT INTO eval_results (run_id, case_id, trial, passed, scores, outputs, error,
               cost_usd, latency_ms, case_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (run_id, case_id, trial) DO UPDATE SET passed = excluded.passed,
               scores = excluded.scores, outputs = excluded.outputs, error = excluded.error,
               cost_usd = excluded.cost_usd, latency_ms = excluded.latency_ms,
               case_hash = excluded.case_hash""",
            (
                r.run_id,
                r.case_id,
                r.trial,
                None if r.passed is None else int(r.passed),
                json.dumps(r.scores, sort_keys=True, default=str),
                json.dumps(r.outputs, sort_keys=True, default=str),
                r.error,
                r.cost_usd,
                r.latency_ms,
                r.case_hash,
            ),
        )

    def results(self, run_id: str) -> list[Result]:
        rows = self.conn.execute(
            "SELECT * FROM eval_results WHERE run_id = ? ORDER BY case_id, trial", (run_id,)
        ).fetchall()
        return [
            Result(
                r["run_id"],
                r["case_id"],
                r["trial"],
                None if r["passed"] is None else bool(r["passed"]),
                json.loads(r["scores"]),
                json.loads(r["outputs"]),
                r["error"],
                r["cost_usd"],
                r["latency_ms"],
                r["case_hash"],
            )
            for r in rows
        ]

    def failures(self, run_id: str) -> list[Result]:
        return [r for r in self.results(run_id) if r.is_case and not r.outcome]

    # -- human notes ---------------------------------------------------------------------

    def annotate(self, run_id: str, case_id: str, trial: int, note: str) -> None:
        self.conn.execute(
            """INSERT INTO eval_annotations (run_id, case_id, trial, note, created_at)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT (run_id, case_id, trial)
               DO UPDATE SET note = excluded.note, created_at = excluded.created_at""",
            (run_id, case_id, trial, note.strip(), _now()),
        )

    def annotations(self, run_id: str) -> dict[str, str]:
        rows = self.conn.execute(
            "SELECT case_id, trial, note FROM eval_annotations WHERE run_id = ?", (run_id,)
        ).fetchall()
        return {f"{r['case_id']}#{r['trial']}": r["note"] for r in rows}

    def save_taxonomy(self, run_id: str, categories: list[dict], model: str | None) -> None:
        with db.transaction(self.conn):
            self.conn.execute("DELETE FROM eval_taxonomy WHERE run_id = ?", (run_id,))
            for c in categories:
                self.conn.execute(
                    """INSERT INTO eval_taxonomy (run_id, category, description, count, case_ids,
                       model, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run_id,
                        c["name"],
                        c["description"],
                        len(c["case_ids"]),
                        json.dumps(c["case_ids"]),
                        model,
                        _now(),
                    ),
                )

    def taxonomy(self, run_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM eval_taxonomy WHERE run_id = ? ORDER BY count DESC, category",
            (run_id,),
        ).fetchall()

    # -- judge calibration ---------------------------------------------------------------

    def add_judge_label(
        self, run_id: str, case_id: str, trial: int, criterion: str, human_pass: bool
    ) -> None:
        self.conn.execute(
            """INSERT INTO judge_labels (run_id, case_id, trial, criterion, human_pass, created_at)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (run_id, case_id, trial, criterion)
               DO UPDATE SET human_pass = excluded.human_pass""",
            (run_id, case_id, trial, criterion, int(human_pass), _now()),
        )

    def delete_judge_label(self, run_id: str, case_id: str, trial: int, criterion: str) -> None:
        self.conn.execute(
            "DELETE FROM judge_labels WHERE run_id = ? AND case_id = ? AND trial = ? "
            "AND criterion = ?",
            (run_id, case_id, trial, criterion),
        )

    def judge_labels(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM judge_labels ORDER BY id").fetchall()

    # -- error analysis: open + axial coding (evals/errors.py) ---------------------------

    def add_review(self, source: str, item: str, note: str) -> int:
        """One reviewed item; an empty note means "looks fine". Returns its review id."""
        note = note.strip()
        self.conn.execute(
            """INSERT INTO error_reviews (source, item, failed, note, created_at)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT (source, item) DO UPDATE SET
               failed = excluded.failed, note = excluded.note, created_at = excluded.created_at""",
            (source, item, int(bool(note)), note, _now()),
        )
        row = self.conn.execute(
            "SELECT id FROM error_reviews WHERE source = ? AND item = ?", (source, item)
        ).fetchone()
        if not note:  # no longer a failure: it cannot stay in a failure mode
            self.conn.execute("DELETE FROM failure_mode_items WHERE review_id = ?", (row[0],))
        return row[0]

    def reviews(self, source: str | None = None) -> list[sqlite3.Row]:
        """Reviews (oldest first) with their failure mode, if coded."""
        return self.conn.execute(
            """SELECT r.*, i.mode FROM error_reviews r
               LEFT JOIN failure_mode_items i ON i.review_id = r.id
               WHERE (? IS NULL OR r.source = ?) ORDER BY r.created_at, r.id""",
            (source, source),
        ).fetchall()

    def add_failure_mode(self, name: str, description: str, proposed_by: str) -> None:
        self.conn.execute(
            """INSERT INTO failure_modes (name, description, proposed_by, created_at)
               VALUES (?, ?, ?, ?) ON CONFLICT (name) DO NOTHING""",
            (name, description.strip(), proposed_by, _now()),
        )

    def failure_modes(self) -> dict[str, sqlite3.Row]:
        rows = self.conn.execute("SELECT * FROM failure_modes ORDER BY created_at, name")
        return {r["name"]: r for r in rows}

    def code_review(self, review_id: int, mode: str) -> None:
        self.conn.execute(
            """INSERT INTO failure_mode_items (review_id, mode, coded_at) VALUES (?, ?, ?)
               ON CONFLICT (review_id) DO UPDATE SET mode = excluded.mode,
               coded_at = excluded.coded_at""",
            (review_id, mode, _now()),
        )

    # -- baselines -----------------------------------------------------------------------

    def set_baseline(self, suite: str, run_id: str) -> None:
        """The baseline records the run's config, so a later gate can show what it is
        being compared with (variant, models, prompts, dataset, sim settings)."""
        run = self.get_run(run_id)
        config = json.loads(run["config"]) if run else {}
        config.pop("case_ids", None)
        config["dataset"] = run["dataset"] if run else None
        self.conn.execute(
            """INSERT INTO eval_baselines (suite, run_id, set_at, config) VALUES (?, ?, ?, ?)
               ON CONFLICT (suite) DO UPDATE SET run_id = excluded.run_id,
               set_at = excluded.set_at, config = excluded.config""",
            (suite, run_id, _now(), json.dumps(config, sort_keys=True)),
        )

    def baseline_config(self, suite: str) -> dict | None:
        row = self.conn.execute(
            "SELECT config FROM eval_baselines WHERE suite = ?", (suite,)
        ).fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def baseline(self, suite: str) -> str | None:
        row = self.conn.execute(
            "SELECT run_id FROM eval_baselines WHERE suite = ?", (suite,)
        ).fetchone()
        return row[0] if row else None
