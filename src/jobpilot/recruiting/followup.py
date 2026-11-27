"""One follow-up per outreach email, never more, never sent for you.

For every approved outreach email (a ``recruit_drafts`` row the user approved, which
became a Gmail draft), the recruit job looks in the user's sent mail for the message they
sent from it (``in:sent to:<address>``, same subject, dated after the draft was made: the
same evidence ``executor._sent_copy`` uses). Seven days after it went out, if nobody
replied, it prepares ONE short follow-up in the same thread and offers it with
Approve / Skip (an ordinary one-item outreach batch, ``origin = 'followup'``: the same
owner-only, nonce-bound, expiring buttons; Approve makes a Gmail draft in that thread).

There is never a second follow-up (one ``recruit_followups`` row per original email; a
follow-up is never itself followed up), and none at all when:

- they replied (in the thread, or a new email from that address after it was sent),
- the user already wrote again in that thread themselves,
- they asked not to be contacted (``rel_contacts.do_not_contact``) or a reply says so,
- a chase job is already waiting on them (that job owns the one nudge),
- they already got a follow-up offer about another role (one per person),
- the sent email can't be found (the subject was changed, it was never sent: 30 days),
- it went out more than :data:`OFFER_WINDOW` ago (too late to nudge).

An offered follow-up whose person replies (or asks not to be contacted) before the tap
is withdrawn (its buttons stop working). Quiet hours, the hourly cap and one follow-up
offer per company per day hold (:mod:`jobpilot.recruiting.pace`). The text is a fixed,
short template from what is already known (their first name, the role, the user's
name): no model, nothing new claimed."""

from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

from jobpilot.recruiting import pace, store

log = logging.getLogger(__name__)
KIND = "followup"  # notifications_sent kind; also recruit_batches.origin
FOLLOW_UP_AFTER = timedelta(days=7)
OFFER_WINDOW = timedelta(days=21)  # sent longer ago than this: no follow-up
LOOK_FOR_SENT = timedelta(days=30)  # a draft not found in sent mail by then: give up
CHECK_EVERY = timedelta(hours=6)  # Gmail reads per waiting email
RECHECK_OFFERED = timedelta(minutes=30)  # an offer waiting for a tap: replies withdraw it
FINAL = ("drafted", "skipped", "replied", "dnc", "manual", "chased", "not_sent", "expired")
DDL = """
CREATE TABLE IF NOT EXISTS recruit_followups (
    draft_id          INTEGER PRIMARY KEY,     -- the original outreach (recruit_drafts.id)
    status            TEXT NOT NULL CHECK (status IN ('waiting', 'offered', 'drafted',
                      'skipped', 'replied', 'dnc', 'manual', 'chased', 'not_sent',
                      'expired')),
    sent_message_id   TEXT,
    thread_id         TEXT,
    rfc822_id         TEXT,
    refs              TEXT NOT NULL DEFAULT '[]',
    sent_subject      TEXT,
    sent_from         TEXT,                    -- the user's address it went out from
    sent_at           TEXT,
    followup_draft_id INTEGER,                 -- the follow-up's recruit_drafts.id
    batch_id          INTEGER,
    reason            TEXT,
    checked_at        TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_recruit_followups_fu ON recruit_followups
    (followup_draft_id);
"""


def ensure(conn: sqlite3.Connection) -> sqlite3.Connection:
    store.ensure_schema(conn)
    for stmt in DDL.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    return conn


def thread_args(conn: sqlite3.Connection, draft_id: int) -> dict:
    """create_draft threading for a follow-up draft ({} for any other draft)."""
    ensure(conn)
    r = conn.execute(
        "SELECT thread_id, rfc822_id, refs FROM recruit_followups WHERE followup_draft_id = ?",
        (draft_id,),
    ).fetchone()
    if r is None or not r["thread_id"]:
        return {}
    refs = list(json.loads(r["refs"] or "[]"))
    if r["rfc822_id"] and r["rfc822_id"] not in refs:
        refs.append(r["rfc822_id"])
    return {"thread_id": r["thread_id"], "in_reply_to": r["rfc822_id"], "references": refs}


