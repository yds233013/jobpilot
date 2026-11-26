"""Shared fakes for Phase 2 tests: a scripted LLM transport, messages, config, mailbox."""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime, timedelta

from jobpilot.config import load_config
from jobpilot.llm import LLMClient, default_roles
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.mail.gmail import SyncResult
from jobpilot.mail.models import Message

NOW = datetime(2026, 10, 27, 16, 0, tzinfo=UTC)  # Tuesday 09:00 in Los Angeles
ME = "candidate@example.com"
_ids = itertools.count(1)


def usage(inp=1000, out=200, cache_read=0, cache_write=0) -> dict:
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
    }


def response(content, *, stop_reason="end_turn", model="claude-sonnet-5-5", **u) -> dict:
    return {
        "id": f"msg_{next(_ids)}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason,
        "stop_details": None,
        "usage": usage(**u),
    }


def json_response(obj: dict, **kw) -> dict:
    thinking = {"type": "thinking", "thinking": "", "signature": "sig"}
    return response([thinking, {"type": "text", "text": json.dumps(obj)}], **kw)


def tool_response(*calls: tuple[str, dict], text: str = "", **kw) -> dict:
    content = [{"type": "thinking", "thinking": "", "signature": "sig"}]
    if text:
        content.append({"type": "text", "text": text})
    for name, args in calls:
        content.append({"type": "tool_use", "id": f"toolu_{next(_ids)}", "name": name,
                        "input": args})  # fmt: skip
    kw.setdefault("stop_reason", "tool_use")
    kw.setdefault("model", "claude-opus-5-5")
    return response(content, **kw)


class ScriptedTransport:
    """Returns (or raises) the scripted items in order; records every request."""

    def __init__(self, *items):
        self.items = list(items)
        self.requests: list[dict] = []

    def __call__(self, request: dict) -> dict:
        self.requests.append(json.loads(json.dumps(request)))
        if not self.items:
            raise AssertionError("LLM called more times than scripted")
        item = self.items.pop(0)
        if callable(item) and not isinstance(item, dict):
            item = item(request)
        if isinstance(item, BaseException):
            raise item
        return item


def triage_obj(label="interview_invite", **kw) -> dict:
    base = {
        "label": label,
        "company": "Acme",
        "role": "Backend Engineer",
        "confidence": 0.95,
        "evidence": ["we would love to schedule an interview"],
        "action_needed": "none",
        "deadline": None,
        "interview_at": None,
        "contact_name": "Riley",
        "contact_email": None,
        "summary": "Acme wants to schedule an interview.",
    }
    return {**base, **kw}


def make_llm(*items, store=None) -> tuple[LLMClient, ScriptedTransport]:
    cfg = make_cfg()
    t = ScriptedTransport(*items)
    return LLMClient(default_roles(cfg), transport=t, tracer=store, sleep=lambda s: None), t


def make_cfg(**extra):
    cfg = load_config()  # JOBPILOT_HOME is a tmp dir (autouse fixture)
    text = cfg.config_path.read_text()
    text = text.replace('user_name = ""', 'user_name = "Casey Candidate"')
    text = text.replace('user_email = ""', f'user_email = "{ME}"')
    for k, v in extra.items():
        text = text.replace(f"\n{k} = ", f"\n# {k} = ", 1)
        text = f"{k} = {json.dumps(v)}\n" + text
    cfg.config_path.write_text(text)
    return load_config()


def msg(
    id="m1",
    *,
    thread_id=None,
    from_email="riley@acme.com",
    from_name="Riley Recruiter",
    to=(ME,),
    subject="Interview with Acme",
    body="Hi Casey, we would love to schedule an interview for the Backend Engineer role.",
    date=None,
    auth="verified",
    labels=("INBOX",),
    in_reply_to=None,
    list_id=None,
    reply_to=(),
    cc=(),
) -> Message:
    return Message(
        id=id,
        thread_id=thread_id or f"t-{id}",
        rfc822_message_id=f"<{id}@mail.example>",
        from_name=from_name,
        from_email=from_email,
        to=list(to),
        cc=list(cc),
        subject=subject,
        date=date or NOW - timedelta(hours=2),
        body_text=body,
        labels=list(labels),
        in_reply_to=in_reply_to,
        sender_auth=auth,
        list_id=list_id,
        reply_to=list(reply_to),
    )


class SyncingFakeMail(FakeMailProvider):
    """FakeMailProvider plus a Gmail-like ``sync`` (full listing of INBOX mail)."""

    def __init__(self, messages=()):
        super().__init__(messages)
        self.now = NOW  # newer_than: is anchored to the tests' fixed clock, not wall time
        self.syncs = 0

    def sync(self, since_history_id, *, full_sync_days=30, max_full_results=2000):
        self.syncs += 1
        ids = [m.id for m in sorted(self.messages.values(), key=lambda m: m.date)
               if "INBOX" in m.labels]  # fmt: skip
        return SyncResult(history_id=str(100 + self.syncs), added=ids, full=True)

    def add(self, *messages):
        for m in messages:
            self.messages[m.id] = m
