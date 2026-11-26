"""Fakes for the hosted web tests: a fake Google behind the real send guard, and a
Django test client on the hosted settings in a temp ``$JOBPILOT_DATA``.

Django can be configured only once per process and the dashboard tests may already have
configured it, so the hosted settings are applied with ``override_settings`` for each test.
"""

from __future__ import annotations

import base64
import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

from jobpilot import send_guard
from jobpilot.google_auth import SCOPES

NOW = datetime(2026, 10, 31, 17, 0, tzinfo=UTC)
CLIENT_ID = "123-fake.apps.googleusercontent.com"
BASE = "https://jobpilot.example.test"
BOT = "jobpilot_test_bot"
WEBHOOK_SECRET = "s3cret-webhook-token-0123456789"
KEYS = "k1:" + base64.b64encode(b"\x01" * 32).decode()


class _Resp:
    def __init__(self, status: int) -> None:
        self.status = status


class FakeGoogle:
    """Stands in for httplib2.Http under GuardedHttp, so every request still passes
    ``send_guard.check_request``. Knows the token endpoint and users.getProfile."""

    timeout = 30

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict]] = []
        self.email = "alice@example.com"
        self.scope = " ".join(SCOPES)
        self.token_status = 200
        self.refresh_token: str | None = "1//refresh-ALICE"
        self.codes: set[str] = set()
        self.calendar_tz: str | None = None  # Calendar settings.get timezone; None -> 404

    def request(self, uri, method="GET", body=None, headers=None, *args, **kwargs):
        parts = urlsplit(uri)
        form = {k: v[0] for k, v in parse_qs(body or "").items()} if isinstance(body, str) else {}
        self.requests.append((method, f"{parts.netloc}{parts.path}", form))
        if parts.netloc == "oauth2.googleapis.com" and parts.path == "/token":
            if self.token_status != 200 or form.get("code") not in self.codes:
                return _Resp(400), b'{"error": "invalid_grant"}'
            self.codes.discard(form["code"])  # a code works once
            out = {"access_token": "ya29.ACCESS", "expires_in": 3599, "scope": self.scope,
                   "token_type": "Bearer"}  # fmt: skip
            if self.refresh_token:
                out["refresh_token"] = self.refresh_token
            return _Resp(200), json.dumps(out).encode()
        if parts.path == "/gmail/v1/users/me/profile":
            return _Resp(200), json.dumps({"emailAddress": self.email}).encode()
        if parts.path == "/calendar/v3/users/me/settings/timezone" and self.calendar_tz:
            return _Resp(200), json.dumps({"kind": "calendar#setting", "id": "timezone",
                                           "value": self.calendar_tz}).encode()  # fmt: skip
        return _Resp(404), b"{}"

    def token_calls(self) -> list[dict]:
        return [f for m, u, f in self.requests if u == "oauth2.googleapis.com/token"]


def install_fake_google(monkeypatch) -> FakeGoogle:
    fake = FakeGoogle()
    monkeypatch.setattr(send_guard, "_raw_http", lambda timeout: fake)
    return fake


def hosted_env(monkeypatch, tmp_path) -> None:
    for k, v in {
        "JOBPILOT_DATA": str(tmp_path / "data"), "PUBLIC_BASE_URL": BASE,
        "GOOGLE_CLIENT_ID": CLIENT_ID, "GOOGLE_CLIENT_SECRET": "fake-secret",
        "TOKEN_ENC_KEYS": KEYS, "TELEGRAM_BOT_USERNAME": BOT,
        "TELEGRAM_WEBHOOK_SECRET": WEBHOOK_SECRET, "ADMIN_EMAILS": "founder@example.com",
        "JOBPILOT_WEB_TESTING": "1",
    }.items():  # fmt: skip
        monkeypatch.setenv(k, v)
    (tmp_path / "data").mkdir(exist_ok=True)


def _hosted_settings() -> dict:
    os.environ.setdefault("JOBPILOT_WEB_TESTING", "1")
    from jobpilot.hosted_web import settings as hs

    values = {k: getattr(hs, k) for k in dir(hs) if k.isupper()}
    values.update(ALLOWED_HOSTS=["testserver"], SECURE_SSL_REDIRECT=False,
                  SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False,
                  SECURE_HSTS_SECONDS=0)  # fmt: skip
    return values


@contextmanager
def hosted_django():
    import django
    from django.conf import settings
    from django.test.utils import override_settings

    values = _hosted_settings()
    if not settings.configured:
        settings.configure(**values)
        django.setup()
    skip = {"DATABASES", "LOGGING", "INSTALLED_APPS", "BASE_DIR", "PUBLIC_BASE_URL"}
    with override_settings(**{k: v for k, v in values.items() if k not in skip}):
        yield
