"""iMessage channel (local Mac only, optional): the assistant over Messages.app.

    jobpilot imessage setup --handle +14155550100    # the ONE handle that is the owner
    jobpilot imessage check                          # permissions, plain instructions
    jobpilot serve --channel imessage

* **Incoming:** polls ``~/Library/Messages/chat.db`` READ-ONLY (``mode=ro`` URI) every
  few seconds for new rows from the owner's handle only: ``is_from_me = 0``, service
  ``iMessage`` (an SMS sender id can be spoofed; SMS is ignored), in a one-to-one chat
  (group chats are ignored), not a tapback. The query names only the owner's handle, so
  nobody else's messages are ever read. The first run starts after the newest row (no
  history replay); the cursor lives in ``imessage_state.json`` in the JobPilot home.
* **Outgoing:** AppleScript through ``/usr/bin/osascript`` (:mod:`.osascript`), the text
  passed as an argument (never spliced into the script), to that handle only.
* **Approvals:** buttons become reply keywords. Under a preview: "Reply 1 to send,
  2 to edit, 3 to cancel." "1" / "2" / "3" (or "approve" / "edit" / "cancel") press the
  matching button of the LAST message that had buttons, and only until the next message
  JobPilot sends; anything else is text to the assistant. The Assistant's own approval
  checks (owner, nonce, delivery, hash, expiry, re-run checks) apply unchanged: the channel
  only relays ``handle_button``, and calls ``mark_delivered`` after osascript reports the
  preview went out.
* **Permissions** (granted by the owner, once): Full Disk Access for the program running
  ``jobpilot serve`` (to read chat.db), and Automation -> Messages (to post). Both are
  detected and explained (:func:`permission_problems`).

Setup note: the Mac's Messages must be signed in to a DIFFERENT Apple ID than the owner's
phone (e.g. a spare Apple ID for JobPilot). If they share an Apple ID, the owner's texts
arrive as ``is_from_me = 1`` and are (correctly) ignored.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import tomllib
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape

from jobpilot.assistant.api import Button, OutMessage, delivered_action_ids
from jobpilot.assistant.channels import osascript
from jobpilot.config import Config, write_private_file
from jobpilot.errors import ConfigError, JobPilotError

log = logging.getLogger("jobpilot.serve.imessage")

IMESSAGE_CHAT_ID = "imessage"  # the Assistant's owner chat id for this channel
CHAT_DB = Path("~/Library/Messages/chat.db").expanduser()
CONFIG_FILE = "imessage.toml"
STATE_FILE = "imessage_state.json"
POLL_SECONDS = 3.0
MAX_CHUNK = 3000
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=UTC)
ONE_TO_ONE = 45  # chat.style for a direct conversation (43 = group)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_PNG_BYTES = 20_000_000
NOT_TEXT = "I can only read text for now. Could you type it out?"
OOPS = "Sorry, something went wrong on my side. I've logged it; please try again in a minute."
EDIT_PROMPT = "What should I change? Tell me and I'll redo it (nothing goes out until you approve)."
STALE_MENU = "That number doesn't match anything on screen right now. Ask me to show it again."

FDA_HELP = """\
JobPilot can't read your Messages database (~/Library/Messages/chat.db).
Give it Full Disk Access:
  1. Open System Settings > Privacy & Security > Full Disk Access.
  2. Click +, and add the app that runs `jobpilot serve`: your terminal (Terminal or
     iTerm) when you run it by hand; for the login service, the Python binary shown by
     `uv run python -c "import sys; print(sys.executable)"`.
  3. Turn it on, quit and reopen that app, then run `jobpilot imessage check` again.
