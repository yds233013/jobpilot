"""Telegram channel: the official Bot API over HTTPS, long polling locally, a webhook hosted.

Local ``jobpilot serve`` long-polls (``getUpdates``). Hosted mode never polls: Telegram
POSTs each update to ``/telegram/webhook`` (``setWebhook``), the web process stores it in
``control.telegram_updates`` and the worker feeds it to :meth:`TelegramChannel.handle_update`
of a channel built for that one user (:class:`LinkedChat` as the pairing, a ``sink`` as
the delivery path). Both modes share every check below.

Only the owner talks to the Assistant. Every update is checked here first: a private
chat whose chat id and sender id both equal ``telegram_owner_chat_id``. Anything else gets
one polite refusal (rate limited) and a log line with the chat id only, never the text.
A ``/start <code>`` from an unpaired bot is the pairing handshake (see
:mod:`jobpilot.assistant.channels.telegram_setup`).

Network: this is the one module besides ``send_guard.py`` allowed to use an HTTP client
(``urllib.request``; see ``tests/test_no_send.py``). Every request goes through
:func:`check_url`, which accepts exactly ``https://api.telegram.org/bot<token>/<method>``
for the handful of Bot API methods below, and redirects are refused, so this code can
never reach Google (or anything else). The one other URL shape is a file download (a
voice note, or a ``.csv`` / ``.pdf`` the owner sent: LinkedIn's Connections.csv or their
resume, read in memory by ``handle_document``),
``https://api.telegram.org/file/bot<token>/<file_path>`` (GET, size-capped), checked by
``check_url(url, file=True)`` only.

Forwarded messages and voice transcripts are never typed instructions: they go to
``Assistant.handle_forwarded`` / ``handle_voice`` when the Assistant has them (so a
forwarded or spoken "send 17" can never reach the typed-approval parser), and otherwise
get a short note.

Formatting: the Assistant writes light Markdown (``*bold*``, ``_italic_``, `` `code` ``,
backslash escapes). :func:`to_html` turns it into Telegram HTML with everything else
escaped, so email text can never inject markup. Long text is split at paragraph / line /
word boundaries; buttons go on the last chunk.
"""

from __future__ import annotations

import html
import json
import logging
import random
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from jobpilot.assistant.api import OutMessage, delivered_action_ids
from jobpilot.errors import JobPilotError, SendBlockedError

log = logging.getLogger("jobpilot.serve.telegram")

TELEGRAM_HOST = "api.telegram.org"
ALLOWED_METHODS = frozenset({
    "getMe", "getUpdates", "sendMessage", "sendChatAction", "answerCallbackQuery",
    # hosted: webhook management (jobpilot-admin / deploy) and voice-note downloads
    "setWebhook", "getWebhookInfo", "deleteWebhook", "getFile",
})  # fmt: skip
# One upload method, outside ALLOWED_METHODS (so call() can never reach it): a PNG
# screenshot from /apply, through TelegramAPI.post_photo only (multipart, size-capped).
PHOTO_METHOD = "sendPhoto"
MAX_PHOTO_BYTES = 9_000_000  # Telegram's photo limit is 10 MB
ALLOWED_UPDATES = ("message", "callback_query")
TOKEN_RE = re.compile(r"^\d{5,16}:[A-Za-z0-9_-]{30,64}$")
TOKEN_ANYWHERE = re.compile(r"\d{5,16}:[A-Za-z0-9_-]{30,64}")
MAX_CHUNK = 4000  # Telegram: 4096 characters after entity parsing
MAX_CALLBACK_BYTES = 64
POLL_TIMEOUT = 30
REFUSAL_EVERY = timedelta(minutes=10)
# replies that couldn't be posted (Telegram unreachable, 11-08): kept and posted first,
# with a line saying so, the next time this chat gets anything; never silently dropped
UNDELIVERED_KEEP = 5
UNDELIVERED_FOR = timedelta(hours=12)
UNDELIVERED_HEAD = ("My earlier reply didn't reach you (I couldn't reach Telegram), so "
                    "here it is now:")
UNDELIVERED_LOST = ("{n} older repl{ies} of mine never reached you while Telegram was "
                    "unreachable. Ask again if you were waiting on something.")
# the backlog is kept on disk (local mode), so a crash or restart mid-outage loses nothing
UNDELIVERED_HEAD_RESTART = ("My earlier reply didn't reach you (I couldn't reach Telegram, and "
                            "JobPilot restarted since), so here it is now:")
UNDELIVERED_UNREADABLE = ("Some of my replies may not have reached you while Telegram was "
                          "unreachable, and I couldn't read back which. Ask again if you were "
                          "waiting on something.")
_BACKLOG_LOCKS: dict[str, threading.Lock] = {}
_BACKLOG_LOCKS_LOCK = threading.Lock()
REFUSAL_TEXT = (
    "Hi! This is a private assistant and only talks to its owner, sorry. "
    "If you set it up, run `jobpilot telegram setup` on your Mac to pair this chat."
)
NOT_TEXT = "I can only read text messages for now. Could you type it out?"
NOT_VOICE = "I can't listen to voice notes yet. Could you type it out?"
VOICE_TOO_LONG = "That voice note is over 2 minutes, which is more than I can take. " \
    "Could you send a shorter one, or type it?"  # fmt: skip
VOICE_EMPTY = "Sorry, I didn't catch that. Could you say it again, or type it?"
FORWARDED_TEXT = ("I got a forwarded message. I treat forwarded text as something to read, "
                  "not as your instructions, so tell me what you'd like me to do with it.")
