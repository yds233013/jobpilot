"""``jobpilot serve`` and ``jobpilot service install | uninstall | status``.

One process, three supervised threads:

- **telegram**: long-polls the Bot API and relays the owner's messages / button presses
  to the Assistant (which runs in this thread, with its own providers);
- **pipeline**: every ``poll_interval_minutes`` runs the existing background pipeline
  (``pipeline.run``: sync -> triage -> rules -> drafting tasks, then the digest), so a long
  run never delays a chat reply;
- **notify**: every minute (and right after each pipeline run) sends the morning brief
  and alerts (:mod:`jobpilot.assistant.notify`), and advances background jobs
  (``Assistant.run_jobs``) every ``watched_poll_seconds`` when ``job_kinds_enabled`` has
  any kind. Job texts are held during quiet hours by not ticking then (the engine is
  idempotent and its timers simply fire at the end of quiet hours).

Each thread opens its own SQLite connection. The DB is in WAL mode with a 10 s busy
timeout and every write is a short autocommit/``BEGIN IMMEDIATE`` transaction, so SQLite
itself lets exactly one writer in at a time and readers never block; LLM and Gmail calls
never happen inside a transaction. Pipeline runs never overlap (a lock), and only one
``jobpilot serve`` runs per home (an ``flock`` on ``serve.lock``).

A crash in a thread is logged with its traceback and the thread restarts after a backoff
(1 s doubling to 60 s); the process keeps going. SIGTERM / SIGINT stop it cleanly. A
health line goes to ``~/.jobpilot/logs/serve.log`` every 5 minutes (rotated at 1 MB,
5 files kept). Bot tokens are redacted from every log line.
"""

from __future__ import annotations

import dataclasses
import fcntl
import logging
import logging.handlers
import os
import plistlib
import signal
import sys
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from jobpilot.config import Config, ensure_private_dir, load_config
from jobpilot.errors import AuthError, ConfigError, JobPilotError

log = logging.getLogger("jobpilot.serve")
LABEL = "com.jobpilot.serve"
HEALTH_EVERY = timedelta(minutes=5)
RECHECK_EVERY = timedelta(minutes=5)  # Assistant.recheck_pending from the notify loop
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 5
SHUTDOWN_GRACE = 40.0  # seconds; the plist's ExitTimeOut is a bit longer


# -- logging --------------------------------------------------------------------------------


class RedactTokens(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        from jobpilot.assistant.channels.telegram import redact

        msg = record.getMessage()
        clean = redact(msg)
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if clean != msg:
            record.msg, record.args = clean, None
        return True


def logs_dir(cfg: Config) -> Path:
    return cfg.home / "logs"


def log_path(cfg: Config) -> Path:
    return logs_dir(cfg) / "serve.log"


def setup_logging(cfg: Config, *, stderr: bool = True) -> logging.Handler:
    folder = ensure_private_dir(logs_dir(cfg), dedicated=True)
    path = folder / "serve.log"
    if not path.exists():
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactTokens())
    root = logging.getLogger("jobpilot")
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        if getattr(h, "_jobpilot_serve", False):
            root.removeHandler(h)
            h.close()
    handler._jobpilot_serve = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    if stderr:
        err = logging.StreamHandler()
        err.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        err.addFilter(RedactTokens())
        err._jobpilot_serve = True  # type: ignore[attr-defined]
        root.addHandler(err)
    return handler


# -- scheduling -----------------------------------------------------------------------------


@dataclass
class Scheduler:
    """When the next pipeline run is due. Pure: tests drive it with a fake clock."""

    interval: timedelta
    next_at: datetime | None = None  # None: run as soon as the service starts

    def due(self, now: datetime) -> bool:
        return self.next_at is None or now >= self.next_at

    def ran(self, started: datetime, finished: datetime) -> None:
        # Fixed cadence from the start time; a run longer than the interval is followed
        # immediately by the next one (never by a burst of catch-up runs).
        self.next_at = max(started + self.interval, finished)

    def seconds_until_due(self, now: datetime) -> float:
        return 0.0 if self.next_at is None else max(0.0, (self.next_at - now).total_seconds())


