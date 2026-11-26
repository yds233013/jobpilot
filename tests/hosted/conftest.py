"""Hosted tests: nothing may write under the real ``~/.jobpilot`` (a live bot runs from
it). Every write-capable open, ``os.open`` and SQLite connect to a path under it fails
the test loudly. Tests use temp homes (``JOBPILOT_HOME`` / ``JOBPILOT_DATA``)."""

from __future__ import annotations

import builtins
import io
import os
import sqlite3
import sys
from pathlib import Path

import pytest

REAL_HOME = (Path(os.path.expanduser("~")) / ".jobpilot").resolve()
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


class RealHomeWrite(AssertionError):
    pass


def _under_real_home(path) -> bool:
    try:
        p = Path(os.fsdecode(path)).expanduser()
    except TypeError:
        return False  # a file descriptor
    try:
        p = p.resolve()
    except OSError:
        return False
    return p == REAL_HOME or REAL_HOME in p.parents


@pytest.fixture(autouse=True)
def no_writes_to_the_real_home(monkeypatch):
    real_open, real_os_open, real_connect = builtins.open, os.open, sqlite3.connect

    def guarded_open(file, mode="r", *args, **kwargs):
        if any(c in str(mode) for c in "wax+") and _under_real_home(file):
            raise RealHomeWrite(f"a test tried to write {file} under the real ~/.jobpilot")
        return real_open(file, mode, *args, **kwargs)

    def guarded_os_open(path, flags, *args, **kwargs):
        if flags & _WRITE_FLAGS and _under_real_home(path):
            raise RealHomeWrite(f"a test tried to write {path} under the real ~/.jobpilot")
        return real_os_open(path, flags, *args, **kwargs)

    def guarded_connect(database, *args, **kwargs):
        target = str(database)
        if target.startswith("file:"):
            target = target[5:].split("?", 1)[0]
        if target != ":memory:" and _under_real_home(target):
            raise RealHomeWrite(f"a test tried to open {database} under the real ~/.jobpilot")
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_open)  # pathlib's write_text / open
    monkeypatch.setattr(os, "open", guarded_os_open)
    monkeypatch.setattr(sqlite3, "connect", guarded_connect)
    yield


class _TopLevelConftest:
    """Top-level tests do ``from conftest import b64``; once tests/hosted is on sys.path
    (and this file imported as "conftest"), that would resolve here. Before each
    collector runs, point the name back at pytest's own tests/conftest.py module object
    (the same one whose fixtures run, so its classes, e.g. NetworkBlocked, are shared)."""

    top = Path(__file__).resolve().parents[1] / "conftest.py"

    def __init__(self, config) -> None:
        self.config = config

    def pytest_collectstart(self, collector) -> None:
        current = sys.modules.get("conftest")
        if current is None or Path(getattr(current, "__file__", "")).resolve() == self.top:
            return
        for plugin in self.config.pluginmanager.get_plugins():
            if Path(getattr(plugin, "__file__", "") or "").resolve() == self.top:
                sys.modules["conftest"] = plugin
                return


def pytest_configure(config) -> None:
    if not config.pluginmanager.has_plugin("jobpilot-top-conftest"):
        config.pluginmanager.register(_TopLevelConftest(config), "jobpilot-top-conftest")