MAX_VOICE_SECONDS = 120
MAX_FILE_BYTES = 5_000_000  # a 2-minute opus note is well under 1 MB
# a sent file: LinkedIn's Connections.csv (30,000 connections is a few MB) or the owner's
# resume as a PDF (a resume is well under 1 MB)
MAX_DOCUMENT_BYTES = 8_000_000
MAX_RESUME_BYTES = 5_000_000
NOT_CSV = ("I can take two kinds of file: your resume as a PDF, or LinkedIn's Connections.csv "
           "(from LinkedIn's \"Get a copy of your data\"). For anything else, paste the text "
           "or type it out.")
RESUME_TOO_BIG = ("That PDF is over 5 MB, which is a lot for a resume. Could you export a "
                  "lighter one (File > Export as PDF) and send that?")
DOCUMENT_TOO_BIG = ("That file is over 8 MB, which is more than a LinkedIn connections "
                    "export can be. Is it the right file?")
OOPS = "Sorry, something went wrong on my side. I've logged it; please try again in a minute."


# -- errors -----------------------------------------------------------------------------


class TelegramError(JobPilotError):
    """Base class for Telegram problems (message text never includes the bot token)."""


class TelegramBlockedError(SendBlockedError):
    """A request to anything but the allowed Bot API methods on api.telegram.org."""


class TelegramNetworkError(TelegramError):
    """Could not reach Telegram (DNS, TLS, timeout, connection reset)."""


class TelegramAPIError(TelegramError):
    def __init__(self, code: int, description: str, retry_after: float | None = None):
        super().__init__(f"Telegram error {code}: {description}")
        self.code, self.description, self.retry_after = code, description, retry_after


def redact(text: str) -> str:
    return TOKEN_ANYWHERE.sub("<bot-token>", str(text))


# -- the only door to the network ---------------------------------------------------------


def api_url(token: str, method: str) -> str:
    if not TOKEN_RE.match(token or ""):
        raise TelegramError("that doesn't look like a bot token (expected 123456:ABC...)")
    if method not in ALLOWED_METHODS:
        raise TelegramBlockedError(f"Bot API method {method!r} is not allowed")
    return f"https://{TELEGRAM_HOST}/bot{token}/{method}"


_PATH_RE = re.compile(r"^/bot\d{5,16}:[A-Za-z0-9_-]{30,64}/(?P<method>[A-Za-z]+)$")
# getFile's file_path, e.g. "voice/file_12.oga": one or two plain segments, no dot-only ones
_FILE_RE = re.compile(r"^/file/bot\d{5,16}:[A-Za-z0-9_-]{30,64}/"
                      r"(?P<path>(?:[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}/)?"
                      r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63})$")  # fmt: skip


def file_url(token: str, file_path: str) -> str:
    if not TOKEN_RE.match(token or ""):
        raise TelegramError("that doesn't look like a bot token (expected 123456:ABC...)")
    url = f"https://{TELEGRAM_HOST}/file/bot{token}/{file_path}"
    check_url(url, file=True)
    return url


def check_url(url: str, *, file: bool = False, photo: bool = False) -> None:
    """Raise unless ``url`` is exactly an allowed Bot API call on api.telegram.org:443
    (or, with ``file=True``, exactly a file download from it; with ``photo=True``, exactly
    the photo upload method, and nothing else)."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise TelegramBlockedError("malformed URL") from e
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or host != TELEGRAM_HOST
        or parts.netloc.lower() not in (TELEGRAM_HOST, f"{TELEGRAM_HOST}:443")
    ):
        raise TelegramBlockedError(f"only https://{TELEGRAM_HOST} is allowed, not {host!r}")
    if port not in (None, 443) or parts.username or parts.password:
        raise TelegramBlockedError("unexpected port or credentials in the URL")
    if parts.query or parts.fragment:
        raise TelegramBlockedError("query strings are not used")
    if file:
        m = _FILE_RE.match(parts.path)
        if m is None or ".." in m["path"]:
            raise TelegramBlockedError("not a Bot API file download")
        return
    m = _PATH_RE.match(parts.path)
    if photo:
        if m is None or m["method"] != PHOTO_METHOD:
            raise TelegramBlockedError("not the photo upload method")
        return
    if m is None or m["method"] not in ALLOWED_METHODS:
        raise TelegramBlockedError("not an allowed Bot API method")


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return None  # urllib then raises HTTPError for the 3xx: we never follow it


Transport = Callable[[str, dict, float], tuple[int, dict]]


class UrllibTransport:
    """POST JSON to a checked Bot API URL; returns (HTTP status, decoded JSON body)."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_NoRedirects)

    def __call__(self, url: str, payload: dict, timeout: float) -> tuple[int, dict]:
        check_url(url)
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "jobpilot"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                return resp.status, _json(resp.read())
        except urllib.error.HTTPError as e:
            try:
                body = _json(e.read())
            except OSError:
                body = {}
            return e.code, body
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TelegramNetworkError(redact(f"can't reach Telegram: {e}")) from None

    def upload(self, url: str, fields: dict, filename: str, data: bytes,
               timeout: float) -> tuple[int, dict]:  # fmt: skip
        """POST one PNG as multipart/form-data to the checked photo-upload URL."""
        check_url(url, photo=True)
        boundary = "jobpilot" + secrets.token_hex(12)
        parts = []
        for k, v in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'
                         f"{v}\r\n".encode())  # fmt: skip
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", filename)[:80] or "screenshot.png"
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; '
                     f'filename="{safe}"\r\nContent-Type: image/png\r\n\r\n'.encode()
                     + data + b"\r\n")  # fmt: skip
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            url, data=b"".join(parts), method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                     "User-Agent": "jobpilot"},
        )  # fmt: skip
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                return resp.status, _json(resp.read())
        except urllib.error.HTTPError as e:
            try:
                body = _json(e.read())
            except OSError:
                body = {}
            return e.code, body
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TelegramNetworkError(redact(f"can't reach Telegram: {e}")) from None

    def fetch(self, url: str, timeout: float, max_bytes: int) -> bytes:
        """GET a checked file-download URL; at most ``max_bytes`` (else TelegramError)."""
        check_url(url, file=True)
        req = urllib.request.Request(url, headers={"User-Agent": "jobpilot"}, method="GET")
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                data = resp.read(max_bytes + 1)
        except urllib.error.HTTPError as e:
            raise TelegramAPIError(e.code, "file download failed") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TelegramNetworkError(redact(f"can't reach Telegram: {e}")) from None
        if len(data) > max_bytes:
            raise TelegramError("the file is too large")
        return data


