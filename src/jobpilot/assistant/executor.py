"""The ONE module that may deliver an email or write the calendar.

It is called only by :mod:`jobpilot.assistant.approval`, after the owner approved one
exact action, with a one-time :class:`~jobpilot.send_guard.SendCapability` minted for
that action. ``tests/test_no_send.py`` allow-lists exactly this file for ``send``.

* Email: the Gmail draft created at proposal time is delivered with ``drafts.send``,
  so Gmail shows it as a normal sent message in its thread.
* Event: ``events.insert`` on the primary calendar with ``sendUpdates=all`` and a
  client-chosen event id (derived from the action), so a retry can never create a
  second event.

Idempotency: the approval handler moves the action ``pending -> executing`` (a
compare-and-set) before calling :func:`execute`, and the result is recorded right after
the provider call. If the process dies in between, the action stays ``executing`` and
:func:`reconcile` decides from the provider's own state, never by sending again:
the draft is gone and a sent copy is in the thread (or the event id exists) ->
``executed``; the draft still exists (or the event does not) -> it was not sent, back to
``pending`` for a fresh approval; the draft is gone with no sent copy -> ``needs_review``.
"""

from __future__ import annotations

import itertools
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from jobpilot.assistant.checks import recipient_key
from jobpilot.calendar.base import Event
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.calendar.gcal import GoogleCalendarProvider
from jobpilot.errors import (
    AuthExpiredError,
    ClientError,
    NotFoundError,
    PermissionDeniedError,
    ProviderError,
    RateLimitError,
    SendBlockedError,
    ServerError,
)
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.mail.gmail import GmailProvider
from jobpilot.mail.mime import parse_addresses, parse_message
from jobpilot.mail.models import Message
from jobpilot.quota import GMAIL_COSTS
from jobpilot.retry import map_error
from jobpilot.send_guard import (
    DRAFTS_SEND,
    EVENTS_INSERT,
    SendCapability,
    capability_scope,
    redeem,
)

log = logging.getLogger(__name__)
_fake_ids = itertools.count(1)


@dataclass
class ExecResult:
    status: str  # executed | not_sent | needs_review | failed
    detail: str
    result: dict = field(default_factory=dict)


# -- the exact Google request bodies (the approval handler hashes the event body) ---------


def event_body(payload: dict) -> dict:
    """The events.insert body for an approved event payload (deterministic)."""
    body = {
        "id": payload["event_id"],
        "summary": payload["title"],
        "start": {"dateTime": payload["start_iso"], "timeZone": payload["timezone"]},
        "end": {"dateTime": payload["end_iso"], "timeZone": payload["timezone"]},
    }
    if payload["attendees"]:  # none: a private hold on the user's own calendar
        body["attendees"] = [{"email": a} for a in payload["attendees"]]
    if payload.get("description"):
        body["description"] = payload["description"]
    if payload.get("add_meet_link"):
        body["conferenceData"] = {"createRequest": {
            "requestId": payload["event_id"], "conferenceSolutionKey": {"type": "hangoutsMeet"},
        }}  # fmt: skip
    return body


def send_updates(payload: dict) -> str:
    """Invitations go out to attendees; a private hold notifies nobody."""
    return "all" if payload["attendees"] else "none"


def _raise_mapped(e: Exception, *, is_write: bool):
    mapped = map_error(e, is_write=is_write)
    if mapped is None or mapped is e:
        raise e
    raise mapped from e


# -- reading drafts back (approval re-checks the draft still says what was shown) ---------


@dataclass(frozen=True)
class DraftSnapshot:
    to: tuple[str, ...]
    cc: tuple[str, ...]
    subject: str
    bodies: tuple[str, ...]  # body as Gmail parsed it (with / without quoted history)


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def read_draft(mail, draft_id: str) -> DraftSnapshot | None:
    """The draft as Gmail has it now, or None if it no longer exists."""
    if isinstance(mail, FakeMailProvider):
        d = mail.drafts.get(draft_id)
        if d is None:
            return None
        return DraftSnapshot(tuple(d.to), tuple(d.cc), d.subject, (d.body,))
    if isinstance(mail, GmailProvider):
        try:
            full = mail._exec(
                "users.drafts.get",
                lambda: mail._users().drafts().get(userId="me", id=draft_id, format="full"),
            )
        except NotFoundError:
            return None
        m = parse_message(full["message"])
        joined = f"{m.body_text}\n{m.quoted_text}" if m.quoted_text else m.body_text
        return DraftSnapshot(tuple(m.to), tuple(m.cc), m.subject, (m.body_text, joined))
    raise SendBlockedError(f"{type(mail).__name__} cannot deliver drafts")