JobPilot only reads chat.db (read-only) and only messages from your one handle."""

AUTOMATION_HELP = """\
JobPilot isn't allowed to control Messages (macOS Automation permission).
  1. Open System Settings > Privacy & Security > Automation.
  2. Find the app that runs `jobpilot serve` (Terminal, iTerm, or python) and turn on
     "Messages" under it. If it isn't listed, run `jobpilot imessage check` once and click
     OK on the "wants to control Messages" prompt.
  3. Run `jobpilot imessage check` again."""

NOT_SIGNED_IN_HELP = """\
Messages has no iMessage account signed in on this Mac. Open Messages > Settings >
iMessage and sign in (use a different Apple ID than your phone's, so your texts to it
arrive as messages from you)."""

class IMessageError(JobPilotError):
    pass


class IMessagePermissionError(IMessageError):
    """A macOS permission is missing; ``str(e)`` is the plain instructions."""


# -- handles --------------------------------------------------------------------------------


def normalize_handle(handle: str) -> str:
    """"+1 (415) 555-0100" -> "+14155550100"; emails lowercased. "" if it is neither."""
    h = (handle or "").strip()
    if "@" in h:
        return h.lower() if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", h) else ""
    digits = re.sub(r"\D", "", h)
    if len(digits) == 10 and not h.startswith("+"):
        digits = "1" + digits  # a US number typed without the country code
    return f"+{digits}" if 8 <= len(digits) <= 15 else ""


def handle_variants(handle: str) -> list[str]:
    """How chat.db's ``handle.id`` may spell the owner's handle."""
    n = normalize_handle(handle)
    if not n:
        return []
    if "@" in n:
        return [n]
    return [n, n[1:]]


def load_handle(cfg: Config) -> str:
    path = cfg.home / CONFIG_FILE
    if not path.exists():
        return ""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"Cannot read {path}: {e}") from e
    handle = normalize_handle(str(raw.get("owner_handle", "")))
    if raw.get("owner_handle") and not handle:
        raise ConfigError(f"{path}: owner_handle must be a phone number or an email address")
    return handle


def save_handle(cfg: Config, handle: str) -> str:
    n = normalize_handle(handle)
    if not n:
        raise ConfigError("give a phone number (+14155550100) or an Apple ID email")
    write_private_file(cfg.home / CONFIG_FILE,
                       "# The ONE iMessage handle JobPilot listens to and texts.\n"
                       f"owner_handle = {json.dumps(n)}\n")  # fmt: skip
    return n


# -- chat.db (read-only) ----------------------------------------------------------------------


def decode_attributed_body(blob: bytes | None) -> str | None:
    """The plain text inside ``message.attributedBody`` (an NSAttributedString typedstream;
    newer macOS leaves ``message.text`` NULL and keeps the text only here)."""
    if not blob:
        return None
    i = blob.find(b"NSString")
    if i < 0:
        return None
    rest = blob[i + len(b"NSString"):]
    j = rest.find(b"+", 0, 12)
    if j < 0:
        return None
    pos = j + 1
    if pos >= len(rest):
        return None
    n = rest[pos]
    if n == 0x81:
        length, pos = int.from_bytes(rest[pos + 1:pos + 3], "little"), pos + 3
    elif n == 0x82:
        length, pos = int.from_bytes(rest[pos + 1:pos + 5], "little"), pos + 5
    else:
        length, pos = n, pos + 1
    if length <= 0 or pos + length > len(rest):
        return None
    return rest[pos:pos + length].decode("utf-8", "replace")


def apple_time(value: int | None) -> datetime | None:
    if not value:
        return None
    seconds = value / 1e9 if abs(value) > 10**11 else float(value)
    return APPLE_EPOCH + timedelta(seconds=seconds)


@dataclass(frozen=True)
class Incoming:
    rowid: int
    text: str | None  # None: no text (an attachment, a sticker)
    at: datetime | None
    reaction: bool = False  # a tapback: ignored


_NEW_SQL = """
SELECT m.ROWID, m.text, m.attributedBody, m.associated_message_type, m.date
FROM message AS m
JOIN handle AS h ON h.ROWID = m.handle_id
JOIN chat_message_join AS cmj ON cmj.message_id = m.ROWID
JOIN chat AS c ON c.ROWID = cmj.chat_id
WHERE m.ROWID > ? AND m.is_from_me = 0 AND m.service = 'iMessage' AND c.style = ?
  AND h.id IN ({marks})