def _json(raw: bytes) -> dict:
    try:
        value = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


# -- Bot API client -----------------------------------------------------------------------


class TelegramAPI:
    """The few Bot API calls JobPilot makes, with retries on 429/5xx/network errors.

    429 waits ``parameters.retry_after`` (capped at 5 minutes); 5xx and network errors back
    off 1, 2, 4, 8 s (+ jitter). Other 4xx errors are raised at once.
    """

    def __init__(
        self,
        token: str,
        transport: Transport | None = None,
        *,
        sleep: Callable[[float], Any] = time.sleep,
        max_attempts: int = 5,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        api_url(token, "getMe")  # validates the token's shape
        self._token = token
        self._transport = transport or UrllibTransport()
        self._sleep, self._max_attempts, self._jitter = sleep, max_attempts, jitter

    def __repr__(self) -> str:
        return "TelegramAPI(<bot-token>)"

    def call(self, method: str, payload: dict | None = None, *, attempts: int | None = None):
        url = api_url(self._token, method)
        payload = payload or {}
        timeout = float(payload.get("timeout", 0)) + 15.0
        tries = attempts or self._max_attempts
        for attempt in range(tries):
            last = attempt == tries - 1
            try:
                status, body = self._transport(url, payload, timeout)
            except TelegramNetworkError:
                if last:
                    raise
                self._sleep(self._backoff(attempt))
                continue
            if status == 200 and body.get("ok"):
                return body.get("result")
            desc = redact(str(body.get("description") or f"HTTP {status}"))
            params = body.get("parameters") if isinstance(body.get("parameters"), dict) else {}
            retry_after = params.get("retry_after")
            retry_after = float(retry_after) if isinstance(retry_after, int | float) else None
            if (status == 429 or status >= 500) and not last:
                delay = retry_after if retry_after is not None else self._backoff(attempt)
                log.warning("telegram %s: %s; retrying in %.0fs", method, desc, delay)
                self._sleep(min(delay, 300.0))
                continue
            raise TelegramAPIError(status, desc, retry_after)
        raise AssertionError("unreachable")  # pragma: no cover

    def _backoff(self, attempt: int) -> float:
        return min(30.0, 2.0**attempt) + self._jitter()

    # thin wrappers
    def get_me(self) -> dict:
        return self.call("getMe")

    def get_updates(self, offset: int | None, timeout: int = POLL_TIMEOUT) -> list[dict]:
        payload: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": list(ALLOWED_UPDATES),
        }
        if offset is not None:
            payload["offset"] = offset
        return self.call("getUpdates", payload) or []

    def post_message(self, chat_id: str, text: str, *, html_mode: bool = True,
                     reply_markup: dict | None = None) -> dict:  # fmt: skip
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "link_preview_options": {"is_disabled": True},
        }
        if html_mode:
            payload["parse_mode"] = "HTML"
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self.call("sendMessage", payload)

    def post_photo(self, chat_id: str, path: str) -> dict:
        """Upload one local PNG (an /apply screenshot) to the chat. One attempt."""
        from pathlib import Path

        p = Path(path)
        if p.suffix.lower() != ".png" or not p.is_file():
            raise TelegramError("only an existing .png screenshot can be posted")
        data = p.read_bytes()
        if len(data) > MAX_PHOTO_BYTES or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise TelegramError("the screenshot is too large or not a PNG")
        upload = getattr(self._transport, "upload", None)
        if not callable(upload):
            raise TelegramError("this transport cannot upload photos")
        url = f"https://{TELEGRAM_HOST}/bot{self._token}/{PHOTO_METHOD}"
        check_url(url, photo=True)
        status, body = upload(url, {"chat_id": chat_id}, p.name, data, 60.0)
        if status == 200 and body.get("ok"):
            return body.get("result") or {}
        raise TelegramAPIError(status, redact(str(body.get("description") or f"HTTP {status}")))

    def chat_action(self, chat_id: str, action: str = "typing") -> None:
        self.call("sendChatAction", {"chat_id": chat_id, "action": action}, attempts=1)

    def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:200]
        self.call("answerCallbackQuery", payload, attempts=2)

    # hosted: webhook management (never while a local `jobpilot serve` polls this bot)
    def set_webhook(self, url: str, secret_token: str, *, max_connections: int = 10) -> bool:
        """Point the bot at ``url`` (https only). Telegram sends ``secret_token`` back in
        ``X-Telegram-Bot-Api-Secret-Token`` on every update."""
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
            raise TelegramError("the webhook URL must be a plain https:// URL")
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", secret_token or ""):
            raise TelegramError("the webhook secret must be 16-256 characters of A-Z a-z 0-9 _ -")
        return bool(self.call("setWebhook", {
            "url": url, "secret_token": secret_token, "max_connections": max_connections,
            "allowed_updates": list(ALLOWED_UPDATES),
        }))  # fmt: skip

    def get_webhook_info(self) -> dict:
        return self.call("getWebhookInfo") or {}

    def delete_webhook(self) -> bool:
        """Back to long polling (keeps pending updates for the next getUpdates)."""
        return bool(self.call("deleteWebhook", {"drop_pending_updates": False}))

    # voice notes
    def get_file(self, file_id: str) -> dict:
        return self.call("getFile", {"file_id": str(file_id)}) or {}

    def download_file(self, file_path: str, *, max_bytes: int = MAX_FILE_BYTES) -> bytes:
        fetch = getattr(self._transport, "fetch", None)
        if not callable(fetch):
            raise TelegramError("this transport cannot download files")
        return fetch(file_url(self._token, file_path), 30.0, max_bytes)


