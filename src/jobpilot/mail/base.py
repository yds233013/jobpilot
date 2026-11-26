from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from jobpilot.mail.models import Draft, Message, Thread


@runtime_checkable
class MailProvider(Protocol):
    """Read mail and create drafts. There is deliberately no way to send."""

    def search(self, query: str, max_results: int = 25) -> list[Message]: ...

    def get_message(self, id: str) -> Message: ...

    def get_thread(self, thread_id: str) -> Thread: ...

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
    ) -> str: ...

    def list_drafts(
        self, query: str | None = None, max_results: int | None = 100
    ) -> list[Draft]: ...


# "Re:", "RE:", "Re[2]:", "Re: Re:", "AW:" (German), "SV:" (Nordic), full-width colon.
_REPLY_PREFIX = re.compile(r"^\s*(?:(?:re|aw|sv)(?:\s*\[\d+\])?\s*[:\uff1a]\s*)+", re.I)


def reply_subject(subject: str) -> str:
    """``Re: X`` for any subject, collapsing repeated/odd reply prefixes.

    Forward prefixes are kept ("Fwd: X" -> "Re: Fwd: X"), matching Gmail's behaviour.
    """
    rest = _REPLY_PREFIX.sub("", subject.strip())
    return f"Re: {rest}" if rest else "Re:"


def reply_args(original: Message, *, my_email: str = "") -> dict:
    """Arguments for ``create_draft`` that thread a reply to ``original`` correctly."""
    to = ", ".join(original.reply_to) or original.from_email
    if my_email and to.lower() == my_email.lower():  # replying to my own message
        to = ", ".join(original.to)
    refs = list(original.references)
    if original.rfc822_message_id and original.rfc822_message_id not in refs:
        refs.append(original.rfc822_message_id)
    return {
        "to": to,
        "subject": reply_subject(original.subject),
        "thread_id": original.thread_id,
        "in_reply_to": original.rfc822_message_id,
        "references": refs,
    }
