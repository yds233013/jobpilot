"""``jobpilot-hosted run``: the one Railway process. Supervises two children:

- **web**: gunicorn serving :mod:`jobpilot.hosted_web.wsgi` on ``$PORT`` (2 workers x 4
  threads, access log off: URLs carry OAuth codes and magic-link tokens);
- **worker**: ``python -m jobpilot.hosted.worker`` (Engineer A's module).

If either child exits, the other is stopped and the process exits non-zero, so Railway's
ON_FAILURE policy restarts the pair together. SIGTERM / SIGINT stop both, giving them
``SHUTDOWN_GRACE`` seconds to drain. Children are started with ``multiprocessing`` (spawn),
running our own Python entry points; nothing here shells out.

Before starting it checks the volume (``$JOBPILOT_DATA``, ``/data`` on Railway) is
writable and migrates ``control.db``, so a missing volume fails loudly at boot.
"""

from __future__ import annotations

import logging
import multiprocessing
import multiprocessing.connection
import os
import re
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import typer

from jobpilot.assistant.service import SHUTDOWN_GRACE

log = logging.getLogger("jobpilot.hosted.run")
hosted_app = typer.Typer(no_args_is_help=True, help="Run hosted JobPilot (Railway).")
REQUIRED_ENV = (
    "DJANGO_SECRET_KEY", "PUBLIC_BASE_URL", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET",
    "TOKEN_ENC_KEYS", "TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_USERNAME", "TELEGRAM_WEBHOOK_SECRET",
    "ANTHROPIC_API_KEY",
)  # fmt: skip


def gunicorn_options(port: int) -> dict:
    return {
        "bind": f"0.0.0.0:{port}",
        "workers": 2,
        "threads": 4,
        "worker_class": "gthread",
        "timeout": 60,
        "graceful_timeout": int(SHUTDOWN_GRACE),
        "accesslog": None,  # off: request lines carry ?code=, state and /login/<token>
        "errorlog": "-",
        "loglevel": "warning",
        # Trust X-Forwarded-* from anyone: only safe because Railway's edge is the only way
        # to $PORT. Never run this image where the port is directly reachable.
        "forwarded_allow_ips": "*",
        "proxy_allow_ips": "*",
    }


def run_web(port: int) -> None:  # child process
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "jobpilot.hosted_web.settings")
    from gunicorn.app.base import BaseApplication

    class _App(BaseApplication):
        def load_config(self) -> None:
            for key, value in gunicorn_options(port).items():
                self.cfg.set(key, value)

        def load(self):
            from jobpilot.hosted_web.wsgi import application

            return application

    _App().run()


def run_worker() -> None:  # child process
    import runpy

    runpy.run_module("jobpilot.hosted.worker", run_name="__main__", alter_sys=True)


WORKER_MODULE = "jobpilot.hosted.worker"


def worker_available() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(WORKER_MODULE) is not None
    except (ImportError, ValueError):
        return False


# Telegram's setWebhook accepts only these characters in secret_token.
WEBHOOK_SECRET_RE = re.compile(r"[A-Za-z0-9_-]{1,256}")
KEY_HOWTO = ("python3 -c \"import os,base64;print('k1:'+base64.b64encode(os.urandom(32))"
             ".decode())\"")  # fmt: skip
SECRET_HOWTO = "python3 -c \"import secrets;print(secrets.token_urlsafe(32))\""


def _format_problems(env) -> list[str]:
    """Values that are set but unusable (QS-01): a TOKEN_ENC_KEYS the KeyRing can't parse
    would 500 the first sign-in AFTER the friend granted Google access, and a webhook
    secret Telegram refuses means the bot never hears anything. Names the variable and
    how to make a good value; never echoes the value."""
    from jobpilot.errors import ConfigError
    from jobpilot.hosted.crypto import KeyRing

    out = []
    keys = env.get("TOKEN_ENC_KEYS")
    if keys:
        try:
            KeyRing.parse(keys)
        except ConfigError:
            out.append("TOKEN_ENC_KEYS is malformed: it must be kid:base64(32 random bytes), "
                       f"comma-separated for rotation. Make one with: {KEY_HOWTO}")
    secret = env.get("TELEGRAM_WEBHOOK_SECRET")
    if secret and not WEBHOOK_SECRET_RE.fullmatch(secret):
        out.append("TELEGRAM_WEBHOOK_SECRET may use only A-Z, a-z, 0-9, _ and - (1-256 "
                   f"characters; Telegram refuses anything else). Make one with: {SECRET_HOWTO}")
    return out