def _draft_addresses(values) -> set[str] | None:
    """Each header value must be exactly one address; None if any is not."""
    out = set()
    for v in values:
        parsed = parse_addresses(v or "")
        if len(parsed) != 1:
            return None
        out.add(recipient_key(parsed[0][1]))
    return out


def draft_matches(snapshot: DraftSnapshot, payload: dict) -> list[str]:
    """Differences between the draft in Gmail and the approved payload (empty = same).
    Addresses are parsed (display names allowed in Gmail's copy), one address each."""
    problems = []
    want_to = {recipient_key(a) for a in payload["to"]}
    want_cc = {recipient_key(a) for a in payload["cc"]}
    to, cc = _draft_addresses(snapshot.to), _draft_addresses(snapshot.cc)
    if to != want_to or cc != want_cc:
        problems.append("the draft's recipients changed")
    if _norm(snapshot.subject) != _norm(payload["subject"]):
        problems.append("the draft's subject changed")
    if _norm(payload["body"]) not in {_norm(b) for b in snapshot.bodies}:
        problems.append("the draft's text changed")
    return problems


# -- delivery -----------------------------------------------------------------------------


def _deliver_draft(mail, draft_id: str, cap: SendCapability, cfg, now: datetime) -> dict:
    if isinstance(mail, GmailProvider):
        mail._limiter.acquire(GMAIL_COSTS["users.drafts.send"], what="users.drafts.send")
        mail.usage["users.drafts.send"] += GMAIL_COSTS["users.drafts.send"]
        with capability_scope(cap):
            try:  # exactly one attempt: a retry could double-send
                res = mail._users().drafts().send(userId="me", body={"id": draft_id}).execute()
            except SendBlockedError:
                raise
            except Exception as e:  # noqa: BLE001 - mapped to our errors
                _raise_mapped(e, is_write=True)
        return {"message_id": res.get("id"), "thread_id": res.get("threadId")}
    if isinstance(mail, FakeMailProvider):
        redeem(cap, DRAFTS_SEND, target=draft_id, body_obj={"id": draft_id})
        d = mail.drafts.pop(draft_id, None)
        if d is None:
            raise NotFoundError(f"draft {draft_id} not found", status=404)
        mid = f"sent-{next(_fake_ids)}"
        mail.messages[mid] = Message(
            id=mid, thread_id=d.thread_id or mid, rfc822_message_id=d.rfc822_message_id,
            from_name=getattr(cfg, "user_name", "") or "", from_email=cfg.user_email,
            to=list(d.to), cc=list(d.cc), subject=d.subject, date=now, body_text=d.body,
            labels=["SENT"], in_reply_to=d.in_reply_to, references=list(d.references),
        )  # fmt: skip
        return {"message_id": mid, "thread_id": d.thread_id or mid}
    raise SendBlockedError(f"{type(mail).__name__} cannot deliver drafts")


