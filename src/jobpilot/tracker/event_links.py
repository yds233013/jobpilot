"""Which tracked application a calendar event belongs to, when its title doesn't say.

A Calendly-style title like "Owen Tsai <> Yash Shah" names no company or role, so the
assistant used to list it as just that. :func:`link_event` links it to ONE tracked
application when the tracker has evidence:

- an attendee's address is at an application's recorded ``company_domain``;
- an attendee's address (or a full name in the title) is a contact the tracker tied to
  an application (``rel_contacts``) or the contact of a verified, assigned email thread
  (``triage_results``).

Exactly one application must be named by the evidence; none or several stays unknown.
Free-mail, ATS/notification and the user's own addresses never count. Read-only: the
tracker is never written."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from jobpilot.tracker.companies import (
    canonical_address,
    classify_sender,
    domain_in,
)

# "Owen Tsai <> Yash Shah", "Owen / Yash", "Yash x Owen", "Call: Owen Tsai and Yash"
_SPLIT = re.compile(r"\s*(?:<>|<->|//|[/|&+:,()\[\]]|\s[x×-]\s|\band\b|\bwith\b)\s*", re.I)


@dataclass(frozen=True)
class EventLink:
    application_id: int
    company: str
    role: str
    person: str | None  # the other party's name, when the tracker knows it
    via: str  # "domain" | "contact" | "thread" | "name"

    def label(self) -> str:
        return f"{self.company} ({self.person})" if self.person else self.company


def _name_key(name: str) -> str:
    return " ".join(re.findall(r"[a-z]+", (name or "").lower()))


def _rows(conn: sqlite3.Connection, sql: str, args=()) -> list[sqlite3.Row]:
    try:
        cur = conn.execute(sql, args)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    except sqlite3.OperationalError:  # a table that doesn't exist yet: no evidence there
        return []


def title_names(summary: str) -> list[str]:
    """Full names (two or more words) in a title like "Owen Tsai <> Yash Shah"."""
    out = []
    for part in _SPLIT.split(summary or ""):
        words = re.findall(r"[A-Za-z][A-Za-z'.-]*", part)
        if 2 <= len(words) <= 4 and all(w[0].isupper() for w in words):
            out.append(" ".join(words))
    return out


def link_event(
    conn: sqlite3.Connection,
    summary: str,
    attendees: Iterable[str],
    *,
    self_addresses: Iterable[str] = (),
    self_names: Iterable[str] = (),
) -> EventLink | None:
    mine = {canonical_address(a) for a in self_addresses}
    me = {_name_key(n) for n in self_names if n}
    apps = {r["id"]: r for r in _rows(conn, "SELECT id, company, role, company_domain, "
                                            "status FROM applications")}  # fmt: skip
    if not apps:
        return None
    title = f" {_name_key(summary)} "
    for a in apps.values():  # the title already names a tracked company: nothing to add
        if (k := _name_key(a["company"])) and f" {k} " in title:
            return None
    found: dict[int, tuple[str | None, str]] = {}  # application id -> (person, via)

    def offer(app_id, person, via):
        if app_id in apps and (app_id not in found or (person and not found[app_id][0])):
            found[app_id] = (person or None, via)

    addrs = [canonical_address(a) for a in attendees if a and "@" in a]
    addrs = [a for a in addrs if a not in mine and classify_sender(a) in ("employer", "unknown")]
    contacts = _rows(conn, "SELECT email, name, application_id FROM rel_contacts "
                           "WHERE application_id IS NOT NULL")  # fmt: skip
    threads = _rows(conn, "SELECT contact_email, contact_name, application_id FROM "
                          "triage_results WHERE application_id IS NOT NULL AND status = "
                          "'verified'")  # fmt: skip
    by_email = {canonical_address(c["email"]): (c["application_id"], c["name"], "contact")
                for c in contacts}  # fmt: skip
    for t in threads:
        if t["contact_email"]:
            by_email.setdefault(canonical_address(t["contact_email"]),
                                (t["application_id"], t["contact_name"], "thread"))  # fmt: skip
    for addr in addrs:
        if addr in by_email:
            app_id, name, via = by_email[addr]
            offer(app_id, name, via)
        domain = addr.rpartition("@")[2]
        for a in apps.values():
            if a["company_domain"] and domain_in(domain, frozenset({a["company_domain"].lower()})):
                offer(a["id"], None, "domain")
    names = {_name_key(n): n for n in title_names(summary)}
    for c in [*contacts, *({"name": t["contact_name"], "application_id": t["application_id"]}
                           for t in threads)]:  # fmt: skip
        key = _name_key(c.get("name") or "")
        if len(key.split()) >= 2 and key in names and key not in me:
            offer(c["application_id"], names[key], "name")
    if len(found) != 1:
        return None
    (app_id, (person, via)), = found.items()
    if person is None:  # a domain match: the title's one name that isn't the user's
        others = [n for k, n in names.items() if k not in me]
        person = others[0] if len(others) == 1 and me else None
    a = apps[app_id]
    return EventLink(app_id, a["company"], a["role"], person, via)