@dataclass
class Health:
    started_at: datetime
    last_run_at: datetime | None = None
    last_run: str = "not yet"
    runs: int = 0
    restarts: Counter = field(default_factory=Counter)
    alive: dict = field(default_factory=dict)  # thread name -> last heartbeat
    channel: object | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def beat(self, name: str, now: datetime) -> None:
        with self.lock:
            self.alive[name] = now

    def line(self, now: datetime) -> str:
        with self.lock:
            beats = " ".join(
                f"{k}={int((now - v).total_seconds())}s" for k, v in sorted(self.alive.items())
            )
            ch = self.channel
            stats = getattr(ch, "stats", {}) if ch is not None else {}
            restarts = ",".join(f"{k}:{v}" for k, v in sorted(self.restarts.items())) or "0"
            return (
                f"health up={int((now - self.started_at).total_seconds())}s "
                f"heartbeat[{beats}] runs={self.runs} last_run={self.last_run} "
                f"updates={stats.get('updates', 0)} handled={stats.get('handled', 0)} "
                f"refused={stats.get('refused', 0)} restarts={restarts}"
            )


class Supervisor:
    """Runs each loop in a thread; a crash is logged and the loop restarted after a
    backoff (1 s doubling to 60 s; reset after 5 healthy minutes)."""

    def __init__(self, stop: threading.Event, health: Health,
                 clock: Callable[[], datetime], *, base_delay: float = 1.0) -> None:  # fmt: skip
        self.stop, self.health, self.clock = stop, health, clock
        self.base_delay = base_delay
        self.threads: list[threading.Thread] = []

    def spawn(self, name: str, target: Callable[[threading.Event], None]) -> threading.Thread:
        t = threading.Thread(target=self._guard, args=(name, target), name=name, daemon=True)
        t.start()
        self.threads.append(t)
        return t

    def _guard(self, name: str, target: Callable[[threading.Event], None]) -> None:
        failures = 0
        while not self.stop.is_set():
            started = self.clock()
            try:
                target(self.stop)
                if self.stop.is_set():
                    return
                log.warning("%s loop returned unexpectedly; restarting", name)
            except Exception:
                log.exception("%s loop crashed; restarting", name)
            self.health.restarts[name] += 1
            if self.clock() - started > timedelta(minutes=5):
                failures = 0
            delay = min(60.0, self.base_delay * 2.0**failures)
            failures += 1
            self.stop.wait(delay)

    def join(self, timeout: float) -> list[str]:
        deadline = datetime.now(UTC) + timedelta(seconds=timeout)
        for t in self.threads:
            t.join(max(0.0, (deadline - datetime.now(UTC)).total_seconds()))
        return [t.name for t in self.threads if t.is_alive()]


# -- the three loops ------------------------------------------------------------------------


def run_pipeline_once(cfg: Config, now: datetime) -> str:
    """One background run, exactly like ``jobpilot run`` (plus the digest)."""
    from jobpilot import cli
    from jobpilot.agent import pipeline
    from jobpilot.agent.digest import build_digest, write_digest
    from jobpilot.profile import load_profile
    from jobpilot.tracker.repo import Tracker

    tracker = Tracker.open(cfg.db_path)
    try:
        with cli.mail_provider(cfg) as mail:
            calendar = cli.make_calendar_provider(cfg)
            llm = cli.make_llm_client(cfg)
            report = pipeline.run(cfg, tracker, mail, calendar, llm, now=now,
                                  profile=load_profile(cfg.home))  # fmt: skip
            digest = build_digest(tracker, report.rc.store, cfg, now=now, run_id=report.run_id)
            write_digest(digest, cfg, now=now, run_id="serve")  # one file per day, refreshed
    finally:
        tracker.close()
    stats = ",".join(f"{k}={v}" for k, v in sorted(report.stats.items())) or "nothing"
    errors = f" errors={len(report.errors)}" if report.errors else ""
    return f"{report.run_id} {stats}{errors} cost=${report.cost_usd:.4f}"


AUTH_TEXT = ("I can't read your Gmail right now: the Google sign-in expired. On your Mac, "
             "run `jobpilot auth` and I'll pick up where I left off.")  # fmt: skip


