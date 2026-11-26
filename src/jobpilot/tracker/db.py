"""SQLite connection setup and forward-only schema migrations."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from itertools import count
from pathlib import Path

STATUSES = (
    "interested", "applied", "assessment", "interviewing", "offer",
    "rejected", "withdrawn", "ghosted",
)  # fmt: skip

_STATUS_CHECK = ", ".join(f"'{s}'" for s in STATUSES)

Migration = str | Callable[[sqlite3.Connection], object]


def add_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    """Idempotent ``ALTER TABLE ... ADD COLUMN`` (SQLite has no IF NOT EXISTS for it)."""
    if column not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def _statements(script: str) -> list[str]:
    out, buf = [], ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        raise ValueError(f"incomplete SQL statement in migration: {buf.strip()[:60]!r}")
    return [s for s in out if s.rstrip(";").strip()]


def _rebuilding(step):
    """Mark a migration that rebuilds a table (runs with foreign keys off, then checked)."""

    def run(conn: sqlite3.Connection) -> None:
        step(conn)

    run.rebuilds_tables = True
    return run


# Each migration must be idempotent: it runs inside BEGIN IMMEDIATE after re-checking the
# version, but a crash-safe, re-runnable step is cheap insurance.
MIGRATIONS: tuple[Migration, ...] = (
    # v1: initial schema
    f"""
    CREATE TABLE IF NOT EXISTS applications (
        id              INTEGER PRIMARY KEY,
        company         TEXT NOT NULL,
        company_key     TEXT NOT NULL,
        company_domain  TEXT,
        role            TEXT NOT NULL,
        status          TEXT NOT NULL CHECK (status IN ({_STATUS_CHECK})),
        applied_at      TEXT,
        last_contact_at TEXT,
        next_action     TEXT,
        next_action_due TEXT,
        source          TEXT,
        job_url         TEXT,
        notes           TEXT,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    );
    CREATE UNIQUE INDEX IF NOT EXISTS ux_applications_company_role
        ON applications (lower(company), lower(role));
    CREATE UNIQUE INDEX IF NOT EXISTS ux_applications_key_role
        ON applications (company_key, lower(role));
    CREATE INDEX IF NOT EXISTS ix_applications_domain ON applications (company_domain);
    CREATE INDEX IF NOT EXISTS ix_applications_status ON applications (status);

    CREATE TABLE IF NOT EXISTS application_events (
        id             INTEGER PRIMARY KEY,
        application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        message_id     TEXT,
        event_type     TEXT NOT NULL,
        occurred_at    TEXT NOT NULL,
        summary        TEXT
    );
    CREATE INDEX IF NOT EXISTS ix_events_app ON application_events (application_id, occurred_at);

    CREATE TABLE IF NOT EXISTS processed_messages (
        message_id     TEXT PRIMARY KEY,
        label          TEXT,
        application_id INTEGER REFERENCES applications(id) ON DELETE SET NULL,
        processed_at   TEXT NOT NULL,
        run_id         TEXT
    );

    CREATE TABLE IF NOT EXISTS drafts (
        id             INTEGER PRIMARY KEY,
        gmail_draft_id TEXT UNIQUE,  -- NULL while reserved, before Gmail confirms
        application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        kind           TEXT NOT NULL,
        thread_id      TEXT,
        created_at     TEXT NOT NULL
    );
    -- SQLite treats NULLs as distinct in UNIQUE, so key on ifnull(thread_id, '').
    CREATE UNIQUE INDEX IF NOT EXISTS ux_drafts_app_kind_thread
        ON drafts (application_id, kind, ifnull(thread_id, ''));
    """,
    # v2: leases for draft reservations and message processing (overlapping runs)
    lambda conn: (
        add_column(conn, "drafts", "run_id", "TEXT"),
        add_column(
            conn,
            "processed_messages",
            "status",
            "TEXT NOT NULL DEFAULT 'done' CHECK (status IN ('processing', 'done'))",
        ),
    ),
    # v3: a random, globally unique id per draft reservation (its X-Draft-Ref)
    lambda conn: _v3_message_uuid(conn),
    # v4: local message cache (re-runs never refetch) and sync state (historyId)
    """
    CREATE TABLE IF NOT EXISTS message_cache (
        message_id    TEXT PRIMARY KEY,
        thread_id     TEXT,
        history_id    TEXT,
        internal_date INTEGER,
        format        TEXT NOT NULL CHECK (format IN ('metadata', 'full')),
        data          TEXT NOT NULL,  -- the Gmail API message resource, as JSON
        fetched_at    TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_message_cache_thread ON message_cache (thread_id);
    CREATE TABLE IF NOT EXISTS sync_state (
        key        TEXT PRIMARY KEY,
        value      TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    # v5: durable queue of synced-but-unprocessed messages; draft ref version + state
    lambda conn: _v5(conn),
    # v6: poison-message handling for the queue (attempts, last error, dead letters)
    lambda conn: (
        add_column(conn, "pending_messages", "attempts", "INTEGER NOT NULL DEFAULT 0"),
        add_column(conn, "pending_messages", "last_error", "TEXT"),
        add_column(
            conn,
            "pending_messages",
            "state",
            "TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'dead'))",
        ),
    ),
    # v7: Phase 2 (LLM traces, triage, suggestions, agent tasks/steps, runs)
    lambda conn: _v7(conn),
    # v8: triage_results.action_state may be 'failed' (agent gave up after 3 attempts)
    _rebuilding(lambda conn: _v8(conn)),
    # v9: suggestions.kind may be 'domain' (record a company domain, user-confirmed)
    _rebuilding(lambda conn: _v9(conn)),
    # v10: questions for the user (ask_user); agent_tasks.state may be 'waiting_user'
    _rebuilding(lambda conn: _v10(conn)),
    # v11: Phase 7 assistant (conversations, append-only messages, pending actions)
    lambda conn: _v11(conn),
    # v12: preview shown/delivered tracking, review re-checks; messages never deleted
    lambda conn: _v12(conn),
    # v13: Phase 8 background jobs + the Trust Ledger (cancel reasons, edit classes,
    # 72 h action outcomes, shadow-mode logging)
    lambda conn: _v13(conn),
)


V7_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id      TEXT PRIMARY KEY,
    command     TEXT NOT NULL,
    dry_run     INTEGER NOT NULL DEFAULT 0,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'ok', 'partial', 'failed')),
    stats       TEXT  -- JSON
);
CREATE TABLE IF NOT EXISTS llm_calls (
    id                 INTEGER PRIMARY KEY,
    run_id             TEXT,
    step               TEXT NOT NULL,
    role               TEXT NOT NULL,
    model              TEXT NOT NULL,
    mode               TEXT NOT NULL,  -- live | record | replay
    request_hash       TEXT NOT NULL,
    attempt            INTEGER NOT NULL DEFAULT 1,
    input_tokens       INTEGER NOT NULL DEFAULT 0,
    output_tokens      INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens  INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd           REAL NOT NULL DEFAULT 0,
    latency_ms         INTEGER NOT NULL DEFAULT 0,
    stop_reason        TEXT,
    error              TEXT,
    response_json      TEXT,
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_llm_calls_run ON llm_calls (run_id, id);
CREATE TABLE IF NOT EXISTS triage_results (
    id                INTEGER PRIMARY KEY,
    message_id        TEXT NOT NULL,
    source            TEXT NOT NULL CHECK (source IN ('inbox', 'seed')),
    thread_id         TEXT,
    run_id            TEXT,
    status            TEXT NOT NULL CHECK (status IN
                      ('skipped', 'verified', 'unverified_evidence', 'refused', 'invalid')),
    skip_reason       TEXT,
    sender_class      TEXT,
    sender_auth       TEXT,
    label             TEXT,
    company           TEXT,
    role              TEXT,
    confidence        REAL,
    evidence          TEXT,  -- JSON list of quotes
    evidence_failures TEXT,  -- JSON list of quotes not found in the email
    action_needed     TEXT,
    deadline          TEXT,
    interview_at      TEXT,
    contact_name      TEXT,
    contact_email     TEXT,
    summary           TEXT,
    llm_call_id       INTEGER REFERENCES llm_calls(id) ON DELETE SET NULL,
    decision          TEXT CHECK (decision IS NULL OR decision IN
                      ('applied', 'suggested', 'none', 'skipped')),
    decision_reason   TEXT,
    application_id    INTEGER REFERENCES applications(id) ON DELETE SET NULL,
    action_state      TEXT NOT NULL DEFAULT 'none' CHECK (action_state IN
                      ('none', 'pending', 'waiting_confirmation', 'done', 'skipped')),
    message_date      TEXT,
    created_at        TEXT NOT NULL,
    UNIQUE (message_id, source)
);
CREATE INDEX IF NOT EXISTS ix_triage_run ON triage_results (run_id);
CREATE INDEX IF NOT EXISTS ix_triage_action ON triage_results (action_state);
CREATE TABLE IF NOT EXISTS suggestions (
    id             INTEGER PRIMARY KEY,
    application_id INTEGER REFERENCES applications(id) ON DELETE CASCADE,
    triage_id      INTEGER REFERENCES triage_results(id) ON DELETE CASCADE,
    message_id     TEXT,
    kind           TEXT NOT NULL CHECK (kind IN ('create', 'transition', 'reopen', 'event')),
    proposed       TEXT NOT NULL,  -- JSON: the change that accepting would make
    reason         TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'accepted', 'rejected')),
    run_id         TEXT,
    created_at     TEXT NOT NULL,
    decided_at     TEXT,
    UNIQUE (triage_id, kind)
);
CREATE INDEX IF NOT EXISTS ix_suggestions_status ON suggestions (status);
CREATE TABLE IF NOT EXISTS agent_tasks (
    id             INTEGER PRIMARY KEY,
    task_key       TEXT NOT NULL UNIQUE,
    kind           TEXT NOT NULL,  -- reply_schedule | reply_general | follow_up
    triage_id      INTEGER REFERENCES triage_results(id) ON DELETE SET NULL,
    application_id INTEGER REFERENCES applications(id) ON DELETE CASCADE,
    thread_id      TEXT,
    message_id     TEXT,
    state          TEXT NOT NULL DEFAULT 'pending' CHECK (state IN
                   ('pending', 'running', 'done', 'failed', 'refused', 'step_limit',
                    'max_tokens', 'no_finish')),
    attempts       INTEGER NOT NULL DEFAULT 0,
    outcome        TEXT,
    draft_id       TEXT,
    run_id         TEXT,
    claimed_at     TEXT,
    updated_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_steps (
    id         INTEGER PRIMARY KEY,
    run_id     TEXT,
    task_key   TEXT NOT NULL,
    step       INTEGER NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('llm', 'tool_call', 'tool_result', 'stop')),
    tool_name  TEXT,
    payload    TEXT,  -- JSON
    is_error   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_agent_steps_run ON agent_steps (run_id, id);
"""


def _v8(conn: sqlite3.Connection) -> None:
    start = V7_SCHEMA.index("CREATE TABLE IF NOT EXISTS triage_results (")
    ddl = V7_SCHEMA[start : V7_SCHEMA.index(");", start) + 2]
    old_check = "('none', 'pending', 'waiting_confirmation', 'done', 'skipped')"
    assert old_check in ddl
    ddl = ddl.replace(old_check, old_check[:-1] + ", 'failed')").replace(
        "triage_results (", "triage_results_v8 (", 1
    )
    conn.execute("DROP TABLE IF EXISTS triage_results_v8")
    conn.execute(ddl)
    conn.execute("INSERT INTO triage_results_v8 SELECT * FROM triage_results")
    conn.execute("DROP TABLE triage_results")
    conn.execute("ALTER TABLE triage_results_v8 RENAME TO triage_results")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_triage_run ON triage_results (run_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_triage_action ON triage_results (action_state)")


def _v9(conn: sqlite3.Connection) -> None:
    start = V7_SCHEMA.index("CREATE TABLE IF NOT EXISTS suggestions (")
    ddl = V7_SCHEMA[start : V7_SCHEMA.index(");", start) + 2]
    old_check = "('create', 'transition', 'reopen', 'event')"
    assert old_check in ddl
    ddl = ddl.replace(old_check, old_check[:-1] + ", 'domain')").replace(
        "suggestions (", "suggestions_v9 (", 1
    )
    conn.execute("DROP TABLE IF EXISTS suggestions_v9")
    conn.execute(ddl)
    conn.execute("INSERT INTO suggestions_v9 SELECT * FROM suggestions")
    conn.execute("DROP TABLE suggestions")
    conn.execute("ALTER TABLE suggestions_v9 RENAME TO suggestions")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_suggestions_status ON suggestions (status)")


USER_QUESTIONS_DDL = """
CREATE TABLE IF NOT EXISTS user_questions (
    id             INTEGER PRIMARY KEY,
    task_id        INTEGER REFERENCES agent_tasks(id) ON DELETE CASCADE,
    application_id INTEGER REFERENCES applications(id) ON DELETE CASCADE,
    thread_id      TEXT,
    question       TEXT NOT NULL,
    options        TEXT,  -- JSON list of suggested answers, or NULL
    why            TEXT,
    status         TEXT NOT NULL DEFAULT 'open'
                   CHECK (status IN ('open', 'answered', 'cancelled')),
    answer         TEXT,
    transcript     TEXT,  -- JSON: the agent conversation to resume from (append-only)
    run_id         TEXT,
    created_at     TEXT NOT NULL,
    answered_at    TEXT
);
CREATE INDEX IF NOT EXISTS ix_user_questions_status ON user_questions (status);
CREATE INDEX IF NOT EXISTS ix_user_questions_task ON user_questions (task_id);
"""


def _v10(conn: sqlite3.Connection) -> None:
    start = V7_SCHEMA.index("CREATE TABLE IF NOT EXISTS agent_tasks (")
    ddl = V7_SCHEMA[start : V7_SCHEMA.index(");", start) + 2]
    old_check = "'max_tokens', 'no_finish')"
    assert old_check in ddl
    ddl = ddl.replace(old_check, "'max_tokens', 'no_finish', 'waiting_user')").replace(
        "agent_tasks (", "agent_tasks_v10 (", 1
    )
    conn.execute("DROP TABLE IF EXISTS agent_tasks_v10")
    conn.execute(ddl)
    conn.execute("INSERT INTO agent_tasks_v10 SELECT * FROM agent_tasks")
    conn.execute("DROP TABLE agent_tasks")
    conn.execute("ALTER TABLE agent_tasks_v10 RENAME TO agent_tasks")
    for statement in _statements(USER_QUESTIONS_DDL):
        conn.execute(statement)


ASSISTANT_DDL = """
CREATE TABLE IF NOT EXISTS assistant_conversations (
    id               INTEGER PRIMARY KEY,
    chat_id          TEXT NOT NULL UNIQUE,
    memo             TEXT,             -- rolling summary of turns before window_start_seq
    memo_turn        INTEGER NOT NULL DEFAULT 0,  -- human turn count when memo was written
    window_start_seq INTEGER NOT NULL DEFAULT 0,  -- first message seq sent verbatim
    last_shown_action_id INTEGER,      -- the preview that was the last thing shown
    state            TEXT NOT NULL DEFAULT '{}',  -- JSON: slots offered, etc.
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assistant_messages (
    id              INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    kind            TEXT NOT NULL CHECK (kind IN
                    ('human', 'tool_results', 'model', 'note', 'synthetic')),
    content         TEXT NOT NULL,     -- JSON: the API content blocks, exactly as sent/received
    turn            INTEGER NOT NULL,  -- human turn number this message belongs to
    created_at      TEXT NOT NULL,
    UNIQUE (conversation_id, seq)
);
CREATE TRIGGER IF NOT EXISTS assistant_messages_append_only
    BEFORE UPDATE ON assistant_messages
    BEGIN SELECT RAISE(ABORT, 'assistant_messages is append-only'); END;
CREATE TABLE IF NOT EXISTS pending_actions (
    id              INTEGER PRIMARY KEY,
    conversation_id INTEGER REFERENCES assistant_conversations(id) ON DELETE SET NULL,
    chat_id         TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('email', 'event')),
    payload         TEXT NOT NULL,     -- JSON, canonical: exactly what the preview shows
    payload_sha     TEXT NOT NULL,
    nonce           TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
                    ('preparing', 'pending', 'executing', 'executed', 'cancelled',
                     'expired', 'failed', 'needs_review')),
    draft_ref       TEXT,              -- X-Correlation-ID of the Gmail draft (email)
    result          TEXT,              -- JSON: sent message id / event id
    error           TEXT,
    created_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    approved_at     TEXT,
    executing_at    TEXT,
    executed_at     TEXT,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pending_actions_status ON pending_actions (status);
"""


def _v11(conn: sqlite3.Connection) -> None:
    for statement in _statements(ASSISTANT_DDL):
        conn.execute(statement)


def _v12(conn: sqlite3.Connection) -> None:
    add_column(conn, "pending_actions", "shown_at", "TEXT")  # preview produced for the channel
    add_column(conn, "pending_actions", "delivered_at", "TEXT")  # channel confirmed delivery
    add_column(conn, "pending_actions", "created_turn", "INTEGER")
    add_column(conn, "pending_actions", "review_checked_at", "TEXT")
    conn.execute(
        """CREATE TRIGGER IF NOT EXISTS assistant_messages_never_deleted
           BEFORE DELETE ON assistant_messages
           BEGIN SELECT RAISE(ABORT, 'assistant_messages is append-only'); END"""
    )


JOBS_DDL = """
CREATE TABLE IF NOT EXISTS jobs (
    id              INTEGER PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN ('schedule_meeting', 'chase')),
    status          TEXT NOT NULL CHECK (status IN
                    ('active', 'waiting_user', 'waiting_reply', 'done', 'cancelled', 'failed')),
    title           TEXT NOT NULL,
    counterparty    TEXT NOT NULL,     -- bare address, fixed when the job starts
    counterparty_name TEXT NOT NULL DEFAULT '',
    chat_id         TEXT NOT NULL,     -- the owner chat its actions belong to
    conversation_id INTEGER REFERENCES assistant_conversations(id) ON DELETE SET NULL,
    thread_id       TEXT,              -- the Gmail thread it watches (once known)
    step            TEXT NOT NULL,
    params          TEXT NOT NULL DEFAULT '{}',  -- JSON: duration, window, notes
    state           TEXT NOT NULL DEFAULT '{}',  -- JSON: offered slots, seen messages, ...
    next_check_at   TEXT,
    lease_owner     TEXT,              -- a tick holds the job until lease_until
    lease_until     TEXT,
    outcome         TEXT,              -- how it ended, in plain words
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs (status, next_check_at);
CREATE TABLE IF NOT EXISTS job_events (
    id         INTEGER PRIMARY KEY,
    job_id     INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    at         TEXT NOT NULL,
    kind       TEXT NOT NULL,          -- step | decision | text | trouble | ...
    detail     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_job_events_job ON job_events (job_id, id);
CREATE TABLE IF NOT EXISTS action_outcomes (
    action_id  INTEGER PRIMARY KEY REFERENCES pending_actions(id) ON DELETE CASCADE,
    outcome    TEXT NOT NULL CHECK (outcome IN ('clean', 'bad', 'pending')),
    bad_reason TEXT,
    decided_at TEXT,
    checked_at TEXT,                   -- last 72 h watcher look (bounce / invite deleted)
    last_ok_at TEXT                    -- last look that succeeded (clean needs one late enough)
);
"""


def _v13(conn: sqlite3.Connection) -> None:
    for statement in _statements(JOBS_DDL):
        conn.execute(statement)
    pa = "pending_actions"
    add_column(conn, pa, "job_id", "INTEGER REFERENCES jobs(id) ON DELETE SET NULL")
    add_column(conn, pa, "job_role", "TEXT")  # offer | nudge | invite | reoffer:N
    add_column(conn, pa, "replaces_action_id", "INTEGER")  # revision chain
    add_column(conn, pa, "cancel_reason",
               "TEXT CHECK (cancel_reason IS NULL OR cancel_reason IN "
               "('wrong', 'changed_mind'))")  # fmt: skip
    add_column(conn, pa, "edit_class",
               "TEXT CHECK (edit_class IS NULL OR edit_class IN "
               "('none', 'stylistic', 'factual'))")  # fmt: skip
    # shadow mode: logged only, never acted on
    add_column(conn, pa, "shadow_would_send",
               "INTEGER CHECK (shadow_would_send IS NULL OR shadow_would_send IN (0, 1))")
    add_column(conn, pa, "shadow_confidence", "REAL")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_pending_actions_job ON pending_actions (job_id)")


def _v7(conn: sqlite3.Connection) -> None:
    for statement in _statements(V7_SCHEMA):
        conn.execute(statement)
    add_column(conn, "application_events", "triage_id", "INTEGER")
    add_column(conn, "application_events", "thread_id", "TEXT")
    # Phase 2 writes are idempotent per (application, message, event type). Older rows
    # have no triage_id, so the partial index cannot collide with existing data.
    conn.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS ux_events_triage
           ON application_events (application_id, message_id, event_type)
           WHERE triage_id IS NOT NULL"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_events_thread ON application_events (thread_id)")


def _v5(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS pending_messages (
               message_id TEXT PRIMARY KEY,
               added_at   TEXT NOT NULL,
               source     TEXT NOT NULL CHECK (source IN ('history', 'full'))
           )"""
    )
    # NULL ref_version = reserved before drafts carried a findable ref header ("legacy")
    add_column(conn, "drafts", "ref_version", "INTEGER")
    add_column(conn, "drafts", "state", "TEXT CHECK (state IS NULL OR state = 'failed')")


def _v3_message_uuid(conn: sqlite3.Connection) -> None:
    import uuid

    add_column(conn, "drafts", "message_uuid", "TEXT")
    for (row_id,) in conn.execute("SELECT id FROM drafts WHERE message_uuid IS NULL").fetchall():
        conn.execute("UPDATE drafts SET message_uuid = ? WHERE id = ?", (uuid.uuid4().hex, row_id))
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_drafts_message_uuid ON drafts (message_uuid)"
    )


