"""Single-use link tokens, Telegram links, the webhook inbox and the hosted bot commands.

Everything here reads and writes ``control.db`` only (the web process's one DB).

Link tokens (``/connect``'s ``t.me/<bot>?start=<token>``, ``/login/<token>`` magic links,
reconnect nudges) are 32 url-safe characters, stored as SHA-256 hashes, valid
:data:`~jobpilot.hosted.control.LINK_TOKEN_TTL` (15 min) and consumed with ONE
compare-and-set ``UPDATE``. Only a POST or the bot's ``/start <token>`` consumes; a page
GET only :func:`peek_link_token`, so link scanners can't burn a token.

A Telegram link is one chat <-> one user, both ways (``telegram_links`` has a unique
``chat_id`` and ``user_id`` as primary key): a chat already linked to someone else, or a
user already linked to another chat, is refused, like ``PairingStore.try_pair`` locally.

The webhook stores each update once per ``update_id`` (:func:`store_update`); a
``/start <token>`` payload is stored with the token already hashed, so the inbox never
holds a usable secret. The worker hands ``start`` updates to :func:`complete_start` and
hosted commands (``/stop``, ``/delete``, ``/account``, ``/help``) to
:func:`hosted_command` before anything reaches a tenant's Assistant.

Owner of the ``ControlDB`` signatures for these paths: B (see the CTO notes in the
sprint report: ``ControlDB.issue_link_token`` & co. delegate here).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from jobpilot.assistant.api import Button, OutMessage
from jobpilot.assistant.channels.telegram import classify_update, is_forwarded
from jobpilot.hosted.control import (
    LINK_PURPOSES,
    LINK_TOKEN_TTL,
    ControlDB,
    secret_hash,
)
from jobpilot.tracker.db import transaction

TOKEN_CHARS = 32
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{32}")
_HASH_RE = re.compile(r"[0-9a-f]{64}")
_START_RE = re.compile(r"^/start(?:@\w+)?(?:\s+(?P<arg>\S+))?\s*$", re.IGNORECASE)
# any /start-like line with an argument, however it arrived (forwarded, edited, caption)
_START_ANY = re.compile(r"(?i)(/start(?:@\w+)?)(\s+)(\S+)")
DELETE_BUTTON_TTL = timedelta(minutes=15)
DELETE_PREFIX = "acct:del:"
LINK_RESULTS = ("linked", "already", "chat_taken", "user_taken")


# -- link tokens ------------------------------------------------------------------------------


def issue_link_token(ctrl: ControlDB, user_id: str, purpose: str, *, now: datetime) -> str:
    if purpose not in LINK_PURPOSES:
        raise ValueError(f"unknown link purpose {purpose!r}")
    token = secrets.token_urlsafe(24)  # 24 bytes -> exactly 32 url-safe characters
    ctrl.conn.execute(
        "INSERT INTO link_tokens (token_hash, user_id, purpose, expires_at) VALUES (?, ?, ?, ?)",
        (secret_hash(token), user_id, purpose, (now + LINK_TOKEN_TTL).isoformat()),
    )
    return token


def well_formed(token: object) -> bool:
    return isinstance(token, str) and bool(_TOKEN_RE.fullmatch(token))


def peek_link_token(ctrl: ControlDB, token: str, purpose: str, *, now: datetime) -> str | None:
    """The user_id a still-valid token would log in, WITHOUT consuming it (page GETs)."""
    if not well_formed(token):
        return None
    r = ctrl.conn.execute(
        "SELECT user_id FROM link_tokens WHERE token_hash = ? AND purpose = ? "
        "AND used_at IS NULL AND expires_at > ?",
        (secret_hash(token), purpose, now.isoformat()),
    ).fetchone()
    return r[0] if r else None


def _consume_hash(conn: sqlite3.Connection, token_hash: str, purpose: str, now: datetime
                  ) -> str | None:  # fmt: skip
    rows = conn.execute(
        "UPDATE link_tokens SET used_at = ? WHERE token_hash = ? AND purpose = ? "
        "AND used_at IS NULL AND expires_at > ? RETURNING user_id",
        (now.isoformat(), token_hash, purpose, now.isoformat()),
    ).fetchall()  # exhaust it: a RETURNING statement holds its write until reset
    return rows[0][0] if rows else None


def consume_link_token(ctrl: ControlDB, token: str, purpose: str, *, now: datetime
                       ) -> str | None:  # fmt: skip
    """One compare-and-set: the user_id exactly once; None when unknown, used, expired
    or for another purpose."""
    if not well_formed(token):
        return None
    return _consume_hash(ctrl.conn, secret_hash(token), purpose, now)


# -- Telegram links -----------------------------------------------------------------------------


def _link_conflict(conn: sqlite3.Connection, user_id: str, chat_id: str) -> str | None:
    by_chat = conn.execute("SELECT user_id FROM telegram_links WHERE chat_id = ?",
                           (chat_id,)).fetchone()  # fmt: skip
    by_user = conn.execute("SELECT chat_id FROM telegram_links WHERE user_id = ?",
                           (user_id,)).fetchone()  # fmt: skip
    if by_chat and by_chat[0] == user_id:
        return "already"
    if by_chat:
        return "chat_taken"
    if by_user:
        return "user_taken"
    return None


def link_telegram(ctrl: ControlDB, user_id: str, chat_id: str, tg_user_id: str, *,
                  now: datetime) -> str:  # fmt: skip
    """``linked`` | ``already`` (this exact pair) | ``chat_taken`` | ``user_taken``."""
    chat_id = str(chat_id)
    with transaction(ctrl.conn):
        conflict = _link_conflict(ctrl.conn, user_id, chat_id)
        if conflict:
            return conflict
        ctrl.conn.execute("INSERT INTO telegram_links (user_id, chat_id, tg_user_id, linked_at) "
                          "VALUES (?, ?, ?, ?)",
                          (user_id, chat_id, str(tg_user_id), now.isoformat()))  # fmt: skip
    return "linked"


def unlink_telegram(ctrl: ControlDB, user_id: str) -> bool:
    cur = ctrl.conn.execute("DELETE FROM telegram_links WHERE user_id = ?", (user_id,))
    return cur.rowcount > 0


# -- the webhook inbox ----------------------------------------------------------------------------


def start_arg(text: str) -> str | None:
    m = _START_RE.match(text or "")
    return m["arg"] if m and m["arg"] else None


def _hash_start_args(text: str) -> str:
    return _START_ANY.sub(lambda m: f"{m[1]}{m[2]}{secret_hash(m[3])}", text)


def _scrub(update: dict, kind: str) -> dict:
    """The copy we store: the argument of any ``/start`` (any case, forwarded or not, in
    text or a caption) is replaced by its hash, so the inbox (and so the model, for a
    linked chat) never sees a usable single-use token."""
    clean = json.loads(json.dumps(update))
    msg = clean.get("message")
    if not isinstance(msg, dict):
        return clean
    if kind == "start":
        arg = start_arg(msg.get("text") or "")
        msg["text"] = f"/start {secret_hash(arg)}" if arg else "/start"
        msg["jobpilot_start_hashed"] = True
        return clean
    for key in ("text", "caption"):
        if isinstance(msg.get(key), str) and _START_ANY.search(msg[key]):
            msg[key] = _hash_start_args(msg[key])
    return clean


def store_update(ctrl: ControlDB, update: dict, *, now: datetime) -> bool:
    """Insert once per ``update_id`` (False on a retry or a malformed update). ``user_id``
    is the linked user of the update's chat, or NULL for an unknown chat."""
    update_id = update.get("update_id")
    if not isinstance(update_id, int) or isinstance(update_id, bool):
        return False
    kind, chat_id = classify_update(update)
    user_id = ctrl.user_for_chat(chat_id) if chat_id else None
    payload = json.dumps(_scrub(update, kind), separators=(",", ":"), ensure_ascii=False)
    cur = ctrl.conn.execute(
        "INSERT INTO telegram_updates (update_id, user_id, kind, payload, status, received_at) "
        "VALUES (?, ?, ?, ?, 'new', ?) ON CONFLICT (update_id) DO NOTHING",
        (update_id, user_id, kind, payload, now.isoformat()),
    )
    return cur.rowcount == 1


