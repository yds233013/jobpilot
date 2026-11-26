"""``jobpilot telegram setup | status | unpair``: the bot token and owner pairing.

The token is asked for with hidden input, checked with ``getMe`` and stored in
``~/.jobpilot/telegram.toml`` (mode 600; never in config.toml, never logged or printed).
Pairing: setup prints a random 6-digit code (valid 10 minutes, 5 tries, stored only as a
salted hash). The user sends ``/start <code>`` to the bot from their phone; that private
chat's id becomes ``telegram_owner_chat_id`` in config.toml. Setup waits for the code
itself; a running ``jobpilot serve`` accepts it too.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import re
import secrets
import threading
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from jobpilot.config import Config, ConfigError, load_config, write_private_file
from jobpilot.errors import JobPilotError

PAIRING_TTL = timedelta(minutes=10)
MAX_PAIRING_FAILURES = 5
OWNER_KEY = "telegram_owner_chat_id"

telegram_app = typer.Typer(no_args_is_help=True, help="Text your assistant on Telegram.")
console = Console()


def secrets_path(cfg: Config) -> Path:
    return cfg.home / "telegram.toml"


def _toml_value(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return json.dumps(str(v))  # a JSON string is a valid TOML basic string


def read_secrets(cfg: Config) -> dict:
    path = secrets_path(cfg)
    if not path.exists():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"Cannot read {path}: {e}") from e
    return data


def write_secrets(cfg: Config, data: dict) -> None:
    lines = ["# JobPilot Telegram secrets. Private (mode 600); do not share or commit."]
    lines += [f"{k} = {_toml_value(v)}" for k, v in data.items() if v is not None]
    write_private_file(secrets_path(cfg), "\n".join(lines) + "\n")


def set_config_value(cfg: Config, key: str, value: str) -> None:
    """Set one top-level string key in config.toml, keeping every other line as is."""
    path = cfg.config_path
    text = path.read_text(encoding="utf-8")
    line = f"{key} = {_toml_value(value)}"
    pattern = re.compile(rf"^{re.escape(key)}\s*=.*$", re.M)
    if pattern.search(text):
        text = pattern.sub(lambda _m: line, text, count=1)
    else:  # top-level keys must come before the first [table]
        m = re.search(r"^\[", text, re.M)
        at = m.start() if m else len(text)
        prefix = text[:at]
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        text = prefix + line + "\n" + ("\n" if m else "") + text[at:]
    tomllib.loads(text)  # never write a file we could not read back
    write_private_file(path, text)


def _hash(salt: str, code: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


@dataclass
class PairingStore:
    """Owner chat id + the pending pairing code. Thread-safe; the files are the truth."""

    cfg: Config
    _owner: str = ""

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self._owner = self.cfg.telegram_owner_chat_id
        self._mtime = self._config_mtime()

    def _config_mtime(self) -> float | None:
        try:
            return self.cfg.config_path.stat().st_mtime
        except OSError:
            return None

    def owner(self) -> str:
        """The paired chat id; re-read when config.toml changes (unpair takes effect live)."""
        mtime = self._config_mtime()
        if mtime != self._mtime:
            self._mtime = mtime
            try:
                raw = tomllib.loads(self.cfg.config_path.read_text(encoding="utf-8"))
                self._owner = str(raw.get(OWNER_KEY, "") or "").strip()
            except (OSError, tomllib.TOMLDecodeError):
                pass  # keep the last good value
        return self._owner

    def start_pairing(self, now: datetime) -> str:
        code = f"{secrets.randbelow(10**6):06d}"
        salt = secrets.token_hex(16)
        with self._lock:
            data = read_secrets(self.cfg)
            data.update(pairing_salt=salt, pairing_code_sha256=_hash(salt, code),
                        pairing_expires_at=(now + PAIRING_TTL).isoformat(timespec="seconds"),
                        pairing_failures=0)  # fmt: skip
            write_secrets(self.cfg, data)
        return code

    def pending(self, now: datetime) -> datetime | None:
        data = read_secrets(self.cfg)
        exp = data.get("pairing_expires_at")
        if not data.get("pairing_code_sha256") or not exp:
            return None
        when = datetime.fromisoformat(exp)
        return when if when > now else None

    def try_pair(self, chat_id: str, code: str, now: datetime) -> str:
        """``paired`` | ``wrong`` | ``expired`` | ``locked`` | ``none``."""
        with self._lock:
            data = read_secrets(self.cfg)
            digest, salt = data.get("pairing_code_sha256"), data.get("pairing_salt", "")
            if not digest:
                return "none"
            if datetime.fromisoformat(data["pairing_expires_at"]) <= now:
                self._clear(data)
                return "expired"
            if not hmac.compare_digest(_hash(salt, code.strip()), digest):
                data["pairing_failures"] = int(data.get("pairing_failures", 0)) + 1
                if data["pairing_failures"] >= MAX_PAIRING_FAILURES:
                    self._clear(data)
                    return "locked"
                write_secrets(self.cfg, data)
                return "wrong"
            set_config_value(self.cfg, OWNER_KEY, chat_id)
            self._owner, self._mtime = chat_id, self._config_mtime()
            self._clear(data)
            return "paired"

    def _clear(self, data: dict) -> None:
        for k in ("pairing_salt", "pairing_code_sha256", "pairing_expires_at",
                  "pairing_failures"):  # fmt: skip
            data.pop(k, None)
        write_secrets(self.cfg, data)

    def unpair(self) -> None:
        with self._lock:
            set_config_value(self.cfg, OWNER_KEY, "")
            self._owner, self._mtime = "", self._config_mtime()


def load_token(cfg: Config) -> str:
    token = read_secrets(cfg).get("bot_token", "")
    if not token:
        raise JobPilotError("Telegram is not set up yet: run jobpilot telegram setup")
    return token


def make_api(token: str):
    """Module-level so tests can swap in a fake transport."""
    from jobpilot.assistant.channels.telegram import TelegramAPI

    return TelegramAPI(token)


def _now() -> datetime:
    return datetime.now(UTC)


def mask_chat_id(chat_id: str) -> str:
    return f"...{chat_id[-3:]}" if len(chat_id) > 3 else "set"


# -- CLI ------------------------------------------------------------------------------------


def _fail(msg: str) -> None:
    console.print(f"[red]Error:[/red] {escape(msg)}")
    raise typer.Exit(1)


def _cfg() -> Config:
    try:
        return load_config()
    except JobPilotError as e:
        _fail(str(e))
    raise AssertionError("unreachable")  # pragma: no cover


@telegram_app.command("setup")
def setup_cmd(
    wait_minutes: int = typer.Option(
        10, "--wait", min=0, max=10, help="Minutes to wait here for the /start code"
    ),  # fmt: skip
    keep_token: bool = typer.Option(False, "--keep-token", help="Reuse the saved bot token"),
) -> None:
    """Connect your Telegram bot: token (hidden input), check it, then pair your phone."""
    from jobpilot.assistant.channels.telegram import TOKEN_RE, TelegramError

    cfg = _cfg()
    saved = read_secrets(cfg)
    token = saved.get("bot_token", "") if keep_token else ""
    if not token:
        console.print(
            "Paste the bot token BotFather gave you (it looks like 123456789:AA...).\n"
            "Typing is hidden; press Enter when done."
        )
        token = getpass.getpass("Bot token: ").strip()
    if not TOKEN_RE.match(token):
        _fail("that doesn't look like a bot token (expected digits, a colon, then letters)")
    api = make_api(token)
    try:
        me = api.get_me()
    except TelegramError as e:
        _fail(f"Telegram didn't accept that token ({e}). Copy it again from BotFather.")
    username = str(me.get("username") or "")
    saved.update(bot_token=token, bot_username=username)
    write_secrets(cfg, saved)
    where = escape(str(secrets_path(cfg)))
    console.print(f"[green]OK[/green] Connected to your bot @{escape(username)}. "
                  f"Token saved to {where} (only you can read it).")  # fmt: skip

    store = PairingStore(cfg)
    code = store.start_pairing(_now())
    console.print(
        "\nNow pair your phone: open Telegram, find "
        f"[bold]@{escape(username)}[/bold], and send it this message:\n\n"
        f"    [bold]/start {code}[/bold]\n\n"
        f"The code works once and expires in {int(PAIRING_TTL.total_seconds() // 60)} minutes."
    )
    previous = store.owner()
    if previous:
        console.print(f"(This replaces the chat paired now, {mask_chat_id(previous)}, "
                      "once the new code is used.)")  # fmt: skip
    if wait_minutes == 0:
        console.print("Not waiting; `jobpilot serve` will accept the code while it runs.")
        return
    _wait_for_pairing(api, store, minutes=wait_minutes, previous=previous)


def _wait_for_pairing(api, store: PairingStore, *, minutes: int, previous: str = "") -> None:
    from jobpilot.assistant.channels.telegram import TelegramAPIError, TelegramChannel

    class _NoAssistant:  # pairing only: nothing reaches an Assistant during setup
        def handle_message(self, chat_id, text):
            return [_Reply("Paired. Start `jobpilot serve` on your Mac and text me again.")]

        def handle_button(self, chat_id, data):
            return []

    channel = TelegramChannel(api, _NoAssistant(), store, clock=_now)
    deadline = _now() + timedelta(minutes=minutes)
    console.print("Waiting for your message... (Ctrl-C to stop; you can pair later)")
    try:
        while _now() < deadline and store.owner() in ("", previous):
            try:
                channel.poll_once(timeout=min(30, max(1, int((deadline - _now()).total_seconds()))))
            except TelegramAPIError as e:
                if e.code == 409:
                    console.print("`jobpilot serve` is already running and will accept the code.")
                    return
                raise
    except KeyboardInterrupt:
        console.print("\nStopped waiting. The code still works while `jobpilot serve` runs.")
        return
    if store.owner() not in ("", previous):
        # confirm the pending updates so serve doesn't see the /start again
        try:
            api.get_updates(channel.offset, timeout=0)
        except JobPilotError:
            pass
        console.print(f"[green]Paired[/green] with chat {mask_chat_id(store.owner())}. "
                      "Next: `jobpilot serve` (or `jobpilot service install --yes`).")  # fmt: skip
    else:
        console.print("No code arrived in time. Run `jobpilot telegram setup --keep-token` "
                      "for a new one.")  # fmt: skip


@dataclass(frozen=True)
class _Reply:
    text: str
    buttons: tuple = ()


@telegram_app.command("status")
def status_cmd(
    check: bool = typer.Option(True, "--check/--no-check", help="Ask Telegram (getMe)"),
) -> None:
    """Is a bot connected, which chat is paired, is the service running?"""
    cfg = _cfg()
    data = read_secrets(cfg)
    if not data.get("bot_token"):
        console.print("Telegram: not set up (run jobpilot telegram setup)")
        raise typer.Exit(1)
    line = f"Bot: @{escape(str(data.get('bot_username') or '?'))}"
    if check:
        from jobpilot.assistant.channels.telegram import TelegramError

        try:
            make_api(data["bot_token"]).get_me()
            line += " (token OK)"
        except TelegramError as e:
            line += f" [red](token problem: {escape(str(e))})[/red]"
    console.print(line)
    owner = cfg.telegram_owner_chat_id
    console.print(f"Owner chat: {mask_chat_id(owner) if owner else 'not paired'}")
    exp = PairingStore(cfg).pending(_now())
    if exp is not None:
        console.print(f"Pairing code pending until {exp:%H:%M} UTC")
    from jobpilot.assistant.service import service_status_lines

    for s in service_status_lines(cfg):
        console.print(escape(s), highlight=False)


@telegram_app.command("unpair")
def unpair_cmd(
    forget_token: bool = typer.Option(False, "--forget-token", help="Also delete the bot token"),
) -> None:
    """Stop talking to the paired chat (and optionally delete the bot token)."""
    cfg = _cfg()
    PairingStore(cfg).unpair()
    if forget_token:
        secrets_path(cfg).unlink(missing_ok=True)
        console.print("Unpaired and deleted the bot token.")
    else:
        console.print("Unpaired. Run `jobpilot telegram setup --keep-token` to pair again.")
    console.print("If `jobpilot serve` is running, restart it.")
