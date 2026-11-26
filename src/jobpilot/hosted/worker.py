"""The hosted worker: ``python -m jobpilot.hosted.worker`` (B's supervisor runs it).

Threads:

* **ingress** (every second): claim ``telegram_updates`` (2-minute lease; at most one per
  user, in update_id order) and hand each to the per-user serial executor's *chat* lane.
* **scheduler** (every 30 s): users due a pipeline run (active, auth ok, under budget,
  oldest due first) -> *background* lane: pipeline, then ``run_jobs``, then notify. Every
  60 s each linked user also gets a *minute* tick on the background lane: the
  watched-thread poll (review change 12: an incremental ``history.list`` for users with a
  ``waiting_reply`` job, then ``run_jobs``), re-checks of unconfirmed sends, held messages,
  and ``Notifier.tick``. Every 5 minutes the unapproved-send alarm runs (16b). Every
  ``recruit_every`` (10 min), at a per-user offset, each linked user gets a *recruit*
  unit (recruiting's sweep, answers, saved searches, follow-ups) on its own lane, at
  most ``recruit_slots`` (1) at a time across users, under the user's background lease.
* **keeper** (every 30 s): renews the control-DB leases this process holds.

The executor (:class:`SerialExecutor`) has 8 slots; background work may use at most 3,
so chat always has room. Each user has two serial lanes, ``chat`` (one update at a time,
in order) and ``background`` (one tick at a time), mirrored by ``control.user_leases``
so a second process (or a crashed one's leftovers) can never overlap a lane. A chat reply
does not wait behind that user's pipeline run (as with local ``jobpilot serve``, both are
safe on one SQLite file); a delete holds both lanes.

Every unit of work runs as ``open_tenant -> tenant_scope -> fresh Assistant/providers ->
close``. Nothing here caches user data across units. Crash safety: an update whose
worker died is claimed again after its lease runs out; its staged replies
(:mod:`jobpilot.hosted.outbox`) are posted instead of running the Assistant again.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import itertools
import json
import logging
import os
import random
import re
import secrets
import shutil
import signal
import threading
import traceback
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from jobpilot.errors import AuthError, JobPilotError
from jobpilot.hosted import data_root
from jobpilot.hosted.control import (
    ControlDB,
    install_guard_audit,
)
from jobpilot.hosted.outbox import ChannelPoster, Outbox, Poster
from jobpilot.hosted.tenancy import (
    TenantContext,
    TenantMismatch,
    check_tenant_path,
    install_path_guard,
    open_tenant,
    open_tenant_db,
    read_tenant_db,
    require_tenant,
    tenant_home,
    tenant_scope,
)

log = logging.getLogger("jobpilot.hosted.worker")


@dataclass(frozen=True)
class Settings:
    slots: int = 8
    background_slots: int = 3
    poll_slots: int = 2
    recruit_slots: int = 1  # recruiting's sweep / saved searches / follow-ups, all users
    # each linked user's recruiting unit runs once per recruit_every, at a minute of its
    # own (a hash of the user id), so tenants' sweeps don't all start together
    recruit_every: timedelta = timedelta(minutes=10)
    ingress_every: float = 1.0
    scheduler_every: float = 30.0
    minute_every: timedelta = timedelta(seconds=60)  # watched poll + notify, per user
    pipeline_interval: timedelta = timedelta(minutes=15)
    pipeline_jitter: timedelta = timedelta(minutes=2)
    lease_ttl: timedelta = timedelta(minutes=2)  # renewed every keeper_every while held
    keeper_every: float = 30.0
    recheck_every: timedelta = timedelta(minutes=5)
    alarm_every: timedelta = timedelta(minutes=5)
    refusal_every: timedelta = timedelta(minutes=10)
    # first sync (review change 7): the brief comes from the newest messages of the last
    # days; backfill stays bounded. Later runs drain at most run_limit per run.
    first_sync_since_days: int = 14
    first_sync_max_messages: int = 150
    first_sync_limit: int = 40
    first_sync_drain_days: int = 7
    run_limit: int = 50
    shutdown_grace: float = 40.0


# -- the per-user serial executor --------------------------------------------------------------


class SerialExecutor:
    """A pool of ``slots`` threads running callables per ``(user_id, lane)``, strictly one
    at a time and in submission order within a lane. ``chat`` lanes are always scheduled
    first; the light 60 s ``poll`` ticks (watched threads, jobs, notify) have their own
    ``poll_slots`` so pipeline runs (``background``, at most ``background_slots``, e.g. a
    burst of first syncs) can never starve them, and recruiting's ``recruit`` units (the
    daily sweep, saved searches, follow-ups: web searches, possibly minutes long) get at
    most ``recruit_slots``, so they never take the poll or pipeline threads. A ``key``
    that is already queued or running is not queued again (a re-claimed update, a tick
    that is still going)."""

    LANES = ("chat", "background", "poll", "recruit")
    ORDER = ("poll", "background", "recruit")  # after chat, in this order, each capped

    def __init__(self, slots: int = 8, background_slots: int = 3, poll_slots: int = 2,
                 recruit_slots: int = 1) -> None:  # fmt: skip
        self.slots, self.background_slots = slots, min(background_slots, slots)
        self.poll_slots = min(poll_slots, slots)
        self.recruit_slots = min(recruit_slots, slots)
        self._caps = {"background": self.background_slots, "poll": self.poll_slots,
                      "recruit": self.recruit_slots}  # fmt: skip
        self._pool = ThreadPoolExecutor(slots, thread_name_prefix="jp-unit")
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._queues: dict[tuple[str, str], deque] = {}
        self._running: set[tuple[str, str]] = set()
        self._keys: dict[str, str] = {}  # queued or running key -> lane
        self._busy = dict.fromkeys(self.ORDER, 0)  # running units per capped lane
        self._seq = itertools.count()
        self._closed = False

    def submit(self, user_id: str, lane: str, key: str, fn: Callable[[], None]) -> bool:
        if lane not in self.LANES:
            raise ValueError(f"unknown lane {lane!r}")
        with self._lock:
            if self._closed or key in self._keys:
                return False
            self._keys[key] = lane
            self._queues.setdefault((user_id, lane), deque()).append((next(self._seq), key, fn))
            self._pump()
        return True

    def _pump(self) -> None:  # under the lock
        while len(self._running) < self.slots:
            ready = [(q[0][0], lk) for lk, q in self._queues.items()
                     if q and lk not in self._running]  # fmt: skip
            chat = sorted(r for r in ready if r[1][1] == "chat")
            lk = chat[0][1] if chat else None
            for lane in () if lk is not None else self.ORDER:
                waiting = sorted(r for r in ready if r[1][1] == lane)
                if waiting and self._busy[lane] < self._caps[lane]:
                    lk = waiting[0][1]
                    break
            if lk is None:
                return
            _, key, fn = self._queues[lk].popleft()
            self._running.add(lk)
            if lk[1] in self._busy:
                self._busy[lk[1]] += 1
            self._pool.submit(self._run, lk, key, fn)

    def _run(self, lk: tuple[str, str], key: str, fn: Callable[[], None]) -> None:
        try:
            fn()
        except BaseException:  # noqa: BLE001 - one unit never takes the pool down
            log.exception("unit %s failed", key.split(":", 1)[0])
        finally:
            with self._lock:
                self._running.discard(lk)
                self._keys.pop(key, None)
                if lk[1] in self._busy:
                    self._busy[lk[1]] -= 1
                if not self._queues.get(lk):
                    self._queues.pop(lk, None)
                self._pump()
                self._idle.notify_all()

    def pending(self, lane: str | None = None) -> int:
        with self._lock:
            return sum(len(q) for (_, ln), q in self._queues.items() if lane in (None, ln)) + sum(
                1 for (_, ln) in self._running if lane in (None, ln))  # fmt: skip

    def busy(self, key: str) -> bool:
        with self._lock:
            return key in self._keys

    def wait_idle(self, timeout: float | None = None, *, lane: str | None = None) -> bool:
        """Until nothing is queued or running (on ``lane``, or at all)."""
        with self._lock:
            return self._idle.wait_for(
                lambda: not any(lane in (None, ln) for ln in self._keys.values()), timeout
            )

    def shutdown(self, timeout: float | None = None) -> bool:
        """Stop taking work, let what is queued finish (up to ``timeout``)."""
        with self._lock:
            self._closed = True
        done = self.wait_idle(timeout)
        self._pool.shutdown(wait=done, cancel_futures=not done)
        return done


# -- defaults that touch the real Assistant / pipeline / Telegram -----------------------------


def make_assistant(cfg, *, control: ControlDB | None = None):
    """The tenant's chat. With the control DB (the Worker binds its own), hosted users get
    the recruiting assistant (:mod:`jobpilot.hosted.recruiting`: per-tenant state, spend
    on the tenant's budget); ``HOSTED_RECRUITING=0`` or no control DB: the core one."""
    if control is not None:
        from jobpilot.hosted.recruiting import make_hosted_assistant

        return make_hosted_assistant(cfg, control=control)
    from jobpilot.assistant.api import Assistant

    return Assistant(cfg, tracker_path=cfg.db_path, clock=lambda: datetime.now(UTC))


def make_channel(api, assistant, chat_id: str, sink, *, transcriber=None):
    """B's channel for one linked user: the owner is the chat from telegram_links, and
    replies go to ``sink`` (the Outbox) instead of straight to Telegram."""
    from jobpilot.assistant.channels.telegram import LinkedChat, TelegramChannel

    return TelegramChannel(api, assistant, LinkedChat(chat_id), sink=sink,
                           transcriber=transcriber)  # fmt: skip


def run_pipeline(ctx: TenantContext, now: datetime, *, first_sync: bool, settings: Settings,
                 google_email: str | None = None) -> str:  # fmt: skip
    """One background run for the tenant (``jobpilot run`` plus the digest), with the
    first-sync caps; the mailbox must be the user's own Google account."""
    from jobpilot import cli
    from jobpilot.agent import pipeline
    from jobpilot.agent.digest import build_digest, write_digest
    from jobpilot.profile import load_profile
    from jobpilot.tracker.repo import Tracker

    cfg = ctx.cfg
    if first_sync:
        cfg = dataclasses.replace(cfg, full_sync_max_messages=settings.first_sync_max_messages)
    tracker = Tracker(open_tenant_db(ctx))
    try:
        with cli.mail_provider(cfg) as mail:
            profile = getattr(mail, "profile", None)
            if google_email and callable(profile):
                address = str((profile() or {}).get("emailAddress", "")).lower()
                if address != google_email.lower():
                    raise TenantMismatch("the Google token is for another mailbox")
            calendar = cli.make_calendar_provider(cfg)
            llm = cli.make_llm_client(cfg)
            extra = first_sync_drain(pipeline.run, settings) if first_sync else {}
            report = pipeline.run(
                cfg, tracker, mail, calendar, llm, now=now,
                since_days=settings.first_sync_since_days if first_sync else 30,
                limit=settings.first_sync_limit if first_sync else settings.run_limit,
                profile=load_profile(cfg.home), **extra,
            )  # fmt: skip
            digest = build_digest(tracker, report.rc.store, cfg, now=now, run_id=report.run_id)
            write_digest(digest, cfg, now=now, run_id="serve")
    finally:
        tracker.close()
    stats = ",".join(f"{k}={v}" for k, v in sorted(report.stats.items())) or "nothing"
    return f"{report.run_id} {stats} errors={len(report.errors)} cost=${report.cost_usd:.4f}"


def first_sync_drain(run, settings: Settings) -> dict:
    """The first-sync drain order (review change 7, QA-11), passed to ``pipeline.run``:
    ``newest_first=True`` (drain the queue newest internal date first) and
    ``drain_days=7`` (the first brief reads only the last 7 days; the listing itself
    still backfills ``first_sync_since_days`` / ``first_sync_max_messages``). J owns the
    order inside ``pipeline.run``; each keyword is passed only once it accepts it."""
    import inspect

    params = inspect.signature(run).parameters
    wanted = {"newest_first": True, "drain_days": settings.first_sync_drain_days}
    return {k: v for k, v in wanted.items() if k in params}


def poll_watched(ctx: TenantContext, assistant, now: datetime) -> bool:
    """Change 12: when a ``waiting_reply`` job watches a thread, sync the mailbox now
    (``history.list``, 2 quota units, queues new mail for the next pipeline run) so
    ``run_jobs`` sees a counterparty's reply within a minute. False when nothing is
    watched (no Google call at all)."""
    from jobpilot.assistant.jobs import watched_thread_ids
    from jobpilot.sync import sync_mailbox

    if not watched_thread_ids(assistant.tracker.conn):
        return False
    sync_mailbox(assistant.mail, assistant.tracker, full_sync_days=7,
                 max_full_results=ctx.cfg.full_sync_max_messages, now=now)  # fmt: skip
    return True


CONFIG_TEMPLATE = """# Written by the JobPilot hosted worker for {user_id}.
user_email = {email}
timezone = {tz}
daily_usd_cap = {cap}
hosted_mode = true
# Phase 2 drafting is founder-only; friends get replies through the chat (review 11).
agent_drafting_enabled = false
job_kinds_enabled = ["schedule_meeting"]
"""


def materialize_home(control: ControlDB, user_id: str, root: Path | None = None) -> bool:
    """Create the user's folder and ``config.toml`` from the ``users`` row when missing.
    Never overwrites one (``import-home`` copies the founder's). Runs under the user's
    background lease, and only for an active user, so it can't race a delete. True when
    it wrote something."""
    user = control.get_user(user_id)
    if user is None or user.status != "active":
        return False
    home = tenant_home(user_id, root)
    cfg_path = home / "config.toml"
    if cfg_path.is_file():
        return False
    from jobpilot.config import ensure_private_dir, write_private_file

    ensure_private_dir(home, dedicated=True)
    write_private_file(cfg_path, CONFIG_TEMPLATE.format(
        user_id=user_id, email=json.dumps(user.google_email), tz=json.dumps(user.timezone),
        cap=float(user.daily_usd_cap),
    ))  # fmt: skip
    return True


# -- logs: ids and codes only -------------------------------------------------------------------

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


class HostedLogFilter(logging.Filter):
    """Every hosted log line (architecture §4, change 15): bot tokens redacted, email
    addresses hashed, exception arguments reduced to their class name, and tracebacks to
    ``<Type> at file:line <- file:line``: an exception's message can quote mail, model
    output or a search built from a subject, so it never reaches stdout."""

    def filter(self, record: logging.LogRecord) -> bool:
        from jobpilot.assistant.channels.telegram import redact

        if getattr(record, "_jobpilot_scrubbed", False):
            return True  # one record, several handlers: scrubbed once
        record._jobpilot_scrubbed = True
        if record.exc_info and record.exc_info[0] is not None:
            record.exc_text = _frames_only(record.exc_info[1])
        elif record.exc_text:
            record.exc_text = "(traceback withheld)"
        record.exc_info = None
        record.stack_info = None
        args = record.args
        if isinstance(args, tuple):
            args = tuple(type(a).__name__ if isinstance(a, BaseException) else a for a in args)
        try:
            msg = str(record.msg) % args if args else str(record.msg)
        except (TypeError, ValueError):
            msg = str(record.msg)
        record.msg = _EMAIL.sub(lambda m: f"<email:{_short_hash(m.group())}>", redact(msg))
        record.args = None
        return True


def _short_hash(value: str) -> str:
    import hashlib

    return hashlib.sha256(value.lower().encode()).hexdigest()[:8]


def _frames_only(exc: BaseException | None) -> str:
    parts, seen = [], 0
    while exc is not None and seen < 4:
        frames = traceback.extract_tb(exc.__traceback__)[-6:]
        where = " <- ".join(f"{Path(f.filename).name}:{f.lineno}" for f in reversed(frames))
        parts.append(f"{type(exc).__name__} at {where or '?'}")
        exc, seen = exc.__cause__ or exc.__context__, seen + 1
    return "; caused by ".join(parts)


def install_log_scrubber(handlers=None) -> HostedLogFilter:
    """Put :class:`HostedLogFilter` FIRST on ``handlers`` (default: every handler of the
    root and of every configured logger), so no other filter formats a record's raw
    arguments or traceback before it is scrubbed."""
    f = HostedLogFilter()
    if handlers is None:
        loggers = [logging.getLogger()] + [
            lg for lg in logging.Logger.manager.loggerDict.values()
            if isinstance(lg, logging.Logger)]  # fmt: skip
        handlers = {h for lg in loggers for h in lg.handlers}
    for h in handlers:
        h.filters.insert(0, f)
    return f


BROKEN_ACCOUNT = ("Something is wrong with your account settings on my side. I've flagged "
                  "it; nothing was read or sent.")  # fmt: skip
GLOBAL_CAP_TEXT = ("JobPilot ops: the global daily AI budget is spent, so all LLM work is "
                   "paused until the UTC day {day} ends. Buttons and `send N` still work. "
                   "Raise GLOBAL_DAILY_USD_CAP to resume sooner.")  # fmt: skip
DELETED_TEXT = ("Done: everything JobPilot had about you is deleted, and its access to your "
                "Google account is revoked. Drafts I created stay in your Gmail Drafts "
                "folder. Thanks for trying JobPilot.")  # fmt: skip


def _out(text: str):
    from jobpilot.assistant.api import OutMessage

    return OutMessage(text)


# -- the worker ----------------------------------------------------------------------------


def _holder() -> str:
    return f"{os.uname().nodename[:32]}:{os.getpid()}:{secrets.token_hex(4)}"


def _code(e: BaseException) -> str:
    """Errors are logged by class name only: a message can carry mail text."""
    return type(e).__name__


@dataclass
class Worker:
    control: ControlDB
    poster: Poster
    api: Any = None  # TelegramAPI: channels answer callbacks / show typing with it
    root: Path | None = None
    settings: Settings = field(default_factory=Settings)
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    assistant_factory: Callable[[Any], Any] = make_assistant
    channel_factory: Callable[..., Any] = make_channel
    pipeline_runner: Callable[..., str] = run_pipeline
    watched_poller: Callable[[TenantContext, Any, datetime], bool] = poll_watched
    notifier_factory: Callable[..., Any] | None = None  # None: assistant.notify.Notifier
    linking: Any = None  # None: jobpilot.hosted.linking (B)
    transcriber: Callable[[bytes, dict], str | None] | None = None
    on_alarm: Callable[[list], None] | None = None
    keys: Any = None  # KeyRing; None: TOKEN_ENC_KEYS
    revoker: Callable[[str], bool] | None = None  # None: google_auth.revoke
    holder: str = field(default_factory=_holder)
    # schedule recruit units (None: when the default factory builds recruiting assistants,
    # i.e. unless HOSTED_RECRUITING=0; a test's own factory turns it on explicitly)
    recruit_units: bool | None = None

    def __post_init__(self) -> None:
        s = self.settings
        if self.assistant_factory is make_assistant:  # recruiting needs the tenant's budget
            self.assistant_factory = functools.partial(make_assistant, control=self.control)
            if self.recruit_units is None:
                from jobpilot.hosted.recruiting import hosted_recruiting_on

                self.recruit_units = hosted_recruiting_on()
        self.recruit_units = bool(self.recruit_units)
        self.units = SerialExecutor(s.slots, s.background_slots, s.poll_slots, s.recruit_slots)
        self.outbox = Outbox(self.control, self.poster, clock=self.clock)
        self.stop = threading.Event()
        # (user_id, lane, thread) -> this unit's own lease holder. Holders are per UNIT,
        # not per process, so a unit never "renews" its way into a lane another unit of
        # this same worker holds (QA-01: a delete must not run beside that user's chat turn
        # or minute tick, nor a minute tick beside the pipeline run).
        self._held: dict[tuple[str, str, int], str] = {}
        self._updates: set[int] = set()  # update ids being handled here (lease renewed)
        self._held_lock = threading.Lock()
        # per-process bookkeeping, keyed by opaque ids only (no user data)
        self._minute_at: dict[str, datetime] = {}
        self._recruit_slot: dict[str, int] = {}  # user -> the recruit_every slot last run
        self._recheck_at: dict[str, datetime] = {}
        self._refused_at: dict[str, datetime] = {}
        self._alarm_at: datetime | None = None
        self._alarmed: set[int] = set()
        if self.linking is None:
            from jobpilot.hosted import linking

            self.linking = linking

    # -- leases -----------------------------------------------------------------------------

    def _lease(self, user_id: str, lane: str) -> bool:
        holder = f"{self.holder}:{secrets.token_hex(4)}"
        ok = self.control.acquire_lease(user_id, holder, now=self.clock(),
                                        ttl=self.settings.lease_ttl, lane=lane)  # fmt: skip
        if ok:
            with self._held_lock:
                self._held[(user_id, lane, threading.get_ident())] = holder
        return ok

    def _release(self, user_id: str, lane: str) -> None:
        with self._held_lock:
            holder = self._held.pop((user_id, lane, threading.get_ident()), None)
        if holder is not None:
            self.control.release_lease(user_id, holder, lane=lane)

    def renew_leases(self) -> None:
        with self._held_lock:
            held = list(self._held.items())
            updates = list(self._updates)
        for (user_id, lane, _), holder in held:
            self.control.acquire_lease(user_id, holder, now=self.clock(),
                                       ttl=self.settings.lease_ttl, lane=lane)  # fmt: skip
        for update_id in updates:
            self.control.renew_update(update_id, now=self.clock())

    # -- ingress ----------------------------------------------------------------------------

    def ingress_once(self) -> int:
        """Claim what the executor can take now; returns how many were queued."""
        room = self.settings.slots * 4 - self.units.pending("chat")
        if room <= 0:
            return 0
        n = 0
        for row in self.control.claim_updates(now=self.clock(), limit=room):
            uid = row["user_id"]
            try:  # unknown chats are serial per chat (QA-12), like users
                lane_user = uid or f"chat:{self._update_chat(json.loads(row['payload'] or '{}'))}"
            except (TenantMismatch, ValueError):
                lane_user = f"update:{row['update_id']}"
            if self.units.submit(lane_user, "chat", f"update:{row['update_id']}",
                                    lambda r=dict(row): self.handle_update_row(r)):  # fmt: skip
                n += 1
        return n

    def handle_update_row(self, row: dict) -> None:
        with self._held_lock:
            self._updates.add(row["update_id"])
        try:
            self._handle_update_row(row)
        finally:
            with self._held_lock:
                self._updates.discard(row["update_id"])

    def _handle_update_row(self, row: dict) -> None:
        update_id, uid, kind = row["update_id"], row["user_id"], row["kind"]
        try:
            update = json.loads(row["payload"] or "{}")
        except ValueError:
            self.control.finish_update(update_id, "refused")
            return
        if kind == "start":
            self._start(update_id, update)
        elif uid is None:
            # stored before a /start linked this chat? then it is that user's now (QA-12)
            try:
                linked = self.control.user_for_chat(self._update_chat(update))
            except TenantMismatch:
                linked = None
            if linked:
                self._tenant_update(update_id, linked, update)
            else:
                self._unknown(update_id, update)
        else:
            self._tenant_update(update_id, uid, update)

    def _start(self, update_id: int, update: dict) -> None:
        reply = self.linking.complete_start(self.control, update, now=self.clock())
        if reply is None:
            self.control.finish_update(update_id, "refused")
            return
        self._reply_to_update_chat(update, reply.messages)
        self.control.finish_update(update_id, "done")

    def _unknown(self, update_id: int, update: dict) -> None:
        """A chat linked to nobody: the signup pointer, at most once per chat per 10 min."""
        try:
            chat_id = self._update_chat(update)
        except TenantMismatch:
            self.control.finish_update(update_id, "refused")
            return
        now = self.clock()
        # the chat of a paused user (/stop): /delete and /account still work (QS-03)
        stopped = self.linking.handle_stopped_update(self.control, update, now=now)
        last = self._refused_at.get(chat_id)
        due = last is None or now - last >= self.settings.refusal_every
        if stopped is not None:
            if not stopped.throttle or due:
                if stopped.throttle:
                    self._refused_at[chat_id] = now
                self._answer_callback(update)
                self._reply_to_update_chat(update, stopped.messages)
            self.control.finish_update(update_id, "done")
            return
        if due:
            self._refused_at[chat_id] = now
            self._answer_callback(update, "This assistant is private.")
            self._reply_to_update_chat(update, self.linking.unknown_chat_reply(chat_id).messages)
        self.control.finish_update(update_id, "refused")

    @staticmethod
    def _update_chat(update: dict) -> str:
        cq = update.get("callback_query")
        msg = (cq.get("message") if isinstance(cq, dict) else update.get("message")) or {}
        chat = msg.get("chat") or {}
        if not chat.get("id"):
            raise TenantMismatch("an update without a chat")
        return str(chat["id"])

    def _reply_to_update_chat(self, update: dict, messages) -> None:
        try:
            self.outbox.reply_in_update_chat(update, messages)
        except TenantMismatch:
            log.info("not replying to a non-private chat")

    def _answer_callback(self, update: dict, text: str | None = None) -> None:
        cq = update.get("callback_query")
        if isinstance(cq, dict) and self.api is not None:
            try:
                self.api.answer_callback(str(cq.get("id")), text)
            except Exception as e:  # noqa: BLE001 - the spinner just times out
                log.info("answerCallbackQuery failed: %s", _code(e))

    def _tenant_update(self, update_id: int, uid: str, update: dict) -> None:
        try:
            ctx = open_tenant(uid, control=self.control, root=self.root)
        except TenantMismatch:
            self.control.finish_update(update_id, "refused")  # paused, deleting, no home
            return
        except JobPilotError as e:  # e.g. a broken config.toml: say so, don't spin
            log.warning("update for %s refused: %s", uid, _code(e))
            self.control.finish_update(update_id, "refused")
            self._reply_to_update_chat(update, [_out(BROKEN_ACCOUNT)])
            return
        if not self._lease(uid, "chat"):
            return  # another holder is on this user's chat lane: claimed again later
        key = f"u{update_id}"
        assistant = None
        try:
            with tenant_scope(ctx):
                if self.outbox.sealed(key):  # the turn finished; only posting was cut short
                    assistant = self.assistant_factory(self._cfg(ctx))
                    self.outbox.flush_key(uid, key, on_delivered=assistant.mark_delivered,
                                          keep=True)  # fmt: skip
                else:
                    if self.outbox.staged(key):  # died mid-turn (after "Heard:"): post what
                        assistant = self.assistant_factory(self._cfg(ctx))  # is left, rerun
                        self.outbox.flush_key(uid, key, on_delivered=assistant.mark_delivered,
                                              keep=True)  # fmt: skip
                    self._turn(ctx, uid, update, key, assistant)
                    self.outbox.seal(key)
            self.control.finish_update(update_id, "done")
            with tenant_scope(ctx):
                self.outbox.discard(key)
        finally:
            if assistant is not None:
                _close(assistant)
            self._release(uid, "chat")

    def _turn(self, ctx: TenantContext, uid: str, update: dict, key: str, assistant) -> None:
        reply = self.linking.handle_linked_update(self.control, uid, update, now=self.clock())
        if reply is not None:
            self._answer_callback(update)
            user = self.control.get_user(uid)
            if user is not None and user.status == "deleting":
                # the [Delete everything] press: remember this chat for the confirmation
                self.control.note_delete_chat(uid, self._update_chat(update), now=self.clock())
            if reply.user_id == uid and self.control.chat_id_for(uid):
                self.outbox.deliver(uid, reply.messages, key=key, keep=True)
            else:  # /stop, /delete: the link is already gone
                self._reply_to_update_chat(update, reply.messages)
        elif ctx.chat_id:
            own = assistant or self.assistant_factory(self._cfg(ctx))
            try:
                self._channel_turn(ctx, own, update, key)
            finally:
                if own is not assistant:
                    _close(own)

    def _cfg(self, ctx: TenantContext):
        return dataclasses.replace(ctx.cfg, telegram_owner_chat_id=ctx.chat_id or "")

    def _channel_turn(self, ctx: TenantContext, assistant, update: dict, key: str) -> None:
        uid, owner = ctx.user_id, ctx.chat_id
        tracked = _Answered(assistant)

        def sink(chat_id, messages) -> int:
            if str(chat_id) != owner:  # a refusal for another chat: never via this tenant
                log.info("dropped %d message(s) for a chat that is not %s's", len(messages), uid)
                return 0
            # Once the Assistant has answered, the record is sealed in the same write that
            # stages the answer: a death while posting it then re-runs nothing. Before that
            # (a voice note's "Heard:"), an unsealed record makes the retry run the turn.
            # B's channel marks a message's previews when this returns > 0 (posted now).
            return self.outbox.deliver(uid, messages, key=key, keep=True,
                                       complete=tracked.answered)  # fmt: skip

        voice = _tenant_voice(self.transcriber, ctx)  # this tenant's names only
        channel = self.channel_factory(self.api, tracked, owner, sink, transcriber=voice)
        channel.handle_update(update)

    # -- background -------------------------------------------------------------------------

    def schedule_once(self) -> int:
        """Queue due pipeline runs and per-user minute ticks; run the alarm when due."""
        now, n = self.clock(), 0
        for uid in self.control.due_users(now, limit=self.settings.slots * 4):
            n += self.units.submit(uid, "background", f"pipeline:{uid}",
                                      lambda u=uid: self.pipeline_unit(u))  # fmt: skip
        for uid in self.control.active_user_ids():
            last = self._minute_at.get(uid)
            if last is not None and now - last < self.settings.minute_every:
                continue
            if self.units.busy(f"pipeline:{uid}") or not self.control.chat_id_for(uid):
                continue
            if self.units.submit(uid, "poll", f"minute:{uid}",
                                 lambda u=uid: self.minute_unit(u)):  # fmt: skip
                self._minute_at[uid] = now
                n += 1
        n += self._schedule_recruiting(now)
        deleting = set(self.control.deleting_user_ids())
        for uid in self.control.revoke_pending():
            if uid not in deleting:
                n += self.units.submit(uid, "background", f"revoke:{uid}",
                                       lambda u=uid: self.revoke_unit(u))  # fmt: skip
        for uid in sorted(deleting):
            n += self.units.submit(uid, "background", f"delete:{uid}",
                                   lambda u=uid: self.delete_unit(u))  # fmt: skip
        if self.control.purge_wal_if_pending() is False:
            log.info("control.db WAL purge after a delete still waits for a reader")
        if self._alarm_at is None or now - self._alarm_at >= self.settings.alarm_every:
            self._alarm_at = now
            self.check_alarm()
        return n

    def recruit_slot(self, uid: str, now: datetime) -> int:
        """Which ``recruit_every`` slot ``now`` is in for this user: slots start at an
        offset of the user's own (a hash of the id), so tenants are spread out."""
        period = max(1, int(self.settings.recruit_every.total_seconds()))
        offset = int.from_bytes(hashlib.sha256(uid.encode()).digest()[:8], "big") % period
        return int((now.timestamp() - offset) // period)

    def _schedule_recruiting(self, now: datetime) -> int:
        n = 0
        if not self.recruit_units:
            return 0
        for uid in self.control.active_user_ids():
            slot = self.recruit_slot(uid, now)
            if self._recruit_slot.get(uid) == slot or not self.control.chat_id_for(uid):
                continue
            if self.units.submit(uid, "recruit", f"recruit:{uid}",
                                 lambda u=uid: self.recruit_unit(u)):  # fmt: skip
                self._recruit_slot[uid] = slot
                n += 1
        return n

    def recruit_unit(self, uid: str) -> None:
        """Recruiting's own background work for one user (the daily sweep, finished
        application answers, saved searches, follow-ups) on the ``recruit`` lane. It
        holds the user's background lease (so a delete, a pipeline run or a minute tick
        never runs beside it) and posts through the outbox, held in quiet hours. A user
        whose assistant has no recruiting (``HOSTED_RECRUITING=0``) costs one open."""
        if not self._lease(uid, "background"):
            return  # the user's pipeline/minute is going: the next slot runs it
        try:
            try:
                ctx = open_tenant(uid, control=self.control, root=self.root)
            except (TenantMismatch, JobPilotError):
                return
            if not ctx.chat_id:
                return
            assistant, now = None, self.clock()
            try:
                with tenant_scope(ctx):
                    assistant = self.assistant_factory(self._cfg(ctx))
                    run = getattr(assistant, "run_recruiting", None)
                    msgs = (run(now) or []) if callable(run) else []
                    if msgs:
                        stamp = now.strftime("%Y%m%d%H%M%S%f")
                        self.outbox.deliver(uid, msgs, key=f"rc{stamp}",
                                            on_delivered=assistant.mark_delivered,
                                            hold_quiet=True)  # fmt: skip
            except AuthError as e:
                self._auth_failed(uid, e, now)
                log.warning("recruit unit %s: %s", uid, _code(e))
            except Exception as e:  # noqa: BLE001 - the next slot retries
                log.warning("recruit unit %s failed: %s", uid, _code(e))
            finally:
                if assistant is not None:
                    _close(assistant)
        finally:
            self._release(uid, "background")

    def _next_run(self, now: datetime) -> datetime:
        j = self.settings.pipeline_jitter.total_seconds()
        return now + self.settings.pipeline_interval + timedelta(seconds=random.uniform(-j, j))

    def pipeline_unit(self, uid: str) -> None:
        """Pipeline -> run_jobs -> re-check -> notify, for one user, under the lease."""
        if not self._lease(uid, "background"):
            return
        try:
            materialize_home(self.control, uid, self.root)
            now = self.clock()
            try:
                ctx = open_tenant(uid, control=self.control, root=self.root)
            except TenantMismatch:
                return
            except JobPilotError as e:  # a broken config.toml: not due again every 30 s
                log.warning("pipeline %s: cannot open the tenant: %s", uid, _code(e))
                self.control.record_pipeline(uid, now=now, next_at=self._next_run(now),
                                             error_code=_code(e))  # fmt: skip
                return
            sched = self.control.schedule(uid)
            first = sched is None or sched["last_ok_at"] is None
            user = self.control.get_user(uid)
            code = None
            try:
                with tenant_scope(ctx):
                    summary = self.pipeline_runner(ctx, now, first_sync=first,
                                                   settings=self.settings,
                                                   google_email=user.google_email)  # fmt: skip
                log.info("pipeline %s: %s", uid, summary)
            except AuthError as e:
                code = _code(e)
                self._auth_failed(uid, e, now)
            except Exception as e:  # noqa: BLE001 - the user's next run retries
                code = _code(e)
                log.warning("pipeline %s failed: %s", uid, code)
            self.control.record_pipeline(uid, now=now, next_at=self._next_run(self.clock()),
                                         error_code=code)  # fmt: skip
            self._minute_at[uid] = now  # this run did the minute's work too
            self._minute(ctx, now, force_recheck=True)
        finally:
            self._release(uid, "background")

    def _auth_failed(self, uid: str, e: Exception, now: datetime) -> None:
        from jobpilot.google_auth import AuthRevokedError

        if isinstance(e, AuthRevokedError):
            return  # a disconnect/delete raced this unit: the revoke queue takes it from here
        self.control.set_auth_state(uid, "expired", now=now)  # never overwrites 'revoked'

    def minute_unit(self, uid: str) -> None:
        if not self._lease(uid, "background"):
            return  # the user's pipeline run is going: it ends with this same work
        try:
            try:
                ctx = open_tenant(uid, control=self.control, root=self.root)
            except (TenantMismatch, JobPilotError):
                return
            self._minute(ctx, self.clock())
        finally:
            self._release(uid, "background")

    def _minute(self, ctx: TenantContext, now: datetime, *, force_recheck: bool = False) -> None:
        """Watched poll, run_jobs, re-check, held messages and the notifier (no LLM
        unless a job step needs one)."""
        if not ctx.chat_id:
            return
        uid = ctx.user_id
        assistant = None
        try:
            with tenant_scope(ctx):
                assistant = self.assistant_factory(self._cfg(ctx))
                mark = assistant.mark_delivered
                msgs: list = []
                try:
                    self.watched_poller(ctx, assistant, now)
                except AuthError:
                    raise
                except Exception as e:  # noqa: BLE001 - the job just ticks without new mail
                    log.warning("watched poll %s failed: %s", uid, _code(e))
                msgs += assistant.run_jobs(now) or []
                from jobpilot.relationships.engine import run_due_safe

                msgs += run_due_safe(assistant, now)  # REL jobs (off unless enabled)
                last = self._recheck_at.get(uid)
                if force_recheck or last is None or now - last >= self.settings.recheck_every:
                    self._recheck_at[uid] = now
                    msgs += assistant.recheck_pending() or []
                stamp = now.strftime("%Y%m%d%H%M%S%f")
                if msgs:
                    self.outbox.deliver(uid, msgs, key=f"bg{stamp}", on_delivered=mark,
                                        hold_quiet=True)  # fmt: skip
                self.outbox.flush(uid, on_delivered=mark)  # crash leftovers, held messages
                self._onboarding_brief(ctx, assistant, now)
                self._notify(ctx, assistant, now)
        except AuthError as e:
            self._auth_failed(uid, e, now)
            log.warning("minute tick %s: %s", uid, _code(e))
        except Exception as e:  # noqa: BLE001 - next minute retries
            log.warning("minute tick %s failed: %s", uid, _code(e))
        finally:
            if assistant is not None:
                _close(assistant)

    def _onboarding_brief(self, ctx: TenantContext, assistant, now: datetime) -> None:
        """QA-02: the mini brief the welcome promises, once the first sync has finished
        (B's notify.onboarding_brief is once-only; None before the first run and after)."""
        conn = getattr(getattr(assistant, "tracker", None), "conn", None)
        if conn is None:
            return
        from jobpilot.assistant.notify import onboarding_brief

        try:
            brief = onboarding_brief(conn, self._cfg(ctx), now)
        except Exception as e:  # noqa: BLE001 - never blocks the notifier; next tick retries
            log.warning("onboarding brief %s failed: %s", ctx.user_id, _code(e))
            return
        if brief is not None:
            self.outbox.deliver(ctx.user_id, [brief], key="brief-first",
                                on_delivered=assistant.mark_delivered)  # fmt: skip

    def _notify(self, ctx: TenantContext, assistant, now: datetime) -> None:
        uid = ctx.user_id
        if self.notifier_factory is not None:
            factory = self.notifier_factory
        else:
            from jobpilot.assistant.notify import Notifier as factory

        def deliver(msgs):
            # The notifier owns its retry (it un-claims the row on an error and sends again
            # next tick), so a failed send must not leave a staged copy for flush() too.
            key = f"n{secrets.token_hex(6)}"
            try:
                return self.outbox.deliver(uid, msgs, key=key,
                                           on_delivered=assistant.mark_delivered)  # fmt: skip
            except BaseException:
                self.outbox.discard(key)
                raise

        notifier = factory(self._cfg(ctx), assistant.tracker.conn, deliver,
                           owner=lambda: ctx.chat_id or "",
                           pending_actions=assistant.pending_actions)  # fmt: skip
        notifier.tick(now)

    # -- disconnect / delete: revoke at Google, then forget the token ------------------------

    def revoke_unit(self, uid: str) -> bool:
        """Under the user's background lease: revoke the grant at Google, then delete that
        token row and set ``auth_state=revoked``. A Google error (or a token we can't
        decrypt, so can't revoke) keeps the row for the next pass: never forget a grant
        Google still honours."""
        if not self._lease(uid, "background"):
            return False
        try:
            row = self.control.token_row(uid)
            return row is None or self._revoke_row(uid, row, deleting=False)
        finally:
            self._release(uid, "background")

    def _revoke_row(self, uid: str, row, *, deleting: bool) -> bool:
        from jobpilot import google_auth
        from jobpilot.hosted.crypto import KeyRing, TokenDecryptError, decrypt

        blob = bytes(row["ciphertext"])
        try:
            raw = decrypt(blob, user_id=uid, key_id=row["key_id"],
                          keys=self.keys or KeyRing.from_env()).decode()  # fmt: skip
        except TokenDecryptError:
            log.error("ALERT %s's Google token can't be decrypted (key %s not in "
                      "TOKEN_ENC_KEYS?), so it can't be revoked", uid, row["key_id"])  # fmt: skip
            self.control.audit(uid, "revoke_undecryptable", now=self.clock())
            if not deleting:
                return False  # keep it: restore the key, and the next pass revokes it
            # a delete still goes ahead (the user asked for their data to be gone); the
            # grant dies with Google's 7-day Testing-mode expiry at the latest
            self.control.finish_revoke(uid, ciphertext=blob, now=self.clock())
            return True
        try:
            ok = (self.revoker or google_auth.revoke)(raw)
        except Exception as e:  # noqa: BLE001 - network: next pass
            log.warning("revoke %s failed: %s", uid, _code(e))
            return False
        if not ok:
            log.warning("revoke %s: Google refused; will retry", uid)
            return False
        if not self.control.finish_revoke(uid, ciphertext=blob, now=self.clock()):
            log.info("revoke %s: a new token arrived meanwhile (reconnect); kept it", uid)
        else:
            log.info("revoked Google access for %s", uid)
        return True

    # -- delete (change 19) -------------------------------------------------------------------

    def delete_unit(self, uid: str) -> bool:
        """``status='deleting'``: under BOTH of the user's leases, revoke the Google grant,
        remove the tenant folder (DB, outbox, digests, logs) and its backups, delete the
        control rows (keeping ``invites`` and ``audit``), audit ``deleted`` and confirm to
        the chat the /delete came from. Nothing can re-create the folder afterwards:
        open_tenant, the path guard and materialize_home all refuse a missing user."""
        from jobpilot.quota import drop_limiter

        if not self._lease(uid, "chat"):
            return False
        if not self._lease(uid, "background"):
            self._release(uid, "chat")
            return False
        try:
            user = self.control.get_user(uid)
            if user is None or user.status != "deleting":
                return False
            row = self.control.token_row(uid)
            if row is not None and not self._revoke_row(uid, row, deleting=True):
                return False  # Google unreachable: retry before forgetting the grant
            home = tenant_home(uid, self.root)
            if home.exists():
                shutil.rmtree(home)
            self._purge_backups(uid)
            chat = self.control.delete_chat(uid)
            self.control.delete_user_rows(uid)
            drop_limiter(uid)
            for book in (self._minute_at, self._recheck_at, self._recruit_slot):
                book.pop(uid, None)
            self.control.audit(uid, "deleted", now=self.clock())
            log.info("deleted %s", uid)
            if chat:
                try:
                    self.outbox.confirm_deleted(chat, DELETED_TEXT)
                except Exception as e:  # noqa: BLE001 - the data is gone either way
                    log.info("delete confirmation for %s not sent: %s", uid, _code(e))
            return True
        finally:
            self._release(uid, "background")
            self._release(uid, "chat")

    def _purge_backups(self, uid: str) -> None:
        """Nightly copies live under ``$JOBPILOT_DATA/backups/<day>/<user_id>[...]``."""
        backups = (self.root or data_root()) / "backups"
        if not backups.is_dir():
            return
        for path in list(backups.rglob(f"*{uid}*")):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            elif path.exists():
                path.unlink()

    # -- the unapproved-send alarm (16b) ----------------------------------------------------

    ALARM_WATERMARK = "alarm.guard_audit_id"

    def _approved_at(self, uid: str, action_id: int) -> str | None:
        """``approved_at`` of the action, read-only, whatever the tenant's status (a
        friend who /stops right after an unapproved send must not hide it). "gone" only
        when the tenant's folder is gone (deleted)."""
        conn = read_tenant_db(uid, root=self.root)
        if conn is None:
            return "gone"
        try:
            r = conn.execute("SELECT approved_at FROM pending_actions WHERE id = ?",
                             (int(action_id),)).fetchone()  # fmt: skip
        finally:
            conn.close()
        return r[0] if r else None

    def check_alarm(self) -> list:
        """The unapproved-send alarm (16b) over guard_audit rows newer than the persisted
        watermark. Each row is checked on its own: one that can't be read is logged and
        retried next sweep (the watermark stops just before it), the rest still run."""
        after = int(self.control.get_state(self.ALARM_WATERMARK) or 0)
        rows = self.control.guard_audit_rows(after_id=after)
        hits, mark, stuck = [], after, False
        for r in rows:
            try:
                unapproved = not self._approved_at(r["user_id"], r["action_id"])
            except Exception as e:  # noqa: BLE001 - one bad row never stops the sweep
                log.warning("alarm: guard_audit row %s unreadable: %s", r["id"], _code(e))
                stuck = True
                continue
            if not stuck:
                mark = r["id"]
            if unapproved and r["id"] not in self._alarmed:
                self._alarmed.add(r["id"])
                hits.append(r)
        for r in hits:
            log.error("ALERT unapproved execution: user=%s action=%s kind=%s capability=%s",
                      r["user_id"], r["action_id"], r["kind"], r["capability_id"])  # fmt: skip
            self.control.audit(r["user_id"], "alarm:unapproved_send", now=self.clock())
        if mark != after:
            self.control.set_state(self.ALARM_WATERMARK, str(mark))
        if hits and self.on_alarm is not None:
            self.on_alarm(hits)
        return hits

    # -- admin alerts -----------------------------------------------------------------------

    def alert_admins(self, text: str) -> int:
        """A fixed operator text (no user data) to each ADMIN_EMAILS user's linked chat."""
        n = 0
        for email in {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",")
                      if e.strip()}:  # fmt: skip
            user = self.control.user_by_email(email)
            chat = self.control.chat_id_for(user.user_id) if user else None
            if not chat:
                continue
            try:
                n += self.outbox.alert_admin(chat, text)
            except Exception as e:  # noqa: BLE001 - the log line still has it
                log.error("admin alert not delivered: %s", _code(e))
        return n

    def on_global_trip(self, day: str) -> None:
        """BudgetGate's ``on_trip`` (called once per UTC day it trips)."""
        self.alert_admins(GLOBAL_CAP_TEXT.format(day=day))

    # -- threads ----------------------------------------------------------------------------

    def _loop(self, every: float, step: Callable[[], object], name: str) -> None:
        while not self.stop.is_set():
            try:
                step()
            except Exception:  # noqa: BLE001 - keep looping
                log.exception("%s step failed", name)
            self.stop.wait(every)

    def start(self) -> list[threading.Thread]:
        s = self.settings
        self.backfill_stopped_chats()
        loops = (("ingress", s.ingress_every, self.ingress_once),
                 ("scheduler", s.scheduler_every, self.schedule_once),
                 ("keeper", s.keeper_every, self.renew_leases))  # fmt: skip
        threads = [threading.Thread(target=self._loop, args=(every, step, name), name=name,
                                    daemon=True) for name, every, step in loops]  # fmt: skip
        for t in threads:
            t.start()
        return threads

    def backfill_stopped_chats(self) -> int:
        """Users paused before control.db v5 get their old chat remembered, so /delete
        from it works (N2). Idempotent; a failure only logs a code."""
        from jobpilot.hosted.linking import backfill_stopped_chats

        try:
            added = backfill_stopped_chats(self.control, now=self.clock(), root=self.root)
        except Exception as e:  # noqa: BLE001
            log.warning("stopped-chat backfill failed: %s", _code(e))
            return 0
        if added:
            log.info("stopped-chat backfill: %d paused user(s)", added)
        return added

    def shutdown(self, timeout: float | None = None) -> bool:
        """Stop claiming, drain what is running (``SHUTDOWN_GRACE``). Unfinished updates
        are claimed again after their lease by the next worker."""
        self.stop.set()
        return self.units.shutdown(self.settings.shutdown_grace if timeout is None else timeout)


class _TenantVoice:
    """The worker's one transcriber, for one tenant's turn. Its decoder hints (names) come
    ONLY from the tenant in ``current_tenant``, which must be the turn's own ``ctx``: they
    are read from that tenant's own DB (path-guarded, read-only) on every note, whatever
    the channel passes, and nothing is kept between notes or tenants."""

    takes_contacts = True

    def __init__(self, notes, ctx: TenantContext) -> None:
        self._notes, self._ctx = notes, ctx

    def contacts(self) -> tuple[str, ...]:
        from jobpilot import voice

        tenant = require_tenant()
        if tenant.user_id != self._ctx.user_id:
            raise TenantMismatch("a voice note outside its own tenant's scope")
        db_path = tenant.cfg.db_path
        check_tenant_path(db_path)  # under this tenant's home, or it raises
        return voice.known_contacts(db_path)

    def __call__(self, audio: bytes, meta: dict, *, contacts=()) -> str | None:  # noqa: ARG002
        return self._notes(audio, meta, contacts=self.contacts())


def _tenant_voice(transcriber, ctx: TenantContext):
    """A contacts-aware transcriber gets the tenant's own names; any other is as given."""
    if transcriber is None or not getattr(transcriber, "takes_contacts", False):
        return transcriber
    return _TenantVoice(transcriber, ctx)


def default_transcriber():
    """Voice notes on when faster-whisper and its model are already on disk (never
    downloads: the image needs WITH_VOICE=1 and the model in its HF cache); else None and
    the channel says to type. One model for the process, shared by every tenant."""
    from jobpilot import voice

    return voice.VoiceNotes() if voice.model_on_disk() else None


class _Answered:
    """The Assistant as the channel sees it, noting when a handler has returned."""

    _HANDLERS = ("handle_message", "handle_button", "handle_voice", "handle_forwarded",
                 "handle_document")

    def __init__(self, inner) -> None:
        self._wrapped, self.answered = inner, False

    def __getattr__(self, name):
        attr = getattr(self._wrapped, name)
        if name not in self._HANDLERS or not callable(attr):
            return attr

        def handler(*args, **kwargs):
            out = attr(*args, **kwargs)
            self.answered = True
            return out

        return handler


def _close(obj) -> None:
    close = getattr(obj, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001
            log.exception("closing failed")


# -- process start-up -------------------------------------------------------------------------


def install(control: ControlDB, *, keys=None, clock: Callable[[], datetime] | None = None,
            on_trip: Callable[[str], None] | None = None) -> Callable[[], None]:  # fmt: skip
    """Hosted guards for this process: the tenant path guard, the TokenStore, the budget
    gate and the send audit. Returns one function that removes them all."""
    from jobpilot import google_auth, llm
    from jobpilot.hosted.budget import BudgetGate
    from jobpilot.hosted.crypto import ControlTokenStore, KeyRing

    removers = [
        install_path_guard(control),
        google_auth.use_token_store(ControlTokenStore(control, keys or KeyRing.from_env())),
        llm.install_gate(
            BudgetGate(control, on_trip=on_trip, **({"clock": clock} if clock else {}))
        ),  # fmt: skip
        install_guard_audit(control, clock),
    ]

    def remove() -> None:
        for r in reversed(removers):
            r()

    return remove


def main() -> None:  # pragma: no cover - the deployed entry point
    from jobpilot.assistant.channels.telegram_setup import make_api

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")  # fmt: skip
    install_log_scrubber()
    if os.environ.get("JOBPILOT_HOSTED") != "1":
        raise SystemExit("the hosted worker runs only with JOBPILOT_HOSTED=1")
    control = ControlDB.open()
    api = make_api(os.environ["TELEGRAM_BOT_TOKEN"])
    worker = Worker(control, ChannelPoster(api), api=api, root=data_root(),
                    transcriber=default_transcriber())  # fmt: skip
    install(control, on_trip=worker.on_global_trip)

    def on_signal(signum, _frame):  # noqa: ANN001
        log.info("signal %s: draining", signal.Signals(signum).name)
        worker.stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    worker.start()
    log.info("hosted worker started (holder %s)", worker.holder)
    while not worker.stop.wait(5.0):
        pass
    drained = worker.shutdown()
    log.info("hosted worker stopped%s", "" if drained else " (some units did not finish)")


if __name__ == "__main__":  # pragma: no cover
    main()
