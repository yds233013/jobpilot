"""What the local database already knows about mail, without asking Gmail.

``message_cache`` holds every message JobPilot fetched (inbox sync/triage, seed thread
reads, searches), so cross-thread activity with a company can usually be answered
locally. Only headers are read here (From/To/Cc, date, labels); bodies are not parsed.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from jobpilot.mail.mime import parse_addresses
from jobpilot.tracker.companies import canonical_address, registrable_domain


@dataclass(frozen=True)
class MailRef:
    id: str
    thread_id: str | None
    date: datetime
    from_email: str
    to: tuple[str, ...]  # To and Cc
    labels: tuple[str, ...] = ()

    def from_domain(self) -> str:
        return registrable_domain(self.from_email.rpartition("@")[2])

    def to_domains(self) -> set[str]:
        return {registrable_domain(a.rpartition("@")[2]) for a in self.to if "@" in a}


def ref_from_message(m) -> MailRef:
    return MailRef(m.id, m.thread_id, m.date, m.from_email.lower(),
                   tuple(a.lower() for a in [*m.to, *m.cc]), tuple(m.labels))  # fmt: skip


def _ref_from_resource(res: dict) -> MailRef | None:
    headers = {}
    for h in (res.get("payload") or {}).get("headers") or []:
        headers.setdefault((h.get("name") or "").lower(), h.get("value") or "")
    try:
        when = datetime.fromtimestamp(int(res["internalDate"]) / 1000, tz=UTC)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    sender = (parse_addresses(headers.get("from", "")) or [("", "")])[0][1]
    to = [a for key in ("to", "cc") for _, a in parse_addresses(headers.get(key, ""))]
    return MailRef(str(res.get("id")), res.get("threadId"), when, sender.lower(),
                   tuple(to), tuple(res.get("labelIds") or []))  # fmt: skip


class LocalMailIndex:
    """Cached messages by thread and by (organizational) domain, built once per run."""

    def __init__(self, refs=()) -> None:
        self.by_id: dict[str, MailRef] = {}
        self.by_thread: dict[str, list[MailRef]] = defaultdict(list)
        self.by_domain: dict[str, list[MailRef]] = defaultdict(list)  # from OR to
        self.cached_domains: set[str] = set()  # domains the DATABASE cache already knows
        for r in refs:
            self.add(r)

    @classmethod
    def from_db(cls, conn) -> LocalMailIndex:
        idx = cls()
        try:
            rows = conn.execute("SELECT data FROM message_cache").fetchall()
        except Exception:  # noqa: BLE001 - no cache table: nothing known locally
            return idx
        for (data,) in rows:
            try:
                ref = _ref_from_resource(json.loads(data))
            except (ValueError, TypeError):
                continue
            if ref is not None:
                idx.add(ref)
        idx.cached_domains = set(idx.by_domain)
        return idx

    def add(self, ref: MailRef) -> None:
        if ref.id in self.by_id:
            return
        self.by_id[ref.id] = ref
        if ref.thread_id:
            self.by_thread[ref.thread_id].append(ref)
        for d in {ref.from_domain(), *ref.to_domains()} - {""}:
            self.by_domain[d].append(ref)

    def knows_domain(self, domain: str) -> bool:
        """True if the local cache had mail to/from ``domain`` before this run (threads
        read during the run do not count: they say nothing about OTHER threads)."""
        return domain in self.cached_domains

    def for_domains(self, domains) -> list[MailRef]:
        return [r for d in domains for r in self.by_domain.get(d, [])]

    def for_threads(self, thread_ids) -> list[MailRef]:
        return [r for t in thread_ids for r in self.by_thread.get(t, [])]


def is_mine(ref: MailRef, mine: set[str]) -> bool:
    return canonical_address(ref.from_email) in mine if ref.from_email else False
