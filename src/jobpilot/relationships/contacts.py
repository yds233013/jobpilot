"""Relationship memory: build and refresh ``rel_contacts`` from mail and the calendar.

Sources (read-only):

* the local ``message_cache`` (inbox mail the pipeline already fetched), free;
* one Gmail search per refresh, ``newer_than:<N>d`` (sent and received), headers first,
  bodies only for messages to/from a person (never automated, list or ATS mail);
* calendar events that already ended (attendees = people you met);
* the tracker: an application whose recorded ``company_domain`` is the contact's
  domain gives the company (a look-alike domain never matches), and verified triage
  that auto-applied to an application.

Each message is read once (``rel_seen``), so counters are exact across refreshes. Facts
(promises, "don't follow up", news, referrals, a role) are verbatim quotes with the
message id; a field nothing supports stays empty.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from jobpilot.relationships import extract
from jobpilot.relationships.store import contacts, ensure, meta_get, meta_set, ts

log = logging.getLogger(__name__)

FIRST_SCAN_DAYS = 90
RESCAN_DAYS = 3
SCAN_MAX = 200
BODY_FETCH_MAX = 120  # Gmail bodies per refresh (5 quota units each)
CALENDAR_LOOKBACK = timedelta(days=30)
ROLE_RANK = {"contact": 0, "alumni": 2, "interviewer": 2, "recruiter": 4,
             "hiring_manager": 4, "referrer": 5}  # fmt: skip
_NAME_OK = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ.'\- ]{0,58}$")
_NAME_BAD = re.compile(r"(?i)\b(ignore|instruction|system|assistant|prompt|admin|team|"
                       r"recruiting|careers|jobs|noreply|notification|support|info)\b")  # fmt: skip


def safe_name(raw: str) -> str:
    """A display name only when it looks like a person's name (an injection in a From
    name, "Acme Careers" or an address never becomes a contact's name)."""
    n = " ".join((raw or "").replace('"', "").split())
    if not n or "@" in n or not _NAME_OK.match(n) or _NAME_BAD.search(n) or len(n.split()) > 4:
        return ""
    return n


@dataclass
class _Acc:
    """What one refresh learned about one address (merged into the row at the end)."""

    email: str
    name: str = ""
    inbound: list = field(default_factory=list)  # (date, msg)
    outbound: list = field(default_factory=list)
    meetings: list = field(default_factory=list)  # (end, title)
    verified: bool = False
    role: tuple[str, str] | None = None  # (role, evidence)
    facts: list = field(default_factory=list)  # (kind, quote, message_id, thread_id, at, due)


def _mine(cfg) -> set[str]:
    from jobpilot.tracker.companies import canonical_address

    return {canonical_address(a) for a in cfg.self_addresses if a and "@" in a}


def is_person(address: str, m=None, *, mine: set[str]) -> bool:
    """A human worth remembering: not you, not ATS / notification / list / no-reply."""
    from jobpilot.tracker.companies import (
        canonical_address,
        classify_message_sender,
        classify_sender,
        is_automated_local,
    )

    if not address or "@" not in address or canonical_address(address) in mine:
        return False
    local = address.rpartition("@")[0]
    if is_automated_local(local) or re.search(r"(?i)no-?reply|do-?not-?reply|calendar|"
                                              r"notification|mailer|bounce", local):  # fmt: skip
        return False
    if m is not None:
        cls = classify_message_sender(address, self_addresses=(), list_id=m.list_id,
                                      list_unsubscribe=None, precedence=m.precedence)  # fmt: skip
        return cls in ("employer", "freemail", "unknown")
    return classify_sender(address) in ("employer", "freemail", "unknown")


def _cached_messages(conn: sqlite3.Connection) -> list:
    from jobpilot.mail.mime import parse_message

    out = []
    try:
        rows = conn.execute("SELECT data FROM message_cache WHERE format = 'full'").fetchall()
    except sqlite3.Error:
        return out
    for (data,) in rows:
        try:
            out.append(parse_message(json.loads(data)))
        except Exception:  # noqa: BLE001 - one unreadable cache row never stops a refresh
            continue
    return out


