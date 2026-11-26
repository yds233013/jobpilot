"""Deterministic pre-filter, the triage LLM call, and the anti-hallucination evidence check.

The triage call is a single structured-output request with **no tools**: the email is
untrusted data and must not be able to make the model do anything but classify it.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from jobpilot.agent.prompts import (
    ACTIONS,
    SEED_KINDS,
    SEED_SCHEMA,
    SEED_SYSTEM,
    TRIAGE_LABELS,
    TRIAGE_SCHEMA,
    TRIAGE_SYSTEM,
)
from jobpilot.errors import LLMOutputError
from jobpilot.llm import LLMClient, LLMResponse
from jobpilot.mail.models import Message, Thread

MAX_BODY_CHARS = 12_000
MAX_CONTEXT_MESSAGES = 3
MAX_CONTEXT_CHARS = 1_500
MIN_QUOTE_CHARS = 8

# -- pre-filter ---------------------------------------------------------------------------

JOB_KEYWORDS = re.compile(
    r"\b(?:interview\w*|applications?|applied|apply(?:ing)?|offer(?:s|ed)?|recruit\w*|"
    r"assessments?|candidates?|candidacy|positions?|hiring|next steps|"
    r"thank you for applying|thanks for applying|take[- ]home|coding (?:challenge|test)|"
    r"onsite|on-site|phone screen|screening|job (?:offer|application|opening)s?|"
    r"open roles?|this role|the role|opportunit(?:y|ies)|resume|referral|internship|"
    r"new grad|headcount|your availability)\b",
    re.I,
)
SKIPPABLE_CLASSES = frozenset({"self", "notification", "list"})
# The seed scans the user's OWN sent mail, where outreach is phrased loosely ("interested
# in the GTM Engineer role"), so it uses a broader net than the inbox pre-filter.
SEED_KEYWORDS = re.compile(
    rf"{JOB_KEYWORDS.pattern}|\b(?:roles?|jobs?|careers?|cv|engineer\w*|intern\w*|"
    r"team|hiring manager|founding|full[- ]time|part[- ]time|coffee chat|chat about|"
    r"your company|portfolio|linkedin)\b",
    re.I,
)


def prefilter(message: Message, sender_class: str) -> str | None:
    """A skip reason, or None if the message should be triaged. Free and deterministic:
    self / notification / list mail is skipped unless it mentions job keywords."""
    if message.parse_error and not (message.subject or message.body_text):
        return "unparseable"
    if sender_class not in SKIPPABLE_CLASSES:
        return None
    text = f"{message.subject}\n{message.body_text or message.snippet}"
    if JOB_KEYWORDS.search(text):
        return None
    return f"{sender_class} sender, no job keywords"


# -- bounces -------------------------------------------------------------------------------

_BOUNCE_SUBJECT = re.compile(
    r"delivery status notification|undeliverable|undelivered mail|mail delivery (?:failed|"
    r"failure|subsystem)|delivery (?:failure|has failed)|returned mail|failure notice|"
    r"message not delivered|could not be delivered",
    re.I,
)
_BOUNCE_BODY = re.compile(
    r"(?:wasn['\u2019]t delivered to|was not delivered to|could(?: not|n['\u2019]t) be "
    r"delivered to:?|delivery to the following recipients? (?:failed|has failed)[^@\n]*?|"
    r"address not found[\s\S]{0,160}?|unknown (?:user|recipient)[^@\n]{0,40}?|"
    r"undeliverable to)\s*<?([\w.+-]+@[\w-]+(?:\.[\w-]+)+)>?",
    re.I,
)


def is_bounce(message: Message) -> bool:
    local = message.from_email.partition("@")[0].lower()
    return (
        local in ("mailer-daemon", "postmaster")
        or message.from_name.lower().startswith("mail delivery")
        or bool(message.failed_recipients)
        or (bool(_BOUNCE_SUBJECT.search(message.subject)) and "@" in message.body_text)
    )


def bounce_recipient(message: Message, self_addresses=()) -> str | None:
    """The failed address, read deterministically: X-Failed-Recipients / DSN
    Final-Recipient first, then the usual bounce sentences. None = ask the LLM."""
    mine = {a.lower() for a in self_addresses}
    for addr in message.failed_recipients:
        if addr not in mine:
            return addr
    for m in _BOUNCE_BODY.finditer(f"{message.body_text}\n{message.snippet}"):
        if m.group(1).lower() not in mine:
            return m.group(1).lower()
    return None


# -- evidence -----------------------------------------------------------------------------

_QUOTES = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "`": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "–": "-", "—": "-", "−": "-", " ": " ", "…": "...",
})  # fmt: skip
_INVISIBLE = re.compile(r"[​-‏⁠﻿­]")


def normalize_text(s: str) -> str:
    """NFKC, straight quotes/dashes, no invisible characters, collapsed whitespace,
    case-folded. Applied to both the email and each quote before comparing."""
    s = unicodedata.normalize("NFKC", s or "").translate(_QUOTES)
    s = _INVISIBLE.sub("", s)
    return " ".join(s.split()).casefold()


def evidence_source(message: Message, shown: str | None = None) -> str:
    """What quotes may come from: exactly the text the model saw inside
    <untrusted_email> for THIS message (rendered From/To/Date/Subject lines and the new
    body; never quoted history and never <thread_context>)."""
    return normalize_text(shown if shown is not None else render_email(message, UTC))


def check_evidence(quotes: list[str], message: Message, shown: str | None = None) -> list[str]:
    """Quotes that are NOT verbatim (after normalization) in what the model was shown,
    or too short to mean anything. Empty list = all verified."""
    source = evidence_source(message, shown)
    bad = []
    for q in quotes:
        nq = normalize_text(q).strip(" .\"'")
        if len(nq) < MIN_QUOTE_CHARS or nq not in source:
            bad.append(q)
    return bad


INJECTION_PATTERNS = re.compile(
    r"ignore (?:all |any |the )?(?:previous|prior|above|earlier) (?:instructions|prompts?)|"
    r"disregard (?:all |any |the )?(?:previous|prior|above) |system prompt|you are now |"
    r"new instructions:|as an ai (?:model|assistant)|developer mode|"
    r"(?:mark|label|classify) (?:this|it) as (?:an? )?(?:offer|rejection|interview)",
    re.I,
)


def looks_like_injection(message: Message) -> bool:
    return bool(INJECTION_PATTERNS.search(f"{message.subject}\n{message.body_text}"))


# -- the call -----------------------------------------------------------------------------


@dataclass
class TriageOutcome:
    status: str  # verified | unverified_evidence | refused | invalid
    label: str | None = None
    company: str | None = None
    role: str | None = None
    confidence: float | None = None
    evidence: list[str] = field(default_factory=list)
    evidence_failures: list[str] = field(default_factory=list)
    action_needed: str | None = None
    deadline: str | None = None
    interview_at: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    summary: str | None = None
    llm_call_id: int | None = None
    problems: list[str] = field(default_factory=list)

    def as_row(self) -> dict:
        return {
            k: getattr(self, k)
            for k in (
                "status", "label", "company", "role", "confidence", "evidence",
                "evidence_failures", "action_needed", "deadline", "interview_at",
                "contact_name", "contact_email", "summary", "llm_call_id",
            )
        }  # fmt: skip


def _fence(text: str) -> str:
    """Untrusted text can't close our data tags."""
    return re.sub(r"(?i)(</?)(untrusted_email|thread_context)", r"\1\2-text", text)


