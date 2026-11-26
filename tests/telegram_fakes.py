"""A fake Telegram Bot API (transport level) and a scripted Assistant, for Phase 7 tests.

The fake plugs in where ``UrllibTransport`` would go, so ``TelegramAPI``'s retries and the
channel's parsing run for real; ``check_url`` is applied to every URL like the real one.
"""

from __future__ import annotations

import itertools
import threading

from jobpilot.assistant.api import Button, OutMessage
from jobpilot.assistant.channels.telegram import TelegramAPI, TelegramNetworkError, check_url

TOKEN = "123456789:AAH-fake_token_for_tests_only_abcdefghij"
OWNER = "4242"
_ids = itertools.count(1)


class FakeTelegram:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.updates: list[dict] = []
        self.failures: dict[str, list] = {}  # method -> [(status, body) | Exception, ...]
        self.lock = threading.Lock()
        self.new_message = threading.Event()

    # scripting
    def fail(self, method: str, *items) -> None:
        self.failures.setdefault(method, []).extend(items)

    def text(self, text: str, *, chat_id=OWNER, user_id=None, chat_type="private",
             username="owner") -> dict:  # fmt: skip
        update = {
            "update_id": next(_ids) + 1000,
            "message": {
                "message_id": next(_ids),
                "chat": {"id": int(chat_id), "type": chat_type},
                "from": {"id": int(user_id or chat_id), "is_bot": False, "username": username},
                "text": text,
            },
        }
        with self.lock:
            self.updates.append(update)
        return update

    def voice(self, *, chat_id=OWNER, duration=4, file_size=9000, forwarded=False) -> dict:
        update = {
            "update_id": next(_ids) + 1000,
            "message": {
                "message_id": next(_ids),
                "chat": {"id": int(chat_id), "type": "private"},
                "from": {"id": int(chat_id), "is_bot": False},
                "voice": {"file_id": f"VOICE{next(_ids)}", "duration": duration,
                          "mime_type": "audio/ogg", "file_size": file_size},
            },
        }  # fmt: skip
        if forwarded:
            update["message"]["forward_origin"] = {"type": "hidden_user", "date": 1,
                                                   "sender_user_name": "Someone"}  # fmt: skip
        with self.lock:
            self.updates.append(update)
        return update

    def document(self, data: bytes, *, file_name="Connections.csv", chat_id=OWNER,
                 file_size=None, forwarded=False, caption=None) -> dict:  # fmt: skip
        """The owner sends a file; its bytes are what the next download returns."""
        self.audio = data
        update = {
            "update_id": next(_ids) + 1000,
            "message": {
                "message_id": next(_ids),
                "chat": {"id": int(chat_id), "type": "private"},
                "from": {"id": int(chat_id), "is_bot": False},
                "document": {"file_id": f"DOC{next(_ids)}", "file_name": file_name,
                             "mime_type": "text/csv",
                             "file_size": len(data) if file_size is None else file_size},
            },
        }  # fmt: skip
        if caption is not None:
            update["message"]["caption"] = caption
        if forwarded:
            update["message"]["forward_origin"] = {"type": "user", "date": 1,
                                                   "sender_user": {"id": 99, "is_bot": False}}
        with self.lock:
            self.updates.append(update)
        return update

    def forward(self, text: str, *, chat_id=OWNER) -> dict:
        update = self.text(text, chat_id=chat_id)
        update["message"]["forward_origin"] = {"type": "user", "date": 1,
                                               "sender_user": {"id": 99, "is_bot": False}}
        return update

    def press(self, data: str, *, chat_id=OWNER, user_id=None) -> dict:
        update = {
            "update_id": next(_ids) + 1000,
            "callback_query": {
                "id": f"cb{next(_ids)}",
                "from": {"id": int(user_id or chat_id), "is_bot": False},
                "message": {"message_id": 1, "chat": {"id": int(chat_id), "type": "private"}},
                "data": data,
            },
        }
        with self.lock:
            self.updates.append(update)
        return update

    # inspection
    def methods(self) -> list[str]:
        return [m for m, _ in self.calls]

    def sent(self, chat_id=None) -> list[dict]:
        return [p for m, p in self.calls if m == "sendMessage"
                and (chat_id is None or str(p["chat_id"]) == str(chat_id))]  # fmt: skip

    # the transport
    def __call__(self, url: str, payload: dict, timeout: float):
        check_url(url)
        method = url.rsplit("/", 1)[1]
        with self.lock:
            self.calls.append((method, payload))
            queue = self.failures.get(method)
            if queue:
                item = queue.pop(0)
                if isinstance(item, BaseException):
                    raise item
                return item
            if method == "getMe":
                return 200, {"ok": True, "result": {"id": 1, "is_bot": True,
                                                    "username": "casey_jobpilot_bot"}}  # fmt: skip
            if method == "getUpdates":
                offset = payload.get("offset") or 0
                self.updates = [u for u in self.updates if u["update_id"] >= offset]
                batch = list(self.updates)
                return 200, {"ok": True, "result": batch}
            if method == "sendMessage":
                self.new_message.set()
                return 200, {"ok": True, "result": {"message_id": next(_ids)}}
            if method == "getFile":
                return 200, {"ok": True, "result": {"file_id": payload["file_id"],
                                                    "file_path": "voice/file_7.oga"}}
            if method == "getWebhookInfo":
                return 200, {"ok": True, "result": {"url": self.webhook_url,
                                                    "pending_update_count": 0}}
            if method == "setWebhook":
                self.webhook_url = payload["url"]
            if method == "deleteWebhook":
                self.webhook_url = ""
            return 200, {"ok": True, "result": True}

    webhook_url = ""
    audio = b"OggS\x00fake-opus"

    def upload(self, url: str, fields: dict, filename: str, data: bytes, timeout: float):
        check_url(url, photo=True)
        with self.lock:
            self.calls.append(("sendPhoto", {**fields, "filename": filename, "bytes": len(data)}))
            queue = self.failures.get("sendPhoto")
            if queue:
                return queue.pop(0)
        return 200, {"ok": True, "result": {"message_id": next(_ids)}}

    def fetch(self, url: str, timeout: float, max_bytes: int) -> bytes:
        check_url(url, file=True)
        with self.lock:
            self.calls.append(("download", {"url": url}))
        return self.audio[:max_bytes + 1]


def make_api(fake: FakeTelegram, sleeps: list | None = None) -> TelegramAPI:
    record = sleeps.append if sleeps is not None else (lambda s: None)
    return TelegramAPI(TOKEN, fake, sleep=record, jitter=lambda: 0.0)


class FakeAssistant:
    """Implements the contract interface; records what reached it."""

    def __init__(self, reply=None) -> None:
        self.messages: list[tuple[str, str]] = []
        self.buttons: list[tuple[str, str]] = []
        self.reply = reply

    def handle_message(self, chat_id: str, text: str) -> list[OutMessage]:
        self.messages.append((chat_id, text))
        if self.reply is not None:
            return self.reply(text)
        return [
            OutMessage(
                f"You said: {text}",
                (Button("Send", "act:approve:1:n0nce"), Button("Cancel", "act:cancel:1:n0nce")),
            )
        ]

    def handle_button(self, chat_id: str, data: str) -> list[OutMessage]:
        self.buttons.append((chat_id, data))
        return [OutMessage("Done.")]

    def pending_actions(self) -> list[dict]:
        return []


NETWORK_DOWN = TelegramNetworkError("can't reach Telegram: down")