ORDER BY m.ROWID
LIMIT 50
"""


class ChatDB:
    """Read-only access to Messages' database, for the owner's handle only."""

    def __init__(self, handle: str, path: Path = CHAT_DB,
                 connect: Callable[..., sqlite3.Connection] = sqlite3.connect) -> None:  # fmt: skip
        self.variants = handle_variants(handle)
        if not self.variants:
            raise ConfigError("no iMessage owner handle (jobpilot imessage setup --handle ...)")
        self.path, self._connect = Path(path), connect

    def _open(self) -> sqlite3.Connection:
        try:
            uri = "file:" + urllib.parse.quote(str(self.path)) + "?mode=ro"
            conn = self._connect(uri, uri=True, timeout=5.0)
            conn.execute("SELECT 1 FROM message LIMIT 1").fetchall()
            return conn
        except sqlite3.OperationalError as e:
            msg = str(e).lower()
            if any(s in msg for s in ("unable to open", "authorization denied",
                                      "not authorized", "operation not permitted")):  # fmt: skip
                raise IMessagePermissionError(FDA_HELP) from e
            raise IMessageError(f"reading chat.db failed: {e}") from e

    def latest_rowid(self) -> int:
        conn = self._open()
        try:
            row = conn.execute("SELECT COALESCE(MAX(ROWID), 0) FROM message").fetchone()
            return int(row[0] or 0)
        finally:
            conn.close()

    def new_messages(self, after_rowid: int) -> list[Incoming]:
        conn = self._open()
        try:
            sql = _NEW_SQL.format(marks=",".join("?" * len(self.variants)))
            rows = conn.execute(sql, (int(after_rowid), ONE_TO_ONE, *self.variants)).fetchall()
        finally:
            conn.close()
        out = []
        for rowid, text, body, assoc, date in rows:
            if not text:
                text = decode_attributed_body(body)
            text = (text or "").replace("￼", "").strip() or None  # U+FFFC: attachment
            out.append(Incoming(int(rowid), text, apple_time(date), reaction=bool(assoc)))
        return out


# -- Messages.app (AppleScript) ----------------------------------------------------------------


def _osa_error(stderr: str) -> IMessageError:
    if "-1743" in stderr or "not authorized" in stderr.lower():
        return IMessagePermissionError(AUTOMATION_HELP)
    if "-1728" in stderr or "can’t get account" in stderr.lower() or \
            "can't get account" in stderr.lower():  # fmt: skip
        return IMessagePermissionError(NOT_SIGNED_IN_HELP)
    return IMessageError(f"Messages refused: {stderr.strip()[:200]}")


@dataclass
class Messenger:
    """Posts text to the owner's handle through Messages.app."""

    handle: str
    # the three fixed scripts of channels/osascript.py (tests pass fakes)
    text_sender: Callable[[str, str], tuple[int, str, str]] = osascript.send_text
    png_sender: Callable[[str, str], tuple[int, str, str]] = osascript.send_png
    prober: Callable[[], tuple[int, str, str]] = osascript.probe

    def post(self, text: str) -> None:
        rc, _out, err = self.text_sender(self.handle, text)
        if rc != 0:
            raise _osa_error(err)

    def post_file(self, path: str) -> None:
        """Attach one local PNG (an /apply screenshot), checked by its magic bytes."""
        p = Path(path)
        if p.suffix.lower() != ".png" or not p.is_file():
            raise IMessageError("only an existing .png screenshot can be posted")
        with p.open("rb") as f:
            if f.read(8) != PNG_MAGIC:
                raise IMessageError("that file is not a PNG")
        if p.stat().st_size > MAX_PNG_BYTES:
            raise IMessageError("the screenshot is too large")
        rc, _out, err = self.png_sender(self.handle, str(p.resolve()))
        if rc != 0:
            raise _osa_error(err)

    def probe(self) -> None:
        """Automation permission + a signed-in iMessage account; posts nothing."""
        rc, out, err = self.prober()
        if rc != 0:
            raise _osa_error(err)
        if out.strip() in ("", "0"):
            raise IMessagePermissionError(NOT_SIGNED_IN_HELP)


def permission_problems(chatdb: ChatDB, messenger: Messenger) -> list[str]:
    """Plain instructions for each missing permission ([] = ready)."""
    problems = []
    for check in (chatdb.latest_rowid, messenger.probe):
        try:
            check()
        except IMessageError as e:
            problems.append(str(e))
    return problems


# -- text, menus -----------------------------------------------------------------------------

_APPROVE = re.compile(r"^act:approve:\d{1,9}:")
_CANCEL = re.compile(r"^act:cancel:\d{1,9}:")
_EDIT = "__edit__"
_REPLY = re.compile(r"^\s*(\d{1,2}|approve|edit|cancel)\s*[.!]?\s*$", re.I)


def plain(text: str) -> str:
    """The Assistant's light Markdown as plain text (Messages shows no formatting)."""
    escaped: list[str] = []

    def hold(m: re.Match) -> str:
        escaped.append(m.group(1))
        return f"\x00{len(escaped) - 1}\x00"

    text = re.sub(r"\\([\\`*_\[\]()#+\-.!])", hold, text)
    text = re.sub(r"(?<![\w*])\*(\S(?:.*?\S)?)\*(?![\w*])", r"\1", text)
    text = re.sub(r"(?<![\w_])_(\S(?:.*?\S)?)_(?![\w_])", r"\1", text)
    text = text.replace("`", "")
    return re.sub(r"\x00(\d+)\x00", lambda m: escaped[int(m.group(1))], text)


def split_text(text: str, limit: int = MAX_CHUNK) -> list[str]:
    text = text.strip()
    chunks = []
    while len(text) > limit:
        cut = max(text.rfind(sep, 0, limit) for sep in ("\n\n", "\n", " "))
        cut = cut if cut > limit // 2 else limit
        chunks.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return chunks + ([text] if text else [])


