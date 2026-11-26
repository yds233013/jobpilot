"""Django settings for the hosted web app. Everything that varies comes from the
environment (Railway variables); see ``railway.toml`` for the list.

No Django models, apps or database: the app reads and writes ``control.db`` through
:mod:`jobpilot.hosted.control`. Sessions are a signed cookie (``hosted_web.auth``). Host
header pinned to ``PUBLIC_BASE_URL`` (plus Railway's health checker), HTTPS enforced
behind Railway's proxy, CSRF on every form, a strict Content-Security-Policy.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_BASE_URL = (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
_HTTPS = PUBLIC_BASE_URL.startswith("https://")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or ""
if not SECRET_KEY:
    if os.environ.get("JOBPILOT_HOSTED") == "1":
        raise RuntimeError("DJANGO_SECRET_KEY must be set in hosted mode")
    SECRET_KEY = secrets.token_urlsafe(50)  # local runs only: sessions die with the process
DEBUG = False
ALLOWED_HOSTS = ["healthcheck.railway.app"]  # Railway's health checker sends this Host
if PUBLIC_BASE_URL:
    ALLOWED_HOSTS.append(urlsplit(PUBLIC_BASE_URL).hostname or "")
if os.environ.get("JOBPILOT_WEB_TESTING") == "1":
    ALLOWED_HOSTS.append("testserver")

INSTALLED_APPS: list[str] = []
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "jobpilot.hosted_web.views.SecurityHeadersMiddleware",
]
ROOT_URLCONF = "jobpilot.hosted_web.urls"
WSGI_APPLICATION = "jobpilot.hosted_web.wsgi.application"
DATABASES: dict = {}
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": False,
    "OPTIONS": {"context_processors": []},
}]  # fmt: skip
USE_TZ = True
TIME_ZONE = "UTC"
APPEND_SLASH = False
DATA_UPLOAD_MAX_MEMORY_SIZE = 1_000_000

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = _HTTPS
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
SECURE_HSTS_SECONDS = 3600 if _HTTPS else 0
SECURE_CONTENT_TYPE_NOSNIFF = True
# same-origin, not no-referrer: under no-referrer browsers send "Origin: null" on our own
# form POSTs and Django's CSRF check refuses them. Cross-site navigations (Google, t.me)
# still carry no Referer, so magic-link and OAuth URLs never leave the origin.
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
CSRF_COOKIE_SECURE = _HTTPS
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_TRUSTED_ORIGINS = [PUBLIC_BASE_URL] if PUBLIC_BASE_URL else []
# blocked cookies / in-app browsers: a friendly page, not the developer one (QS-09)
CSRF_FAILURE_VIEW = "jobpilot.hosted_web.views.csrf_failure"
SESSION_COOKIE_SECURE = _HTTPS  # not used by Django itself; read by hosted_web.auth

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    # scrub FIRST (A's HostedLogFilter: exception args -> class names, tracebacks -> frames
    # only, emails hashed), then our URL redaction. wsgi.py also puts it first on every
    # other handler (gunicorn's), so no handler formats a raw exception message.
    "filters": {"scrub": {"()": "jobpilot.hosted.worker.HostedLogFilter"},
                "redact": {"()": "jobpilot.hosted_web.logs.RedactSecrets"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "filters": ["scrub", "redact"]}},
    "loggers": {
        "django": {"handlers": ["console"], "level": "WARNING"},
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.server": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "jobpilot": {"handlers": ["console"], "level": "INFO"},
    },
}
