from __future__ import annotations

import base64
import socket
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


class NetworkBlocked(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any attempt to open a real connection fails the test loudly."""

    def blocked(*args, **kwargs):
        raise NetworkBlocked(f"network access attempted in a test: {args!r}")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.fixture(autouse=True)
def fresh_quota_limiters(monkeypatch):
    """Each test gets fresh shared Gmail quota limiters (they are per-process state)."""
    import jobpilot.quota

    monkeypatch.setattr(jobpilot.quota, "_shared", {})


REAL_HOME = (Path.home() / ".jobpilot").resolve()


@pytest.fixture(autouse=True)
def no_writes_to_real_home(monkeypatch):
    """Writing under the real ~/.jobpilot (the live assistant's data) fails the test loudly."""
    import builtins
    import io
    import os

    real_open, real_os_open = builtins.open, os.open

    def guard(path) -> None:
        if isinstance(path, int):
            return
        if Path(os.fsdecode(path)).resolve().is_relative_to(REAL_HOME):
            raise PermissionError(f"test tried to write under the real {REAL_HOME}: {path}")

    def checked_open(file, mode="r", *args, **kwargs):
        if any(c in mode for c in "wax+"):
            guard(file)
        return real_open(file, mode, *args, **kwargs)

    def checked_os_open(path, flags, *args, **kwargs):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC):
            guard(path)
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", checked_open)
    monkeypatch.setattr(io, "open", checked_open)  # pathlib's write_text / open
    monkeypatch.setattr(os, "open", checked_os_open)


def _is_pytest_handler(h) -> bool:
    return type(h).__module__.startswith("_pytest")


@pytest.fixture(autouse=True)
def isolated_logging():
    """Each test leaves logging as it found it: levels, propagation, handlers and the
    filters on every handler. Without this, Django's LOGGING (applied once, by the first
    hosted web test's ``django.setup()``) leaves a console handler with HostedLogFilter on
    the "jobpilot" logger, and ``install_log_scrubber()`` / ``setup_logging`` add filters
    and handlers too. HostedLogFilter rewrites the shared record (tracebacks -> frames
    only), so a later test's caplog and RedactTokens assertions saw scrubbed text and
    failed only when run after tests/hosted. pytest's own capture handlers (attached and
    detached around each phase) are left to pytest; only their filters are restored."""
    import logging

    manager = logging.Logger.manager
    loggers = {"": logging.getLogger(), **{n: lg for n, lg in manager.loggerDict.items()
                                           if isinstance(lg, logging.Logger)}}  # fmt: skip
    saved = {n: (lg.level, lg.propagate, lg.disabled, list(lg.filters),
                 [h for h in lg.handlers if not _is_pytest_handler(h)])
             for n, lg in loggers.items()}  # fmt: skip
    handler_filters = {h: list(h.filters) for lg in loggers.values() for h in lg.handlers}
    handler_levels = {h: h.level for h in handler_filters}
    yield
    added: set = set()
    now = {"": logging.getLogger(), **{n: lg for n, lg in manager.loggerDict.items()
                                       if isinstance(lg, logging.Logger)}}  # fmt: skip
    for name, lg in now.items():
        level, propagate, disabled, filters, handlers = saved.get(
            name, (logging.NOTSET, True, False, [], []))  # a logger new in this test
        ours = [h for h in lg.handlers if not _is_pytest_handler(h)]
        added.update(h for h in ours if h not in handlers)
        lg.handlers[:] = [h for h in lg.handlers if _is_pytest_handler(h)] + handlers
        lg.level, lg.propagate, lg.disabled = level, propagate, disabled
        lg.filters[:] = filters
    for h, filters in handler_filters.items():
        h.filters[:] = filters
        h.level = handler_levels[h]
    still = {h for lg in now.values() for h in lg.handlers}
    for h in added - still - set(handler_filters):
        h.close()
    manager._clear_cache()


@pytest.fixture(autouse=True)
def jobpilot_home(tmp_path, monkeypatch) -> Path:
    """Every test gets its own JOBPILOT_HOME, so ~/.jobpilot is never touched."""
    home = tmp_path / "jobpilot-home"
    monkeypatch.setenv("JOBPILOT_HOME", str(home))
    return home


class RecordingHttp:
    """Stands in for httplib2.Http: records requests, never touches the network."""

    timeout = 30

    def __init__(self, status: int = 200, content: bytes = b"{}"):
        self.requests: list[tuple[str, str]] = []
        self.status, self.content = status, content

    def request(self, uri, method="GET", body=None, headers=None, *args, **kwargs):
        from unittest.mock import MagicMock

        self.requests.append((method, uri))
        return MagicMock(status=self.status), self.content


def guarded_service():
    """A MagicMock Google service that passes the providers' guarded-transport check."""
    from unittest.mock import MagicMock

    from jobpilot.send_guard import GuardedHttp

    svc = MagicMock()
    svc._http = MagicMock(http=GuardedHttp(RecordingHttp()))
    return svc


def b64(data: str | bytes, charset: str = "utf-8") -> str:
    raw = data.encode(charset) if isinstance(data, str) else data
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def part(
    mime: str,
    data: str | bytes | None = None,
    *,
    charset: str = "utf-8",
    parts=None,
    filename: str = "",
    headers=None,
) -> dict:
    hdrs = list(headers or [])
    if data is not None:
        hdrs.append({"name": "Content-Type", "value": f"{mime}; charset={charset}"})
    p = {"mimeType": mime, "filename": filename, "headers": hdrs, "body": {}}
    if data is not None:
        p["body"] = {"data": b64(data, charset), "size": len(data)}
    if parts is not None:
        p["parts"] = parts
    return p


def gmail_message(
    payload: dict,
    *,
    id="msg1",
    thread_id="thr1",
    headers=None,
    internal_date="1792857600000",
    labels=("INBOX",),
) -> dict:
    base_headers = [
        {"name": "From", "value": "Riley Recruiter <Riley@HeyNoah.io>"},
        {"name": "To", "value": "Candidate <candidate@example.com>, other@example.com"},
        {"name": "Cc", "value": "hm@heynoah.io"},
        {"name": "Subject", "value": "Interview availability"},
        {"name": "Message-ID", "value": "<abc123@mail.heynoah.io>"},
        {"name": "Date", "value": "Tue, 20 Oct 2026 09:00:00 -0700"},
    ]
    payload = {**payload, "headers": base_headers + list(headers or []) + payload["headers"]}
    return {
        "id": id,
        "threadId": thread_id,
        "labelIds": list(labels),
        "snippet": "snip",
        "internalDate": internal_date,
        "payload": payload,
    }