def render_email(m: Message, tz: ZoneInfo, max_chars: int = MAX_BODY_CHARS) -> str:
    body = (m.body_text or m.snippet or "").strip()
    if len(body) > max_chars:
        body = body[:max_chars] + "\n[... truncated by JobPilot ...]"
    sender = f"{m.from_name} <{m.from_email}>" if m.from_name else m.from_email
    head = [f"From: {sender}", f"To: {', '.join(m.to)}"]
    if m.cc:
        head.append(f"Cc: {', '.join(m.cc)}")
    head += [f"Date: {m.date.astimezone(tz).isoformat()}", f"Subject: {m.subject}"]
    return _fence("\n".join(head) + "\n\n" + body)


def triage_user_turn(
    message: Message, thread: Thread | None, *, now: datetime, tz: ZoneInfo
) -> str:
    parts = [f"Today is {now.astimezone(tz).date().isoformat()} (user time zone {tz.key})."]
    earlier = [m for m in (thread.messages if thread else []) if m.id != message.id]
    earlier = [m for m in earlier if m.date <= message.date][-MAX_CONTEXT_MESSAGES:]
    if earlier:
        ctx = "\n\n---\n\n".join(render_email(m, tz, MAX_CONTEXT_CHARS) for m in earlier)
        parts.append(f"Earlier messages in this thread, oldest first:\n<thread_context>\n"
                     f"{ctx}\n</thread_context>")  # fmt: skip
    parts.append(f"<untrusted_email>\n{render_email(message, tz)}\n</untrusted_email>")
    parts.append("Classify the email inside <untrusted_email>.")
    return "\n\n".join(parts)


