from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Message:
    id: str
    thread_id: str
    rfc822_message_id: str | None
    from_name: str
    from_email: str
    to: list[str]
    cc: list[str]
    subject: str
    date: datetime  # always tz-aware
    snippet: str = ""
    body_text: str = ""  # new content only; quoted reply history removed
    quoted_text: str = ""  # the removed history ("On ... wrote:", "> ..." lines)
    labels: list[str] = field(default_factory=list)
    in_reply_to: str | None = None
    references: list[str] = field(default_factory=list)
    reply_to: list[str] = field(default_factory=list)  # every Reply-To address
    # Every Authentication-Results / ARC-Authentication-Results header value, top
    # first, *including untrusted ones the sender may have inserted*. They are kept
    # as a list on purpose (for auditing/debugging); never read trust from them
    # directly -- use ``sender_authenticated``, which only trusts Gmail's own header.
    authentication_results: list[str] = field(default_factory=list)
    arc_authentication_results: list[str] = field(default_factory=list)
    # "verified" (aligned DMARC/DKIM pass in Gmail's own verdict), "weak" (aligned SPF
    # only), or "none" (anything else, incl. no trustworthy Gmail verdict at all).
    sender_auth: str = "none"
    # Mailing-list / bulk signals (used to classify newsletters and lists)
    list_id: str | None = None
    list_unsubscribe: str | None = None
    precedence: str | None = None
    history_id: str | None = None
    # False when fetched with format=metadata (no body); get_message() loads the rest
    is_full: bool = True
    # Bounces: addresses a delivery-status notification says could not be reached
    # (X-Failed-Recipients header, Final-Recipient in a message/delivery-status part).
    failed_recipients: list[str] = field(default_factory=list)
    # Set when the message could not be parsed; the other fields are then minimal.
    parse_error: str | None = None

    def __post_init__(self) -> None:
        if self.date.tzinfo is None:
            raise ValueError("Message.date must be timezone-aware")

    @property
    def sender_authenticated(self) -> bool:
        """True only when ``sender_auth == "verified"``."""
        return self.sender_auth == "verified"

    @property
    def sender_domain(self) -> str:
        return self.from_email.rpartition("@")[2].lower()

    @property
    def has_quoted(self) -> bool:
        return bool(self.quoted_text)


@dataclass(frozen=True)
class Thread:
    id: str
    messages: list[Message]

    @property
    def latest(self) -> Message | None:
        return max(self.messages, key=lambda m: m.date, default=None)

    @property
    def subject(self) -> str:
        return self.messages[0].subject if self.messages else ""


@dataclass(frozen=True)
class Draft:
    id: str
    thread_id: str | None
    to: list[str]
    subject: str
    body: str = ""
    cc: list[str] = field(default_factory=list)
    in_reply_to: str | None = None
    references: list[str] = field(default_factory=list)
    rfc822_message_id: str | None = None  # assigned by Gmail; ours is replaced
    draft_ref: str | None = None  # our X-Draft-Ref header (Gmail preserves it)
