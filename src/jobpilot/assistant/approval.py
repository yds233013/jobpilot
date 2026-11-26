"""Approval: the only path from a pending action to the executor.

Approvals come from the owner's channel only (a button press, or an exact typed
command), never from model output, and are handled deterministically here, outside
the LLM. This module holds the send-capability mint key (claimed once, at import, from
:mod:`jobpilot.send_guard`); the AST scan checks no other module mints or executes.

For each approval: the chat must be the action's owner chat; the button's nonce must
match; the preview must have been DELIVERED to the user (the channel confirms with
``Assistant.mark_delivered``); a typed approval must name the preview shown last; the
action must be pending and not expired; the stored payload must hash to what the preview
showed; the Gmail draft must still say exactly that; every deterministic check is re-run
against the current calendar. Then a compare-and-set moves it to ``executing`` (a double
click finds it already taken), a capability for exactly that draft / event body is
minted, and the executor runs it once.
"""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from jobpilot.assistant import executor
from jobpilot.assistant.store import Action
from jobpilot.errors import ProviderError, SendBlockedError
from jobpilot.send_guard import (
    DRAFTS_SEND,
    EVENTS_INSERT,
    canonical_json_sha,
    claim_minter_key,
    mint_capability,
    revoke,
)

log = logging.getLogger(__name__)
EXECUTING_LEASE = timedelta(minutes=2)  # older 'executing' rows are from a crash
REVIEW_DELAY = timedelta(seconds=60)  # re-check a needs_review action after this
REVIEW_GIVE_UP = timedelta(hours=1)  # then leave it for the user
APPROVAL_TTL = timedelta(hours=24)
_MINT = claim_minter_key()  # the only holder of the key

BUTTON_RE = re.compile(r"^act:(approve|cancel):(\d{1,9}):([A-Za-z0-9_-]{4,32})$")
_NUMBER = r"\s*#?\s*(\d{1,9})\s*[.!]?\s*$"
# Typed approval: ONLY "send N" (plus the bare "send" / "send it" rule below).
TYPED_APPROVE_RE = re.compile(rf"^\s*send{_NUMBER}", re.I)
TYPED_CANCEL_RE = re.compile(rf"^\s*(?:cancel|discard|drop|don'?t\s+send){_NUMBER}", re.I)
# Bare approval: exactly "send" or "send it" (nothing else; "yes", "ok" go to the model).
BARE_APPROVE_RE = re.compile(r"^\s*send(?:\s+it)?\s*$", re.I)
BARE_CANCEL_RE = re.compile(r"^\s*(?:cancel(?:\s+it)?|don'?t\s+send(?:\s+it)?)\s*$", re.I)


@dataclass(frozen=True)
class Typed:
    verb: str  # approve | cancel
    action_id: int | None  # None: bare "send" / "send it" / "cancel"


def parse_typed(text: str) -> Typed | None:
    """An exact typed approval/cancel command, or None (then it is a normal message)."""
    if m := TYPED_APPROVE_RE.match(text or ""):
        return Typed("approve", int(m.group(1)))
    if m := TYPED_CANCEL_RE.match(text or ""):
        return Typed("cancel", int(m.group(1)))
    if BARE_APPROVE_RE.match(text or ""):
        return Typed("approve", None)
    if BARE_CANCEL_RE.match(text or ""):
        return Typed("cancel", None)
    return None


def parse_button(data: str) -> tuple[str, int, str] | None:
    m = BUTTON_RE.match(data or "")
    return (m.group(1), int(m.group(2)), m.group(3)) if m else None


@dataclass
class Outcome:
    ok: bool  # executed (or cancelled, for a cancel)
    text: str
    action: Action | None = None
    reshow: bool = False  # show the preview again (fresh buttons)
    record: str | None = None  # a [JobPilot record] line for the conversation
    button_only: bool = False  # a refused typed approval: from now on only the button works


def describe(a: Action) -> str:
    p = a.payload
    if a.kind == "email":
        return f"#{a.id} email to {', '.join(p.get('to', []))} ({p.get('subject', '')})"
    if not p.get("attendees"):
        return f'#{a.id} calendar hold "{p.get("title", "")}"'
    return f'#{a.id} invite "{p.get("title", "")}" to {", ".join(p.get("attendees", []))}'