# -- what the bot says --------------------------------------------------------------------------


@dataclass(frozen=True)
class Reply:
    """Messages for the chat the update came from. ``chat_id`` is that update's own private
    chat (sender id == chat id), never a value read from text."""

    chat_id: str
    messages: list[OutMessage] = field(default_factory=list)
    user_id: str | None = None  # the user now linked to that chat, if any
    throttle: bool = False  # a generic nudge: the worker rate-limits it like a stranger's


def _public_url(path: str = "") -> str:
    base = (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
    return f"{base}{path}" if base else path or "/"


# The first thing a new friend reads: short, warm, three things to try (the same three as
# the "all set" page), and the promise. The worker's onboarding brief follows it.
WELCOME = ("Hi, welcome to JobPilot! You're linked to your Google account now. "
           "Reading your last 7 days of mail; I'll text you a short brief in a minute or two.\n\n"
           "Meanwhile, try one of these:\n"
           "• \"learn about me\" (a few quick questions so I know what you're after)\n"
           "• \"find GTM roles at startups posted this week\"\n"
           "• \"what's happening with my applications?\"\n\n"
           "Nothing is ever sent without your tap.")  # fmt: skip
# QS-02: say which zone briefs, quiet hours and offered meeting times use, and how to fix it
WELCOME_TZ = ("Your time zone is set to {zone} (it's {clock} there now). Wrong? Send "
              "/account and change it on your account page.")  # fmt: skip


def welcome(timezone: str | None, now: datetime) -> str:
    """The welcome text, with the user's time zone line."""
    from jobpilot.hosted.oauth_web import DEFAULT_TIMEZONE, timezone_label

    tz = timezone or DEFAULT_TIMEZONE
    try:
        local = now.astimezone(ZoneInfo(tz))
    except Exception:  # noqa: BLE001 - a zone tenancy would refuse too: fall back
        tz = DEFAULT_TIMEZONE
        local = now.astimezone(ZoneInfo(tz))
    clock = local.strftime("%I:%M %p").lstrip("0")
    return f"{WELCOME}\n\n{WELCOME_TZ.format(zone=timezone_label(tz), clock=clock)}"
START_HELP = "Hi! To use JobPilot, sign in at {url} and tap *Link Telegram* there."
START_EXPIRED = ("That link has expired or was already used. Open {url} and tap "
                 "*Link Telegram* again for a fresh one.")  # fmt: skip
START_CHAT_TAKEN = ("This Telegram account is already linked to another JobPilot account. "
                    "Send /stop there first, then try again.")  # fmt: skip
START_USER_TAKEN = ("Your JobPilot account is already linked to another Telegram account. "
                    "Unlink it on {url} first, then try again.")  # fmt: skip
START_INACTIVE = ("That account is paused or being deleted. To resume, sign in at {url} "
                  "and tap Resume on your account page.")  # fmt: skip
UNKNOWN_CHAT = ("Hi! This is JobPilot, a private friends-only beta. If you have an invite, "
                "sign in at {url} and I'll be linked to you.")  # fmt: skip


def complete_start(ctrl: ControlDB, payload: str | dict, *, now: datetime) -> Reply | None:
    """The worker's handler for a ``start`` inbox row. Consumes the (hashed) token and
    links that private chat in one transaction; a conflict leaves the token unused. None
    when the update is not a usable private-chat ``/start``."""
    update = json.loads(payload) if isinstance(payload, str) else payload
    msg = update.get("message") or {}
    if is_forwarded(msg):
        return None  # a forwarded "/start <token>" is someone else's words: never links
    chat, sender = msg.get("chat") or {}, msg.get("from") or {}
    chat_id = str(chat.get("id", ""))
    if chat.get("type") != "private" or str(sender.get("id", "")) != chat_id or sender.get(
            "is_bot", False) or not chat_id:  # fmt: skip
        return None
    connect = _public_url("/")
    linked_user = ctrl.user_for_chat(chat_id)
    arg = start_arg(msg.get("text") or "")
    if not arg:
        if linked_user:
            return Reply(chat_id, [OutMessage("You're already linked. Just text me.")],
                         linked_user)  # fmt: skip
        return Reply(chat_id, [OutMessage(START_HELP.format(url=connect))])
    token_hash = arg if msg.get("jobpilot_start_hashed") else secret_hash(arg)
    if not _HASH_RE.fullmatch(token_hash):
        return Reply(chat_id, [OutMessage(START_EXPIRED.format(url=connect))], linked_user)
    with transaction(ctrl.conn):
        r = ctrl.conn.execute(
            "SELECT user_id FROM link_tokens WHERE token_hash = ? AND purpose = 'telegram_link' "
            "AND used_at IS NULL AND expires_at > ?", (token_hash, now.isoformat())).fetchone()
        if r is None:
            # A retry of an update we already completed (worker crashed after the link
            # committed): same token, consumed, and this chat is linked to its user.
            used = ctrl.conn.execute(
                "SELECT user_id FROM link_tokens WHERE token_hash = ? AND purpose = "
                "'telegram_link' AND used_at IS NOT NULL", (token_hash,)).fetchone()  # fmt: skip
            if used is not None and linked_user == used[0]:
                again = ctrl.get_user(linked_user)
                return Reply(chat_id, [OutMessage(welcome(again.timezone if again else None,
                                                          now))], linked_user)  # fmt: skip
            return Reply(chat_id, [OutMessage(START_EXPIRED.format(url=connect))], linked_user)
        user_id = r[0]
        user = ctrl.get_user(user_id)
        if user is None or user.status != "active":
            return Reply(chat_id, [OutMessage(START_INACTIVE.format(url=connect))], linked_user)
        conflict = _link_conflict(ctrl.conn, user_id, chat_id)
        if conflict == "chat_taken":
            return Reply(chat_id, [OutMessage(START_CHAT_TAKEN)], linked_user)
        if conflict == "user_taken":
            return Reply(chat_id, [OutMessage(START_USER_TAKEN.format(
                url=_public_url("/account")))], linked_user)  # fmt: skip
        if _consume_hash(ctrl.conn, token_hash, "telegram_link", now) != user_id:
            return Reply(chat_id, [OutMessage(START_EXPIRED.format(url=connect))], linked_user)
        if conflict is None:
            ctrl.conn.execute(
                "INSERT INTO telegram_links (user_id, chat_id, tg_user_id, linked_at) "
                "VALUES (?, ?, ?, ?)", (user_id, chat_id, str(sender.get("id")), now.isoformat()))
        forget_stopped_chat(ctrl, user_id=user_id, chat_id=chat_id)
        ctrl.audit(user_id, "telegram_linked", now=now)
    return Reply(chat_id, [OutMessage(welcome(user.timezone, now))], user_id)


def unknown_chat_reply(chat_id: str) -> Reply:
    """For an update from a chat linked to nobody (the worker rate-limits these)."""
    return Reply(str(chat_id), [OutMessage(UNKNOWN_CHAT.format(url=_public_url("/")))])


# -- hosted commands: /stop, /delete, /account, /help --------------------------------------------


def _button_key() -> bytes:
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET") or os.environ.get("DJANGO_SECRET_KEY")
    if not secret:
        raise RuntimeError("TELEGRAM_WEBHOOK_SECRET is not set")
    return hashlib.sha256(b"jobpilot-delete-button|" + secret.encode()).digest()


def delete_button_data(user_id: str, *, now: datetime) -> str:
    """``acct:del:<expiry minute>:<mac>``, bound to the user, valid 15 minutes; 37 bytes."""
    expiry = int((now + DELETE_BUTTON_TTL).timestamp() // 60)
    mac = hmac.new(_button_key(), f"{user_id}|{expiry}".encode(), "sha256").hexdigest()[:20]
    return f"{DELETE_PREFIX}{expiry}:{mac}"


def check_delete_button(user_id: str, data: str, *, now: datetime) -> bool:
    if not data.startswith(DELETE_PREFIX):
        return False
    expiry_s, _, mac = data[len(DELETE_PREFIX):].partition(":")
    if not expiry_s.isdigit() or int(expiry_s) < now.timestamp() // 60:
        return False
    want = hmac.new(_button_key(), f"{user_id}|{expiry_s}".encode(), "sha256").hexdigest()[:20]
    return hmac.compare_digest(want, mac)


HELP_TEXT = ("I'm JobPilot, your job search over text. I read your Gmail and Calendar, "
             "keep track of your applications, draft emails and invites in your voice, and "
             "never send anything without your tap.\n\n"
             "Try \"learn about me\" or \"what's happening with my applications?\"\n\n"
             "/account: a sign-in link for your account page\n"
             "/stop: pause me and unlink this chat (your data stays)\n"
             "/delete: erase everything I have about you\n"
             "/help: this message")  # fmt: skip
STOPPED = ("Paused. I've stopped reading your mail and unlinked this chat; your data is "
           "kept. To come back, sign in at {url} and tap Resume. To erase everything "
           "instead, send /delete here.")  # fmt: skip
PAUSED_HERE = ("I'm paused, so I'm not reading your mail. Send /delete to erase everything "
               "I have about you, or /account for a link to your account page (Resume is "
               "there).")  # fmt: skip
DELETE_ASK = ("This erases everything JobPilot has about you: your tracker, chat history "
              "and Google sign-in. Drafts I created in your Gmail stay in your Drafts "
              "folder. This can't be undone.")  # fmt: skip
DELETING = ("Deleting everything now. I'll stop reading your mail at once; drafts I "
            "created stay in your Gmail Drafts folder. Goodbye, and thanks for trying "
            "JobPilot.")  # fmt: skip
DELETE_STALE = "That button has expired. Send /delete again if you still want to."
ACCOUNT_LINK = "Your account page (link works once, for 15 minutes): {url}"
_COMMANDS = ("/stop", "/delete", "/account", "/help")


def _command(text: str) -> str | None:
    word = (text or "").strip().split(maxsplit=1)
    head = word[0].split("@", 1)[0].lower() if word else ""
    return head if head in _COMMANDS else None


def is_hosted_command(text: str | None) -> bool:
    return _command(text or "") is not None


def _set_status(ctrl: ControlDB, user_id: str, status: str) -> None:
    ctrl.conn.execute("UPDATE users SET status = ? WHERE user_id = ?", (status, user_id))


# -- web session epochs (QA-06) -------------------------------------------------------------------
# A signed session cookie carries the user's epoch; bumping it ends every outstanding
# cookie server-side (logout, pause, disconnect, delete). Ids and integers only.
_EPOCH_DDL = ("CREATE TABLE IF NOT EXISTS web_session_epochs (user_id TEXT PRIMARY KEY, "
              "epoch INTEGER NOT NULL)")  # fmt: skip


def session_epoch(ctrl: ControlDB, user_id: str) -> int:
    ctrl.conn.execute(_EPOCH_DDL)
    r = ctrl.conn.execute("SELECT epoch FROM web_session_epochs WHERE user_id = ?",
                          (user_id,)).fetchone()  # fmt: skip
    return int(r[0]) if r else 0


def end_web_sessions(ctrl: ControlDB, user_id: str) -> None:
    ctrl.conn.execute(_EPOCH_DDL)
    ctrl.conn.execute("INSERT INTO web_session_epochs (user_id, epoch) VALUES (?, 1) "
                      "ON CONFLICT (user_id) DO UPDATE SET epoch = epoch + 1", (user_id,))


def stop_user(ctrl: ControlDB, user_id: str, *, now: datetime) -> None:
    """``/stop`` and the web's pause: status ``paused`` and the Telegram link removed.
    The data stays; Resume on the account page brings it back. The chat that was linked
    is remembered in ``stopped_chats`` so it can still send /delete (QS-03)."""
    with transaction(ctrl.conn):
        _set_status(ctrl, user_id, "paused")
        chat = ctrl.conn.execute("SELECT chat_id FROM telegram_links WHERE user_id = ?",
                                 (user_id,)).fetchone()  # fmt: skip
        if chat is not None:
            ctrl.conn.execute("DELETE FROM stopped_chats WHERE user_id = ?", (user_id,))
            ctrl.conn.execute(
                "INSERT INTO stopped_chats (chat_id, user_id, stopped_at) VALUES (?, ?, ?) "
                "ON CONFLICT (chat_id) DO UPDATE SET user_id = excluded.user_id, "
                "stopped_at = excluded.stopped_at", (chat[0], user_id, now.isoformat()))
        unlink_telegram(ctrl, user_id)
        end_web_sessions(ctrl, user_id)
        ctrl.audit(user_id, "stopped", now=now)


def resume_user(ctrl: ControlDB, user_id: str, *, now: datetime) -> bool:
    """The account page's Resume: a paused account becomes active again (the worker reads
    mail from its next pass). False when there is nothing to resume."""
    with transaction(ctrl.conn):
        cur = ctrl.conn.execute("UPDATE users SET status = 'active' WHERE user_id = ? AND "
                                "status = 'paused'", (user_id,))  # fmt: skip
        if cur.rowcount:
            ctrl.audit(user_id, "resumed", now=now)
    return cur.rowcount > 0


def forget_stopped_chat(ctrl: ControlDB, *, user_id: str, chat_id: str) -> None:
    ctrl.conn.execute("DELETE FROM stopped_chats WHERE user_id = ? OR chat_id = ?",
                      (user_id, str(chat_id)))  # fmt: skip


def stopped_user_for_chat(ctrl: ControlDB, chat_id: str) -> str | None:
    """The PAUSED user whose linked chat this was when they paused, or None."""
    r = ctrl.conn.execute(
        "SELECT s.user_id FROM stopped_chats s JOIN users u ON u.user_id = s.user_id "
        "WHERE s.chat_id = ? AND u.status = 'paused'", (str(chat_id),)).fetchone()  # fmt: skip
    return r[0] if r else None


def backfill_stopped_chats(ctrl: ControlDB, *, now: datetime, root=None) -> int:
    """One-off, idempotent: users paused BEFORE control.db v5 have no ``stopped_chats``
    row (their link was simply deleted), so their old chat couldn't send /delete. Recover
    that chat from the tenant's own DB, read-only: the private chat the assistant talked
    to (hosted channels only ever converse with the user's linked chat). Remembered only
    when there is exactly one such chat, it is a private-chat id (a positive integer, i.e.
    the user's own Telegram id), and no user is linked to it or remembers it now. The
    usual stopped-chat checks then apply (private chat, sender == chat). Returns how many
    rows were added."""
    from jobpilot.hosted.tenancy import read_tenant_db

    added = 0
    users = [r[0] for r in ctrl.conn.execute(
        "SELECT u.user_id FROM users u WHERE u.status = 'paused' "
        "AND NOT EXISTS (SELECT 1 FROM stopped_chats s WHERE s.user_id = u.user_id) "
        "AND NOT EXISTS (SELECT 1 FROM telegram_links t WHERE t.user_id = u.user_id)")]
    for user_id in users:
        try:
            conn = read_tenant_db(user_id, root=root)
        except Exception:  # noqa: BLE001 - a malformed id or path: skip that user
            continue
        if conn is None:
            continue
        try:
            chats = {str(r[0]) for r in conn.execute(
                "SELECT DISTINCT chat_id FROM assistant_conversations")}
        except sqlite3.Error:
            chats = set()
        finally:
            conn.close()
        chats = {c for c in chats if c.isdigit() and c != "0"}
        if len(chats) != 1:
            continue
        (chat_id,) = chats
        with transaction(ctrl.conn):
            taken = ctrl.conn.execute(
                "SELECT 1 FROM telegram_links WHERE chat_id = ? UNION ALL "
                "SELECT 1 FROM stopped_chats WHERE chat_id = ? OR user_id = ?",
                (chat_id, chat_id, user_id)).fetchone()  # fmt: skip
            still_paused = ctrl.conn.execute(
                "SELECT 1 FROM users WHERE user_id = ? AND status = 'paused'",
                (user_id,)).fetchone()  # fmt: skip
            if taken or not still_paused:
                continue
            ctrl.conn.execute("INSERT INTO stopped_chats (chat_id, user_id, stopped_at) "
                              "VALUES (?, ?, ?)", (chat_id, user_id, now.isoformat()))
            ctrl.audit(user_id, "stopped_chat_backfilled", now=now)
            added += 1
    return added


def request_delete(ctrl: ControlDB, user_id: str, *, now: datetime) -> None:
    """Mark the user ``deleting``: tenant opens are refused from now on, and the worker's
    delete pipeline (A) revokes the token and removes the folder and rows."""
    with transaction(ctrl.conn):
        _set_status(ctrl, user_id, "deleting")
        unlink_telegram(ctrl, user_id)
        end_web_sessions(ctrl, user_id)
        ctrl.audit(user_id, "delete_requested", now=now)


def request_disconnect(ctrl: ControlDB, user_id: str, *, now: datetime) -> None:
    """The web's "Disconnect Google": a REQUEST only. ``auth_state='revoked'`` with the
    ``google_tokens`` row still present means "revoke pending"; the worker (A), under the
    user's lease, revokes the token at Google and then deletes the row. The web never
    deletes it itself (a concurrent refresh would write it back, and Google would keep the
    grant alive)."""
    with transaction(ctrl.conn):
        ctrl.conn.execute("UPDATE users SET status = 'paused', auth_state = 'revoked' "
                          "WHERE user_id = ?", (user_id,))  # fmt: skip
        end_web_sessions(ctrl, user_id)
        ctrl.audit(user_id, "google_disconnect_requested", now=now)


def disconnect_pending(ctrl: ControlDB) -> list[str]:
    """User ids whose Google token the worker must revoke at Google and then delete."""
    return [r[0] for r in ctrl.conn.execute(
        "SELECT u.user_id FROM users u JOIN google_tokens t ON t.user_id = u.user_id "
        "WHERE u.auth_state = 'revoked' ORDER BY u.user_id")]  # fmt: skip


def hosted_command(ctrl: ControlDB, user_id: str, chat_id: str, text: str, *,
                   now: datetime) -> Reply | None:  # fmt: skip
    """The worker calls this for a linked chat's text before the Assistant sees it; None
    when it is not a hosted command (the Assistant handles it)."""
    cmd = _command(text)
    if cmd is None:
        return None
    if cmd == "/help":
        return Reply(chat_id, [OutMessage(HELP_TEXT)], user_id)
    if cmd == "/account":
        token = issue_link_token(ctrl, user_id, "web_login", now=now)
        return Reply(chat_id, [OutMessage(ACCOUNT_LINK.format(url=_public_url(f"/login/{token}")))],
                     user_id)  # fmt: skip
    if cmd == "/stop":
        stop_user(ctrl, user_id, now=now)
        return Reply(chat_id, [OutMessage(STOPPED.format(url=_public_url("/")))], None)
    # /delete: a deterministic button; nothing happens until it is pressed
    data = delete_button_data(user_id, now=now)
    return Reply(chat_id, [OutMessage(DELETE_ASK, (Button("Delete everything", data),
                                                   Button("Keep my data", "acct:keep")))],
                 user_id)  # fmt: skip


def is_hosted_button(data: str | None) -> bool:
    return isinstance(data, str) and data.startswith("acct:")


def hosted_button(ctrl: ControlDB, user_id: str, chat_id: str, data: str, *, now: datetime
                  ) -> Reply | None:  # fmt: skip
    """The worker calls this for a linked chat's button press first; None when the button
    is not a hosted one (the Assistant handles it)."""
    if not is_hosted_button(data):
        return None
    if data == "acct:keep":
        return Reply(chat_id, [OutMessage("OK, nothing was deleted.")], user_id)
    if not check_delete_button(user_id, data, now=now):
        return Reply(chat_id, [OutMessage(DELETE_STALE)], user_id)
    request_delete(ctrl, user_id, now=now)
    return Reply(chat_id, [OutMessage(DELETING)], None)


def _private_sender(update: dict):
    """``(chat_id, data, text)`` for a private chat's own message or button press (sender
    is the chat), else None. A forwarded message is someone else's words: None."""
    if isinstance(update.get("callback_query"), dict):
        cq = update["callback_query"]
        chat = (cq.get("message") or {}).get("chat") or {}
        sender, data, text = cq.get("from") or {}, cq.get("data"), None
    elif isinstance(update.get("message"), dict):
        msg = update["message"]
        if is_forwarded(msg):
            return None
        chat, sender, data, text = msg.get("chat") or {}, msg.get("from") or {}, None, msg.get(
            "text")  # fmt: skip
    else:
        return None
    chat_id = str(chat.get("id", ""))
    if not chat_id or chat.get("type") != "private" or str(sender.get("id", "")) != chat_id:
        return None
    return chat_id, data, text


def handle_stopped_update(ctrl: ControlDB, update: dict, *, now: datetime) -> Reply | None:
    """An update from a chat that is linked to nobody but WAS the linked chat of a user who
    is now paused (QS-03): /delete (and its button) work, /account sends a sign-in link
    (Resume and Delete are on that page), anything else gets a short "I'm paused" note
    (``throttle=True``). Never reads mail and never resumes. None for any other chat."""
    got = _private_sender(update)
    if got is None:
        return None
    chat_id, data, text = got
    user_id = stopped_user_for_chat(ctrl, chat_id)
    if user_id is None:
        return None
    if data is not None:
        data = str(data)
        if data.startswith(DELETE_PREFIX) and check_delete_button(user_id, data, now=now):
            request_delete(ctrl, user_id, now=now)
            ctrl.note_delete_chat(user_id, chat_id, now=now)
            return Reply(chat_id, [OutMessage(DELETING)], None)
        if data == "acct:keep":
            return Reply(chat_id, [OutMessage("OK, nothing was deleted.")], None)
        if data.startswith(DELETE_PREFIX):
            return Reply(chat_id, [OutMessage(DELETE_STALE)], None)
        return Reply(chat_id, [OutMessage(PAUSED_HERE)], None, throttle=True)
    cmd = _command(text or "") if isinstance(text, str) else None
    if cmd == "/delete":
        data = delete_button_data(user_id, now=now)
        return Reply(chat_id, [OutMessage(DELETE_ASK, (Button("Delete everything", data),
                                                       Button("Keep my data", "acct:keep")))],
                     None)  # fmt: skip
    if cmd == "/account":
        token = issue_link_token(ctrl, user_id, "web_login", now=now)
        return Reply(chat_id, [OutMessage(ACCOUNT_LINK.format(url=_public_url(f"/login/{token}")))],
                     None)  # fmt: skip
    return Reply(chat_id, [OutMessage(PAUSED_HERE)], None, throttle=cmd is None)


def handle_linked_update(ctrl: ControlDB, user_id: str, update: dict, *, now: datetime
                         ) -> Reply | None:  # fmt: skip
    """The worker's one call before a tenant's Assistant: a hosted command or a hosted
    button from ``user_id``'s own linked private chat gets its Reply here (for a button,
    the worker also answers the callback query); anything else returns None and goes to
    ``TelegramChannel.handle_update`` (which re-checks the owner)."""
    if isinstance(update.get("callback_query"), dict):
        cq = update["callback_query"]
        chat = (cq.get("message") or {}).get("chat") or {}
        sender, data, text = cq.get("from") or {}, cq.get("data"), None
    elif isinstance(update.get("message"), dict):
        msg = update["message"]
        chat, sender, data, text = msg.get("chat") or {}, msg.get("from") or {}, None, msg.get(
            "text")  # fmt: skip
        if is_forwarded(msg):
            return None  # a forwarded "/delete" is someone else's words
    else:
        return None
    chat_id = str(chat.get("id", ""))
    if (chat.get("type") != "private" or str(sender.get("id", "")) != chat_id
            or ctrl.chat_id_for(user_id) != chat_id):  # fmt: skip
        return None
    if data is not None:
        return hosted_button(ctrl, user_id, chat_id, str(data), now=now)
    if isinstance(text, str):
        return hosted_command(ctrl, user_id, chat_id, text, now=now)
    return None
