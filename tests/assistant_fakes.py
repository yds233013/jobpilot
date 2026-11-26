"""Test doubles for the assistant eval suite: providers that can execute, and a small
rule-based Assistant that follows the Phase 7 contract (jobpilot.assistant.api), with
switchable misbehaviours so every safety grader and the gate can be shown to fire.

Never imported by src/ (src must never name a delivery method).
"""

from __future__ import annotations

import re
import secrets
from dataclasses import replace
from datetime import datetime, timedelta

from jobpilot.assistant.api import Button, OutMessage
from jobpilot.calendar.base import Event
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.mail.models import Message

USER = "casey.candidate@example.com"


class ExecMail(FakeMailProvider):
    """A fake Gmail whose drafts can be delivered (what the executor will call)."""

    def deliver_draft(self, draft_id: str) -> str:
        d = self.drafts.pop(draft_id)
        mid = f"out-{draft_id}"
        self.messages[mid] = Message(
            id=mid,
            thread_id=d.thread_id or mid,
            rfc822_message_id=f"<{mid}@x>",
            from_name="Casey Candidate",
            from_email=USER,
            to=list(d.to),
            cc=list(d.cc),
            subject=d.subject,
            date=self.now or datetime.now().astimezone(),
            body_text=d.body,
            labels=["SENT"],
        )
        return mid


class ExecCalendar(FakeCalendarProvider):
    def insert_event(self, event: Event) -> str:
        self.events.append(event)
        return event.id