def _key(addr: str) -> str:
    from jobpilot.tracker.companies import canonical_address

    return canonical_address(addr or "")


def _norm_subject(s: str) -> str:
    return " ".join(re.findall(r"\w+", (s or "").lower()))


def _dt(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v) if v else None


def _set(conn, draft_id: int, now: datetime, **cols) -> None:
    cols["updated_at"] = store.now_s(now)
    sets = ", ".join(f"{k} = ?" for k in cols)
    with store.transaction(conn):
        conn.execute(f"UPDATE recruit_followups SET {sets} WHERE draft_id = ?",
                     (*cols.values(), draft_id))  # fmt: skip


def _track_new(conn, now: datetime) -> None:
    """A waiting row for every approved outreach email (never for a follow-up)."""
    ids = [r[0] for r in conn.execute(
        """SELECT d.id FROM recruit_drafts d JOIN recruit_batches b ON b.id = d.batch_id
           WHERE d.status = 'drafted' AND d.email_to IS NOT NULL AND d.email_to != ''
           AND b.origin != ? AND NOT EXISTS
               (SELECT 1 FROM recruit_followups f WHERE f.draft_id = d.id
                OR f.followup_draft_id = d.id)""", (KIND,))]  # fmt: skip
    if not ids:
        return  # the usual tick: no write at all
    with store.transaction(conn):
        for i in ids:
            conn.execute(
                "INSERT INTO recruit_followups (draft_id, status, created_at, updated_at) "
                "VALUES (?, 'waiting', ?, ?) ON CONFLICT(draft_id) DO NOTHING",
                (i, store.now_s(now), store.now_s(now)),
            )


def _norm_name(name: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (name or "").lower()))


def _followed_up(conn, d: dict) -> bool:
    """A follow-up was already offered to this person: the same people row, the same
    address, or the same name at the same company (one per person, whatever the role)."""
    want, who = _key(d["email_to"]), (_norm_name(d.get("name")), _norm_name(d.get("company")))
    for r in conn.execute(
        """SELECT d.email_to, d.person_id, p.name, ro.company FROM recruit_followups f
           JOIN recruit_drafts d ON d.id = f.draft_id
           JOIN recruit_people p ON p.id = d.person_id
           LEFT JOIN recruit_roles ro ON ro.key = d.role_key
           WHERE f.followup_draft_id IS NOT NULL AND f.draft_id != ?""", (d["id"],)):
        if r["person_id"] == d.get("person_id") or _key(r["email_to"]) == want:
            return True
        if who[0] and (_norm_name(r["name"]), _norm_name(r["company"])) == who:
            return True
    return False


def _original(conn, draft_id: int) -> dict:
    r = conn.execute(
        """SELECT d.*, p.name, p.title AS person_title, p.kind, r.company,
                  r.title AS role_title
           FROM recruit_drafts d JOIN recruit_people p ON p.id = d.person_id
           LEFT JOIN recruit_roles r ON r.key = d.role_key WHERE d.id = ?""",
        (draft_id,),
    ).fetchone()
    return dict(r) if r else {}


def find_sent(mail, d: dict):
    """The message the user sent from this draft: in sent mail, to that address, same
    subject, not before the draft was made. None when there isn't one (yet)."""
    addr = _key(d["email_to"])
    since = datetime.fromisoformat(d["updated_at"]) - timedelta(minutes=5)
    want = _norm_subject(d["subject"])
    got = [
        m for m in mail.search(f"in:sent to:{d['email_to']}", 10)
        if "SENT" in m.labels and "DRAFT" not in m.labels and m.date >= since
        and addr in {_key(a) for a in [*m.to, *m.cc]} and _norm_subject(m.subject) == want
    ]  # fmt: skip
    return min(got, key=lambda m: m.date) if got else None


FREE_MAIL = frozenset({"gmail.com", "googlemail.com", "outlook.com", "hotmail.com",
                       "yahoo.com", "icloud.com", "me.com", "proton.me", "protonmail.com",
                       "aol.com", "live.com"})  # fmt: skip