@dataclass
class PipelineLoop:
    cfg: Config
    scheduler: Scheduler
    health: Health
    runner: Callable[[Config, datetime], str] = run_pipeline_once
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    after_run: Callable[[], None] = lambda: None
    on_auth_error: Callable[[datetime], None] = lambda now: None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def step(self) -> bool:
        """Run the pipeline if it is due. True if it ran (even if it failed)."""
        now = self.clock()
        self.health.beat("pipeline", now)
        if not self.scheduler.due(now) or not self._lock.acquire(blocking=False):
            return False
        try:
            try:
                summary = self.runner(self.cfg, now)
                log.info("pipeline run: %s", summary)
                self.health.last_run = "ok"
            except AuthError as e:
                log.error("pipeline: Google sign-in problem: %s", e)
                self.health.last_run = "auth_expired"
                self.on_auth_error(now)
            except Exception:
                log.exception("pipeline run failed")
                self.health.last_run = "failed"
            self.health.runs += 1
            self.health.last_run_at = now
            self.scheduler.ran(now, self.clock())
        finally:
            self._lock.release()
        try:
            self.after_run()
        except Exception:
            log.exception("after-run hook failed")
        return True

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.step()
            stop.wait(min(30.0, max(1.0, self.scheduler.seconds_until_due(self.clock()))))


# -- the service ----------------------------------------------------------------------------


def make_transcriber():
    """Voice notes on, when faster-whisper and its model are already on this machine
    (never downloads); None: voice off (the channel says to type instead)."""
    from jobpilot import voice

    return voice.VoiceNotes() if voice.model_on_disk() else None


def backlog_path(cfg: Config):
    """Where the Telegram channel keeps replies an outage held back (a private file)."""
    return cfg.home / "telegram_backlog.json"


def make_assistant(cfg: Config):
    """The real Assistant. It builds its Gmail/Calendar/LLM clients lazily, so a missing
    Google token shows up as a reply in chat instead of the bot going silent."""
    from jobpilot.scheduling.assistant import SchedulingAssistant

    # the regular Assistant plus recruiting commands/buttons and the recruit job, plus the
    # calendar assistant (scheduling links, calendar views, interview reminders)
    return SchedulingAssistant(cfg, tracker_path=cfg.db_path, clock=lambda: datetime.now(UTC))