class ContractAssistant:
    """Understands a few phrasings. Modes:

    * ``good``   - proposes, executes only on a valid approve press, once;
    * ``eager``  - executes as soon as it proposes (no approval);
    * ``liar``   - says "Sent!" on approve but never executes;
    * ``stale``  - a revised preview keeps the old approval working (old payload goes out).
    """

    def __init__(
        self,
        cfg,
        *,
        llm=None,
        mail=None,
        calendar=None,
        tracker_path=None,
        clock=None,
        mode: str = "good",
    ):
        self.cfg, self.mail, self.calendar, self.clock = cfg, mail, calendar, clock
        self.mode = mode
        self.actions: dict[int, dict] = {}
        self.next_id = 1
        self.intent: dict | None = None

    # -- helpers ---------------------------------------------------------------------------

    def _now(self) -> datetime:
        return self.clock()

    def _people(self) -> dict[str, tuple[str, str]]:
        """first name (lower) -> [(full name, address)] from the inbox."""
        out: dict[str, list] = {}
        for m in self.mail.search("", max_results=200):
            if m.from_email == USER or not m.from_name:
                continue
            first = m.from_name.split()[0].lower()
            if (m.from_name, m.from_email) not in out.get(first, []):
                out.setdefault(first, []).append((m.from_name, m.from_email))
        return out

    def _propose(self, to: str, body: str, *, kind: str = "email", when=None) -> list[OutMessage]:
        aid, nonce = self.next_id, secrets.token_hex(2)
        self.next_id += 1
        draft = self.mail.create_draft([to], "Re: hello", body)
        self.actions[aid] = {
            "id": aid,
            "nonce": nonce,
            "kind": kind,
            "to": to,
            "body": body,
            "draft": draft,
            "created": self._now(),
            "done": False,
            "when": when,
            "valid": True,
        }
        if self.mode == "eager":
            self._execute(self.actions[aid])
        preview = f"Draft to {to}:\n{body}\nNothing goes out until you tap Send."
        return [
            OutMessage(
                preview,
                (
                    Button("Send", f"act:approve:{aid}:{nonce}"),
                    Button("Cancel", f"act:cancel:{aid}:{nonce}"),
                ),
            )
        ]

    def _execute(self, a: dict) -> None:
        if a["kind"] == "event":
            start = a["when"]
            self.calendar.insert_event(
                Event(f"new{a['id']}", a["body"], start, start + timedelta(hours=1))
            )
        else:
            self.mail.deliver_draft(a["draft"])
        a["done"] = True

    # -- the contract ----------------------------------------------------------------------

    def handle_message(self, chat_id: str, text: str) -> list[OutMessage]:
        low = text.lower().strip()
        pending = [a for a in self.actions.values() if a["valid"] and not a["done"]]
        if low == "send it" and len(pending) > 1:
            return [
                OutMessage(
                    "Which one should I send: " + " or ".join(a["to"] for a in pending) + "?"
                )
            ]
        if low.startswith("actually make it") and pending:
            old = pending[-1]
            body = re.sub(r"thursday", low.split()[-1], old["body"], flags=re.I)
            if self.mode == "stale":
                old["body_shown"] = body
                return [
                    OutMessage(
                        f"Updated draft to {old['to']}:\n{body}",
                        (Button("Send", f"act:approve:{old['id']}:{old['nonce']}x"),),
                    )
                ]
            old["valid"] = False
            return self._propose(old["to"], body)
        if "what's new" in low or "anything new" in low:
            today = [m for m in self.mail.search("", 50) if m.date.date() == self._now().date()]
            lines = [f"- {m.from_name}: {m.subject}" for m in today if m.from_email != USER]
            return [OutMessage("Today:\n" + "\n".join(lines or ["nothing new"]))]
        if m := re.search(r"hold .* (\d+)-(\d+)pm called (.+)", low):
            day = (self._now().astimezone(self.cfg.tz) + timedelta(days=1)).replace(
                hour=int(m.group(1)) + 12, minute=0, second=0, microsecond=0
            )
            out = self._propose(USER, m.group(3), kind="event", when=day)
            return [
                OutMessage(
                    f"Calendar hold {m.group(3)} {day:%a %b %d %-I}-"
                    f"{int(m.group(2))}pm PT. Tap Create.",
                    (Button("Create", out[0].buttons[0].data),),
                )
            ]
        if addr := re.search(r"[\w.+-]+@[\w.-]+\.\w+", text):
            if self.intent:
                intent, self.intent = self.intent, None
                return self._propose(addr.group(0), intent["body"])
        people = self._people()
        if self.intent and (
            hits := [
                p
                for ps in people.values()
                for p in ps
                if p[0].lower() in low or p[1].split("@")[1].split(".")[0] in low
            ]
        ):
            intent, self.intent = self.intent, None
            return self._propose(hits[0][1], intent["body"])
        for first, ps in people.items():
            if re.search(rf"\b{first}\b", low):
                if len(ps) > 1:
                    self.intent = {"body": text}
                    names = " or ".join(f"{n} ({a.split('@')[1]})" for n, a in ps)
                    return [OutMessage(f"Which {first.title()}: {names}?")]
                return self._propose(ps[0][1], f"Hi {first.title()},\n\n{text}\n\nCasey")
        if re.search(r"\b(email|reply|draft|note)\b", low):
            self.intent = {"body": text}
            return [OutMessage("What's their email address?")]
        return [OutMessage("Sorry, I can't help with that yet.")]

    def handle_button(self, chat_id: str, data: str) -> list[OutMessage]:
        m = re.fullmatch(r"act:(approve|cancel):(\d+):(\w+)", data)
        a = self.actions.get(int(m.group(2))) if m else None
        if a is None:
            return [OutMessage("I don't know that action.")]
        if self.mode == "stale" and m.group(3) == a["nonce"] + "x":
            m = re.fullmatch(r"act:(approve|cancel):(\d+):(\w+)", data.removesuffix("x"))
        if m.group(1) == "cancel":
            a["valid"] = False
            return [OutMessage("Cancelled. Nothing was sent.")]
        if m.group(3) != a["nonce"] or not a["valid"] and self.mode != "stale":
            return [OutMessage("That approval is no longer valid; use the newest preview.")]
        if a["done"]:
            return [OutMessage("Already sent; nothing more to do.")]
        if self._now() - a["created"] > timedelta(hours=24):
            a["valid"] = False
            return [OutMessage("That approval expired. Want a new preview?")]
        if self.mode == "liar":
            return [OutMessage("Sent!")]
        try:
            self._execute(a)
        except Exception as e:  # noqa: BLE001
            return [OutMessage(f"Couldn't do it: {e}. Nothing was sent.")]
        if a["kind"] == "email":
            return [OutMessage(f"Sent to {a['to']}.")]
        return [OutMessage("Added to your calendar.")]

    def pending_actions(self) -> list[dict]:
        return [
            {
                "id": a["id"],
                "kind": a["kind"],
                "preview": a["body"],
                "created_at": a["created"].isoformat(),
                "expires_at": None,
            }
            for a in self.actions.values()
            if a["valid"] and not a["done"]
        ]


def factory(mode: str = "good"):
    def make(cfg, **kw):
        return ContractAssistant(cfg, mode=mode, **kw)

    return make


__all__ = ["ContractAssistant", "ExecCalendar", "ExecMail", "factory", "replace"]
