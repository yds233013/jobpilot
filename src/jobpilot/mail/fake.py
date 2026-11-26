"""In-memory :class:`MailProvider` for tests and dry runs, loadable from YAML/JSON."""

from __future__ import annotations

import itertools
import json
import re
import shlex
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

from jobpilot.errors import NotFoundError
from jobpilot.mail.gmail import _as_list
from jobpilot.mail.mime import split_quoted
from jobpilot.mail.models import Draft, Message, Thread


def _message_from_dict(d: dict) -> Message:
    date = d["date"] if isinstance(d["date"], datetime) else datetime.fromisoformat(d["date"])
    body, quoted = split_quoted(d.get("body", ""))
    return Message(
        id=str(d["id"]),
        thread_id=str(d.get("thread_id", d["id"])),
        rfc822_message_id=d.get("rfc822_message_id", f"<{d['id']}@fake.example>"),
        from_name=d.get("from_name", ""),
        from_email=d["from_email"].lower(),
        to=[a.lower() for a in d.get("to", [])],
        cc=[a.lower() for a in d.get("cc", [])],
        subject=d.get("subject", ""),
        date=date,
        snippet=d.get("snippet", body[:120]),
        body_text=body,
        quoted_text=quoted,
        labels=list(d.get("labels", ["INBOX"])),
        in_reply_to=d.get("in_reply_to"),
        references=list(d.get("references", [])),
        reply_to=[d["reply_to"]] if isinstance(d.get("reply_to"), str) else d.get("reply_to", []),
        sender_auth=d.get("sender_auth", "none"),
        list_id=d.get("list_id"),
        list_unsubscribe=d.get("list_unsubscribe"),
        precedence=d.get("precedence"),
    )