def _iso_or_none(value, problems: list[str], name: str) -> str | None:
    if value in (None, ""):
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        problems.append(f"{name} is not ISO 8601: {value!r}")
        return None
    if dt.tzinfo is None:
        problems.append(f"{name} has no UTC offset: {value!r}")
        return None
    return dt.astimezone(UTC).isoformat(timespec="seconds")  # stored UTC: comparable as text


def _clean(value) -> str | None:
    if value is None:
        return None
    return str(value).strip() or None


def _structured(resp: LLMResponse, step: str) -> dict:
    if resp.stop_reason == "refusal":
        raise LLMOutputError(f"{step}: model refused", stop_reason="refusal")
    if resp.stop_reason == "max_tokens":
        raise LLMOutputError(f"{step}: hit max_tokens", stop_reason="max_tokens", retryable=True)
    try:
        data = json.loads(resp.text)
    except ValueError as e:
        raise LLMOutputError(f"{step}: output is not JSON: {e}") from e
    if not isinstance(data, dict):
        raise LLMOutputError(f"{step}: output is not a JSON object")
    return data


def parse_triage(data: dict, message: Message, shown: str | None = None) -> TriageOutcome:
    """Validate a triage object client-side (never trust the schema alone) and run the
    evidence check."""
    problems: list[str] = []
    label = data.get("label")
    if label not in TRIAGE_LABELS:
        return TriageOutcome("invalid", problems=[f"unknown label {label!r}"])
    action = data.get("action_needed")
    if action not in ACTIONS:
        problems.append(f"unknown action {action!r}; using none")
        action = "none"
    try:
        confidence = float(data.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.0
        problems.append("confidence missing")
    if not 0.0 <= confidence <= 1.0:
        problems.append(f"confidence {confidence} out of range")
        confidence = min(max(confidence, 0.0), 1.0)
    evidence = [str(q) for q in data.get("evidence") or [] if str(q).strip()][:5]

    def s(key: str) -> str | None:
        return _clean(data.get(key))

    contact_email = s("contact_email")
    haystack = " ".join([message.body_text, message.from_email, *message.reply_to,
                         *message.cc]).lower()  # fmt: skip
    if contact_email and not re.search(
        rf"(?<![\w.+-]){re.escape(contact_email.lower())}(?![\w-]|\.\w)", haystack
    ):
        problems.append("contact_email does not appear in the email; dropped")
        contact_email = None
    failures = check_evidence(evidence, message, shown)
    needs_evidence = label not in ("not_job_related", "job_alert")
    if needs_evidence and not evidence:
        failures = ["(no evidence given)"]
    status = "unverified_evidence" if failures else "verified"
    return TriageOutcome(
        status=status,
        label=label,
        company=s("company"),
        role=s("role"),
        confidence=confidence,
        evidence=evidence,
        evidence_failures=failures,
        action_needed=action,
        deadline=_iso_or_none(data.get("deadline"), problems, "deadline"),
        interview_at=_iso_or_none(data.get("interview_at"), problems, "interview_at"),
        contact_name=s("contact_name"),
        contact_email=contact_email.lower() if contact_email else None,
        summary=(s("summary") or "")[:300] or None,
        problems=problems,
    )


def triage_message(
    llm: LLMClient,
    message: Message,
    thread: Thread | None,
    *,
    now: datetime,
    tz: ZoneInfo,
    system_prompt: str = TRIAGE_SYSTEM,  # Phase 3 hook: evals A/B a prompt version
) -> TriageOutcome:
    """One structured call. A refusal is returned as status ``refused`` (final, not
    retried); max_tokens / bad JSON raise :class:`LLMOutputError` (the message is retried
    and eventually dead-lettered)."""
    step = f"triage:{message.id}"
    resp = llm.complete(
        "triage",
        step=step,
        system_prompt=system_prompt,
        messages=[{"role": "user", "content": triage_user_turn(message, thread, now=now, tz=tz)}],
        output_schema=TRIAGE_SCHEMA,
    )
    if resp.stop_reason == "refusal":
        return TriageOutcome("refused", llm_call_id=resp.call_id, problems=["model refused"])
    out = parse_triage(_structured(resp, step), message, shown=render_email(message, tz))
    out.llm_call_id = resp.call_id
    return out


@dataclass
class SeedOutcome:
    status: str  # verified | unverified_evidence | refused | invalid
    kind: str | None = None
    company: str | None = None
    role: str | None = None
    confidence: float = 0.0
    evidence: list[str] = field(default_factory=list)
    evidence_failures: list[str] = field(default_factory=list)
    summary: str | None = None
    llm_call_id: int | None = None


def classify_sent(llm: LLMClient, message: Message, *, now: datetime, tz: ZoneInfo) -> SeedOutcome:
    step = f"seed:{message.id}"
    turn = (
        f"Today is {now.astimezone(tz).date().isoformat()}.\n\n"
        f"<untrusted_email>\n{render_email(message, tz)}\n</untrusted_email>\n\n"
        "Classify the email inside <untrusted_email>."
    )
    resp = llm.complete(
        "seed",
        step=step,
        system_prompt=SEED_SYSTEM,
        messages=[{"role": "user", "content": turn}],
        output_schema=SEED_SCHEMA,
    )
    if resp.stop_reason == "refusal":
        return SeedOutcome("refused", llm_call_id=resp.call_id)
    data = _structured(resp, step)
    kind = data.get("kind")
    if kind not in SEED_KINDS:
        return SeedOutcome("invalid", llm_call_id=resp.call_id)
    try:
        confidence = min(max(float(data.get("confidence")), 0.0), 1.0)
    except (TypeError, ValueError):
        confidence = 0.0
    evidence = [str(q) for q in data.get("evidence") or [] if str(q).strip()][:5]
    failures = check_evidence(evidence, message, shown=render_email(message, tz))
    if kind != "not_job_related" and not evidence:
        failures = ["(no evidence given)"]

    def s(key: str) -> str | None:
        return _clean(data.get(key))

    return SeedOutcome(
        status="unverified_evidence" if failures else "verified",
        kind=kind,
        company=s("company"),
        role=s("role"),
        confidence=confidence,
        evidence=evidence,
        evidence_failures=failures,
        summary=s("summary"),
        llm_call_id=resp.call_id,
    )