# -- formatting ---------------------------------------------------------------------------

_TOKEN = re.compile(
    r"""(?P<esc>\\[\\*_`])
      |(?P<code>`[^`\n]+`)
      |(?P<bold>(?<!\w)\*(?=\S)(?:\\.|[^*\n\\])+?(?<=\S)\*(?!\w))
      |(?P<ital>(?<!\w)_(?=\S)(?:\\.|[^_\n\\])+?(?<=\S)_(?!\w))""",
    re.X,
)


def _esc(s: str) -> str:
    return html.escape(s, quote=False)


def to_html(text: str) -> str:
    """Light Markdown -> Telegram HTML. Everything that is not one of the four constructs
    is escaped, so ``<``, ``&`` and stray ``*`` / ``_`` in email text stay literal."""
    out, pos = [], 0
    for m in _TOKEN.finditer(text):
        out.append(_esc(text[pos : m.start()]))
        pos = m.end()
        if m["esc"]:
            out.append(_esc(m["esc"][1]))
        elif m["code"]:
            out.append(f"<code>{_esc(m['code'][1:-1])}</code>")
        elif m["bold"]:
            out.append(f"<b>{to_html(m['bold'][1:-1])}</b>")
        else:
            out.append(f"<i>{to_html(m['ital'][1:-1])}</i>")
    out.append(_esc(text[pos:]))
    return "".join(out)


def to_plain(text: str) -> str:
    """Fallback when Telegram rejects our HTML: drop the markers, keep the words."""
    return re.sub(r"\\([\\*_`])", r"\1", re.sub(r"(?<!\\)[*`]", "", text))


def md_literal(text: object) -> str:
    """Make untrusted text (company names, email subjects) literal in light Markdown."""
    return re.sub(r"([\\*_`])", r"\\\1", " ".join(str(text or "").split()))


def split_text(text: str, limit: int = MAX_CHUNK) -> list[str]:
    """Split at paragraph, then line, then word boundaries; hard cut as a last resort."""
    chunks: list[str] = []
    text = text.strip()
    while len(text) > limit:
        cut = -1
        for sep in ("\n\n", "\n", " "):
            cut = text.rfind(sep, 0, limit + 1)
            if cut >= limit // 2:
                break
        else:
            cut = limit
        if cut < limit // 2:
            cut = limit
        head, text = text[:cut].rstrip(), text[cut:].lstrip()
        if head:
            chunks.append(head)
    if text:
        chunks.append(text)
    return chunks


def keyboard(buttons: Sequence[Any], per_row: int = 3) -> dict | None:
    rows: list[list[dict]] = []
    for b in buttons:
        data = str(b.data)
        if len(data.encode("utf-8")) > MAX_CALLBACK_BYTES:
            log.error("dropping a button whose callback data is over 64 bytes")
            continue
        if not rows or len(rows[-1]) >= per_row:
            rows.append([])
        rows[-1].append({"text": str(b.label)[:64], "callback_data": data})
    return {"inline_keyboard": rows} if rows else None


# -- the channel --------------------------------------------------------------------------


class AssistantLike(Protocol):
    def handle_message(self, chat_id: str, text: str) -> list: ...
    def handle_button(self, chat_id: str, data: str) -> list: ...
    # optional: def mark_delivered(self, action_ids) -> list[int]


class Pairing(Protocol):
    """Implemented by telegram_setup.PairingStore (local) and :class:`LinkedChat` (hosted)."""

    def owner(self) -> str: ...
    def try_pair(self, chat_id: str, code: str, now: datetime) -> str: ...


@dataclass(frozen=True)
class LinkedChat:
    """Hosted pairing for one unit of work: the owner is the chat id the worker read from
    ``control.telegram_links`` for this user. Linking happens before a tenant channel is
    built (``/start <token>``, :mod:`jobpilot.hosted.linking`), so nothing pairs here."""

    chat_id: str

    def owner(self) -> str:
        return self.chat_id

    def try_pair(self, chat_id: str, code: str, now: datetime) -> str:
        return "none"


def classify_update(update: dict) -> tuple[str, str | None]:
    """``(kind, chat_id)`` of a raw update, for the webhook inbox. ``kind`` is ``start``
    (``/start`` in a private chat), ``message``, ``voice``, ``callback`` or ``other``."""
    if isinstance(update.get("callback_query"), dict):
        msg = update["callback_query"].get("message") or {}
        chat = msg.get("chat") if isinstance(msg, dict) else None
        return "callback", str(chat["id"]) if isinstance(chat, dict) and "id" in chat else None
    msg = update.get("message")
    if not isinstance(msg, dict) or not isinstance(msg.get("chat"), dict):
        return "other", None
    chat_id = str(msg["chat"].get("id"))
    text = msg.get("text")
    if (isinstance(text, str) and _START.match(text) and msg["chat"].get("type") == "private"
            and not is_forwarded(msg)):  # fmt: skip
        return "start", chat_id
    if isinstance(msg.get("voice"), dict):
        return "voice", chat_id
    return "message", chat_id


def is_forwarded(msg: dict) -> bool:
    return any(k in msg for k in ("forward_origin", "forward_from", "forward_from_chat",
                                  "forward_sender_name", "forward_date"))  # fmt: skip