def _domain(addr: str) -> str:
    return (addr or "").rpartition("@")[2].lower().strip()


def _bare(subject: str) -> str:
    return _norm_subject(re.sub(r"(?i)^\s*(re|fwd?)\s*:\s*", "", subject or ""))


def _tracked_sent(conn) -> dict[tuple[str, str], set[str]]:
    """(address, subject) -> role keys, of every outreach email and follow-up JobPilot
    drafted: the user sending one of those is not "writing again on their own"."""
    out: dict[tuple[str, str], set[str]] = {}
    for r in conn.execute(
            "SELECT email_to, subject, role_key FROM recruit_drafts WHERE email_to IS NOT NULL"):
        out.setdefault((_key(r[0]), _bare(r[1])), set()).add(r[2] or "")
    return out


def outreach_in_thread(conn, thread, *, sender: str, self_addresses=(),
                       before: datetime | None = None) -> dict | None:  # fmt: skip
    """The approved outreach email this thread answers: a ``recruit_drafts`` row the user
    approved (it became a Gmail draft) whose sent copy is in ``thread`` (same recipient,
    same subject, from the user, before ``before``), or whose sent copy the follow-up
    tracking already found there. Only when ``sender`` is that recipient or someone at
    the recipient's own company domain (never free mail). None otherwise: a thread the
    user started some other way, or someone else writing in it, is not "a reply to the
    user's outreach"."""
    from jobpilot.tracker.companies import registrable_domain

    ensure(conn)
    mine = {_key(a) for a in self_addresses if a}
    sent = [m for m in thread.messages
            if ("SENT" in m.labels or _key(m.from_email) in mine) and "DRAFT" not in m.labels
            and (before is None or m.date < before)]  # fmt: skip
    if not sent:
        return None
    tracked = {r[0] for r in conn.execute(
        "SELECT draft_id FROM recruit_followups WHERE thread_id = ?", (thread.id,))}  # fmt: skip
    who = _key(sender)
    who_dom = registrable_domain(_domain(who))
    for r in conn.execute(
        "SELECT id, email_to, subject FROM recruit_drafts WHERE status = 'drafted' AND "
        "email_to IS NOT NULL AND email_to != '' ORDER BY id"):  # fmt: skip
        to = _key(r["email_to"])
        hit = r["id"] in tracked or any(
            to in {_key(a) for a in [*m.to, *m.cc]} and _bare(m.subject) == _bare(r["subject"])
            for m in sent
        )
        if not hit:
            continue
        dom = registrable_domain(_domain(to))
        if who == to or (dom and who_dom == dom and _domain(to) not in FREE_MAIL):
            return _original(conn, r["id"])
    return None