def menu_for(buttons: Sequence[Button]) -> tuple[str, dict[str, Button | str]]:
    """The reply-keyword line and its keyword -> button map for one message's buttons."""
    approve = next((b for b in buttons if _APPROVE.match(b.data)), None)
    cancel = next((b for b in buttons if _CANCEL.match(b.data)), None)
    if approve is not None and cancel is not None:
        verb = approve.label[:1].lower() + approve.label[1:]
        line = f"Reply 1 to {verb}, 2 to edit, 3 to cancel."
        return line, {"1": approve, "approve": approve, "2": _EDIT, "edit": _EDIT,
                      "3": cancel, "cancel": cancel}  # fmt: skip
    keys: dict[str, Button | str] = {}
    parts = []
    for n, b in enumerate(buttons, 1):
        keys[str(n)] = b
        parts.append(f"{n} for {b.label}")
    return "Reply " + ", ".join(parts) + ".", keys


# -- the channel ----------------------------------------------------------------------------


@dataclass
class IMessageChannel:
    assistant: Any  # AssistantLike: handle_message / handle_button / mark_delivered
    chatdb: ChatDB
    messenger: Messenger
    state_path: Path | None = None  # where the chat.db cursor is kept
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    poll_seconds: float = POLL_SECONDS
    heartbeat: Callable[[], object] | None = None
    cursor: int | None = None
    menu: dict[str, Button | str] = field(default_factory=dict)
    stats: dict = field(default_factory=lambda: {"received": 0, "handled": 0, "ignored": 0})
    _lock: threading.RLock = field(default_factory=threading.RLock)

    # cursor -------------------------------------------------------------------------------

    def _load_cursor(self) -> None:
        if self.cursor is not None:
            return
        if self.state_path is not None and self.state_path.exists():
            try:
                self.cursor = int(json.loads(self.state_path.read_text())["last_rowid"])
                return
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("unreadable %s; starting after the newest message", self.state_path)
        self.cursor = self.chatdb.latest_rowid()  # never replay history
        self._save_cursor()

    def _save_cursor(self) -> None:
        if self.state_path is not None:
            write_private_file(self.state_path, json.dumps({"last_rowid": self.cursor}))

    # polling ------------------------------------------------------------------------------

    def poll_once(self) -> int:
        self._load_cursor()
        incoming = self.chatdb.new_messages(self.cursor or 0)
        for m in incoming:
            self.cursor = max(self.cursor or 0, m.rowid)  # advance first: no poison loops
            self._save_cursor()
            self.stats["received"] += 1
            if m.reaction:
                self.stats["ignored"] += 1
                continue
            self.handle_text(m.text)
        return len(incoming)

    def run(self, stop: threading.Event) -> None:
        failures = 0
        while not stop.is_set():
            if self.heartbeat is not None:
                self.heartbeat()
            try:
                self.poll_once()
                failures = 0
                stop.wait(self.poll_seconds)
            except IMessagePermissionError:
                raise  # the supervisor logs the instructions loudly
            except (IMessageError, sqlite3.Error) as e:
                failures += 1
                wait = min(60.0, 2.0**failures)
                log.warning("iMessage polling failed (%s); retrying in %.0fs", e, wait)
                stop.wait(wait)

    # one owner message --------------------------------------------------------------------

    def handle_text(self, text: str | None) -> None:
        with self._lock:
            if not text:
                self.deliver([OutMessage(NOT_TEXT)])
                return
            m = _REPLY.match(text)
            if m and self.menu:
                picked = self.menu.get(m.group(1).lower())
                if picked == _EDIT:
                    self.deliver([OutMessage(EDIT_PROMPT)])
                    return
                if isinstance(picked, Button):
                    self._work(lambda: self.assistant.handle_button(IMESSAGE_CHAT_ID, picked.data),
                               kind="button", text=picked.data)  # fmt: skip
                    return
                if m.group(1).isdigit():
                    self.deliver([OutMessage(STALE_MENU)])
                    return
            self._work(lambda: self.assistant.handle_message(IMESSAGE_CHAT_ID, text),
                       kind="message", text=text)  # fmt: skip

    def _work(self, fn: Callable[[], list], *, kind: str = "message", text: str = "") -> None:
        from jobpilot.monitor import turns

        with turns.collect(kind, text) as trace:
            try:
                replies = fn()
            except IMessagePermissionError:
                raise
            except Exception as e:
                log.exception("assistant failed")
                trace.error = type(e).__name__
                self._save_trace(trace, [OutMessage(OOPS)])
                self.deliver([OutMessage(OOPS)])
                return
        self.stats["handled"] += 1
        self._save_trace(trace, list(replies or []))
        self.deliver(list(replies or []))

    def _save_trace(self, trace, replies: list) -> None:
        save = getattr(self.assistant, "save_turn_trace", None)
        if callable(save):
            try:
                save(IMESSAGE_CHAT_ID, trace, replies)
            except Exception:  # noqa: BLE001 - a trace never breaks a reply
                log.exception("saving the chat trace failed")

    # output -------------------------------------------------------------------------------

    def deliver(self, messages: Sequence[Any]) -> int:
        """Post each message; the reply-keyword menu goes under the last one with buttons
        and replaces any earlier menu (a batch with no buttons clears it). Previews are
        marked delivered only after osascript reports success."""
        with self._lock:
            messages = list(messages)
            last_with_buttons = max((i for i, m in enumerate(messages)
                                     if getattr(m, "buttons", ())), default=None)  # fmt: skip
            self.menu = {}  # the old menu dies as soon as anything new is posted
            n = 0
            for i, m in enumerate(messages):
                image = str(getattr(m, "image", "") or "")
                if image:
                    try:
                        self.messenger.post_file(image)
                        n += 1
                    except IMessagePermissionError:
                        raise
                    except IMessageError as e:  # the text still says where things stand
                        log.warning("could not post the screenshot: %s", e)
                text = plain(str(getattr(m, "text", "") or ""))
                buttons = tuple(getattr(m, "buttons", ()) or ())
                menu: dict[str, Button | str] = {}
                if buttons and i == last_with_buttons:
                    line, menu = menu_for(buttons)
                    text = f"{text}\n\n{line}" if text else line
                elif buttons:
                    text += "\n\n(Ask me to show this one again to answer it.)"
                for chunk in split_text(text):
                    self.messenger.post(chunk)
                    n += 1
                if menu:
                    self.menu = menu
                ids = delivered_action_ids([m]) if i == last_with_buttons else []
                mark = getattr(self.assistant, "mark_delivered", None)
                if ids and callable(mark):
                    mark(ids)
            return n

    def deliver_to_owner(self, messages: Sequence[Any]) -> int:
        return self.deliver(messages)