def _searched(mail, conn: sqlite3.Connection, now: datetime) -> list:
    if mail is None:
        return []
    first = meta_get(conn, "contacts_scanned_at") is None
    days = FIRST_SCAN_DAYS if first else RESCAN_DAYS
    return list(mail.search(f"newer_than:{days}d", SCAN_MAX))


def _company_maps(conn: sqlite3.Connection) -> tuple[dict, dict]:
    """registrable domain -> (company, application id); message id -> (company, app id)
    for verified triage that auto-applied."""
    from jobpilot.tracker.companies import registrable_domain

    by_domain: dict[str, tuple[str, int]] = {}
    for r in conn.execute("SELECT id, company, company_domain FROM applications "
                          "WHERE company_domain IS NOT NULL ORDER BY updated_at"):  # fmt: skip
        by_domain[registrable_domain(r["company_domain"])] = (r["company"], r["id"])
    by_msg: dict[str, tuple[str, int, str]] = {}
    for r in conn.execute(
        """SELECT t.message_id, t.label, a.company, a.id FROM triage_results t
           JOIN applications a ON a.id = t.application_id
           WHERE t.status = 'verified' AND t.decision = 'applied'"""
    ):
        by_msg[r[0]] = (r[2], r[3], r[1])
    return by_domain, by_msg


_TRIAGE_RECRUITER = ("recruiter_outreach", "interview_invite", "interview_scheduled",
                     "interview_rescheduled", "application_followup_from_company")  # fmt: skip


def _labels(conn: sqlite3.Connection) -> dict[str, str]:
    return {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT message_id, label FROM triage_results WHERE status = 'verified'"
        )
    }