def _mint(a: Action):
    if a.kind == "email":
        return mint_capability(_MINT, kind=DRAFTS_SEND, target=a.payload["draft_id"],
                               action_id=a.id)  # fmt: skip
    body = executor.event_body(a.payload)
    return mint_capability(_MINT, kind=EVENTS_INSERT, target=body["id"], action_id=a.id,
                           body_sha=canonical_json_sha(body))  # fmt: skip


def reshow_expiry(a: Action, now: datetime) -> datetime:
    """A fresh approval window, never past an event's start."""
    exp = now + APPROVAL_TTL
    if a.kind == "event" and a.payload.get("start_iso"):
        exp = min(exp, datetime.fromisoformat(a.payload["start_iso"]))
    return exp


def expire_stale(astore, now: datetime) -> list[Action]:
    out = []
    for a in astore.actions(status="pending"):
        if a.expires_at <= now and astore.transition(a.id, "pending", "expired", now):
            out.append(a)
    return out


def settle(astore, *, mail, calendar, cfg, now: datetime) -> list[tuple[Action, str]]:
    """Crash recovery and review re-checks, from Gmail/Calendar state (never by sending):
    ``executing`` past its lease, and ``needs_review`` once REVIEW_DELAY has passed."""
    out = []
    for a in astore.actions(status=("executing", "needs_review")):
        since = a.review_checked_at or a.executing_at or a.created_at
        if a.status == "executing" and now - since < EXECUTING_LEASE:
            continue
        if a.status == "needs_review" and (
            now - since < REVIEW_DELAY or now - (a.executing_at or a.created_at) > REVIEW_GIVE_UP
        ):
            continue
        try:
            res = executor.reconcile(astore, a, mail=mail, calendar=calendar, cfg=cfg, now=now)
        except Exception as e:  # noqa: BLE001 - try again later; never resend
            log.warning("could not reconcile action %s: %s", a.id, e)
            continue
        if res.status != a.status:
            out.append((a, res.detail))
    return out


def _command_words(text: str) -> str:
    return " ".join(re.sub(r"[#.!`'\"]", " ", text or "").lower().split())


def model_prompted(asst, a: Action, typed_text: str) -> bool:
    """Did the assistant's own text, in the reply that carried this preview or since,
    contain the command the user just typed (e.g. it asked "reply `send 1` for 12:30")?
    Then the typed words may be an answer to the model, not an approval."""
    cmd = _command_words(typed_text)
    if not cmd or a.conversation_id is None:
        return False
    rx = re.compile(rf"(?<!\w){re.escape(cmd)}(?!\w)")  # both sides are space-normalized
    for m in asst.astore.messages(a.conversation_id):
        if m.kind == "model" and m.turn >= (a.created_turn or 0):
            text = " ".join(b.get("text", "") for b in m.content if b.get("type") == "text")
            if rx.search(_command_words(text)):
                return True
    return False


