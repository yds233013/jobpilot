"""Outbound Telegram for hosted mode: the only way a tenant's messages reach a chat.

:meth:`Outbox.deliver` takes a ``user_id``, never a chat id. It refuses any user other
than ``current_tenant`` and re-resolves the chat from ``control.telegram_links`` on every
call, so a reply can only go to the chat linked to the tenant whose data produced it.

Crash safety (at-least-once, without repeats in the common cases): a unit of work
*stages* its replies in the tenant's home (``outbox/<key>.json``, mode 600, deleted with
the user) before posting, and records each message as posted right after Telegram
accepts it. A retried unit (the worker died) that finds its key staged posts only what is
left instead of running the Assistant again, so a crash after the Assistant answered, or
between two messages, repeats nothing. Only a crash in the instant between Telegram
accepting a message and the record being written can repeat that one message.

After a message carrying an approval preview is really posted, ``on_delivered`` (the
Assistant's ``mark_delivered``) is told; until then that action cannot be approved.

Background messages (jobs, re-checks) are held during the user's quiet hours and posted by
:meth:`Outbox.flush` once they end; chat replies are never held.

The one exception to "user_id only": :meth:`Outbox.reply_in_update_chat` answers the
private chat an inbox update came from (``/start`` linking, unknown chats, ``/stop`` and
``/delete`` after the link is gone). The chat id is read from the update itself, never
from text or a DB, and only for a private chat whose sender is that chat.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any, Protocol

from jobpilot.config import ensure_private_dir, write_private_file
from jobpilot.hosted.control import ControlDB
from jobpilot.hosted.tenancy import TenantMismatch, require_tenant

log = logging.getLogger(__name__)
_KEY = re.compile(r"[A-Za-z0-9_.-]{1,80}")


class Poster(Protocol):
    """What the Outbox needs from the Telegram channel (B): post one OutMessage (split,
    HTML, keyboard) to a chat; returns how many Telegram messages that took."""

    def post(self, chat_id: str, message: Any) -> int: ...


class ChannelPoster:
    """:class:`Poster` over a :class:`~jobpilot.assistant.channels.telegram.TelegramAPI`,
    reusing the channel's own rendering (``TelegramChannel.post_one``, which marks nothing:
    the Outbox calls ``mark_delivered`` once a preview is really posted)."""

    def __init__(self, api) -> None:
        from jobpilot.assistant.channels.telegram import TelegramChannel

        self.api = api
        self._channel = TelegramChannel(api, None, None)  # renders only; never handles updates

    def post(self, chat_id: str, message: Any) -> int:
        return self._channel.post_one(str(chat_id), message)


def _encode(m: Any) -> dict:
    buttons = getattr(m, "buttons", ()) or ()
    return {"text": str(getattr(m, "text", "") or ""),
            "buttons": [[str(b.label), str(b.data)] for b in buttons]}  # fmt: skip


def _decode(d: dict):
    from jobpilot.assistant.api import Button, OutMessage

    return OutMessage(d["text"], tuple(Button(lbl, data) for lbl, data in d["buttons"]))


def in_quiet_hours(cfg, now: datetime) -> bool:
    window: tuple[time, time] | None = getattr(cfg, "quiet_hours", None)
    if not window:
        return False
    t = now.astimezone(cfg.tz).time()
    lo, hi = window
    return lo <= t < hi if lo < hi else (t >= lo or t < hi)


class Outbox:
    def __init__(self, control: ControlDB, poster: Poster, *,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:  # fmt: skip
        self.control, self.poster, self.clock = control, poster, clock

    # -- staging (files in the tenant's home) ---------------------------------------------

    @staticmethod
    def _dir(home: Path) -> Path:
        return home / "outbox"

    def _path(self, key: str) -> Path:
        if not _KEY.fullmatch(key):
            raise ValueError("bad outbox key")
        home = require_tenant().home
        if not (home / "config.toml").is_file():  # deleted (or never made): never re-create
            raise TenantMismatch("the tenant's home is gone")
        return self._dir(home) / f"{key}.json"

    def staged(self, key: str) -> bool:
        return self._path(key).exists()

    def stage(self, key: str, msgs: Sequence[Any], *, hold_quiet: bool = False,
              complete: bool = False) -> None:  # fmt: skip
        """Record ``msgs`` under ``key`` (appending to anything already staged there);
        ``complete`` seals the record in the same write (see :meth:`seal`)."""
        path = self._path(key)
        ensure_private_dir(path.parent, dedicated=True)
        state = self._read(path) or {"messages": [], "posted": 0, "hold_quiet": hold_quiet,
                                     "created_at": self.clock().isoformat()}  # fmt: skip
        state["messages"] += [_encode(m) for m in msgs]
        if complete:
            state["complete"] = True
        write_private_file(path, json.dumps(state))

    @staticmethod
    def _read(path: Path) -> dict | None:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            log.warning("unreadable outbox file %s; dropping it", path.name)
            path.unlink(missing_ok=True)
            return None

    # -- delivery -------------------------------------------------------------------------

    def deliver(self, user_id: str, msgs: Sequence[Any], *, key: str | None = None,
                on_delivered: Callable[[list], object] | None = None,
                hold_quiet: bool = False, keep: bool = False, complete: bool = False
                ) -> int:  # fmt: skip
        """Stage ``msgs`` (under ``key``, or a fresh one) and post everything staged there.
        Returns the number of Telegram messages posted now. ``keep``: leave the (fully
        posted) record until :meth:`discard`, so a retry of that unit repeats nothing."""
        ctx = require_tenant()
        if user_id != ctx.user_id:
            raise TenantMismatch("delivering to a user other than the current tenant")
        key = key or f"m{self.clock().strftime('%Y%m%d%H%M%S%f')}"
        if msgs:
            self.stage(key, msgs, hold_quiet=hold_quiet, complete=complete)
        return self.flush_key(user_id, key, on_delivered=on_delivered, keep=keep)

    def discard(self, key: str) -> None:
        try:
            self._path(key).unlink(missing_ok=True)
        except TenantMismatch:
            pass  # the home is gone: nothing left to discard

    def seal(self, key: str) -> None:
        """The unit finished its whole turn: a retry posts what is left and re-runs
        nothing. An unsealed record (the unit died mid-turn, e.g. after a voice note's
        "Heard:") means the turn must run again."""
        path = self._path(key)
        state = self._read(path) or {"messages": [], "posted": 0, "hold_quiet": False,
                                     "created_at": self.clock().isoformat()}  # fmt: skip
        state["complete"] = True
        ensure_private_dir(path.parent, dedicated=True)
        write_private_file(path, json.dumps(state))

    def sealed(self, key: str) -> bool:
        state = self._read(self._path(key))
        return bool(state and state.get("complete"))

    def flush_key(self, user_id: str, key: str, *,
                  on_delivered: Callable[[list], object] | None = None, keep: bool = False
                  ) -> int:  # fmt: skip
        from jobpilot.assistant.api import delivered_action_ids

        ctx = require_tenant()
        if user_id != ctx.user_id:
            raise TenantMismatch("delivering to a user other than the current tenant")
        path = self._path(key)
        state = self._read(path)
        if state is None:
            return 0
        if state.get("hold_quiet") and in_quiet_hours(ctx.cfg, self.clock()):
            return 0
        chat_id = self.control.chat_id_for(user_id)  # re-resolved every time
        if chat_id is None:
            log.info("outbox: %s has no linked chat; dropping %d message(s)", user_id,
                     len(state["messages"]) - state["posted"])  # fmt: skip
            path.unlink(missing_ok=True)
            return 0
        n = 0
        while state["posted"] < len(state["messages"]):
            m = _decode(state["messages"][state["posted"]])
            n += self.poster.post(chat_id, m)
            state["posted"] += 1
            write_private_file(path, json.dumps(state))
            ids = delivered_action_ids([m])
            if ids and on_delivered is not None:
                try:
                    on_delivered(ids)
                except Exception:  # noqa: BLE001 - the preview just can't be approved yet
                    log.exception("mark_delivered failed")
        if not keep:
            path.unlink(missing_ok=True)
        return n

    def flush(self, user_id: str, *, on_delivered: Callable[[list], object] | None = None
              ) -> int:  # fmt: skip
        """Post everything staged for the current tenant (oldest first): leftovers of a
        crashed unit, and background messages held through quiet hours."""
        ctx = require_tenant()
        if user_id != ctx.user_id:
            raise TenantMismatch("delivering to a user other than the current tenant")
        folder = self._dir(ctx.home)
        if not folder.is_dir():
            return 0
        n = 0
        for path in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime_ns):
            if path.stem.startswith("u"):
                continue  # a chat update's record: its own retry posts (and discards) it
            n += self.flush_key(user_id, path.stem, on_delivered=on_delivered)
        return n

    # -- the chat-id paths -------------------------------------------------------------------

    def confirm_deleted(self, chat_id: str, text: str) -> int:
        """After a delete: the fixed confirmation (no user data) to the chat the /delete
        came from, captured from that update when the button was pressed."""
        from jobpilot.assistant.api import OutMessage

        return self.poster.post(str(chat_id), OutMessage(text))

    def alert_admin(self, chat_id: str, text: str) -> int:
        """An operator alert (a fixed text, no user data) to an admin's linked chat."""
        from jobpilot.assistant.api import OutMessage

        return self.poster.post(str(chat_id), OutMessage(text))

    def reply_in_update_chat(self, update: dict, msgs: Sequence[Any]) -> int:
        """Answer the private chat ``update`` came from (linking, unknown chats, /stop and
        /delete replies after the link is gone). Refuses anything but a private chat whose
        sender is that chat."""
        if isinstance(update.get("callback_query"), dict):
            cq = update["callback_query"]
            chat, sender = (cq.get("message") or {}).get("chat") or {}, cq.get("from") or {}
        else:
            msg = update.get("message") or {}
            chat, sender = msg.get("chat") or {}, msg.get("from") or {}
        chat_id = str(chat.get("id", ""))
        if (chat.get("type") != "private" or not chat_id or str(sender.get("id", "")) != chat_id
                or sender.get("is_bot", False)):  # fmt: skip
            raise TenantMismatch("not a private chat with its own sender")
        return sum(self.poster.post(chat_id, m) for m in msgs)