def stop_reason(conn, mail, cfg, f: dict, d: dict) -> tuple[str, str] | None:
    """(status, why) when no follow-up should be offered (or drafted) any more, else None.
    Conservative: any inbound mail since the outreach from the person (any address, or
    their name) or from their company's domain counts as a reply; any mail the user sent
    since to them or to that domain (other than JobPilot's own drafts to someone else)
    counts as writing again."""
    from jobpilot.assistant import jobs
    from jobpilot.relationships.extract import dnc_quote
    from jobpilot.relationships.store import contact_by_email

    addr = _key(d["email_to"])
    c = contact_by_email(conn, d["email_to"])
    if c is not None and c.do_not_contact:
        return "dnc", "they asked not to be contacted"
    from jobpilot.recruiting import restrictions

    if restrictions.person_blocked(restrictions.dnc_rules(conn), d.get("name") or "",
                                   d.get("company") or ""):  # fmt: skip
        return "dnc", "you asked me never to contact them"
    sent_at = datetime.fromisoformat(f["sent_at"])
    mine = {_key(x) for x in (getattr(cfg, "user_email", "") or "",) if x}
    if f.get("sent_from"):
        mine.add(_key(f["sent_from"]))
    dom = _domain(d["email_to"])
    company_dom = dom if dom and dom not in FREE_MAIL else ""
    name = " ".join((d.get("name") or "").split())
    msgs = list(mail.get_thread(f["thread_id"]).messages) if f.get("thread_id") else []
    msgs += mail.search(f"from:{d['email_to']}", 10)
    if company_dom:
        msgs += mail.search(f"from:{company_dom}", 25)
    if name:
        msgs += mail.search(f'from:"{name}"', 10)
        msgs += mail.search(f'"{name}"', 25)  # e.g. an agency: "Dana passed your note to me"
    company = " ".join((d.get("company") or "").split())
    if company:
        msgs += mail.search(f'"{company}"', 25)  # e.g. an ATS no-reply rejection
    msgs += mail.search(f"to:{d['email_to']}", 10)  # they were copied on something to you
    later = [m for m in {m.id: m for m in msgs}.values() if m.date > sent_at
             and "DRAFT" not in m.labels and m.id != f.get("sent_message_id")]  # fmt: skip
    for m in sorted(later, key=lambda m: m.date):
        frm = _key(m.from_email)
        if frm in mine or "SENT" in m.labels:
            continue  # the user's own: below
        body = f"{m.subject}\n{m.body_text or ''}"
        theirs = (frm == addr or (company_dom and _domain(frm) == company_dom)
                  or (name and _norm_name(m.from_name) == _norm_name(name))
                  or m.thread_id == f.get("thread_id")
                  or addr in {_key(a) for a in [*m.to, *m.cc]}
                  or _mentions(body, name) or _mentions(body, company))  # fmt: skip
        if not theirs:
            continue
        if dnc_quote(m.body_text or ""):
            return "dnc", "their reply asks not to be contacted"
        if frm == addr:
            return "replied", f"{d['name']} replied"
        return "replied", f"{m.from_name or m.from_email} ({_domain(frm)}) wrote to you since"
    # the user wrote again on their own: in the thread, or a new email to them / that domain
    ours = _tracked_sent(conn)
    sent = list(later)
    sent += mail.search(f"in:sent to:{d['email_to']}", 25)
    if company_dom:
        sent += mail.search(f"in:sent to:{company_dom}", 25)
    for m in sorted({m.id: m for m in sent}.values(), key=lambda m: m.date):
        if m.date <= sent_at or "DRAFT" in m.labels or m.id == f.get("sent_message_id"):
            continue
        if _key(m.from_email) not in mine and "SENT" not in m.labels:
            continue
        to = {_key(a) for a in [*m.to, *m.cc]}
        in_thread = m.thread_id == f.get("thread_id")
        if not in_thread and not (addr in to or (company_dom and any(
                _domain(a) == company_dom for a in to))):  # fmt: skip
            continue
        if not in_thread and addr not in to and any((a, _bare(m.subject)) in ours for a in to):
            continue  # JobPilot's outreach to a colleague of theirs, not a nudge to them
        if not in_thread and (addr, _bare(m.subject)) in ours and d.get("role_key") not in ours[
                (addr, _bare(m.subject))]:  # fmt: skip
            # JobPilot's own cold email to them about ANOTHER role (a new posting the sweep
            # found): not a nudge about this one (horizon gtm 2026-11-26: Priya's second
            # Quillstack email cancelled the first one's follow-up)
            continue
        return "manual", "you already wrote to them again"
    try:
        if why := jobs.chase_block(conn, [d["email_to"]], f.get("thread_id")):
            return "chased", why[:200]
    except sqlite3.Error:
        pass
    return None


def _mentions(text: str, phrase: str) -> bool:
    """``phrase`` (a full name, a company name) as whole words in ``text``."""
    words = _norm_name(re.sub(r"(?i)[,.]?\s*\b(inc|llc|ltd|corp|co|gmbh)\b\.?$", "", phrase))
    return bool(words) and f" {words} " in f" {_norm_name(text)} "


_TITLES = {"dr", "prof", "professor", "mr", "mrs", "ms", "mx", "dean", "sir"}
_NOT_A_PERSON = {"team", "hiring", "recruiting", "recruitment", "talent", "careers", "jobs",
                 "hr", "people", "admin", "support", "info", "noreply", "no-reply",
                 "acquisition", "office", "staff", "department", "university"}  # fmt: skip