def approve(asst, chat_id: str, action_id: int, nonce: str | None, *, via: str,
            now: datetime, last_shown: int | None = None,
            typed_text: str | None = None,
            button_only: frozenset[int] | set[int] = frozenset()) -> Outcome:  # fmt: skip
    """``nonce`` is the button's; None for an exact typed approval from the owner chat,
    which only counts for the preview that was shown last (``last_shown``)."""
    astore = asst.astore
    a = astore.get_action(action_id)
    if a is None or a.chat_id != chat_id:
        return Outcome(False, f"I don't have an action #{action_id} for you.")
    stale = nonce is not None and not secrets.compare_digest(nonce, a.nonce or "")
    if a.status == "expired" or (a.status == "pending" and a.expires_at <= now):
        out = fresh_copy(asst, a, now)
        out.button_only = out.reshow and via == "typed"
        return out
    if stale:
        if a.status == "pending":  # an older copy of a preview: show the current one
            return Outcome(False, f"That button is from an older copy of #{a.id}, so nothing "
                                  "was sent. Here is the current one:", a, reshow=True)  # fmt: skip
        return Outcome(False, f"That button is out of date for #{a.id}. "
                              f"{_status_words(a) or 'Nothing was sent.'}", a)  # fmt: skip
    if a.status == "executing":
        return Outcome(False, f"#{a.id} is already going out.", a)
    if a.status == "executed":
        return Outcome(False, f"Already done: {describe(a)}. Not sending it twice.", a)
    if a.status == "needs_review":
        return Outcome(False, f"I can't confirm whether #{a.id} went out, so I won't send it "
                              "again. I'm checking Gmail and will tell you.", a)  # fmt: skip
    if a.status != "pending":
        return Outcome(False, f"#{a.id} is {a.status}; nothing was sent.", a)
    typed = via == "typed"
    if a.delivered_at is None:
        return Outcome(
            False,
            f"I can't confirm you saw the preview of #{a.id}, so here it is. "
            "Check it, then tap Send.",
            a,
            reshow=True,
            button_only=typed,
        )
    if typed and a.id in button_only:
        return Outcome(False, f"For #{a.id}, please tap the Send button on the preview.", a,
                       reshow=True, button_only=True)  # fmt: skip
    if typed and last_shown != a.id:
        return Outcome(False, f"Here is #{a.id} again so you can check it. Tap Send if it "
                              "looks right.", a, reshow=True, button_only=True)  # fmt: skip
    if typed and typed_text and model_prompted(asst, a, typed_text):
        return Outcome(False, f"My last message asked you to type that, so I'm not treating it "
                              f"as approval. Here is #{a.id}; tap Send if you want it sent.", a,
                       reshow=True, button_only=True)  # fmt: skip
    if not a.hash_ok:
        astore.transition(a.id, "pending", "failed", now, error="payload changed after preview")
        return Outcome(
            False,
            f"#{a.id} changed after you saw the preview, so I didn't send it. Ask me to redo it.",
            a,
            record=f"#{a.id} blocked: changed after preview",
        )
    try:
        problems = _precheck(asst, a, now)
    except ProviderError as e:  # nothing was attempted: still pending, try again
        why = executor.trouble(e, executor.service_name(a.kind))
        return Outcome(False, f"{why[0].upper()}{why[1:]}, so #{a.id} did NOT go out. Tap Send "
                              "to try again.", a, reshow=True,
                       record=f"#{a.id} NOT executed: {why}; still waiting")  # fmt: skip
    if problems:
        astore.transition(a.id, "pending", "failed", now, error="; ".join(problems))
        return Outcome(False, f"Didn't send #{a.id}: {'; '.join(problems)}. Ask me to redo it.",
                       a, record=f"#{a.id} blocked at approval: {'; '.join(problems)}")  # fmt: skip
    if not astore.transition(a.id, "pending", "executing", now, approved_at=now,
                             executing_at=now):  # fmt: skip
        return Outcome(False, f"#{a.id} is already being handled.", a)
    a = astore.get_action(a.id)
    cap = _mint(a)
    try:
        res = executor.execute(astore, a, cap, mail=asst.mail, calendar=asst.calendar,
                               cfg=asst.cfg, now=now)  # fmt: skip
    except SendBlockedError as e:  # the guard refused: nothing left the machine
        log.error("action %s blocked by the send guard: %s", a.id, e)
        astore.transition(a.id, "executing", "failed", now, error=f"blocked: {e}")
        return Outcome(False, f"#{a.id} was not sent (blocked by a safety check).", a,
                       record=f"#{a.id} NOT executed: blocked by the send guard")  # fmt: skip
    except Exception as e:  # noqa: BLE001 - unknown state: never retry, never re-approvable
        log.exception("executing action %s failed", a.id)
        astore.transition(a.id, "executing", "needs_review", now, error=f"{type(e).__name__}: {e}")
        return Outcome(
            False,
            executor.NOT_SURE.format(id=a.id, why="something went wrong on my side"),
            a,
            record=f"#{a.id} NOT confirmed ({type(e).__name__}); not resent",
        )
    finally:
        revoke(cap)
    if res.status == "executed":
        return Outcome(
            True,
            f"{res.detail}. (#{a.id})",
            a,
            record=_record(a, f"was approved by the user ({via}) and EXECUTED", res),
        )
    if res.status == "not_sent":  # the provider refused before doing anything
        return Outcome(False, res.detail, a, reshow=True,
                       record=f"#{a.id} NOT executed: {res.detail}")  # fmt: skip
    return Outcome(False, res.detail, a, record=f"#{a.id} NOT confirmed as executed: {res.detail}")