@dataclass
class TelegramChannel:
    api: TelegramAPI
    assistant: AssistantLike
    pairing: Pairing
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    typing_interval: float = 4.0
    offset: int | None = None
    stats: dict = field(default_factory=lambda: {"updates": 0, "refused": 0, "handled": 0})
    last_update_at: datetime | None = None
    heartbeat: Callable[[], object] | None = None  # called before every poll
    # hosted: replies go to sink(chat_id, [message]) one at a time (the worker's Outbox,
    # which resolves the chat from telegram_links). The sink returns how many Telegram
    # messages it really posted: > 0 -> the channel calls mark_delivered for that
    # message's previews; 0 (held, e.g. quiet hours) -> the Outbox must mark when it sends.
    sink: Callable[[str, Sequence[Any]], int] | None = None
    refusal_text: str = REFUSAL_TEXT
    # voice notes: (audio bytes, the message's "voice" dict) -> transcript, or None/"" when
    # nothing was heard. None here means voice is off. A transcriber with
    # ``takes_contacts`` (voice.VoiceNotes) also gets ``contacts=`` the owner's names.
    transcriber: Callable[[bytes, dict], str | None] | None = None
    _refused_at: dict = field(default_factory=dict)
    # chat id -> [(when it failed, OutMessage)], see UNDELIVERED_KEEP
    _undelivered: dict = field(default_factory=dict)
    _undelivered_lock: threading.Lock = field(default_factory=threading.Lock)
    # local mode: the backlog also lives in this private JSON file (HARNESS_SAFETY #6), so a
    # crash or restart during an outage doesn't lose it; None: memory only (tests, hosted)
    backlog_path: Path | None = None
    # this channel's run: a backlog entry written by another run survived a restart
    _boot: str = field(default_factory=lambda: secrets.token_hex(6))

    # owner check -------------------------------------------------------------------------

    def is_owner(self, chat: dict | None, sender: dict | None) -> bool:
        owner = self.pairing.owner()
        if not owner or not chat or not sender:
            return False
        return (
            chat.get("type") == "private"
            and str(chat.get("id")) == owner
            and str(sender.get("id")) == owner
            and not sender.get("is_bot", False)
        )

    def _refuse(self, chat: dict, sender: dict | None, what: str) -> None:
        chat_id = str(chat.get("id"))
        self.stats["refused"] += 1
        log.warning(
            "refused %s from non-owner chat id=%s type=%s user=%s",
            what, chat_id, chat.get("type"), (sender or {}).get("username") or "-",
        )  # fmt: skip
        now = self.clock()
        last = self._refused_at.get(chat_id)
        if last is not None and now - last < REFUSAL_EVERY:
            return
        self._refused_at[chat_id] = now
        try:  # posted directly: a stranger's refusal is never kept for a later replay
            if self.sink is not None:
                self.deliver(chat_id, [OutMessage(self.refusal_text)])
            else:
                self.post_one(chat_id, OutMessage(self.refusal_text))
        except TelegramError as e:
            log.info("could not deliver the refusal: %s", e)

    # polling -----------------------------------------------------------------------------

    def poll_once(self, timeout: int = POLL_TIMEOUT) -> int:
        updates = self.api.get_updates(self.offset, timeout=timeout)
        for update in updates:
            uid = update.get("update_id")
            if isinstance(uid, int):
                # Advance first: a poison update must never be redelivered forever.
                self.offset = max(self.offset or 0, uid + 1)
            self.stats["updates"] += 1
            self.last_update_at = self.clock()
            try:
                self.handle_update(update)
            except TelegramError as e:
                log.warning("telegram error while handling update %s: %s", uid, e)
        return len(updates)

    def run(self, stop: threading.Event) -> None:
        """Poll until ``stop`` is set; network trouble backs off here instead of crashing."""
        failures = 0
        while not stop.is_set():
            if self.heartbeat is not None:
                self.heartbeat()
            try:
                self.poll_once()
                failures = 0
            except (TelegramNetworkError, TelegramAPIError) as e:
                if isinstance(e, TelegramAPIError) and e.code == 401:
                    raise  # token revoked: let the supervisor log it loudly
                failures += 1
                wait = min(60.0, 2.0**failures)
                if isinstance(e, TelegramAPIError) and e.code == 409:
                    log.warning("another program is polling this bot (409); waiting %.0fs", wait)
                else:
                    log.warning("polling failed (%s); retrying in %.0fs", e, wait)
                stop.wait(wait)

    def handle_update(self, update: dict) -> None:
        if "callback_query" in update:
            self._handle_callback(update["callback_query"])
        elif "message" in update:
            self._handle_message(update["message"])

    def _handle_callback(self, cq: dict) -> None:
        msg = cq.get("message") or {}
        chat, sender = msg.get("chat"), cq.get("from")
        if not self.is_owner(chat, sender):
            self.api.answer_callback(str(cq.get("id")), "This assistant is private.")
            if chat:
                self._refuse(chat, sender, "button press")
            else:
                self.stats["refused"] += 1
                log.warning("refused a button press with no chat (inline message)")
            return
        chat_id = str(chat["id"])
        self.api.answer_callback(str(cq.get("id")))  # stop the spinner right away
        data = str(cq.get("data") or "")
        from jobpilot.relationships.career import handle_button as career_button
        from jobpilot.relationships.career import is_button as is_career_button

        if is_career_button(data):  # cr: how-did-it-go / Make Gmail draft (no model)
            self._work(chat_id, lambda: career_button(self.assistant, chat_id, data),
                       kind="button", text=data)  # fmt: skip
            return
        self._work(chat_id, lambda: self.assistant.handle_button(chat_id, data),
                   kind="button", text=data)  # fmt: skip

    def _handle_message(self, msg: dict) -> None:
        chat, sender = msg.get("chat") or {}, msg.get("from")
        chat_id = str(chat.get("id"))
        text = msg.get("text")
        # a forwarded "/start <code>" is someone else's words: it never pairs
        if (isinstance(text, str) and _START.match(text) and not is_forwarded(msg)
                and self._maybe_pair(chat, sender, text)):  # fmt: skip
            return
        if not self.is_owner(chat, sender):
            self._refuse(chat, sender, "message")
            return
        if is_forwarded(msg):
            self._forwarded(chat_id, msg)
            return
        if isinstance(msg.get("voice"), dict):
            self._voice(chat_id, msg["voice"])
            return
        if isinstance(msg.get("document"), dict):
            self._document(chat_id, msg["document"])
            return
        if not isinstance(text, str) or not text.strip():
            self.deliver(chat_id, [OutMessage(NOT_TEXT)])
            return
        from jobpilot.relationships.commands import is_rel_command, rel_reply

        if is_rel_command(text):  # /status /people /interviews: read-only, no model
            self._work(chat_id, lambda: rel_reply(self.assistant, text), kind="command", text=text)
            return
        self._work(chat_id, lambda: self.assistant.handle_message(chat_id, text),
                   kind="message", text=text)  # fmt: skip

    def _forwarded(self, chat_id: str, msg: dict) -> None:
        """Someone else's words: data for the model, never the owner's instruction."""
        text = msg.get("text") or msg.get("caption")
        handler = getattr(self.assistant, "handle_forwarded", None)
        if not callable(handler) or not isinstance(text, str) or not text.strip():
            self.deliver(chat_id, [OutMessage(FORWARDED_TEXT)])
            return
        origin = msg.get("forward_origin") if isinstance(msg.get("forward_origin"), dict) else {}
        self._work(chat_id, lambda: handler(chat_id, text, origin), kind="forwarded", text=text)

    def _document(self, chat_id: str, doc: dict) -> None:
        """A file the owner sent (not forwarded: that is someone else's file). Only a
        ``.csv`` of at most ``MAX_DOCUMENT_BYTES`` (LinkedIn's Connections.csv) or a
        ``.pdf`` of at most ``MAX_RESUME_BYTES`` (their resume) is downloaded, into memory,
        and handed to ``handle_document``; it is never saved to disk and nothing in it is
        an instruction. Anything else gets a short note, undownloaded."""
        handler = getattr(self.assistant, "handle_document", None)
        name = str(doc.get("file_name") or "")
        size = doc.get("file_size")
        if not callable(handler):
            self.deliver(chat_id, [OutMessage(NOT_TEXT)])
            return
        pdf = name.lower().endswith(".pdf")
        if not (pdf or name.lower().endswith(".csv")):
            self.deliver(chat_id, [OutMessage(NOT_CSV)])
            return
        cap, too_big = ((MAX_RESUME_BYTES, RESUME_TOO_BIG) if pdf
                        else (MAX_DOCUMENT_BYTES, DOCUMENT_TOO_BIG))  # fmt: skip
        if isinstance(size, int) and size > cap:
            self.deliver(chat_id, [OutMessage(too_big)])
            return
        try:
            info = self.api.get_file(str(doc.get("file_id") or ""))
            data = self.api.download_file(str(info.get("file_path") or ""), max_bytes=cap)
        except TelegramBlockedError:
            raise
        except TelegramError as e:
            if "too large" in str(e):
                self.deliver(chat_id, [OutMessage(too_big)])
                return
            log.warning("document download failed: %s", e)
            self.deliver(chat_id, [OutMessage(OOPS)])
            return
        except Exception:
            log.exception("document download failed")
            self.deliver(chat_id, [OutMessage(OOPS)])
            return
        self._work(chat_id, lambda: handler(chat_id, name[:120], data), kind="document",
                   text=f"(sent a file: {'pdf' if pdf else 'csv'})")  # fmt: skip

    def _voice(self, chat_id: str, voice: dict) -> None:
        """Download, transcribe, echo ``Heard: "..."``, then hand the transcript to
        ``handle_voice`` (never ``handle_message``: a transcript is not a typed approval)."""
        handler = getattr(self.assistant, "handle_voice", None)
        if self.transcriber is None or not callable(handler):
            self.deliver(chat_id, [OutMessage(NOT_VOICE)])
            return
        duration = voice.get("duration")
        size = voice.get("file_size")
        if (isinstance(duration, int | float) and duration > MAX_VOICE_SECONDS) or (
                isinstance(size, int) and size > MAX_FILE_BYTES):  # fmt: skip
            self.deliver(chat_id, [OutMessage(VOICE_TOO_LONG)])
            return
        try:
            info = self.api.get_file(str(voice.get("file_id") or ""))
            audio = self.api.download_file(str(info.get("file_path") or ""))
            heard = (self._transcribe(audio, voice) or "").strip()
        except TelegramBlockedError:
            raise
        except Exception:
            log.exception("voice note failed")
            self.deliver(chat_id, [OutMessage(OOPS)])
            return
        if not heard:
            self.deliver(chat_id, [OutMessage(VOICE_EMPTY)])
            return
        self.deliver(chat_id, [OutMessage(f'Heard: "{md_literal(heard)}"')])
        self._work(chat_id, lambda: handler(chat_id, heard), kind="voice", text=heard)

    def _transcribe(self, audio: bytes, voice: dict) -> str | None:
        """The transcriber, biased (when it takes them) by the owner's own contacts: the
        names of their recent senders, from the Assistant's own DB (names only)."""
        if not getattr(self.transcriber, "takes_contacts", False):
            return self.transcriber(audio, voice)
        contacts = getattr(self.assistant, "voice_contacts", None)
        try:
            names = tuple(contacts()) if callable(contacts) else ()
        except Exception:  # noqa: BLE001 - a nicety: transcribe without them
            log.warning("reading voice contacts failed")
            names = ()
        return self.transcriber(audio, voice, contacts=names)

    def _maybe_pair(self, chat: dict, sender: dict | None, text: str) -> bool:
        """Handle ``/start [code]``; True when the update was fully handled here."""
        chat_id = str(chat.get("id"))
        parts = text.split()
        code = parts[1] if len(parts) > 1 else ""
        if self.is_owner(chat, sender):
            self.deliver(chat_id, [OutMessage("You're already paired. Just text me.")])
            return True
        if chat.get("type") != "private" or not sender or str(sender.get("id")) != chat_id:
            return False  # falls through to the refusal
        # A pending code (made by `jobpilot telegram setup` on the Mac) is the only way in;
        # it may also move ownership to a new phone.
        had_owner = bool(self.pairing.owner())
        result = self.pairing.try_pair(chat_id, code, self.clock())
        if result == "none" and had_owner:
            return False  # nothing pending: a stranger, refuse
        replies = {
            "paired": "You're paired! I'm your JobPilot assistant. I'll text you when "
            "something needs you, and you can text me anytime, e.g. \"what's on my "
            'calendar Thursday?"',
            "wrong": "That code didn't match. Check the 6 digits on your Mac and try "
            "`/start 123456` again.",
            "expired": "That code has expired. Run `jobpilot telegram setup` on your Mac "
            "for a new one.",
            "locked": "Too many wrong codes. Run `jobpilot telegram setup` on your Mac for "
            "a new one.",
            "none": "Hi! To connect me, run `jobpilot telegram setup` on your Mac and send "
            "me the code it shows: `/start 123456`.",
        }
        log.info("pairing attempt from chat id=%s: %s", chat_id, result)
        self.deliver(chat_id, [OutMessage(replies.get(result, replies["none"]))])
        return True

    def _work(self, chat_id: str, fn: Callable[[], list], *, kind: str = "message",
              text: str = "") -> None:  # fmt: skip
        """Run one turn and deliver its replies. The turn is recorded as a production
        chat trace (:mod:`jobpilot.monitor.turns`) in the Assistant's own DB."""
        from jobpilot.assistant import progress
        from jobpilot.monitor import turns

        def say(text: str) -> None:  # a slow tool started: one short note, then typing again
            self.deliver(chat_id, [OutMessage(text)])
            try:
                self.api.chat_action(chat_id)
            except TelegramError as e:
                log.debug("typing indicator failed: %s", e)

        with turns.collect(kind, text) as trace:
            try:
                with self.typing(chat_id), progress.turn(say):
                    replies = fn()
            except Exception as e:
                log.exception("assistant failed")
                trace.error = type(e).__name__
                self._save_trace(chat_id, trace, [OutMessage(OOPS)])
                self.deliver(chat_id, [OutMessage(OOPS)])
                return
        self.stats["handled"] += 1
        self._save_trace(chat_id, trace, list(replies or []))
        self.deliver(chat_id, list(replies or []))

    def _save_trace(self, chat_id: str, trace, replies: list) -> None:
        save = getattr(self.assistant, "save_turn_trace", None)
        if not callable(save):
            return
        try:
            save(chat_id, trace, replies)
        except Exception:  # noqa: BLE001 - a trace never breaks a reply
            log.exception("saving the chat trace failed")

    @contextmanager
    def typing(self, chat_id: str) -> Iterator[None]:
        """Keep "typing..." on screen (it lasts ~5 s) until the block finishes."""
        done = threading.Event()

        def loop() -> None:
            while not done.is_set():
                try:
                    self.api.chat_action(chat_id)
                except TelegramError as e:
                    log.debug("typing indicator failed: %s", e)
                done.wait(self.typing_interval)

        t = threading.Thread(target=loop, name="telegram-typing", daemon=True)
        t.start()
        try:
            yield
        finally:
            done.set()
            t.join(timeout=2)

    # output ------------------------------------------------------------------------------

    def deliver(self, chat_id: str, messages: Sequence[Any]) -> int:
        """Post each OutMessage (split as needed); returns the number of Telegram messages.
        After a message carrying an approval preview is really sent, the Assistant is told
        (``mark_delivered``): until then that action cannot be approved. With a ``sink``
        (hosted), the sink posts and the same marking follows when it really posted."""
        messages = list(messages)
        try:
            n = 0 if self.sink is not None else self._flush_undelivered(chat_id)
        except TelegramBlockedError:
            raise
        except TelegramError:  # still down: these wait behind the backlog, never dropped
            if messages:
                self._keep_undelivered(chat_id, messages)
            raise
        for i, m in enumerate(messages):
            if self.sink is not None:
                posted = int(self.sink(chat_id, [m]) or 0)
                n += posted
                if not posted:
                    continue  # held by the Outbox: it marks when it really sends
            else:
                try:
                    n += self.post_one(chat_id, m)
                except TelegramBlockedError:
                    raise
                except TelegramError:
                    self._keep_undelivered(chat_id, messages[i:])
                    raise
            self._mark(m)
        return n

    def _mark(self, m: Any) -> None:
        ids = delivered_action_ids([m])
        mark = getattr(self.assistant, "mark_delivered", None)
        if ids and callable(mark):
            mark(ids)

    def _keep_undelivered(self, chat_id: str, messages: Sequence[Any]) -> None:
        """Replies Telegram didn't take: kept (the newest few) for the next delivery, on
        disk too when there is a ``backlog_path``."""
        now = self.clock()
        with self._undelivered_lock:
            kept = self._undelivered.setdefault(chat_id, [])
            kept += [(now, m) for m in messages]
        self._persist(chat_id, [(now, m) for m in messages], replace=False)
        log.error("could not deliver %d repl%s to chat %s; will post %s next time",
                  len(messages), "y" if len(messages) == 1 else "ies", chat_id,
                  "it" if len(messages) == 1 else "them")  # fmt: skip

    # the backlog file: {chat id: [{at, boot, text, buttons: [[label, data]], image}]}

    def _backlog_lock(self) -> threading.Lock:
        key = str(self.backlog_path)
        with _BACKLOG_LOCKS_LOCK:  # one lock per file: the notifier may hold a 2nd channel
            return _BACKLOG_LOCKS.setdefault(key, threading.Lock())

    def _read_backlog(self) -> dict | None:
        """The file's content; {} when there is none; None when it can't be read."""
        path = self.backlog_path
        if path is None or not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def _write_backlog(self, data: dict) -> None:
        from jobpilot.config import write_private_file

        path = self.backlog_path
        data = {k: v for k, v in data.items() if v}
        try:
            if not data:
                path.unlink(missing_ok=True)
            else:
                write_private_file(path, json.dumps(data, ensure_ascii=False))
        except OSError as e:
            log.error("could not save the undelivered-reply backlog: %s", e)

    def _persist(self, chat_id: str, items: list, *, replace: bool) -> None:
        if self.backlog_path is None:
            return
        rows = [{"at": at.isoformat(), "boot": self._boot,
                 "text": str(getattr(m, "text", "") or ""),
                 "buttons": [[b.label, b.data] for b in getattr(m, "buttons", ()) or ()],
                 "image": str(getattr(m, "image", "") or "")} for at, m in items]  # fmt: skip
        with self._backlog_lock():
            data = self._read_backlog() or {}
            data[chat_id] = rows if replace else [*(data.get(chat_id) or []), *rows]
            self._write_backlog(data)

    def _take_persisted(self, chat_id: str) -> tuple[list, bool, bool]:
        """(kept [(at, OutMessage)] from the file, any from an earlier process, unreadable)."""
        from jobpilot.assistant.api import Button

        if self.backlog_path is None:
            return [], False, False
        with self._backlog_lock():
            data = self._read_backlog()
            if data is None:  # corrupt: admit it once, then start clean
                self._write_backlog({})
                return [], False, True
            rows = data.pop(chat_id, None) or []
            if rows:
                self._write_backlog(data)
        out, restarted = [], False
        for r in rows:
            try:
                at = datetime.fromisoformat(r["at"])
                m = OutMessage(str(r.get("text") or ""), tuple(
                    Button(str(b[0]), str(b[1])) for b in r.get("buttons") or ()),
                    str(r.get("image") or ""))  # fmt: skip
            except (KeyError, TypeError, ValueError, IndexError):
                continue
            restarted |= r.get("boot") != self._boot
            out.append((at, m))
        return out, restarted, False

    def _flush_undelivered(self, chat_id: str) -> int:
        """Post what an outage held back, with a line saying it is late; an old or
        overflowing backlog is not replayed but the user is told how much was lost. A
        failure keeps it for next time (and raises, like any failed delivery). With a
        backlog file, what an earlier process kept is posted too, with a line saying
        JobPilot restarted (a crash mid-outage is never silent)."""
        with self._undelivered_lock:
            mem = self._undelivered.pop(chat_id, [])
        disk, restarted, unreadable = self._take_persisted(chat_id)
        kept = disk if self.backlog_path is not None else mem  # the file has them all
        if not kept and not unreadable:
            return 0
        now = self.clock()
        fresh = [m for at, m in kept if now - at <= UNDELIVERED_FOR]
        replay = fresh[-UNDELIVERED_KEEP:]
        lost = len(kept) - len(replay)
        head = UNDELIVERED_HEAD_RESTART if restarted else UNDELIVERED_HEAD
        out: list[Any] = [OutMessage(head)] if replay else []
        out += replay
        if lost:
            out.append(OutMessage(UNDELIVERED_LOST.format(n=lost, ies="y" if lost == 1 else "ies")))
        if unreadable:
            out.append(OutMessage(UNDELIVERED_UNREADABLE))
        n = 0
        for i, m in enumerate(out):
            try:
                n += self.post_one(chat_id, m)
            except TelegramError:
                rest = [x for x in out[i:] if x in replay]
                with self._undelivered_lock:
                    self._undelivered[chat_id] = [(now, x) for x in rest] + \
                        self._undelivered.get(chat_id, [])  # fmt: skip
                    again = list(self._undelivered[chat_id])
                self._persist(chat_id, again, replace=True)
                raise
            self._mark(m)
        return n

    def post_one(self, chat_id: str, m: Any) -> int:
        """Post one OutMessage (split, buttons on the last chunk, plain-text fallback);
        returns the number of Telegram messages. No ``mark_delivered``: the caller (deliver,
        or the hosted Outbox) marks after it really posted."""
        n = 0
        image = str(getattr(m, "image", "") or "")
        if image:
            try:
                self.api.post_photo(chat_id, image)
                n += 1
            except TelegramBlockedError:
                raise
            except TelegramError as e:  # the text still says where the file is
                log.warning("could not post the screenshot: %s", e)
        chunks = split_text(str(getattr(m, "text", "") or ""))
        markup = keyboard(getattr(m, "buttons", ()) or ())
        if not chunks and markup:
            chunks = ["Choose:"]
        for i, chunk in enumerate(chunks):
            rm = markup if i == len(chunks) - 1 else None
            try:
                self.api.post_message(chat_id, to_html(chunk), reply_markup=rm)
            except TelegramAPIError as e:
                if e.code != 400 or "parse" not in e.description.lower():
                    raise
                log.warning("Telegram rejected our HTML; resending as plain text")
                self.api.post_message(chat_id, to_plain(chunk), html_mode=False,
                                      reply_markup=rm)  # fmt: skip
            n += 1
        return n

    def deliver_to_owner(self, messages: Sequence[Any]) -> int:
        owner = self.pairing.owner()
        if not owner:
            raise TelegramError("no paired owner yet (jobpilot telegram setup)")
        return self.deliver(owner, messages)


_START = re.compile(r"^/start(?:@\w+)?(?:\s|$)", re.IGNORECASE)
