"""Questions the drafting agent asked the user (``ask_user``), and answering them.

The functions here are the one API for every front end: the CLI (``jobpilot questions``
/ ``jobpilot answer``), the dashboard and a future chat interface. Each takes an open
sqlite3 connection to the tracker DB, or opens the configured one when ``conn`` is None.

Answering makes the parked task pending again; the next ``jobpilot run`` continues the
agent's conversation with "The user answered: ..." as the ask_user result. Nothing is
drafted or sent here.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from jobpilot.agent.store import Store, UserQuestion
from jobpilot.errors import JobPilotError

MAX_ANSWER_CHARS = 2000


@dataclass(frozen=True)
class QuestionView:
    """What a front end shows for one question."""

    id: int
    question: str
    options: list[str] | None
    why: str | None
    status: str
    answer: str | None
    application_id: int | None
    company: str | None
    role: str | None
    thread_id: str | None
    created_at: str


@contextmanager
def _connection(conn: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
    if conn is not None:
        yield conn
        return
    from jobpilot.config import load_config
    from jobpilot.tracker.repo import Tracker

    tracker = Tracker.open(load_config().db_path)
    try:
        yield tracker.conn
    finally:
        tracker.close()


def _view(conn: sqlite3.Connection, q: UserQuestion) -> QuestionView:
    row = (
        conn.execute(
            "SELECT company, role FROM applications WHERE id = ?", (q.application_id,)
        ).fetchone()
        if q.application_id
        else None
    )
    return QuestionView(
        q.id, q.question, q.options, q.why, q.status, q.answer, q.application_id,
        row["company"] if row else None, row["role"] if row else None, q.thread_id,
        q.created_at,
    )  # fmt: skip


def list_open_questions(conn: sqlite3.Connection | None = None) -> list[QuestionView]:
    """Every question still waiting for the user, oldest first."""
    with _connection(conn) as c:
        return [_view(c, q) for q in Store(c).questions("open")]


def list_questions(
    status: str | None = None, conn: sqlite3.Connection | None = None
) -> list[QuestionView]:
    with _connection(conn) as c:
        return [_view(c, q) for q in Store(c).questions(status)]


def answer_question(
    question_id: int,
    text: str,
    *,
    conn: sqlite3.Connection | None = None,
    remember: bool = False,
    home=None,
    now: datetime | None = None,
) -> QuestionView:
    """Record the user's answer; the task resumes on the next run. With ``remember``,
    the answer is also saved as a standing preference in profile.toml (so the agent
    will not ask again)."""
    answer = " ".join(str(text or "").split())
    if not answer:
        raise JobPilotError("the answer is empty")
    if len(answer) > MAX_ANSWER_CHARS:
        raise JobPilotError(f"the answer is longer than {MAX_ANSWER_CHARS} characters")
    with _connection(conn) as c:
        store = Store(c)
        q = store.get_question(question_id)
        if q is None or q.status != "open":
            raise JobPilotError(f"no open question {question_id}")
        if remember:  # the profile first: a failure here leaves the question open
            from jobpilot.profile import append_standing_preference

            append_standing_preference(preference_text(q.question, answer), home)
        if not store.decide_question(question_id, "answered", answer, at=now or datetime.now(UTC)):
            raise JobPilotError(f"question {question_id} was answered meanwhile")
        return _view(c, store.get_question(question_id))


def cancel_question(
    question_id: int, *, conn: sqlite3.Connection | None = None, now: datetime | None = None
) -> QuestionView:
    """The user does not want a draft for this one: the task ends without a draft."""
    with _connection(conn) as c:
        store = Store(c)
        if not store.decide_question(question_id, "cancelled", None, at=now or datetime.now(UTC)):
            raise JobPilotError(f"no open question {question_id}")
        return _view(c, store.get_question(question_id))


def preference_text(question: str, answer: str) -> str:
    """A standing preference that reads on its own later, e.g.
    'Q: Are you OK with pair programming instead of a whiteboard? A: yes'."""
    return f"Q: {' '.join(question.split())} A: {' '.join(answer.split())}"