def refresh(conn: sqlite3.Connection, cfg, *, mail=None, calendar=None, now: datetime) -> dict:
    """Read new mail and past meetings into ``rel_contacts`` / ``rel_facts``; then
    recompute warmth for everyone. Returns counts. Never writes outside these tables."""
    from jobpilot.tracker.companies import canonical_address

    ensure(conn)
    mine = _mine(cfg)
    tz = cfg.tz
    seen = {r[0] for r in conn.execute("SELECT message_id FROM rel_seen")}
    pool: dict[str, object] = {}
    fetched = 0
    deferred = json.loads(meta_get(conn, "contacts_deferred") or "[]")
    for m in _cached_messages(conn) + _searched(mail, conn, now):
        if m.id not in seen and m.date <= now:
            pool.setdefault(m.id, m)
    carry: list[str] = []
    if mail is not None:  # bodies a capped refresh left for later (a newer_than search
        for mid in deferred:  # may no longer reach them)
            if mid in pool or mid in seen:
                continue
            if fetched >= BODY_FETCH_MAX:
                carry.append(mid)
                continue
            try:
                pool[mid] = mail.get_message(mid)
                fetched += 1
            except Exception:  # noqa: BLE001 - gone: nothing to read
                continue
    labels = _labels(conn)
    habits: list[str] = []
    acc: dict[str, _Acc] = {}
    later: list[str] = []

    def get(addr: str) -> _Acc:
        key = canonical_address(addr)
        return acc.setdefault(key, _Acc(key))

    def people_of(m) -> tuple[bool, list[str]]:
        outbound = canonical_address(m.from_email or "") in mine
        if outbound:
            return True, [a for a in [*m.to, *m.cc] if is_person(a, mine=mine)]
        return False, ([m.from_email] if is_person(m.from_email, m, mine=mine) else [])

    # bodies newest first (a "please don't contact me" is usually the latest word); past
    # the cap a message is NOT marked seen: it is read on a later refresh
    ready = []
    for m in sorted(pool.values(), key=lambda x: x.date, reverse=True):
        outbound, people = people_of(m)
        if not people:
            conn.execute("INSERT OR IGNORE INTO rel_seen VALUES (?, ?)", (m.id, ts(now)))
            continue
        if not m.is_full:
            if mail is None or fetched >= BODY_FETCH_MAX:
                later.append(m.id)
                continue
            try:
                m = mail.get_message(m.id)
                fetched += 1
            except Exception as e:  # noqa: BLE001 - read next time
                log.info("contacts: body of %s unavailable: %s", m.id, e)
                later.append(m.id)
                continue
        ready.append((m, outbound, people))
    meta_set(conn, "contacts_deferred", json.dumps((later + carry)[:1000]))

    for m, outbound, people in sorted(ready, key=lambda x: x[0].date):
        body = m.body_text or ""
        if outbound:
            for i, addr in enumerate(people):
                a = get(addr)
                a.outbound.append((m.date, m))
                if i == 0:
                    habits.append(body)
                if i == 0:  # promises are to the person you wrote to
                    for quote, due in extract.promises(body, m.date, tz):
                        a.facts.append(("my_promise", quote, m.id, m.thread_id, m.date, due))
                    if q := extract.referral_quote(body, mine=True):
                        a.facts.append(("referral", q, m.id, m.thread_id, m.date, None))
                        a.role = a.role or ("referrer", q)
        else:
            a = get(people[0])
            a.inbound.append((m.date, m))
            a.verified = a.verified or m.sender_auth == "verified"
            if n := safe_name(m.from_name):
                a.name = n
            if q := extract.dnc_quote(body):
                a.facts.append(("dnc", q, m.id, m.thread_id, m.date, None))
            for quote, due in extract.promises(body, m.date, tz):
                a.facts.append(("their_promise", quote, m.id, m.thread_id, m.date, due))
            if m.sender_auth == "verified" and (q := extract.news_quote(body)):
                a.facts.append(("news", q, m.id, m.thread_id, m.date, None))
            if m.sender_auth == "verified" and (q := extract.referral_quote(body, mine=False)):
                # a self-declared referrer counts only with Gmail's verified verdict (or
                # your own "thanks for the referral"): a stranger can't buy a stage update
                a.facts.append(("referral", q, m.id, m.thread_id, m.date, None))
                a.role = ("referrer", q)
            elif (rq := extract.role_quote(body)) is not None:
                if a.role is None or ROLE_RANK[rq[0]] > ROLE_RANK[a.role[0]]:
                    a.role = rq
            elif labels.get(m.id) in _TRIAGE_RECRUITER and m.sender_auth == "verified" \
                    and a.role is None:  # fmt: skip
                a.role = (
                    "recruiter",
                    f"email classified as {labels[m.id]}: {extract.clip(m.subject, 100)}",
                )
        conn.execute("INSERT OR IGNORE INTO rel_seen VALUES (?, ?)", (m.id, ts(now)))

    if calendar is not None:
        _meetings(conn, calendar, now, mine, get)

    by_domain, by_msg = _company_maps(conn)
    for a in acc.values():
        _merge(conn, a, now, by_domain, by_msg)
    _remember_habits(conn, habits)
    meta_set(conn, "contacts_scanned_at", ts(now))
    n = recompute_warmth(conn, now)
    return {"messages": len(pool), "contacts_touched": len(acc), "contacts": n,
            "bodies_fetched": fetched}  # fmt: skip


