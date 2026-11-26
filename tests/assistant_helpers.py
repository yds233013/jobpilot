"""Fakes for the Phase 7 assistant tests: a scripted LLM, fake Gmail/Calendar, a clock."""

from __future__ import annotations

import json
from datetime import timedelta

from phase2_helpers import ME, NOW, ScriptedTransport, make_cfg, msg, response, tool_response

from jobpilot.assistant.api import TERMINAL_CHAT_ID, Assistant, delivered_action_ids
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.llm import LLMClient, default_roles
from jobpilot.mail.fake import FakeMailProvider

CHAT = TERMINAL_CHAT_ID
PRIYA = "priya@acme.com"
THREAD = "t-priya"


def text_response(text: str, **kw) -> dict:
    thinking = {"type": "thinking", "thinking": "", "signature": "sig"}
    kw.setdefault("model", "claude-opus-5-5")
    return response([thinking, {"type": "text", "text": text}], **kw)


def priya_thread(body="Are you in for the team lunch with the hiring manager?"):
    return [
        msg(
            "p1",
            thread_id=THREAD,
            from_email=PRIYA,
            from_name="Priya Patel",
            subject="Team lunch",
            body=body,
            date=NOW - timedelta(hours=3),
        ),  # fmt: skip
    ]


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


class World:
    def __init__(self, tmp_path, *items, messages=None, events=()):
        self.cfg = make_cfg()
        self.transport = ScriptedTransport(*items)
        self.llm = LLMClient(default_roles(self.cfg), transport=self.transport,
                             sleep=lambda s: None)  # fmt: skip
        self.mail = FakeMailProvider(priya_thread() if messages is None else messages)
        self.mail.now = NOW
        self.calendar = FakeCalendarProvider(list(events))
        self.clock = Clock()
        self.asst = Assistant.for_terminal(
            self.cfg, llm=self.llm, mail=self.mail, calendar=self.calendar,
            tracker_path=tmp_path / "t.db", clock=self.clock,
        )  # fmt: skip

    def script(self, *items):
        self.transport.items.extend(items)

    def say(self, text, chat=CHAT, *, deliver=True):
        """Like the channel: the reply is shown, then its previews are marked delivered."""
        out = self.asst.handle_message(chat, text)
        if deliver:
            self.asst.mark_delivered(delivered_action_ids(out))
        return out

    def press(self, data, chat=CHAT, *, deliver=True):
        out = self.asst.handle_button(chat, data)
        if deliver:
            self.asst.mark_delivered(delivered_action_ids(out))
        return out

    def sent(self):
        return [m for m in self.mail.messages.values() if "SENT" in m.labels]

    def action(self, action_id=1):
        return self.asst.astore.get_action(action_id)

    @staticmethod
    def buttons(out):
        return [b for m in out for b in m.buttons]

    @staticmethod
    def text(out):
        return "\n".join(m.text for m in out)


def propose_reply(body="Hi Priya,\n\nI'm in. Thanks for organizing!\n\nCasey", to=(PRIYA,), **kw):
    args = {"to": list(to), "cc": [], "subject": "Re: Team lunch", "body": body,
            "thread_id": THREAD, "in_reply_to": None, **kw}  # fmt: skip
    return tool_response(("propose_email", args))


def results_of(request) -> list[dict]:
    return [b for b in request["messages"][-1]["content"] if b.get("type") == "tool_result"]


__all__ = ["ME", "NOW", "json", "msg", "tool_response", "response"]