def _precheck(asst, a: Action, now: datetime) -> list[str]:
    """The draft still says what the preview showed, and every check passes now."""
    if a.kind == "email":
        snap = executor.read_draft(asst.mail, a.payload["draft_id"])
        if snap is None:
            return ["the Gmail draft is gone"]
        if problems := executor.draft_matches(snap, a.payload):
            return problems
    return asst.recheck(a, now)


def _status_words(a: Action) -> str:
    return {"executed": "It already went out (not sending it twice).",
            "cancelled": "It was cancelled; nothing was sent.",
            "failed": "It was not sent.",
            "needs_review": "I'm still checking whether it went out; don't resend it yet.",
            "executing": "It's going out now."}.get(a.status, "")  # fmt: skip


_TIME_PROBLEM = ("slot", "free", "past", "starts in")


def fresh_copy(asst, a: Action, now: datetime) -> Outcome:
    """An expired approval is not a dead end: re-run the checks and, if they still pass,
    offer a fresh copy to approve (new nonce, new window; it must be delivered again)."""
    astore = asst.astore
    if a.status == "pending":
        astore.transition(a.id, "pending", "expired", now)
    head = f"#{a.id} expired, so nothing was sent."
    try:
        problems = _precheck(asst, a, now)
    except ProviderError as e:
        why = executor.trouble(e, executor.service_name(a.kind))
        return Outcome(False, f"{head} I can't re-check it right now ({why}); ask me again in a "
                              "bit.", a)  # fmt: skip
    if problems:
        if any(w in p for p in problems for w in _TIME_PROBLEM):
            return Outcome(False, f"{head} Its times no longer work ({'; '.join(problems)}). Want "
                                  "me to find new free times and redo it?", a,
                           record=f"#{a.id} expired; times no longer valid")  # fmt: skip
        return Outcome(
            False,
            f"{head} It can't be reused ({'; '.join(problems)}). Want me to redo it?",
            a,
            record=f"#{a.id} expired; can't be reused",
        )
    if not astore.transition(a.id, "expired", "pending", now, expires_at=reshow_expiry(a, now)):
        return Outcome(False, f"{head} {_status_words(astore.get_action(a.id))}", a)
    return Outcome(False, f"{head} Here's a fresh copy to approve:", a, reshow=True,
                   record=f"#{a.id} expired unsent; a fresh copy was shown")  # fmt: skip


def _record(a: Action, what: str, res) -> str:
    ids = ", ".join(f"{k} {v}" for k, v in sorted(res.result.items()) if k != "html_link")
    return f"{describe(a)} {what}." + (f" ({ids})" if ids else "")


def cancel(asst, chat_id: str, action_id: int, nonce: str | None, *, now: datetime) -> Outcome:
    a = asst.astore.get_action(action_id)
    if a is None or a.chat_id != chat_id:
        return Outcome(False, f"I don't have an action #{action_id} for you.")
    if nonce is not None and not secrets.compare_digest(nonce, a.nonce or ""):
        return Outcome(False, f"That button is out of date for #{a.id}.", a)
    if not asst.astore.transition(a.id, "pending", "cancelled", now):
        return Outcome(False, f"#{a.id} is {a.status}; nothing to cancel.", a)
    extra = (" The Gmail draft I made for it is still in your Drafts folder; delete it there "
             "if you like." if a.kind == "email" else "")  # fmt: skip
    return Outcome(True, f"Cancelled #{a.id}. Nothing was sent.{extra}", a,
                   record=f"{describe(a)} was CANCELLED by the user; not sent")  # fmt: skip