# Called with the path before every connect(), before a missing file is created; a hook
# vetoes by raising. Hosted mode registers its tenant path guard here
# (jobpilot.hosted.tenancy); with nothing registered, connect() is unchanged.
ConnectHook = Callable[[Path | str], None]
_connect_hooks: list[ConnectHook] = []


def register_connect_hook(hook: ConnectHook) -> Callable[[], None]:
    """Run ``hook(path)`` before every :func:`connect`; returns a function that removes it."""
    _connect_hooks.append(hook)

    def remove() -> None:
        if hook in _connect_hooks:
            _connect_hooks.remove(hook)

    return remove


def connect(path: Path | str) -> sqlite3.Connection:
    """Open the DB (created with mode 600), WAL mode, foreign keys on, autocommit."""
    for hook in tuple(_connect_hooks):
        hook(path)
    if str(path) != ":memory:":
        path = Path(path)
        if not path.exists():
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
        path.chmod(0o600)
    conn = sqlite3.connect(str(path), autocommit=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")  # first, so the WAL switch can wait too
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


_savepoints = count(1)


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """``BEGIN IMMEDIATE`` (takes the write lock up front); nested use becomes a SAVEPOINT."""
    if conn.in_transaction:
        name = f"sp_{next(_savepoints)}"
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield conn
        except BaseException:
            conn.execute(f"ROLLBACK TO {name}")
            conn.execute(f"RELEASE {name}")
            raise
        conn.execute(f"RELEASE {name}")
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def schema_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = conn.execute("SELECT max(version) FROM schema_version").fetchone()
    return row[0] or 0


def migrate(conn: sqlite3.Connection, migrations: Sequence[Migration] = MIGRATIONS) -> int:
    """Apply pending migrations, each in its own ``BEGIN IMMEDIATE`` transaction.

    The version is re-read *after* the write lock is taken, so two processes opening an
    old database at the same time apply each step exactly once.
    """
    if schema_version(conn) > len(migrations):
        raise RuntimeError(
            f"Database schema v{schema_version(conn)} is newer than this JobPilot "
            f"(v{len(migrations)})"
        )
    for version, step in enumerate(migrations, start=1):
        if schema_version(conn) >= version:  # cheap pre-check without the lock
            continue
        rebuild = getattr(step, "rebuilds_tables", False)
        if rebuild:  # SQLite's table-rebuild procedure: FK actions must not fire on DROP
            # PRAGMA foreign_keys is a silent no-op inside a transaction, which would let
            # the DROP cascade into child tables.
            assert not conn.in_transaction, "table-rebuild migrations need autocommit"
            conn.execute("PRAGMA foreign_keys = OFF")
        try:
            with transaction(conn):
                if schema_version(conn) >= version:  # someone else applied it meanwhile
                    continue
                if callable(step):
                    step(conn)
                else:
                    for statement in _statements(step):
                        conn.execute(statement)
                if rebuild and conn.execute("PRAGMA foreign_key_check").fetchall():
                    raise RuntimeError(f"migration v{version} broke a foreign key")
                conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
        finally:
            if rebuild:
                conn.execute("PRAGMA foreign_keys = ON")
    return schema_version(conn)