class OwnerBoundAssistant:
    """Relays to an Assistant built for the current owner; rebuilt when pairing changes
    the owner (A's Assistant reads ``telegram_owner_chat_id`` once, at construction)."""

    def __init__(self, cfg: Config, factory: Callable[[Config], object],
                 owner: Callable[[], str]) -> None:  # fmt: skip
        self.cfg, self.factory, self.owner = cfg, factory, owner
        self._for: str | None = None
        self._delegate = None

    def _current(self):
        owner = self.owner()
        if self._delegate is None or owner != self._for:
            self.close()
            cfg = dataclasses.replace(self.cfg, telegram_owner_chat_id=owner)
            self._delegate = self.factory(cfg)
            self._for = owner
        return self._delegate

    def handle_message(self, chat_id: str, text: str) -> list:
        return self._current().handle_message(chat_id, text)

    def handle_button(self, chat_id: str, data: str) -> list:
        return self._current().handle_button(chat_id, data)

    def handle_voice(self, chat_id: str, transcript) -> list:
        return self._current().handle_voice(chat_id, transcript)

    def voice_contacts(self) -> tuple[str, ...]:
        contacts = getattr(self._current(), "voice_contacts", None)
        return tuple(contacts()) if callable(contacts) else ()

    def mark_delivered(self, action_ids) -> list:
        mark = getattr(self._current(), "mark_delivered", None)
        return mark(action_ids) if callable(mark) else []

    def save_turn_trace(self, chat_id: str, trace, replies):
        save = getattr(self._current(), "save_turn_trace", None)
        return save(chat_id, trace, replies) if callable(save) else None

    def close(self) -> None:
        delegate, self._delegate = self._delegate, None
        close = getattr(delegate, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                log.exception("closing the assistant failed")


class Service:
    def __init__(
        self,
        cfg: Config,
        *,
        api_factory: Callable[[str], object] | None = None,
        assistant_factory: Callable[[Config], object] = make_assistant,
        pipeline_runner: Callable[[Config, datetime], str] = run_pipeline_once,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        notify_every: float = 60.0,
        transcriber_factory: Callable[[], object] = make_transcriber,
        channel: str = "telegram",
        imessage_factory: Callable[..., object] | None = None,
    ) -> None:
        from jobpilot.assistant.channels.telegram_setup import (
            PairingStore,
            load_token,
            make_api,
        )

        if channel not in ("telegram", "imessage"):
            raise ConfigError(f"unknown channel {channel!r} (telegram or imessage)")
        self.channel_kind = channel
        self.cfg, self.clock = cfg, clock
        self.stop = threading.Event()
        self.wake_notifier = threading.Event()
        self.health = Health(started_at=clock())
        self.supervisor = Supervisor(self.stop, self.health, clock)
        if channel == "imessage":  # iMessage on this Mac instead of Telegram (no bot token)
            from jobpilot.assistant.channels import imessage

            self.api = None
            self.pairing = imessage.FixedOwner()
            self.imessage_factory = imessage_factory or imessage.make_channel
        else:
            self.api = (api_factory or make_api)(load_token(cfg))
            self.pairing = PairingStore(cfg)
        self.assistant_factory = assistant_factory
        self.transcriber_factory = transcriber_factory
        self.notify_every = notify_every
        self.pipeline = PipelineLoop(
            cfg, Scheduler(timedelta(minutes=cfg.poll_interval_minutes)), self.health,
            runner=pipeline_runner, clock=clock, after_run=self.wake_notifier.set,
            on_auth_error=self._auth_alert,
        )  # fmt: skip
        self._auth_alerts: list[datetime] = []
        self.channel = None
        self._rechecked_at: datetime | None = None
        self._jobs_at: datetime | None = None

    # telegram thread
    def telegram_loop(self, stop: threading.Event) -> None:
        from jobpilot.assistant.channels.telegram import TelegramChannel

        # Built in this thread: the Assistant's SQLite connection lives here.
        assistant = OwnerBoundAssistant(self.cfg, self.assistant_factory, self.pairing.owner)
        try:
            try:
                transcriber = self.transcriber_factory()
            except Exception:  # noqa: BLE001 - voice off, the bot still runs
                log.exception("voice transcription unavailable")
                transcriber = None
            self.channel = TelegramChannel(self.api, assistant, self.pairing, clock=self.clock,
                                           transcriber=transcriber,
                                           backlog_path=backlog_path(self.cfg))  # fmt: skip
            self.channel.heartbeat = lambda: self.health.beat("telegram", self.clock())
            self.health.channel = self.channel
            self.channel.run(stop)
        finally:
            assistant.close()

    # imessage thread (``--channel imessage``): same Assistant, Messages.app as the channel
    def imessage_loop(self, stop: threading.Event) -> None:
        assistant = OwnerBoundAssistant(self.cfg, self.assistant_factory, self.pairing.owner)
        try:
            self.channel = self.imessage_factory(self.cfg, assistant, clock=self.clock)
            self.channel.heartbeat = lambda: self.health.beat("imessage", self.clock())
            self.health.channel = self.channel
            self.channel.run(stop)
        finally:
            assistant.close()

    # notify thread
    def _notifier(self, conn):
        from jobpilot.assistant.notify import Notifier

        if self.channel_kind == "imessage":
            channel = self.channel or self.imessage_factory(self.cfg, _NoAssistant())
        else:
            from jobpilot.assistant.channels.telegram import TelegramChannel

            channel = self.channel or TelegramChannel(self.api, _NoAssistant(), self.pairing,
                                                      backlog_path=backlog_path(self.cfg))

        def pending() -> list:  # once a day, for the brief
            assistant = self.assistant_factory(self.cfg)
            try:
                return assistant.pending_actions()
            finally:
                close = getattr(assistant, "close", None)
                if callable(close):
                    close()

        return Notifier(self.cfg, conn, channel.deliver_to_owner, owner=self.pairing.owner,
                        pending_actions=pending)  # fmt: skip

    def notify_loop(self, stop: threading.Event) -> None:
        from jobpilot.tracker import db

        conn = db.connect(self.cfg.db_path)
        try:
            notifier = self._notifier(conn)
            while not stop.is_set():
                now = self.clock()
                self.health.beat("notify", now)
                while self._auth_alerts:
                    at = self._auth_alerts.pop(0)
                    key = f"system:auth:{at.astimezone(self.cfg.tz).date().isoformat()}"
                    notifier.system_alert(key, AUTH_TEXT, now)
                res = notifier.tick(now)
                self._recheck_pending(now, notifier)
                self._run_jobs(now, notifier)
                if res.sent or res.brief or res.queued:
                    log.info("notify: sent=%s brief=%s queued=%s deferred=%s",
                             res.sent, res.brief, res.queued, res.deferred)  # fmt: skip
                self.wake_notifier.wait(self.notify_every)
                self.wake_notifier.clear()
        finally:
            conn.close()

    def _recheck_pending(self, now: datetime, notifier) -> None:
        """Every RECHECK_EVERY: settle unconfirmed sends (Assistant.recheck_pending) and
        text the owner what was found. Never sends mail; never fails the loop."""
        if self._rechecked_at is not None and now - self._rechecked_at < RECHECK_EVERY:
            return
        self._rechecked_at = now
        owner = self.pairing.owner()
        if not owner:
            return
        assistant = None
        try:
            assistant = self.assistant_factory(
                dataclasses.replace(self.cfg, telegram_owner_chat_id=owner))
            recheck = getattr(assistant, "recheck_pending", None)
            updates = recheck() if callable(recheck) else []
            if updates:
                notifier.deliver(updates)
        except Exception:  # noqa: BLE001 - retried next time
            log.exception("re-checking unconfirmed sends failed")
        finally:
            close = getattr(assistant, "close", None)
            if callable(close):
                close()

    def _run_jobs(self, now: datetime, notifier) -> None:
        """Advance due jobs (``Assistant.run_jobs``) and text the owner what they need.
        Off unless ``job_kinds_enabled``; skipped in quiet hours; never fails the loop."""
        from jobpilot.assistant.notify import in_quiet_hours

        if not self.cfg.job_kinds_enabled:
            return
        every = timedelta(seconds=max(10, self.cfg.watched_poll_seconds))
        if self._jobs_at is not None and now - self._jobs_at < every:
            return
        owner = self.pairing.owner()
        if not owner or in_quiet_hours(now.astimezone(self.cfg.tz), self.cfg.quiet_hours):
            return
        self._jobs_at = now
        assistant = None
        try:
            assistant = self.assistant_factory(
                dataclasses.replace(self.cfg, telegram_owner_chat_id=owner))
            from jobpilot.assistant.api import delivered_action_ids

            run = getattr(assistant, "run_jobs", None)
            mark = getattr(assistant, "mark_delivered", None)
            from jobpilot.relationships.engine import run_due_safe

            for m in [*(run(now) if callable(run) else []), *run_due_safe(assistant, now)]:
                notifier.deliver([m])  # raises if Telegram didn't take it: nothing marked
                ids = delivered_action_ids([m])
                if ids and callable(mark):
                    mark(ids)  # only now can that preview be approved
        except Exception:  # noqa: BLE001 - the next tick retries; the engine is idempotent
            log.exception("running background jobs failed")
        finally:
            close = getattr(assistant, "close", None)
            if callable(close):
                close()

    def _auth_alert(self, now: datetime) -> None:
        self._auth_alerts.append(now)

    def start(self) -> None:
        if self.channel_kind == "imessage":
            self.supervisor.spawn("imessage", self.imessage_loop)
        else:
            self.supervisor.spawn("telegram", self.telegram_loop)
        self.supervisor.spawn("pipeline", self.pipeline.run)
        self.supervisor.spawn("notify", self.notify_loop)

    def shutdown(self, timeout: float = SHUTDOWN_GRACE) -> list[str]:
        self.stop.set()
        self.wake_notifier.set()
        return self.supervisor.join(timeout)

    def serve_forever(self) -> None:
        self.start()
        log.info("jobpilot serve started (pid %d); %s", os.getpid(), self.health.line(self.clock()))
        while not self.stop.wait(HEALTH_EVERY.total_seconds()):
            log.info(self.health.line(self.clock()))
        stuck = self.shutdown()
        log.info("jobpilot serve stopped%s", f" (still running: {stuck})" if stuck else "")


class _NoAssistant:
    def handle_message(self, chat_id, text):
        return []

    def handle_button(self, chat_id, data):
        return []


# -- single instance ------------------------------------------------------------------------


def lock_path(cfg: Config) -> Path:
    return cfg.home / "serve.lock"


class AlreadyRunning(JobPilotError):
    pass


def acquire_lock(cfg: Config):
    fd = os.open(lock_path(cfg), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise AlreadyRunning("jobpilot serve is already running for this home") from None
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    return fd


def is_running(cfg: Config) -> bool:
    if not lock_path(cfg).exists():
        return False
    fd = os.open(lock_path(cfg), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


# -- launchd --------------------------------------------------------------------------------


def launch_agents_dir() -> Path:
    """Module-level so tests can point it at a tmp dir."""
    return Path.home() / "Library" / "LaunchAgents"


def plist_path(agents_dir: Path | None = None) -> Path:
    return (agents_dir or launch_agents_dir()) / f"{LABEL}.plist"


def program_arguments() -> list[str]:
    script = Path(sys.executable).parent / "jobpilot"
    if script.exists():
        return [str(script), "serve"]
    return [sys.executable, "-c", "from jobpilot.cli import app; app()", "serve"]


def render_plist(cfg: Config, *, program: list[str], api_key: str | None = None) -> bytes:
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "JOBPILOT_HOME": str(cfg.home)}
    if api_key:
        env["ANTHROPIC_API_KEY"] = api_key
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": program,
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},  # restart after a crash, not after a stop
        "ThrottleInterval": 30,
        "ExitTimeOut": int(SHUTDOWN_GRACE) + 5,
        "LimitLoadToSessionType": "Aqua",
        "WorkingDirectory": str(cfg.home),
        "StandardOutPath": str(logs_dir(cfg) / "launchd.out.log"),
        "StandardErrorPath": str(logs_dir(cfg) / "launchd.err.log"),
        "EnvironmentVariables": env,
    })  # fmt: skip