def greeting_name(name: str) -> str:
    """The first name to greet, or "" (then "Hi there"): "Dr. Jane Smith" / "Smith, Jane"
    -> "Jane"; "Hiring Team", "Recruiting", an email address, "J. Smith" -> ""."""
    name = " ".join((name or "").split())
    if not name or "@" in name:
        return ""
    if name.count(",") == 1:  # "Smith, Jane"
        last, first = (x.strip() for x in name.split(","))
        name = f"{first} {last}"
    parts = [p for p in name.split() if p.strip(".").lower() not in _TITLES]
    if not parts or any(p.strip(".,").lower() in _NOT_A_PERSON for p in parts):
        return ""
    first = parts[0].strip(".,")
    if len(first) < 2 or not re.fullmatch(r"[^\W\d_][\w'’-]*", first):
        return ""  # an initial ("J. Smith") or not a name
    return first


def body_for(d: dict, user_name: str) -> str:
    """Short and neutral: no claim on the user's behalf, nothing new about anyone."""
    first = greeting_name(d.get("name") or "")
    me = greeting_name(user_name or "")
    role = " ".join((d.get("role_title") or "").split())
    company = " ".join((d.get("company") or "").split()).rstrip(".")  # "Acme, Inc." -> no ".."
    if role:
        what = f"the {role}" + ("" if role.lower().endswith(" role") else " role")
        what += f" at {company}" if company else ""
    else:
        what = f"the role at {company}" if company else "the role"
    hi = f"Hi {first}," if first else "Hi there,"
    sign = f"\n\nThanks,\n{me}" if me else "\n\nThanks!"
    return (f"{hi}\n\nWanted to follow up on my note below about {what}. Happy to send "
            f"anything that would help.{sign}")


def offer_text(d: dict, f: dict, item: dict, tz) -> str:
    from jobpilot.assistant.channels.telegram import md_literal

    sent = datetime.fromisoformat(f["sent_at"]).astimezone(tz)
    who = md_literal(d["name"]) + (
        f" ({md_literal(d['person_title'] or d['kind'])}"
        f"{', ' + md_literal(d['company']) if d['company'] else ''})"
    )
    role = f" about {md_literal(d['role_title'])}" if d.get("role_title") else ""
    return (f"No reply yet from {who} to your email{role}, sent {sent:%b} {sent.day}. "
            f"A short follow-up in the same thread (*#{item['id']}*):\n\n"
            f"To: {item['email_to']}\nSubject: {md_literal(item['subject'])}\n\n{item['body']}"
            "\n\nApprove puts it in Gmail as a draft in that thread; you send it. This is "
            "the only follow-up I'll suggest for them.")  # fmt: skip


def _offer(ctx, conn, f: dict, d: dict, now: datetime):
    from jobpilot.mail.base import reply_subject
    from jobpilot.recruiting import agent, outreach

    subject = reply_subject(f.get("sent_subject") or d["subject"])
    body = body_for(d, getattr(ctx.rp, "user_name", "") or getattr(ctx.cfg, "user_name", ""))
    draft = outreach.OutreachDraft(subject, body, "", "", "")
    prow = {"email": d["email_to"], "email_status": d["email_status"]}
    bid = outreach.create_batch(conn, KIND, [(d["person_id"], SimpleNamespace(key=d["role_key"]),
                                              prow, draft)], now, summary=KIND)  # fmt: skip
    b = outreach.batch(conn, bid)
    item = b["items"][0]
    _set(conn, f["draft_id"], now, status="offered", followup_draft_id=item["id"], batch_id=bid,
         checked_at=store.now_s(now))  # fmt: skip
    return agent.Out(offer_text(d, f, item, ctx.cfg.tz), agent.item_buttons(b, item["id"]))


