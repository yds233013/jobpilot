"""Tracker v13 (review change 3) on a ``.backup`` copy of a v12 database."""

import sqlite3

import pytest

from jobpilot.tracker import db

V13_COLUMNS = {"job_id", "job_role", "replaces_action_id", "cancel_reason", "edit_class",
               "shadow_would_send", "shadow_confidence"}  # fmt: skip


def _v12_with_rows(path):
    conn = db.connect(path)
    assert db.migrate(conn, db.MIGRATIONS[:12]) == 12
    conn.execute("""INSERT INTO assistant_conversations (chat_id, created_at, updated_at)
                    VALUES ('c', '2026-10-27T00:00:00+00:00', '2026-10-27T00:00:00+00:00')""")
    conn.execute("""INSERT INTO pending_actions (conversation_id, chat_id, kind, payload,
                    payload_sha, nonce, status, created_at, expires_at, updated_at)
                    VALUES (1, 'c', 'email', '{}', 'x', 'n', 'executed',
                    '2026-10-27T00:00:00+00:00',
                    '2026-10-28T00:00:00+00:00', '2026-10-27T00:00:00+00:00')""")
    return conn


def test_v13_on_a_backup_of_a_v12_db(tmp_path):
    live = _v12_with_rows(tmp_path / "v12.db")
    copy = db.connect(tmp_path / "copy.db")
    live.backup(copy)  # what the cutover does: `sqlite3 .backup`, then migrate the copy
    assert db.schema_version(copy) == 12
    assert db.migrate(copy) == 13 and db.migrate(copy) == 13  # idempotent
    cols = {r[1] for r in copy.execute("PRAGMA table_info(pending_actions)")}
    assert V13_COLUMNS <= cols
    row = copy.execute("SELECT * FROM pending_actions").fetchone()
    assert row["status"] == "executed" and all(row[c] is None for c in V13_COLUMNS)
    tables = {r[0] for r in copy.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"jobs", "job_events", "action_outcomes"} <= tables
    assert copy.execute("PRAGMA foreign_key_check").fetchall() == []
    assert db.schema_version(live) == 12  # the original is untouched


@pytest.mark.parametrize("sql", [
    "UPDATE pending_actions SET cancel_reason = 'meh'",
    "UPDATE pending_actions SET edit_class = 'huge'",
    "UPDATE pending_actions SET shadow_would_send = 2",
    "INSERT INTO action_outcomes (action_id, outcome) VALUES (1, 'great')",
    "INSERT INTO jobs (kind, status, title, counterparty, chat_id, step, created_at, updated_at) "
    "VALUES ('auto_send', 'active', 't', 'a@b.c', 'c', 's', 'x', 'x')",
])  # fmt: skip
def test_v13_constraints(tmp_path, sql):
    conn = _v12_with_rows(tmp_path / "v.db")
    db.migrate(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql)
