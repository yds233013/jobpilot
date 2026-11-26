"""``jobpilot dashboard``: serve the API and the prebuilt frontend on 127.0.0.1 only."""

from __future__ import annotations

import os
import sys
from pathlib import Path

HOST = "127.0.0.1"  # never 0.0.0.0: the dashboard shows your mail-derived data
DEFAULT_PORT = 8765
SERVER_DIR = Path(__file__).resolve().parent.parent


def setup(*, allow_actions: bool = False) -> None:
    os.environ["DJANGO_SETTINGS_MODULE"] = "jobpilot_dashboard.settings"
    os.environ["JOBPILOT_DASHBOARD_ALLOW_ACTIONS"] = "1" if allow_actions else "0"
    if str(SERVER_DIR) not in sys.path:
        sys.path.insert(0, str(SERVER_DIR))
    import django

    django.setup()


def run(*, port: int = DEFAULT_PORT, allow_actions: bool = False, echo=print) -> None:
    setup(allow_actions=allow_actions)
    from django.conf import settings
    from django.core.servers.basehttp import WSGIServer
    from django.core.servers.basehttp import run as wsgi_run

    from jobpilot_dashboard.wsgi import application

    if not (settings.WEB_DIST / "index.html").exists():
        echo(f"warning: {settings.WEB_DIST} has no build; only the API will work "
             "(cd dashboard/web && npm ci && npm run build)")  # fmt: skip
    from jobpilot.config import jobpilot_home
    from jobpilot.demo import demo_info

    mode = "read-write actions ENABLED (--allow-actions)" if allow_actions else "read-only"
    home = jobpilot_home()
    kind = "DEMO data" if demo_info(home) is not None else "data"
    echo(f"JobPilot dashboard on http://{HOST}:{port}/ ({mode}); {kind} from {home}; "
         "Ctrl+C to stop")  # fmt: skip
    wsgi_run(HOST, port, application, ipv6=False, threading=True, server_cls=WSGIServer)
