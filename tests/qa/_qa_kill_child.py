"""Child process for test_qa_kill9.py: a real hosted Worker over a shared $JOBPILOT_DATA,
with file-backed fakes so what it did survives a SIGKILL:

* ``posts.jsonl``: every message the Outbox posted (the "Telegram" the user sees);
* ``calls.jsonl``: every Assistant turn (the "LLM" was asked);
* ``points.jsonl``: kill points reached.

``python _qa_kill_child.py <root> <point> <victim_uid>``; ``point`` is ``in_turn``,
``after_post``, ``in_pipeline`` or ``none``. At the point (for the victim only) the child
records it and blocks until the parent kills it with SIGKILL."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "hosted")]


def append(path: Path, obj: dict) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, (json.dumps(obj) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)


def block(root: Path, point: str, uid: str) -> None:
    append(root / "points.jsonl", {"point": point, "uid": uid, "pid": os.getpid()})
    threading.Event().wait()  # until SIGKILL


class FilePoster:
    def __init__(self, root: Path, point: str, victim: str, chat_of: dict) -> None:
        self.root, self.point, self.victim, self.chat_of = root, point, victim, chat_of
        self.lock = threading.Lock()

    def post(self, chat_id, message) -> int:
        with self.lock:
            append(self.root / "posts.jsonl", {"chat": str(chat_id), "text": message.text})
        if self.point == "after_post" and self.chat_of.get(self.victim) == str(chat_id):
            block(self.root, "after_post", self.victim)
        return 1


class FileAssistant:
    def __init__(self, root: Path, point: str, victim: str, cfg) -> None:
        self.root, self.point, self.victim, self.uid = root, point, victim, cfg.home.name

    def handle_message(self, chat_id, text):
        from jobpilot.assistant.api import OutMessage

        append(self.root / "calls.jsonl", {"uid": self.uid, "text": text})
        time.sleep(0.01)
        if self.point == "in_turn" and self.uid == self.victim:
            block(self.root, "in_turn", self.uid)
        return [OutMessage(f"echo {text}")]

    def handle_button(self, chat_id, data):
        from jobpilot.assistant.api import OutMessage

        return [OutMessage(f"pressed {data}")]

    def mark_delivered(self, ids):
        return [i for i, _ in ids]

    def run_jobs(self, now):
        return []

    def recheck_pending(self):
        return []

    def close(self):
        pass


def build_worker(root: Path, point: str, victim: str, clock=None):
    from telegram_fakes import FakeTelegram, make_api

    from jobpilot.hosted.control import ControlDB
    from jobpilot.hosted.worker import Settings, Worker

    control = ControlDB.open(root / "control.db")
    chat_of = {r[0]: r[1] for r in control.conn.execute(
        "SELECT user_id, chat_id FROM telegram_links")}  # fmt: skip

    def pipeline(ctx, now, **kw):
        append(root / "calls.jsonl", {"uid": ctx.user_id, "text": "<pipeline>"})
        if point == "in_pipeline" and ctx.user_id == victim:
            block(root, "in_pipeline", ctx.user_id)
        return "ok"

    kw = {"clock": clock} if clock else {}
    worker = Worker(control, FilePoster(root, point, victim, chat_of), api=make_api(FakeTelegram()),
                    root=root, settings=Settings(ingress_every=0.05, scheduler_every=0.2),
                    assistant_factory=lambda cfg: FileAssistant(root, point, victim, cfg),
                    pipeline_runner=pipeline, watched_poller=lambda ctx, a, now: False,
                    notifier_factory=lambda *a, **k: type("N", (), {"tick": lambda s, n: None})(),
                    **kw)  # fmt: skip
    return worker, control


def main() -> None:
    root, point, victim = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    os.environ["JOBPILOT_HOSTED"] = "1"
    os.environ["JOBPILOT_DATA"] = str(root)
    worker, _ = build_worker(root, point, victim)
    worker.start()
    append(root / "points.jsonl", {"point": "started", "uid": "", "pid": os.getpid()})
    threading.Event().wait()


if __name__ == "__main__":
    main()