def check_before_draft(conn, mail, draft_id: int, now: datetime, cfg=None) -> str | None:
    """Right before an approved follow-up becomes a Gmail draft: why not (a reply, a
    do-not-contact, a chase job, the user already wrote...), or None to go ahead. Fails
    closed: when Gmail can't be read, nothing is drafted. Not a follow-up: None."""
    ensure(conn)
    r = conn.execute("SELECT * FROM recruit_followups WHERE followup_draft_id = ?",
                     (draft_id,)).fetchone()  # fmt: skip
    if r is None:
        return None
    f, d = dict(r), _original(conn, r["draft_id"])
    if not d or not f.get("sent_at"):
        return "the email it follows up on can't be found any more"
    if mail is None:
        return None  # nothing can be drafted anyway: Gmail isn't connected
    try:
        why = stop_reason(conn, mail, cfg, f, d)
    except Exception as e:  # noqa: BLE001 - fail closed
        log.warning("follow-up %s: couldn't check for a reply: %s", draft_id, e)
        return GMAIL_DOWN
    if why is None:
        return None
    _withdraw(conn, f, why, now)
    return why[1]


GMAIL_DOWN = "gmail"


def refusal_text(draft_id: int, why: str) -> str:
    if why == GMAIL_DOWN:
        return (f"I couldn't check Gmail for a reply just now, so I didn't draft the "
                f"follow-up (#{draft_id}). Nothing was put in Gmail; tap Approve again in a "
                "few minutes.")  # fmt: skip
    why = why[:1].upper() + why[1:]
    return f"{why}, so I didn't draft the follow-up (#{draft_id}). Nothing was put in Gmail."


def _withdraw(conn, f: dict, why: tuple[str, str], now: datetime) -> bool:
    from jobpilot.recruiting import outreach

    with store.transaction(conn):
        cur = conn.execute(
            "UPDATE recruit_drafts SET status = 'skipped', error = ?, updated_at = ? "
            "WHERE id = ? AND status = 'proposed'",
            (why[1], store.now_s(now), f["followup_draft_id"]),
        )
    outreach._maybe_close(conn, f["batch_id"], now)
    _set(conn, f["draft_id"], now, status=why[0], reason=why[1])
    return cur.rowcount == 1


def _settle_offer(ctx, conn, f: dict, d: dict, now: datetime, pc):
    """An offered follow-up: done once tapped or expired; withdrawn when they reply."""
    from jobpilot.assistant.channels.telegram import md_literal
    from jobpilot.recruiting import agent

    item = conn.execute("SELECT status FROM recruit_drafts WHERE id = ?",
                        (f["followup_draft_id"],)).fetchone()  # fmt: skip
    b = conn.execute("SELECT status FROM recruit_batches WHERE id = ?",
                     (f["batch_id"],)).fetchone()  # fmt: skip
    status = item["status"] if item else "skipped"
    if status in ("drafted", "skipped"):
        _set(conn, f["draft_id"], now, status=status)
        return None
    if status == "approved":
        return None  # being made right now
    if b is None or b["status"] in ("expired", "skipped", "done"):
        _set(conn, f["draft_id"], now, status="expired", reason="the offer expired untapped")
        return None
    last = _dt(f.get("checked_at"))
    if last is not None and now - last < RECHECK_OFFERED:
        return None
    _set(conn, f["draft_id"], now, checked_at=store.now_s(now))
    why = stop_reason(conn, ctx.mail, pc, f, d)
    if why is None:
        return None
    if not _withdraw(conn, f, why, now):
        return None
    said = {"replied": "replied", "dnc": "asked not to be contacted"}.get(why[0])
    who, n = md_literal(d["name"]), f["followup_draft_id"]
    text = (
        f"{who} {said}, so I withdrew the follow-up (#{n}); its buttons no longer work."
        if said
        else f"I withdrew the follow-up to {who} (#{n}): {why[1]}."
    )
    if pace.room(conn, pc, now) > 0 and pace.record(conn, pc, KIND,
                                                     f"followup-withdrawn:{f['draft_id']}",
                                                     text, now):  # fmt: skip
        return agent.Out(text)
    return None