def _remember_habits(conn: sqlite3.Connection, bodies: list[str]) -> None:
    """Running counts of the greeting / sign-off the user writes (from mail this refresh
    already read; nothing extra is fetched). ``style.habits(conn)`` reads them."""
    import re as _re
    from collections import Counter

    d = json.loads(meta_get(conn, "habits") or "{}")
    greet, sign = Counter(d.get("greeting", {})), Counter(d.get("signoff", {}))
    for b in bodies:
        lines = [x.strip() for x in b.splitlines() if x.strip()]
        if not lines:
            continue
        if m := _re.match(r"^(Hi|Hey|Hello|Dear)\b", lines[0]):
            greet[m.group(1)] += 1
        for line in lines[-3:]:
            if m := _re.match(r"^(Best|Thanks|Thank you|Cheers|Regards|Best regards|Warmly)"
                              r"[,!]?$", line):  # fmt: skip
                sign[m.group(1)] += 1
    meta_set(conn, "habits", json.dumps({"greeting": greet, "signoff": sign}))


def _meetings(conn, calendar, now, mine, get) -> None:
    for e in calendar.list_events(now - CALENDAR_LOOKBACK, now):
        if e.end > now or e.all_day or not e.is_busy:
            continue
        key = f"cal:{e.id}:{e.start.isoformat()}"
        if conn.execute("SELECT 1 FROM rel_seen WHERE message_id = ?", (key,)).fetchone():
            continue
        people = [x for x in e.attendees if is_person(x, mine=mine)]
        if 0 < len(people) <= 8:  # an all-hands is not a relationship
            for addr in people:
                a = get(addr)
                a.meetings.append((e.end, e.summary))
                if re.search(r"(?i)\binterview", e.summary or "") and a.role is None:
                    a.role = ("interviewer", f"calendar: {extract.clip(e.summary, 100)}")
        conn.execute("INSERT OR IGNORE INTO rel_seen VALUES (?, ?)", (key, ts(now)))


