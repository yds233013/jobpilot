"""Where "sounds like the user" comes from: a pluggable style source.

A :class:`VoiceSource` gives the writer a :class:`VoiceBrief` (style notes and a few
samples of the user's own writing) and may rewrite a finished draft (``polish``). The
default combines the ``[recruiting] voice_notes`` of profile.toml with up to three of
the user's own sent emails, only if they opt in (``voice_source = "sent_mail"``; read-only
Gmail search ``in:sent``; those samples then go to the model). Another engineer's
fine-tuned voice model plugs in by registering itself in code::

    register_voice_source("finetuned", factory)   # factory(cfg, rp, mail) -> VoiceSource
    # profile.toml: voice_source = "finetuned"   (a name, never an import path)

Whatever the source returns, the deterministic outreach checks still run on the final
text (facts, links, length, no AI tells), so a style model can't add claims."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger(__name__)
MAX_SAMPLE_CHARS = 700


@dataclass(frozen=True)
class VoiceBrief:
    notes: tuple[str, ...] = ()
    samples: tuple[str, ...] = ()  # the user's own words, verbatim
    source: str = "none"

    def prompt_block(self) -> str:
        parts = []
        if self.notes:
            parts.append(
                "How the user writes (their notes):\n" + "\n".join(f"- {n}" for n in self.notes)
            )
        if self.samples:
            parts.append(
                "Samples of the user's own emails (match their greeting, length, "
                "rhythm and sign-off; never copy facts from them):\n" + "\n---\n".join(self.samples)
            )
        return (
            "\n\n".join(parts)
            or "No samples of the user's writing are available: write "
            "plainly, short sentences, like a person typing a quick note."
        )


class VoiceSource(Protocol):
    name: str

    def brief(self) -> VoiceBrief: ...

    def polish(self, text: str, *, kind: str) -> str:  # kind: email | linkedin | answer
        ...


@dataclass
class ProfileVoice:
    notes: tuple[str, ...] = ()
    name: str = "profile"

    def brief(self) -> VoiceBrief:
        return VoiceBrief(notes=tuple(self.notes), source=self.name)

    def polish(self, text: str, *, kind: str) -> str:
        return text


def _clean_sample(body: str) -> str:
    lines = []
    for ln in (body or "").splitlines():
        if re.match(r"^\s*(>|On .+ wrote:|-- ?$|Sent from my)", ln):
            break
        lines.append(ln.rstrip())
    text = "\n".join(lines).strip()
    return text[:MAX_SAMPLE_CHARS]


@dataclass
class SentMailVoice:
    """Up to ``n`` of the user's own recent sent emails, as style samples."""

    mail: object
    n: int = 3
    name: str = "sent_mail"
    _cache: tuple[str, ...] | None = field(default=None, repr=False)

    def brief(self) -> VoiceBrief:
        if self._cache is None:
            samples = []
            try:
                for m in self.mail.search("in:sent newer_than:180d", max_results=15):
                    body = m.body_text
                    if not body and hasattr(self.mail, "get_message"):
                        body = self.mail.get_message(m.id).body_text
                    s = _clean_sample(body)
                    if 80 <= len(s) and len(s.split()) >= 15:
                        samples.append(s)
                    if len(samples) >= self.n:
                        break
            except Exception as e:  # noqa: BLE001 - style is best effort, never blocks a draft
                log.warning("sent-mail voice samples unavailable: %s", e)
            self._cache = tuple(samples)
        return VoiceBrief(samples=self._cache, source=self.name)

    def polish(self, text: str, *, kind: str) -> str:
        return text


@dataclass
class CombinedVoice:
    parts: list
    name: str = "default"

    def brief(self) -> VoiceBrief:
        notes, samples = [], []
        for p in self.parts:
            b = p.brief()
            notes += list(b.notes)
            samples += list(b.samples)
        return VoiceBrief(tuple(notes), tuple(samples[:3]), self.name)

    def polish(self, text: str, *, kind: str) -> str:
        for p in self.parts:
            text = p.polish(text, kind=kind)
        return text


BUILTIN_SOURCES = ("default", "profile", "sent_mail")
_REGISTRY: dict = {}  # name -> factory(cfg, rp, mail) -> VoiceSource, registered IN CODE


def register_voice_source(name: str, factory) -> None:
    """For a style model (e.g. the fine-tuned voice model): its package calls this at
    import, and profile.toml then names it (``voice_source = "finetuned"``). profile.toml
    is data: it can only pick a registered name, never import a module."""
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,40}", name) or name in BUILTIN_SOURCES:
        raise ValueError(f"bad voice source name {name!r}")
    _REGISTRY[name] = factory


def make_voice(cfg, rp, mail=None) -> VoiceSource:
    """``default``/``profile``: your voice_notes only. ``sent_mail`` (opt-in): also up to
    three of your recent sent emails as samples, which are then part of the prompt sent to
    the model. Any other name must be registered in code; hosted mode allows built-ins
    only."""
    spec = rp.voice_source
    profile = ProfileVoice(tuple(rp.voice_notes))
    if spec in ("default", "profile"):
        return profile
    if spec == "sent_mail":
        return CombinedVoice([profile, SentMailVoice(mail)], name="sent_mail") if mail else profile
    from jobpilot.errors import ConfigError

    if getattr(cfg, "hosted_mode", False):
        raise ConfigError(f"voice_source {spec!r}: hosted mode only allows {BUILTIN_SOURCES}")
    if spec not in _REGISTRY:
        raise ConfigError(
            f"voice_source {spec!r} is not a registered voice source "
            f"(built-in: {', '.join(BUILTIN_SOURCES)})"
        )
    return _REGISTRY[spec](cfg, rp, mail)
