"""v8 rebuilds triage_results (new CHECK value) without cascading into its children."""

import sqlite3

import pytest

from jobpilot.tracker import db


def test_v8_keeps_rows_and_children(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.migrate(conn, db.MIGRATIONS[:7])
    conn.execute("""INSERT INTO triage_results (message_id, source, status, created_at)
                    VALUES ('m1', 'inbox', 'verified', '2026-10-27T00:00:00+00:00')""")
    conn.execute("""INSERT INTO suggestions (triage_id, kind, proposed, reason, created_at)
                    VALUES (1, 'event', '{}', 'r', '2026-10-27T00:00:00+00:00')""")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE triage_results SET action_state = 'failed'")
    assert db.migrate(conn) == len(db.MIGRATIONS) == 13
    assert conn.execute("SELECT count(*) FROM suggestions").fetchone()[0] == 1
    conn.execute("UPDATE triage_results SET action_state = 'failed'")
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # the cascade still works after the rebuild
    conn.execute("DELETE FROM triage_results")
    assert conn.execute("SELECT count(*) FROM suggestions").fetchone()[0] == 0
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ix_triage_run", "ix_triage_action"} <= names


def test_rebuild_migrations_refuse_to_run_inside_a_transaction(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.migrate(conn, db.MIGRATIONS[:7])
    conn.execute("BEGIN")
    with pytest.raises(AssertionError, match="autocommit"):
        db.migrate(conn)  # FK toggling would silently no-op and cascade on DROP
    conn.execute("ROLLBACK")
    assert db.migrate(conn) == 13


def test_v9_allows_domain_suggestions(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.migrate(conn)
    conn.execute("""INSERT INTO suggestions (kind, proposed, reason, created_at)
                    VALUES ('domain', '{}', 'r', '2026-10-27T00:00:00+00:00')""")