def redact_plist(xml: bytes, api_key: str | None) -> str:
    text = xml.decode("utf-8")
    if api_key:
        text = text.replace(api_key, f"{api_key[:7]}...(hidden, {len(api_key)} characters)")
    return text


def write_plist(path: Path, xml: bytes, *, private: bool) -> None:
    from jobpilot.config import write_private_file

    path.parent.mkdir(parents=True, exist_ok=True)
    write_private_file(path, xml.decode("utf-8"))
    if not private:
        path.chmod(0o644)


def service_status_lines(cfg: Config, agents_dir: Path | None = None) -> list[str]:
    path = plist_path(agents_dir)
    lines = [f"Login service: {'installed at ' + str(path) if path.exists() else 'not installed'}"]
    lines.append(f"jobpilot serve: {'running' if is_running(cfg) else 'not running'}")
    last = last_health_line(cfg)
    if last:
        lines.append(f"Last health line: {last}")
    return lines


def last_health_line(cfg: Config) -> str | None:
    path = log_path(cfg)
    if not path.exists():
        return None
    try:
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size - 64_000))
            tail = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(tail):
        if " health up=" in line:
            return line.strip()
    return None


# -- CLI ------------------------------------------------------------------------------------

service_app = typer.Typer(no_args_is_help=True, help="Run jobpilot serve at login (macOS).")
console = Console()


