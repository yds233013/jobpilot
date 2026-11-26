"""Dashboard API tests: Django's test client against fixture DBs built with the real
tracker/eval code in a tmp JOBPILOT_HOME. No network, ~/.jobpilot never touched."""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

import pytest

pytest.importorskip("django", reason="dashboard deps: uv sync --group dashboard")

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "jobpilot_dashboard.settings")
os.environ["JOBPILOT_DASHBOARD_ALLOW_ACTIONS"] = "0"
os.environ["JOBPILOT_DASHBOARD_TESTING"] = "1"

import django  # noqa: E402

django.setup()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise RuntimeError(f"network access attempted in a test: {args!r}")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.fixture(autouse=True)
def jobpilot_home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "jobpilot-home"
    monkeypatch.setenv("JOBPILOT_HOME", str(home))
    return home


@pytest.fixture
def client():
    from django.test import Client

    return Client()


@pytest.fixture
def world(jobpilot_home):
    from dashboard_tests.fixtures import build_world

    return build_world(jobpilot_home)
