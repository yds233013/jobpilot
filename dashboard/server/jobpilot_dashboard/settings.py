"""Django settings for the local dashboard.

Local only: bound to 127.0.0.1, Host header pinned to localhost names (DNS-rebinding
protection), no CORS, CSRF on every write, a strict Content-Security-Policy. Django owns
no models and no database: the product and eval DBs are opened read-only by
``jobpilot_dashboard.data`` through the existing ``jobpilot`` modules.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIST = Path(os.environ.get("JOBPILOT_DASHBOARD_DIST") or BASE_DIR.parent / "web" / "dist")

# A fresh key per process: nothing is signed that must outlive the server.
SECRET_KEY = os.environ.get("JOBPILOT_DASHBOARD_SECRET") or secrets.token_urlsafe(50)
DEBUG = os.environ.get("JOBPILOT_DASHBOARD_DEBUG") == "1"
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
if os.environ.get("JOBPILOT_DASHBOARD_TESTING") == "1":
    ALLOWED_HOSTS.append("testserver")  # Django's test client

# Write actions (accept/reject suggestion, confirm application) are off unless the
# server was started with --allow-actions.
JOBPILOT_ALLOW_ACTIONS = os.environ.get("JOBPILOT_DASHBOARD_ALLOW_ACTIONS") == "1"

INSTALLED_APPS: list[str] = []
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "jobpilot_dashboard.security.ContentSecurityPolicyMiddleware",
]
ROOT_URLCONF = "jobpilot_dashboard.urls"
WSGI_APPLICATION = "jobpilot_dashboard.wsgi.application"
DATABASES: dict = {}  # Django needs no DB of its own
TEMPLATES: list = []
USE_TZ = True
TIME_ZONE = "UTC"
APPEND_SLASH = False

CSRF_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_HTTPONLY = False  # the frontend reads it to set X-CSRFToken
CSRF_TRUSTED_ORIGINS = (
    ["http://localhost:5173", "http://127.0.0.1:5173"]  # the Vite dev server (npm run dev)
    if os.environ.get("JOBPILOT_DASHBOARD_DEV") == "1"
    else []
)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "no-referrer"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"django": {"handlers": ["console"], "level": "WARNING"}},
}