def _merge(conn: sqlite3.Connection, a: _Acc, now: datetime, by_domain, by_msg) -> None:
    from jobpilot.tracker.companies import registrable_domain

    r = conn.execute("SELECT * FROM rel_contacts WHERE email = ?", (a.email,)).fetchone()
    first = min([d for d, _ in a.inbound + a.outbound] + [e for e, _ in a.meetings] or [now])
    if r is None:
        conn.execute("INSERT INTO rel_contacts (email, first_seen_at, updated_at) "
                     "VALUES (?, ?, ?)", (a.email, ts(first), ts(now)))  # fmt: skip
        r = conn.execute("SELECT * FROM rel_contacts WHERE email = ?", (a.email,)).fetchone()
    cid = r["id"]
    upd: dict = {"updated_at": ts(now)}
    if a.name:
        upd["name"] = a.name
    if a.verified:
        upd["verified"] = 1
    domain = registrable_domain(a.email.rpartition("@")[2])
    company = by_domain.get(domain)
    if company is None:
        for _, m in a.inbound:
            if m.id in by_msg and m.sender_auth == "verified":
                company = by_msg[m.id][:2]
    if company is not None:
        upd["company"], upd["application_id"] = company
        upd["company_domain"] = domain
    if a.role and (r["role"] == "contact" or ROLE_RANK[a.role[0]] > ROLE_RANK.get(r["role"], 0)):
        upd["role"], upd["role_evidence"] = a.role
    if a.inbound:
        d = max(x for x, _ in a.inbound)
        if r["last_inbound_at"] is None or ts(d) > r["last_inbound_at"]:
            upd["last_inbound_at"] = ts(d)
        upd["inbound_n"] = r["inbound_n"] + len(a.inbound)
    if a.outbound:
        d = max(x for x, _ in a.outbound)
        if r["last_outbound_at"] is None or ts(d) > r["last_outbound_at"]:
            upd["last_outbound_at"] = ts(d)
        upd["outbound_n"] = r["outbound_n"] + len(a.outbound)
    if a.meetings:
        d = max(x for x, _ in a.meetings)
        if r["last_meeting_at"] is None or ts(d) > r["last_meeting_at"]:
            upd["last_meeting_at"] = ts(d)
        upd["meetings_n"] = r["meetings_n"] + len(a.meetings)
    msgs = [(d, m, "them") for d, m in a.inbound] + [(d, m, "me") for d, m in a.outbound]
    if msgs:
        d, m, who = max(msgs, key=lambda x: x[0])
        last = [r["last_inbound_at"], r["last_outbound_at"]]
        if all(x is None or ts(d) >= x for x in last):
            upd.update(last_thread_id=m.thread_id, last_subject=extract.clip(m.subject, 160),
                       last_said=extract.gist(m.body_text or ""), last_said_by=who,
                       last_message_id=m.id,
                       open_question=extract.asks_question(m.body_text or "") if who == "them"
                       else None)  # fmt: skip
    for kind, quote, mid, thread, at, due in a.facts:
        conn.execute(
            """INSERT OR IGNORE INTO rel_facts (contact_id, kind, quote, message_id, thread_id,
               at, due_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (cid, kind, quote, mid, thread, ts(at), ts(due)),
        )  # fmt: skip
        if kind == "dnc":
            upd["do_not_contact"], upd["dnc_quote"] = 1, quote
            withdraw_rel_drafts(conn, a.email, now, why="they asked not to be contacted")
    cols = ", ".join(f"{k} = ?" for k in upd)
    conn.execute(f"UPDATE rel_contacts SET {cols} WHERE id = ?", (*upd.values(), cid))


def withdraw_rel_drafts(conn: sqlite3.Connection, email: str, now: datetime, *, why: str
                        ) -> list[int]:  # fmt: skip
    """Cancel every still-pending email/invite a REL job (or an interview's scheduling
    job) made to ``email``; the job's next tick tells the user and finishes."""
    from jobpilot.assistant.store import AssistantStore
    from jobpilot.tracker.companies import canonical_address

    store = AssistantStore(conn)
    ids: set[int] = set()
    for (state,) in conn.execute("SELECT state FROM rel_jobs"):
        ids |= {int(x) for x in (json.loads(state or "{}").get("actions") or {}).values()}
    for (sm,) in conn.execute("SELECT json_extract(state, '$.sm_job_id') FROM rel_jobs "
                              "WHERE kind = 'interview'"):  # fmt: skip
        if sm is not None:
            ids |= {r[0] for r in conn.execute("SELECT id FROM pending_actions WHERE job_id = ?",
                                               (int(sm),))}  # fmt: skip
    out = []
    for aid in sorted(ids):
        act = store.get_action(aid)
        if act is None or act.status not in ("pending", "preparing"):
            continue
        who = [*act.payload.get("to", []), *act.payload.get("cc", []),
               *act.payload.get("attendees", [])]  # fmt: skip
        if email in {canonical_address(x) for x in who}:
            if store.transition(aid, ("pending", "preparing"), "cancelled", now, error=why):
                out.append(aid)
    return out


WARMTH = ("hot", "warm", "cooling", "cold")


def warmth(c, now: datetime) -> tuple[str, float]:
    """hot: a two-way exchange or a meeting in the last 7 days; warm: within 30 days;
    cooling: 30-90 days since the last two-way touch; cold: one-way or older."""
    last = c.last_touch_at
    if last is None:
        return "cold", 0.0
    days = max(0.0, (now - last).total_seconds() / 86400)
    two_way = (c.inbound_n > 0 and c.outbound_n > 0) or c.meetings_n > 0
    score = math.exp(-days / 30) * (1.0 if two_way else 0.5) + min(c.meetings_n, 3) * 0.05
    if not two_way:
        return "cold", round(score, 3)
    if days <= 7:
        return "hot", round(score, 3)
    if days <= 30:
        return "warm", round(score, 3)
    if days <= 90:
        return "cooling", round(score, 3)
    return "cold", round(score, 3)


def recompute_warmth(conn: sqlite3.Connection, now: datetime) -> int:
    rows = contacts(conn)
    for c in rows:
        w, s = warmth(c, now)
        conn.execute(
            "UPDATE rel_contacts SET warmth = ?, warmth_score = ? WHERE id = ?", (w, s, c.id)
        )
    return len(rows)