def preflight(env: dict | None = None, *, worker: bool = True) -> list[str]:
    """Problems that would make the deploy useless; empty when ready. ``worker=False``
    is ``run --web-only`` (a deploy before the worker module exists)."""
    from jobpilot.hosted import data_root
    from jobpilot.hosted.control import ControlDB

    env = os.environ if env is None else env
    problems = [f"{k} is not set" for k in REQUIRED_ENV if not env.get(k)]
    if worker and not worker_available():
        problems.append(f"worker module missing ({WORKER_MODULE} can't be imported); "
                        "deploy with `jobpilot-hosted run --web-only` until it lands")
    if env.get("JOBPILOT_HOSTED") != "1":
        problems.append("JOBPILOT_HOSTED must be 1")
    if env.get("PUBLIC_BASE_URL") and not env["PUBLIC_BASE_URL"].startswith("https://"):
        problems.append("PUBLIC_BASE_URL must be https://")
    problems += _format_problems(env)
    root = data_root()
    try:
        (root / "users").mkdir(parents=True, exist_ok=True)
        probe = root / ".write-probe"
        probe.write_text("ok")
        probe.unlink()
        ControlDB.open().close()  # creates / migrates control.db
    except OSError as e:
        problems.append(f"the data volume {root} is not writable ({type(e).__name__})")
    return problems


def supervise(children: dict[str, Callable[[], None]], *, grace: float = SHUTDOWN_GRACE,
              stop: threading.Event | None = None) -> int:  # fmt: skip
    """Start every child; return when one exits (code 1) or ``stop`` is set (code 0)."""
    ctx = multiprocessing.get_context("spawn")
    procs = {name: ctx.Process(target=fn, name=name, daemon=False) for name, fn in children.items()}
    for p in procs.values():
        p.start()
    stop = stop or threading.Event()
    code = 0
    while not stop.is_set():
        ready = multiprocessing.connection.wait([p.sentinel for p in procs.values()], timeout=1.0)
        if ready:
            dead = [n for n, p in procs.items() if p.sentinel in ready]
            log.error("child %s exited (code %s); stopping the rest", ",".join(dead),
                      ",".join(str(procs[n].exitcode) for n in dead))  # fmt: skip
            code = 1
            break
    for p in procs.values():
        if p.is_alive():
            p.terminate()  # SIGTERM: gunicorn and the worker both drain on it
    for p in procs.values():
        p.join(grace)
        if p.is_alive():
            p.kill()
            p.join(5)
    return code


@hosted_app.callback()
def _root() -> None:
    """Hosted JobPilot."""


@hosted_app.command("check")
def check_cmd(web_only: bool = typer.Option(False, "--web-only", help="Don't require the worker"),
              ) -> None:  # fmt: skip
    """Check the environment and the data volume, then exit (0 = ready to run)."""
    problems = preflight(worker=not web_only)
    for p in problems:
        typer.echo(f"not ready: {p}")
    if problems:
        raise typer.Exit(2)
    typer.echo("ready")


@hosted_app.command("run")
def run_cmd(
    port: int = typer.Option(None, help="Web port (default: $PORT, else 8000)"),
    skip_preflight: bool = typer.Option(False, help="Start even if the env check fails"),
    web_only: bool = typer.Option(False, "--web-only",
                                  help="Run only the web app (no worker: nothing is processed)"),
) -> None:
    """Run the web app and the worker together; exit if either dies."""
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    problems = preflight(worker=not web_only)
    if problems and not skip_preflight:
        for p in problems:
            log.error("preflight: %s", p)
        raise typer.Exit(2)
    port = port or int(os.environ.get("PORT") or 8000)
    stop = threading.Event()

    def on_signal(signum, _frame):  # noqa: ANN001
        log.info("signal %s: stopping", signum)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    log.info("jobpilot-hosted starting (pid %d, port %d, data %s)", os.getpid(), port,
             Path(os.environ.get("JOBPILOT_DATA") or "/data"))  # fmt: skip
    children: dict[str, Callable[[], None]] = {"web": _Web(port)}
    if web_only:
        log.warning("--web-only: the worker is not running; updates wait in the inbox")
    else:
        children["worker"] = run_worker
    code = supervise(children, stop=stop)
    raise typer.Exit(code)


class _Web:
    """Picklable target for the spawned web child."""

    def __init__(self, port: int) -> None:
        self.port = port

    def __call__(self) -> None:
        run_web(self.port)


def main() -> None:
    hosted_app()