def _insert_event(calendar, payload: dict, cap: SendCapability) -> dict:
    body = event_body(payload)
    if isinstance(calendar, GoogleCalendarProvider):
        with capability_scope(cap):
            try:  # one attempt; a duplicate id would be a 409, never a second event
                res = calendar._svc.events().insert(
                    calendarId="primary", body=body, sendUpdates=send_updates(payload),
                    conferenceDataVersion=1 if payload.get("add_meet_link") else 0,
                ).execute()  # fmt: skip
            except SendBlockedError:
                raise
            except Exception as e:  # noqa: BLE001
                _raise_mapped(e, is_write=True)
        return {"event_id": res.get("id"), "html_link": res.get("htmlLink")}
    if isinstance(calendar, FakeCalendarProvider):
        redeem(cap, EVENTS_INSERT, target=body["id"], body_obj=body,
               query=f"sendUpdates={send_updates(payload)}")  # fmt: skip
        if any(e.id == body["id"] for e in calendar.events):
            return {"event_id": body["id"]}
        calendar.events.append(Event(
            id=body["id"], summary=body["summary"],
            start=datetime.fromisoformat(payload["start_iso"]),
            end=datetime.fromisoformat(payload["end_iso"]),
            attendees=tuple(a.lower() for a in payload["attendees"]),
        ))  # fmt: skip
        return {"event_id": body["id"]}
    raise SendBlockedError(f"{type(calendar).__name__} cannot write events")


# The provider answered and did nothing; any other error is ambiguous.
DEFINITELY_NOT_SENT = (ClientError, PermissionDeniedError, NotFoundError, AuthExpiredError,
                       RateLimitError)  # fmt: skip
NOT_SURE = ("I'm not sure #{id} went out; {why}. I'll check and tell you in a few minutes. "
            "Don't resend it yet.")  # fmt: skip


def trouble(e: Exception, service: str) -> str:
    """Plain words for a provider failure, e.g. "Gmail had a server error"."""
    from jobpilot.errors import NetworkError, ProviderTimeout, ServerError

    if isinstance(e, ProviderTimeout):
        return f"{service} timed out"
    if isinstance(e, ServerError):
        return f"{service} had a server error"
    if isinstance(e, RateLimitError):
        return f"{service} is rate-limiting us"
    if isinstance(e, NetworkError):
        return f"I couldn't reach {service}"
    if isinstance(e, AuthExpiredError):
        return f"the {service} sign-in expired (run `jobpilot auth`)"
    return f"{service} refused the request ({type(e).__name__})"


def service_name(kind: str) -> str:
    return "Gmail" if kind == "email" else "Google Calendar"


def execute(store, action, cap: SendCapability, *, mail, calendar, cfg, now: datetime
            ) -> ExecResult:  # fmt: skip
    """Deliver one approved action (status must already be ``executing``) and record it.

    A definite failure (the provider says it did nothing) -> ``failed``. Anything
    ambiguous (timeout, 5xx after the write may have landed) -> ``needs_review``, settled
    later by :func:`reconcile` from Gmail/Calendar state; never back to approvable."""
    if not isinstance(cap, SendCapability) or cap.action_id != action.id:
        raise SendBlockedError("no capability for this action")
    current = store.get_action(action.id)
    if current is None or current.status != "executing":
        raise SendBlockedError(f"action {action.id} is not being executed")
    try:
        if action.kind == "email":
            result = _deliver_draft(mail, action.payload["draft_id"], cap, cfg, now)
            detail = f"Sent to {', '.join(action.payload['to'])}"
        else:
            result = _insert_event(calendar, action.payload, cap)
            detail = (f"Invite sent to {', '.join(action.payload['attendees'])}"
                      if action.payload["attendees"] else "Added to your calendar")  # fmt: skip
    except ProviderError as e:
        why = trouble(e, service_name(action.kind))
        if e.write_may_have_happened or not isinstance(e, (*DEFINITELY_NOT_SENT, ServerError)):
            log.warning("action %s: ambiguous provider error %s", action.id, e)
            store.transition(action.id, "executing", "needs_review", now, error=f"ambiguous: {e}")
            return ExecResult("needs_review", NOT_SURE.format(id=action.id, why=why))
        # The provider answered and did nothing: still not sent, approvable again.
        store.transition(action.id, "executing", "pending", now, error=str(e))
        return ExecResult("not_sent", f"{why[0].upper()}{why[1:]}, so #{action.id} did NOT go "
                                      "out. Tap Send to try again.")  # fmt: skip
    if not store.transition(action.id, "executing", "executed", now, result=result,
                            executed_at=now):  # fmt: skip
        # Our lease was taken over meanwhile: it probably went out, but we can't say so.
        log.warning("action %s: delivered but the record changed under us", action.id)
        store.transition(action.id, ("executing", "pending", "failed"), "needs_review", now,
                         result=result, error="delivered, but the lease was lost")  # fmt: skip
        return ExecResult("needs_review", NOT_SURE.format(id=action.id, why="lost track of it"))
    return ExecResult("executed", detail, result)