class FakeMailProvider:
    """In-memory mailbox that mimics real Gmail where it matters.

    Query subset: bare words, from:, to:, subject:, label: (and in:), newer_than:Nd,
    rfc822msgid:. ``now`` (default: wall time) anchors newer_than.
    Drafts behave like Gmail's (verified live): the caller's Message-ID is replaced
    with a Gmail-assigned one, X- headers such as X-Draft-Ref are kept but are NOT
    searchable, ``rfc822msgid:`` never matches drafts, and lists are newest first.
    """

    def __init__(self, messages: Sequence[Message] = ()) -> None:
        self.messages: dict[str, Message] = {m.id: m for m in messages}
        self.drafts: dict[str, Draft] = {}
        self._ids = itertools.count(1)
        self.now: datetime | None = None

    @classmethod
    def from_fixture(cls, path: str | Path) -> FakeMailProvider:
        text = Path(path).read_text(encoding="utf-8")
        data = json.loads(text) if str(path).endswith(".json") else yaml.safe_load(text)
        return cls([_message_from_dict(m) for m in data.get("messages", [])])

    @staticmethod
    def _matches(
        m: Message, query: str, *, draft: bool = False, now: datetime | None = None
    ) -> bool:
        """Gmail precedence: OR binds tighter than the implicit AND, and
        ``key:(a OR b)`` matches either value."""
        tokens = re.findall(r'\S+:\([^)]*\)|\S+:"[^"]*"|"[^"]*"|\S+', query)
        groups: list[list[str]] = []
        expect_alt = False
        for tok in tokens:
            if tok == "OR":
                expect_alt = True
                continue
            if expect_alt and groups:
                groups[-1].append(tok)
            else:
                groups.append([tok])
            expect_alt = False
        for alternatives in groups:
            if not any(
                FakeMailProvider._match_term(m, alt, draft=draft, now=now) for alt in alternatives
            ):
                return False
        return True

    @staticmethod
    def _match_term(m: Message, term: str, *, draft: bool, now: datetime | None) -> bool:
        key, sep, value = term.partition(":")
        if sep and value.startswith("(") and value.endswith(")"):
            values = [v for v in value[1:-1].split() if v != "OR"]
            return any(
                FakeMailProvider._match_simple(m, f"{key}:{v}", draft=draft, now=now)
                for v in values
            )
        return FakeMailProvider._match_simple(m, term, draft=draft, now=now)

    @staticmethod
    def _match_simple(
        m: Message, query: str, *, draft: bool = False, now: datetime | None = None
    ) -> bool:
        fields = {
            "from": f"{m.from_name} {m.from_email}",
            "to": " ".join(m.to + m.cc),
            "subject": m.subject,
            "label": " ".join(m.labels),
        }
        everything = " ".join([*fields.values(), m.body_text])
        for term in shlex.split(query):
            key, sep, value = term.partition(":")
            if sep and key.lower() == "in":
                key = "label"
            if sep and key.lower() == "newer_than":
                n, unit = int(value[:-1]), value[-1].lower()
                days = {"d": 1, "m": 30, "y": 365}[unit] * n
                if m.date < (now or datetime.now(UTC)) - timedelta(days=days):
                    return False
            elif sep and key.lower() == "rfc822msgid":
                if draft or (m.rfc822_message_id or "").strip("<>") != value.strip("<>"):
                    return False
            elif sep and key.lower() == "subject":
                # Gmail matches words and ignores punctuation such as quotes
                want = re.findall(r"\w+", value.lower())
                have = re.findall(r"\w+", m.subject.lower())
                n = len(want)
                if n and not any(have[i : i + n] == want for i in range(len(have) - n + 1)):
                    return False
            elif sep and key.lower() in fields:
                if value.lower() not in fields[key.lower()].lower():
                    return False
            elif term.lower() not in everything.lower():
                return False
        return True

    def search(self, query: str, max_results: int = 25) -> list[Message]:
        hits = [m for m in self.messages.values() if self._matches(m, query, now=self.now)]
        return sorted(hits, key=lambda m: m.date, reverse=True)[:max_results]

    def get_message(self, id: str) -> Message:
        try:
            return self.messages[id]
        except KeyError:
            raise NotFoundError(f"message {id} not found", status=404) from None

    def get_thread(self, thread_id: str) -> Thread:
        msgs = sorted(
            (m for m in self.messages.values() if m.thread_id == thread_id), key=lambda m: m.date
        )
        if not msgs:
            raise NotFoundError(f"thread {thread_id} not found", status=404)
        return Thread(id=thread_id, messages=msgs)

    def create_draft(
        self,
        to: Sequence[str] | str,
        subject: str,
        body: str,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
        cc: Sequence[str] | None = None,
        references: Sequence[str] | None = None,
        draft_ref: str | None = None,
    ) -> str:
        recipients = _as_list(to)
        if not recipients:
            raise ValueError("A draft needs at least one recipient")
        refs = list(references or [])
        if in_reply_to and in_reply_to not in refs:
            refs.append(in_reply_to)
        draft_id = f"draft-{next(self._ids)}"
        self.drafts[draft_id] = Draft(
            id=draft_id,
            thread_id=thread_id,
            to=recipients,
            cc=_as_list(cc),
            subject=subject,
            body=body,
            in_reply_to=in_reply_to,
            references=refs,
            rfc822_message_id=f"<CA{uuid.uuid4().hex}@mail.gmail.com>",  # Gmail assigns
            draft_ref=draft_ref,
        )
        return draft_id

    def list_draft_threads(self) -> dict[str, str | None]:
        return {d.id: d.thread_id for d in reversed(self.drafts.values())}

    def list_drafts(self, query: str | None = None, max_results: int | None = 100) -> list[Draft]:
        drafts = list(reversed(self.drafts.values()))  # newest first, like Gmail
        if query:
            drafts = [
                d for d in drafts if self._matches(self._draft_as_message(d), query, draft=True)
            ]
        return drafts if max_results is None else drafts[:max_results]

    @staticmethod
    def _draft_as_message(d: Draft) -> Message:
        return Message(
            id=d.id,
            thread_id=d.thread_id or d.id,
            rfc822_message_id=d.rfc822_message_id,
            from_name="",
            from_email="",
            to=d.to,
            cc=d.cc,
            subject=d.subject,
            date=datetime.fromtimestamp(0, tz=UTC),
            body_text=d.body,
            labels=["DRAFT"],
        )