class FixedOwner:
    """The Service's pairing stand-in for iMessage: the owner chat is fixed."""

    def owner(self) -> str:
        return IMESSAGE_CHAT_ID


def make_channel(cfg: Config, assistant: Any, **kw) -> IMessageChannel:
    handle = load_handle(cfg)
    if not handle:
        raise ConfigError("no iMessage owner handle yet: run "
                          "`jobpilot imessage setup --handle +14155550100`")  # fmt: skip
    return IMessageChannel(assistant, ChatDB(handle), Messenger(handle),
                           state_path=cfg.home / STATE_FILE, **kw)  # fmt: skip


# -- CLI ------------------------------------------------------------------------------------

imessage_app = typer.Typer(no_args_is_help=True,
                           help="Text the assistant over iMessage (this Mac only).")
console = Console()


def _cfg() -> Config:
    from jobpilot.config import load_config

    try:
        return load_config()
    except JobPilotError as e:
        console.print(f"[red]Error:[/red] {escape(str(e))}")
        raise typer.Exit(1) from None


@imessage_app.command("setup")
def setup_cmd(handle: str = typer.Option(..., "--handle",
                                         help="Your phone number or Apple ID email")) -> None:
    """Save the ONE handle JobPilot listens to and texts."""
    cfg = _cfg()
    try:
        n = save_handle(cfg, handle)
    except JobPilotError as e:
        console.print(f"[red]Error:[/red] {escape(str(e))}")
        raise typer.Exit(1) from None
    console.print(f"Saved: JobPilot listens only to {escape(n)}. Next: `jobpilot imessage "
                  "check`, then `jobpilot serve --channel imessage`.")  # fmt: skip


@imessage_app.command("check")
def check_cmd() -> None:
    """Check Full Disk Access (chat.db, read-only) and Automation (Messages); posts nothing."""
    cfg = _cfg()
    handle = load_handle(cfg)
    if not handle:
        console.print("No handle yet: `jobpilot imessage setup --handle +14155550100`.")
        raise typer.Exit(1)
    problems = permission_problems(ChatDB(handle), Messenger(handle))
    for p in problems:
        console.print(escape(p), highlight=False)
        console.print()
    if problems:
        raise typer.Exit(1)
    console.print(f"Ready: reading chat.db and posting to {escape(handle)} both work.")
