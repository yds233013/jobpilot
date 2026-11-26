"""A short "working on it" note while a slow tool runs (live finding 2026-11-05: a
discovery search took ~2 minutes with nothing on screen but "typing...").

The channel opens a :class:`Progress` for one user turn (``with progress.turn(say)``);
the Assistant calls :func:`note` when a slow tool starts. At most ONE note per turn, and
none at all without a channel (the terminal chat, tests, practice runs). A note is plain
fixed text from code (never model text) and a failure to post it never breaks the turn."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

log = logging.getLogger("jobpilot.assistant.progress")


class Progress:
    def __init__(self, say: Callable[[str], object]) -> None:
        self._say = say
        self.sent: str | None = None

    def note(self, text: str) -> bool:
        if self.sent is not None or not text:
            return False
        self.sent = text
        try:
            self._say(text)
        except Exception:  # noqa: BLE001 - a progress note is a nicety, never a failure
            log.warning("could not post the progress note", exc_info=True)
        return True


_current: ContextVar[Progress | None] = ContextVar("jobpilot_progress", default=None)


@contextmanager
def turn(say: Callable[[str], object]) -> Iterator[Progress]:
    p = Progress(say)
    token = _current.set(p)
    try:
        yield p
    finally:
        _current.reset(token)


def note(text: str) -> bool:
    """Post ``text`` now if a channel opened this turn and nothing was posted yet."""
    p = _current.get()
    return p.note(text) if p is not None else False