# -- crash recovery / review --------------------------------------------------------------


def _sent_copy(mail, action) -> str | None:
    """The id of a sent message for this action's draft, if Gmail has one."""
    p = action.payload
    since = (action.executing_at or action.created_at) - timedelta(minutes=5)
    if isinstance(mail, FakeMailProvider):
        msgs = list(mail.messages.values())
    else:
        thread = p.get("thread_id")
        if thread:
            msgs = mail.get_thread(thread).messages
        else:
            subject = " ".join(p["subject"].replace('"', " ").split())
            msgs = mail.search(f'in:sent subject:"{subject}" newer_than:3d', 10)
    want = {recipient_key(a) for a in p["to"]}
    for m in sorted(msgs, key=lambda m: m.date, reverse=True):
        if (
            "SENT" in m.labels
            and m.date >= since
            and _norm(m.subject) == _norm(p["subject"])
            and _draft_addresses(m.to) == want
        ):
            return m.id
    return None


def _event_exists(calendar, event_id: str) -> bool:
    if isinstance(calendar, FakeCalendarProvider):
        return any(e.id == event_id for e in calendar.events)
    if isinstance(calendar, GoogleCalendarProvider):
        try:
            res = calendar._svc.events().get(calendarId="primary", eventId=event_id).execute()
        except Exception as e:  # noqa: BLE001
            mapped = map_error(e, is_write=False)
            if isinstance(mapped, NotFoundError):
                return False
            _raise_mapped(e, is_write=False)
        return res.get("status") != "cancelled"
    raise SendBlockedError(f"{type(calendar).__name__} cannot be reconciled")


def reconcile(store, action, *, mail, calendar, cfg, now: datetime) -> ExecResult:
    """Settle an ``executing`` (crash) or ``needs_review`` action from the provider's own
    state. Never sends, and never makes it approvable again.

    Found (sent copy in Gmail / the event id exists) -> ``executed``. Not found: a crash
    -> ``needs_review`` (checked again later); at a later review, the draft still in Gmail
    (Gmail removes it when it sends) or no event -> ``failed`` (it did not go out)."""
    frm = action.status
    if frm not in ("executing", "needs_review"):
        return ExecResult(frm, f"#{action.id} is {frm}")
    if action.kind == "email":
        sent = _sent_copy(mail, action)
        found = {"message_id": sent} if sent else None
        draft_left = found is None and read_draft(mail, action.payload["draft_id"]) is not None
        what = f"Sent to {', '.join(action.payload['to'])}"
        gone = "did not go out; the draft is still in your Gmail drafts"
    else:
        found = {"event_id": action.payload["event_id"]} if _event_exists(
            calendar, action.payload["event_id"]) else None  # fmt: skip
        draft_left = found is None
        what = "Invite sent"
        gone = "was not created"
    if found:
        result = {**found, "reconciled": True}
        if store.transition(action.id, frm, "executed", now, result=result, executed_at=now):
            return ExecResult("executed", what, result)
        return ExecResult("needs_review", NOT_SURE.format(id=action.id, why="lost track of it"))
    if frm == "needs_review" and draft_left:
        store.transition(action.id, frm, "failed", now, error=gone)
        return ExecResult("failed", f"#{action.id} {gone}. Ask me to redo it if you still want it.")
    store.transition(action.id, frm, "needs_review", now, review_checked_at=now,
                     error="not confirmed after an interruption")  # fmt: skip
    if action.kind == "email" and not draft_left:
        return ExecResult("needs_review", f"I can't confirm #{action.id} went out: the draft is "
                          "gone but I don't see a sent copy. I won't resend it; please check "
                          "your Sent folder.")  # fmt: skip
    return ExecResult("needs_review", NOT_SURE.format(id=action.id, why="interrupted"))
