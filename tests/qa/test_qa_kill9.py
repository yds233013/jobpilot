"""QA red team, part 1b: the hosted worker killed with a real SIGKILL (``kill -9``) in a
child process, at several points, then a fresh worker (this process, a new holder)
takes over the same $JOBPILOT_DATA after the leases run out. File-backed fakes
(``_qa_kill_child.py``) record what was posted to "Telegram" and what the Assistant was
asked, so the evidence survives the kill.

Asserted: every update answered, no reply posted twice, per-user order kept, and a
pipeline killed mid-run is simply re-run."""

from __future__ import annotations

import itertools
import json
import os
import signal
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

CHILD = Path(__file__).with_name("_qa_kill_child.py")
_ids = itertools.count(int(time.time()) % 100000 * 1000)


def _setup(root: Path, n: int = 10):
    from jobpilot.hosted.control import ControlDB
    from jobpilot.hosted.worker import materialize_home

    control = ControlDB.open(root / "control.db")
    now = datetime.now(UTC)
    users, chats = [], {}
    for i in range(n):
        email = f"kill{i}@x.com"
        control.add_invite(email, invited_by="qa", now=now)
        uid = control.upsert_user(email, timezone="UTC", daily_usd_cap=5, now=now).user_id
        materialize_home(control, uid, root)
        chat = str(8100 + i)
        assert control.link_telegram(uid, chat, chat, now=now)
        users.append(uid)
        chats[uid] = chat
    return control, users, chats


def _text(control, chat: str, text: str) -> dict:
    from jobpilot.hosted import linking

    update = {"update_id": next(_ids), "message": {
        "message_id": next(_ids), "chat": {"id": int(chat), "type": "private"},
        "from": {"id": int(chat), "is_bot": False}, "text": text}}  # fmt: skip
    assert linking.store_update(control, update, now=datetime.now(UTC))
    return update


def _lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def _spawn(root: Path, point: str, victim: str) -> subprocess.Popen:
    env = {**os.environ, "JOBPILOT_HOSTED": "1", "JOBPILOT_DATA": str(root),
           "JOBPILOT_HOME": str(root / "local-home"), "PYTHONUNBUFFERED": "1"}  # fmt: skip
    return subprocess.Popen([sys.executable, str(CHILD), str(root), point, victim], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip


def _wait_for(pred, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return False


def _kill9(proc: subprocess.Popen) -> None:
    os.kill(proc.pid, signal.SIGKILL)
    assert proc.wait(10) == -signal.SIGKILL


def _restart_and_drain(root: Path, control, *, minutes=3, timeout=30.0):
    """A new worker in this process whose clock is past the dead holder's leases."""
    from _qa_kill_child import build_worker

    worker, ctrl2 = build_worker(
        root, "none", "", clock=lambda: datetime.now(UTC) + timedelta(minutes=minutes)
    )
    try:
        assert _wait_for(lambda: (worker.ingress_once(), worker.schedule_once(),
                                  worker.units.wait_idle(5), control.inbox_depth() == 0)[-1],
                         timeout), "inbox did not drain after the restart"  # fmt: skip
        worker.units.wait_idle(10)
    finally:
        worker.shutdown(5)
        ctrl2.close()


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s" * 32)
    control, users, chats = _setup(tmp_path)
    procs = []
    yield tmp_path, control, users, chats, procs
    for p in procs:
        if p.poll() is None:
            p.kill()
            p.wait(5)
    control.close()


def _check(root, users, chats, expected):
    posts = _lines(root / "posts.jsonl")
    for uid in users:
        mine = [p["text"] for p in posts if p["chat"] == chats[uid]]
        want = [f"echo {t}" for t in expected[uid]]
        dupes = {t: n for t, n in Counter(mine).items() if n > 1}
        assert not dupes, (uid, dupes)
        assert mine == want, (uid, mine, want)  # all answered, in order


@pytest.mark.parametrize("point", ["in_turn", "in_pipeline"])
def test_kill9_mid_unit_then_restart_answers_everything_once_in_order(world, point):
    root, control, users, chats, procs = world
    victim = users[3]
    if point == "in_pipeline":
        control.conn.execute(
            "UPDATE user_schedule SET next_pipeline_at = ?",
            ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(),),
        )
    expected = {uid: [] for uid in users}
    for i in range(3):
        for uid in users:
            t = f"m{i}-{uid[-4:]}"
            _text(control, chats[uid], t)
            expected[uid].append(t)
    proc = _spawn(root, point, victim)
    procs.append(proc)
    assert _wait_for(lambda: any(p["point"] == point for p in _lines(root / "points.jsonl"))), (
        point, _lines(root / "points.jsonl"))  # fmt: skip
    time.sleep(0.3)  # let the other tenants make progress meanwhile
    _kill9(proc)
    _restart_and_drain(root, control)
    _check(root, users, chats, expected)
    if point == "in_pipeline":  # the killed run is simply run again by the next worker
        runs = [c for c in _lines(root / "calls.jsonl")
                if c["uid"] == victim and c["text"] == "<pipeline>"]  # fmt: skip
        assert len(runs) >= 2


def test_kill9_during_a_50_update_burst_at_a_random_moment(world):
    root, control, users, chats, procs = world
    expected = {uid: [] for uid in users}
    for i in range(5):
        for uid in users:
            t = f"b{i}-{uid[-4:]}"
            _text(control, chats[uid], t)
            expected[uid].append(t)
    proc = _spawn(root, "none", "")
    procs.append(proc)
    assert _wait_for(lambda: len(_lines(root / "posts.jsonl")) >= 17)
    _kill9(proc)
    _restart_and_drain(root, control)
    posts = _lines(root / "posts.jsonl")
    dupes = Counter((p["chat"], p["text"]) for p in posts)
    # the Outbox documents one at-least-once window (Telegram accepted, record not yet
    # written); a random kill may land there at most once per in-flight unit
    assert sum(n - 1 for n in dupes.values()) <= 1, {k: v for k, v in dupes.items() if v > 1}
    for uid in users:
        mine = list(dict.fromkeys(p["text"] for p in posts if p["chat"] == chats[uid]))
        assert mine == [f"echo {t}" for t in expected[uid]], (uid, mine)


@pytest.mark.xfail(
    strict=True,
    reason="QA-10: a SIGKILL after Telegram accepted a message "
    "but before the Outbox recorded it re-posts that message on restart "
    "(documented at-least-once window)",
)
def test_kill9_right_after_telegram_accepted_does_not_repeat_the_message(world):
    root, control, users, chats, procs = world
    victim = users[0]
    _text(control, chats[victim], "only-once")
    proc = _spawn(root, "after_post", victim)
    procs.append(proc)
    assert _wait_for(lambda: any(p["point"] == "after_post"
                                 for p in _lines(root / "points.jsonl")))  # fmt: skip
    _kill9(proc)
    _restart_and_drain(root, control)
    posts = [p["text"] for p in _lines(root / "posts.jsonl") if p["chat"] == chats[victim]]
    assert posts == ["echo only-once"], posts