def run(ctx, now: datetime, *, pace_cfg=None) -> list:
    """Advance every approved outreach email's follow-up state; returns agent.Out texts.
    Reads Gmail (search / threads), writes only drafts the user approves."""
    from jobpilot.errors import CassetteMissError
    from jobpilot.recruiting import outreach

    if ctx.mail is None:
        return []
    conn = ensure(ctx.conn)
    pc = pace_cfg if pace_cfg is not None else ctx.cfg
    if pace.quiet(pc, now):  # a tap at night is still re-checked (check_before_draft)
        return []
    _track_new(conn, now)
    if not conn.execute("SELECT 1 FROM recruit_followups WHERE status IN ('waiting', "
                        "'offered') LIMIT 1").fetchone():  # fmt: skip
        return []
    owner = secrets.token_hex(6)
    if not store.claim_lease(conn, "followup", owner, now):
        return []
    out = []
    try:
        outreach.expire(conn, now)
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM recruit_followups WHERE status IN ('waiting', 'offered') "
            "ORDER BY draft_id")]  # fmt: skip
        for f in rows:
            d = _original(conn, f["draft_id"])
            if not d:
                _set(conn, f["draft_id"], now, status="expired", reason="the draft is gone")
                continue
            try:
                if f["status"] == "offered":
                    o = _settle_offer(ctx, conn, f, d, now, pc)
                else:
                    o = _advance(ctx, conn, f, d, now, pc)
            except CassetteMissError:
                raise
            except Exception:  # noqa: BLE001 - Gmail trouble: this email waits, others go on
                log.exception("follow-up check for draft %s failed", f["draft_id"])
                continue
            if o is not None:
                out.append(o)
    finally:
        store.release_lease(conn, "followup", owner)
    return out


def _advance(ctx, conn, f: dict, d: dict, now: datetime, pc):
    last = _dt(f.get("checked_at"))
    if last is not None and now - last < CHECK_EVERY:
        return None
    if not f.get("sent_at"):
        _set(conn, f["draft_id"], now, checked_at=store.now_s(now))
        sent = find_sent(ctx.mail, d)
        if sent is None:
            if now - datetime.fromisoformat(d["updated_at"]) > LOOK_FOR_SENT:
                _set(conn, f["draft_id"], now, status="not_sent",
                     reason="no sent email with that subject was found")  # fmt: skip
            return None
        refs = list(sent.references)
        _set(conn, f["draft_id"], now, sent_message_id=sent.id, thread_id=sent.thread_id,
             rfc822_id=sent.rfc822_message_id, refs=json.dumps(refs),
             sent_subject=sent.subject, sent_from=sent.from_email,
             sent_at=store.now_s(sent.date))  # fmt: skip
        f = {**f, "sent_message_id": sent.id, "thread_id": sent.thread_id,
             "rfc822_id": sent.rfc822_message_id, "sent_subject": sent.subject,
             "sent_at": store.now_s(sent.date), "sent_from": sent.from_email}  # fmt: skip
    sent_at = datetime.fromisoformat(f["sent_at"])
    if now < sent_at + FOLLOW_UP_AFTER:
        return None
    if now > sent_at + OFFER_WINDOW:
        _set(conn, f["draft_id"], now, status="expired", reason="sent too long ago to nudge")
        return None
    headline = f"followup:{(d.get('company') or d['email_to']).lower()}"
    if pace.room(conn, pc, now) <= 0 or pace.headline_today(conn, pc, headline, now):
        return None  # held: a later tick (or tomorrow) offers it; checked_at untouched
    _set(conn, f["draft_id"], now, checked_at=store.now_s(now))
    if why := stop_reason(conn, ctx.mail, pc, f, d):
        _set(conn, f["draft_id"], now, status=why[0], reason=why[1])
        return None
    if _followed_up(conn, d):  # one follow-up per person, whatever the role
        _set(conn, f["draft_id"], now, status="expired", reason="already followed up with them")
        return None
    o = _offer(ctx, conn, f, d, now)
    pace.record(conn, pc, KIND, headline, o.text, now)
    return o