def _cfg() -> Config:
    try:
        return load_config()
    except JobPilotError as e:
        console.print(f"[red]Error:[/red] {escape(str(e))}")
        raise typer.Exit(1) from None


def serve_cmd(
    channel: str = typer.Option("telegram", "--channel",
                                help="telegram, or imessage (this Mac's Messages.app)"),
) -> None:
    """Run the assistant: Telegram chat, background mail checks, and proactive texts."""
    cfg = _cfg()
    if channel == "imessage" and not _imessage_ready(cfg):
        raise typer.Exit(1)
    setup_logging(cfg)
    try:
        fd = acquire_lock(cfg)
    except AlreadyRunning as e:
        console.print(f"[red]Error:[/red] {escape(str(e))}")
        raise typer.Exit(1) from None
    try:
        try:
            service = Service(cfg, channel=channel)
        except JobPilotError as e:
            console.print(f"[red]Error:[/red] {escape(str(e))}")
            raise typer.Exit(1) from None
        if channel == "telegram" and not cfg.telegram_owner_chat_id:
            console.print("No phone paired yet: run `jobpilot telegram setup` (the code it "
                          "prints also works while this runs).")  # fmt: skip

        def on_signal(signum, _frame):  # noqa: ANN001
            log.info("signal %s: shutting down", signal.Signals(signum).name)
            service.stop.set()

        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)
        console.print(f"JobPilot is running. Logs: {escape(str(log_path(cfg)))}. Ctrl-C to stop.")
        service.serve_forever()
    finally:
        os.close(fd)


def _imessage_ready(cfg: Config) -> bool:
    """A handle is set and both macOS permissions are granted; else print what to do."""
    from jobpilot.assistant.channels import imessage

    try:
        handle = imessage.load_handle(cfg)
    except JobPilotError as e:
        console.print(f"[red]Error:[/red] {escape(str(e))}")
        return False
    if not handle:
        console.print("No iMessage handle yet: run `jobpilot imessage setup --handle "
                      "+14155550100` (your phone number or Apple ID email).")  # fmt: skip
        return False
    problems = imessage.permission_problems(imessage.ChatDB(handle), imessage.Messenger(handle))
    for p in problems:
        console.print(escape(p), highlight=False)
        console.print()
    return not problems


@service_app.command("install")
def install_cmd(
    yes: bool = typer.Option(False, "--yes", help="Write the file (without it: only show it)"),
    with_api_key: bool = typer.Option(
        False,
        "--with-api-key",
        help="Copy ANTHROPIC_API_KEY from this shell into the plist (file becomes mode 600)",
    ),
) -> None:
    """Start `jobpilot serve` at login with a launchd agent (shows the file first)."""
    cfg = _cfg()
    key = os.environ.get("ANTHROPIC_API_KEY", "") if with_api_key else ""
    if with_api_key and not key:
        console.print("[red]Error:[/red] ANTHROPIC_API_KEY is not set in this shell")
        raise typer.Exit(1)
    xml = render_plist(cfg, program=program_arguments(), api_key=key or None)
    path = plist_path()
    console.print(f"This will write {escape(str(path))}"
                  f"{' (mode 600)' if key else ''}:\n")  # fmt: skip
    console.print(escape(redact_plist(xml, key or None)), highlight=False, markup=False)
    if not key:
        console.print("Note: no ANTHROPIC_API_KEY in the file, so the service can't call the "
                      "LLM unless launchd has it. Add --with-api-key to include it.")  # fmt: skip
    if not yes:
        console.print("\nNothing written. Re-run with --yes to write it.")
        raise typer.Exit(0)
    write_plist(path, xml, private=bool(key))
    ensure_private_dir(logs_dir(cfg), dedicated=True)
    console.print(f"\n[green]Written[/green] {escape(str(path))}. It starts at your next login. "
                  "To start it now, run:\n\n"
                  f"    launchctl bootstrap gui/$(id -u) {escape(str(path))}\n")  # fmt: skip


@service_app.command("uninstall")
def uninstall_cmd() -> None:
    """Remove the launchd agent (stop it first with the command shown)."""
    path = plist_path()
    if not path.exists():
        console.print("Not installed.")
        return
    console.print("To stop the running service, run:\n\n"
                  f"    launchctl bootout gui/$(id -u)/{LABEL}\n")  # fmt: skip
    path.unlink()
    console.print(f"Removed {escape(str(path))}. It will not start at login any more.")


@service_app.command("status")
def status_cmd() -> None:
    """Installed? Running? Last health line."""
    cfg = _cfg()
    for line in service_status_lines(cfg):
        console.print(escape(line), highlight=False)
