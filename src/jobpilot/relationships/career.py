"""J-REL ``career``: the interview loop around a tracked application, a weekly pipeline
text and an offer helper. Deterministic and templated: no model call anywhere here.

* **Prep pack**: the evening before an interview that is linked to an application (an
  ``interview`` job booked it, or the user ACCEPTED it and an attendee has sent them
  Gmail-verified mail about that application; a title or a listed address alone never
  links), one short text: when, who (names and roles only as
  relationship memory or the thread quote them), what the company does + stage (the
  saved posting through :func:`jobpilot.recruiting.brief.compose`, cited; unknown stays
  unknown), the posting's must-haves against the user's own ``background`` lines, three
  questions typical for that role type and two to ask them.
* **Post-interview**: ~90 minutes after it ends, "how did it go?" with four one-tap
  answers (once). Then a thank-you draft shown in chat (to the interviewer when one has
  a thread with the user, else to the recruiter, worded as "thanks for setting it up";
  none if the user already wrote after the interview); its button makes a Gmail DRAFT in
  the thread (``drafting.create_draft_once``), never a send. If nothing is heard from
  the company for ``FOLLOW_UP_BUSINESS_DAYS``, one reminder text.
* **Weekly**: Sunday evening (local), at most 8 lines, only when the picture changed.
* **Offer helper**: a verified offer email from the application's own domain (or from
  someone who already wrote about it) -> its terms quoted exactly as written, each only
  with its evidence (an amount, a date...; quoted history and signatures skipped), what
  it doesn't say, the other active processes, and a polite reply draft (thanks + time +
  the missing details) whose button makes a Gmail draft only.

Every text goes through :func:`_may_text`: quiet hours (deferred to their end), the
notifier's per-hour cap (texts are recorded in ``notifications_sent`` so the cap counts
them) and one text per company per kind per local day. Do-not-contact people get no
draft and no follow-up nudge.

Buttons (``cr:<job>:<verb>:<nonce>``) are handled by :func:`handle_button`; the Telegram
channel routes them here (owner-only, nonce-bound, one answer per job, under the job's
engine lease; it unwraps the service's ``OwnerBoundAssistant``).
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, time, timedelta

from jobpilot.relationships.engine import Tick, by_key, create, get, next_local
from jobpilot.relationships.store import FINISHED, contact_by_email, dt, ensure, job_event, ts

KIND = "career"
SWEEP_EVERY = timedelta(minutes=10)
LOOKAHEAD = timedelta(days=4)  # interviews are picked up this far ahead
PREP_HOUR = 18  # the prep pack arrives at 6 PM local the evening before
ASK_AFTER = timedelta(minutes=90)  # "how did it go?" after the end
ASK_LATEST = timedelta(hours=20)  # past this (quiet hours, downtime) it is not asked
ANSWER_TTL = timedelta(hours=48)  # buttons stop working after this
FOLLOW_UP_BUSINESS_DAYS = 5
FOLLOW_UP_HOUR = 10
WEEKLY_HOUR, WEEKLY_DAY = 18, 6  # Sunday 6 PM local
WEEKLY_LATE = timedelta(hours=12)  # a weekly text this late is skipped for the week
STALLED_AFTER = timedelta(days=7)
OFFER_MAX_AGE = timedelta(days=3)
ACTIVE = ("interested", "applied", "assessment", "interviewing", "offer")
WAITING = ("applied", "assessment", "interviewing")
MAX_WEEKLY_LINES = 8
ANSWERS = {"g": "great", "o": "ok", "r": "rough", "s": "skip"}
RECRUITER_WORDS = r"(?i)recruit|talent|sourc|coordinat|people (?:team|partner)|\bHR\b"
BUTTON = re.compile(r"^cr:(\d{1,9}):(g|o|r|s|d|x):([A-Za-z0-9_-]{8,24})$")


def enabled(cfg) -> bool:
    from jobpilot.relationships.engine import enabled_kinds

    return KIND in enabled_kinds(cfg)


# -- texting rules ------------------------------------------------------------------------------


def _company_key(company: str) -> str:
    from jobpilot.tracker.companies import normalize_company

    return normalize_company(company or "") or "unknown"


def _alert_key(t: Tick, feature: str, company: str) -> str:
    local = t.now.astimezone(t.tz)
    return f"career:{feature}:{_company_key(company)}:{local.date().isoformat()}"


def _quiet_end(t: Tick) -> datetime:
    from jobpilot.assistant.notify import in_quiet_hours

    _, end = t.cfg.quiet_hours
    local = t.now.astimezone(t.tz)
    at = local.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    if at <= local:
        at = datetime.combine(local.date() + timedelta(days=1), end, tzinfo=t.tz)
    while in_quiet_hours(at, t.cfg.quiet_hours):  # odd windows: walk to the first free minute
        at += timedelta(minutes=15)
    return at


def _may_text(t: Tick, feature: str, company: str) -> str:
    """'ok', or why not: 'quiet' / 'rate' (the caller is rescheduled) or 'dup' (this
    company already got this kind of text today)."""
    from jobpilot.assistant.notify import ensure_tables, in_quiet_hours
    from jobpilot.assistant.notify import ts as nts

    ensure_tables(t.conn)
    if in_quiet_hours(t.now.astimezone(t.tz), t.cfg.quiet_hours):
        t.at(_quiet_end(t))
        return "quiet"
    if t.conn.execute("SELECT 1 FROM notifications_sent WHERE key = ?",
                      (_alert_key(t, feature, company),)).fetchone():  # fmt: skip
        return "dup"
    sent = t.conn.execute("SELECT COUNT(*) FROM notifications_sent WHERE status = 'sent' AND "
                          "kind != 'brief' AND sent_at > ?",
                          (nts(t.now - timedelta(hours=1)),)).fetchone()[0]  # fmt: skip
    if sent >= int(getattr(t.cfg, "max_alerts_per_hour", 4) or 4):
        t.later(timedelta(minutes=15))
        return "rate"
    return "ok"


def _say(t: Tick, feature: str, company: str, text: str, buttons=()) -> None:
    from jobpilot.assistant.notify import ts as nts

    t.conn.execute(
        """INSERT INTO notifications_sent (key, kind, status, text, headline, created_at,
           sent_at) VALUES (?, ?, 'sent', ?, ?, ?, ?) ON CONFLICT (key) DO NOTHING""",
        (_alert_key(t, feature, company), f"career_{feature}", text[:2000],
         f"{feature} for {company}"[:80], nts(t.now), nts(t.now)),
    )  # fmt: skip
    t.text(text, buttons)


def _lit(s) -> str:
    from jobpilot.assistant.channels.telegram import md_literal

    return md_literal(s)


def _keep_lines(text: str) -> str:
    """Literal in light Markdown, line breaks kept (a draft body shown in chat)."""
    return re.sub(r"([\\*_`])", r"\\\1", text or "")


def _q(s: str, n: int = 200) -> str:
    """A verbatim quote (whitespace collapsed, clipped at the end only), made literal."""
    from jobpilot.relationships.extract import clip

    return f"“{_lit(clip(s, n))}”"


def _when(at: datetime, tz) -> str:
    from jobpilot.agent.checks import zone_label

    local = at.astimezone(tz)
    return f"{local:%a %b} {local.day}, {local.strftime('%I:%M %p').lstrip('0')} " \
           f"{zone_label(local)}"  # fmt: skip


def _day_word(at: datetime, now: datetime, tz) -> str:
    a, n = at.astimezone(tz).date(), now.astimezone(tz).date()
    return "today" if a == n else "tomorrow" if a == n + timedelta(days=1) else \
        f"on {at.astimezone(tz):%A}"  # fmt: skip


def _buttons(job_id: int, nonce: str, pairs) -> tuple:
    from jobpilot.assistant.api import Button

    return tuple(Button(label, f"cr:{job_id}:{verb}:{nonce}") for label, verb in pairs)


# -- applications, events, threads ----------------------------------------------------------------


def _app(conn, app_id: int | None):
    if not app_id:
        return None
    return conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()


def _mine(cfg) -> set[str]:
    return {a.lower() for a in (getattr(cfg, "self_addresses", ()) or ())}


def verified_senders(conn, mail, cfg, app) -> dict:
    """{address: (thread id, name, message)}: the latest Gmail-verified email from each
    person at the application's own domain, from the application's triaged threads.
    These are the only company people we "know" (anyone can list an address on an
    invite; nobody can send verified mail from it)."""
    from jobpilot.tracker.companies import canonical_address, registrable_domain

    if mail is None or app is None:
        return {}
    dom = registrable_domain(app["company_domain"].lower()) if app["company_domain"] else None
    mine = _mine(cfg)
    out: dict = {}
    rows = conn.execute(
        """SELECT message_id FROM triage_results WHERE application_id = ? AND
           status = 'verified' AND sender_auth = 'verified' AND
           COALESCE(sender_class, '') != 'self' ORDER BY COALESCE(message_date, created_at)
           DESC, id DESC LIMIT 25""", (app["id"],)).fetchall()  # fmt: skip
    for r in rows:
        try:
            m = mail.get_message(r["message_id"])
        except Exception:  # noqa: BLE001 - gone from Gmail
            continue
        addr = canonical_address(m.from_email)
        if m.sender_auth != "verified" or addr in mine or addr in out:
            continue
        if dom and registrable_domain(addr.rpartition("@")[2]) != dom:
            continue
        out[addr] = (m.thread_id, m.from_name, m)
    return out


def link_event(conn, cfg, e, mail=None) -> tuple[int, dict | None] | None:
    """(application id, the interview job that booked it or None) when ``e`` is an
    interview for a tracked, active application; else None. A title never links, and
    neither does an address on the invite by itself (anyone can list one): the event
    must be the one an ``interview`` job booked, or one the user ACCEPTED that has an
    attendee who has sent the user verified mail about that application."""
    from jobpilot.relationships.engine import list_jobs
    from jobpilot.tracker.companies import canonical_address, is_employer_domain, registrable_domain

    if e.status == "cancelled" or e.all_day or e.my_response == "declined":
        return None
    for j in list_jobs(conn, kind="interview", include_finished=True):
        b = j["state"].get("booked") or {}
        if b.get("event_id") == e.id and j["application_id"]:
            a = _app(conn, j["application_id"])
            if a is not None and a["status"] in ACTIVE:
                return j["application_id"], j
    if e.my_response != "accepted" or mail is None:
        return None
    mine = _mine(cfg)
    people = {canonical_address(a) for a in e.attendees if "@" in a and a.lower() not in mine}
    doms = {registrable_domain(a.rpartition("@")[2]) for a in people}
    doms = {d for d in doms if d and is_employer_domain(d)}
    if not doms:
        return None
    rows = conn.execute(
        f"SELECT * FROM applications WHERE company_domain IS NOT NULL AND "
        f"status IN ({','.join('?' * len(ACTIVE))}) ORDER BY updated_at DESC", ACTIVE,
    ).fetchall()  # fmt: skip
    for r in rows:
        if registrable_domain(r["company_domain"].lower()) not in doms:
            continue
        if people & set(verified_senders(conn, mail, cfg, r)):
            return r["id"], None
    return None


def _event(t: Tick, event_id: str, near: datetime):
    lo = min(near, t.now) - timedelta(days=1)
    for e in t.asst.calendar.list_events(lo, max(near, t.now) + timedelta(days=60)):
        if e.id == event_id:
            return e
    return None


def _thread_contact(t: Tick, app_id: int, company_domain: str | None):
    """(thread id, their address, their name, their last message) of the latest verified
    email from the company about this application, or None."""
    from jobpilot.tracker.companies import registrable_domain

    rows = t.conn.execute(
        """SELECT message_id, thread_id FROM triage_results WHERE application_id = ? AND
           status = 'verified' AND sender_auth = 'verified' AND
           COALESCE(sender_class, '') != 'self' ORDER BY COALESCE(message_date, created_at)
           DESC, id DESC LIMIT 5""", (app_id,)).fetchall()  # fmt: skip
    dom = registrable_domain(company_domain.lower()) if company_domain else None
    mine = _mine(t.cfg)
    for r in rows:
        try:
            m = t.asst.mail.get_message(r["message_id"])
        except Exception:  # noqa: BLE001 - gone from Gmail
            continue
        addr = m.from_email.lower()
        if m.sender_auth != "verified" or addr in mine:
            continue
        if dom and registrable_domain(addr.rpartition("@")[2]) != dom:
            continue
        return m.thread_id, addr, m.from_name, m
    return None


def _latest_in_thread(t: Tick, thread_id: str, them: str):
    try:
        thread = t.asst.mail.get_thread(thread_id)
    except Exception:  # noqa: BLE001
        return None
    return max((m for m in thread.messages), key=lambda m: m.date, default=None)


def _dnc(conn, email: str | None):
    c = contact_by_email(conn, email) if email else None
    return c if c is not None and c.do_not_contact else None


# -- the sweep ----------------------------------------------------------------------------------


def sweep(t: Tick) -> None:
    _weekly(t)
    _find_interviews(t)
    _find_offers(t)
    t.later(SWEEP_EVERY)


def _find_interviews(t: Tick) -> None:
    try:  # also one that already started (booked last minute, or we were down)
        events = t.asst.calendar.list_events(t.now - ASK_LATEST, t.now + LOOKAHEAD)
    except Exception:  # noqa: BLE001 - the calendar is down: next sweep
        return
    for e in events:
        if e.end + ASK_LATEST <= t.now or by_key(t.conn, f"career:iv:{e.id}") is not None:
            continue
        link = link_event(t.conn, t.cfg, e, t.asst.mail)
        if link is None:
            continue
        app_id, ij = link
        a = _app(t.conn, app_id)
        st = {"event_id": e.id, "start": e.start.isoformat(), "end": e.end.isoformat(),
              "title": e.summary, "attendees": list(e.attendees), "company": a["company"],
              "role": a["role"], "nonce": secrets.token_urlsafe(9)}  # fmt: skip
        if ij is not None:
            st.update(thread_id=ij["thread_id"], them=ij["state"].get("recruiter"),
                      them_name=ij["state"].get("recruiter_name"),
                      invite_id=ij["state"].get("invite_id"))  # fmt: skip
            if ij["state"].get("brief_sent") not in (None, "career"):
                st["prep_done"] = "the interview job's brief"  # never two briefs
        create(t.conn, kind=KIND, key=f"career:iv:{e.id}", title=f"{a['company']} interview",
               step="prep", now=t.now, application_id=app_id,
               thread_id=st.get("thread_id"), contact=st.get("them"), state=st)  # fmt: skip


def _trusted_offer(t: Tick, r, m) -> bool:
    """A verified sender at the application's own domain, or one who has already sent
    verified mail about this application (a recruiter at an agency/ATS domain)."""
    from jobpilot.tracker.companies import canonical_address, registrable_domain

    if m.sender_auth != "verified" or m.from_email.lower() in _mine(t.cfg):
        return False
    if not r["application_id"]:
        return False
    a = _app(t.conn, r["application_id"])
    if a is None or a["status"] in ("rejected", "withdrawn"):
        return False
    dom = registrable_domain(m.from_email.rpartition("@")[2].lower())
    if a["company_domain"] and registrable_domain(a["company_domain"].lower()) == dom:
        return True
    me = canonical_address(m.from_email)
    for (mid,) in t.conn.execute(
        "SELECT message_id FROM triage_results WHERE application_id = ? AND message_id != ? "
        "AND status = 'verified' AND sender_auth = 'verified' AND label != 'offer'",
        (a["id"], m.id),
    ):
        try:
            earlier = t.asst.mail.get_message(mid)
        except Exception:  # noqa: BLE001
            continue
        if earlier.sender_auth == "verified" and canonical_address(earlier.from_email) == me:
            # wrote about this application before, AS a recruiter (their signature says
            # so): an agency recruiter, not a friend forwarding the thread
            c = contact_by_email(t.conn, me)
            return c is not None and c.role == "recruiter" and \
                bool(re.search(RECRUITER_WORDS, c.role_evidence or ""))  # fmt: skip
    return False


def _find_offers(t: Tick) -> None:
    rows = t.conn.execute(
        """SELECT * FROM triage_results WHERE label = 'offer' AND status = 'verified' AND
           sender_auth = 'verified' AND COALESCE(sender_class, '') != 'self' AND
           COALESCE(message_date, created_at) >= ? ORDER BY message_date, id""",
        (ts(t.now - OFFER_MAX_AGE),)).fetchall()  # fmt: skip
    for r in rows:
        thread = r["thread_id"] or r["message_id"]
        if by_key(t.conn, f"career:offer:{thread}") is not None:
            continue
        try:
            m = t.asst.mail.get_message(r["message_id"])
        except Exception:  # noqa: BLE001
            continue
        if not _trusted_offer(t, r, m):  # a look-alike: the notify alert flags it, no more
            continue
        a = _app(t.conn, r["application_id"])
        create(t.conn, kind=KIND, key=f"career:offer:{thread}", title=f"{a['company']} offer",
               step="offer", now=t.now, application_id=a["id"], thread_id=m.thread_id,
               contact=m.from_email.lower(),
               state={"message_id": m.id, "company": a["company"], "role": a["role"],
                      "them": m.from_email.lower(), "them_name": m.from_name,
                      "nonce": secrets.token_urlsafe(9)})  # fmt: skip


# -- item jobs ----------------------------------------------------------------------------------


def advance(t: Tick) -> None:
    for _ in range(4):
        before = t.step
        {
            "prep": prep,
            "after": after,
            "asked": asked,
            "thanks": thanks,
            "follow_wait": follow_wait,
            "offer": offer,
            "offer_wait": offer_wait,
        }[t.step](t)
        if t.step == before or t.status in FINISHED:
            return


def _times(t: Tick) -> tuple[datetime, datetime]:
    return datetime.fromisoformat(t.state["start"]), datetime.fromisoformat(t.state["end"])


def _refresh_event(t: Tick) -> bool:
    """Follow the calendar: a moved event moves everything; a removed or declined one
    before it starts ends the job. False when the job ended."""
    start, end = _times(t)
    if t.now >= end:
        return True
    try:
        e = _event(t, t.state["event_id"], start)
    except Exception:  # noqa: BLE001 - the calendar is down: keep the last known times
        return True
    if e is None or e.status == "cancelled" or e.my_response == "declined":
        t.finish("cancelled", "the interview is no longer on the calendar")
        return False
    if e.start != start or e.end != end:
        if e.start.astimezone(t.tz).date() != start.astimezone(t.tz).date():
            t.state.pop("prep_done", None)
        t.state.update(start=e.start.isoformat(), end=e.end.isoformat(), title=e.summary,
                       attendees=list(e.attendees))  # fmt: skip
        t.event("moved", old=start.isoformat(), new=e.start.isoformat())
    return True


def prep_at(start: datetime, tz) -> datetime:
    """6 PM local on the evening before ``start`` (DST-safe: built from the local date)."""
    day = start.astimezone(tz).date() - timedelta(days=1)
    return datetime.combine(day, time(PREP_HOUR), tzinfo=tz)


def prep(t: Tick) -> None:
    if not _refresh_event(t):
        return
    start, end = _times(t)
    if t.now >= start:
        t.step = "after"
        return
    if not t.state.get("prep_done"):
        due = max(prep_at(start, t.tz), dt(t.job["created_at"]) or t.now)
        if t.now >= due:
            why = _may_text(t, "prep", t.state["company"])
            if why == "ok":
                _say(t, "prep", t.state["company"], prep_pack(t))
                t.state["prep_done"] = ts(t.now)
            elif why == "dup":
                t.state["prep_done"] = "dup"
        else:
            t.at(due)
    t.at(min(start, t.now + timedelta(hours=2)))


def _profile(cfg):
    from jobpilot.recruiting.config import RecruitingProfile, load

    try:
        return load(cfg)
    except Exception:  # noqa: BLE001 - no/invalid profile: background unknown
        return RecruitingProfile()


def _posting(conn, app):
    """The saved posting (``recruit_roles``) for this application, or None."""
    from jobpilot.recruiting.ats import Role

    try:
        rows = conn.execute("SELECT data, url, company, title FROM recruit_roles").fetchall()
    except Exception:  # noqa: BLE001 - no recruiting tables yet
        return None
    url = (app["job_url"] or "").strip()
    for r in rows:
        if url and r["url"] == url:
            return Role.from_dict(json.loads(r["data"]))
    for r in rows:
        if r["company"].lower() == app["company"].lower() and \
                r["title"].lower() == app["role"].lower():  # fmt: skip
            return Role.from_dict(json.loads(r["data"]))
    return None


ROLE_TYPES = (  # (type, title pattern) - first match wins
    ("ML", r"machine learning|\bml\b|\bai\b|data scien|research (scien|eng)|applied scien"),
    ("data", r"data (eng|analy|platform)|analytics|\banalyst\b"),
    ("infrastructure", r"infra|\bsre\b|reliability|devops|platform"),
    ("mobile", r"\bios\b|android|mobile"),
    ("frontend", r"front[- ]?end|\bui\b|\bweb\b"),
    ("backend", r"back[- ]?end|software|\bswe\b|developer|full[- ]?stack|engineer"),
    ("product", r"product manag|\bpm\b|program manag"),
    ("design", r"design|\bux\b"),
)
QUESTIONS = {
    "ML": (
        "Walk me through a model you took from idea to production.",
        "How did you evaluate it, and what would you change?",
        "Tell me about a time the data was wrong or messy.",
    ),
    "data": (
        "Design a pipeline for a messy daily data source.",
        "How do you make sure a dashboard's numbers are right?",
        "Tell me about an analysis that changed a decision.",
    ),
    "infrastructure": (
        "Walk me through an outage you handled.",
        "How would you design deploys for many services?",
        "How do you decide what to monitor and alert on?",
    ),
    "mobile": (
        "How do you keep an app fast on slow devices and networks?",
        "Tell me about a hard bug you shipped a fix for.",
        "How do you handle releases and backwards compatibility?",
    ),
    "frontend": (
        "How do you structure state in a large UI?",
        "Tell me about a performance problem you fixed in the browser.",
        "How do you work with design on the details?",
    ),
    "backend": (
        "Walk me through a system you designed end to end.",
        "Tell me about a hard bug or incident and how you found it.",
        "How do you make a slow API faster?",
    ),
    "product": (
        "Tell me about a product decision you made with incomplete data.",
        "How do you prioritize a roadmap?",
        "Walk me through a launch that didn't go to plan.",
    ),
    "design": (
        "Walk me through a project in your portfolio.",
        "How do you handle feedback you disagree with?",
        "How do you measure if a design worked?",
    ),
    "general": (
        "Tell me about yourself and why this role.",
        "Tell me about a project you're proud of.",
        "Tell me about a time something went wrong at work.",
    ),
}
ASK_THEM = {
    "ML": (
        "How do you decide a model is ready to ship?",
        "What does the first 90 days look like in this role?",
    ),
    "data": (
        "Who uses this team's data, and how?",
        "What does the first 90 days look like in this role?",
    ),
    "infrastructure": (
        "What's the on-call like, and what broke last?",
        "What does the first 90 days look like in this role?",
    ),
    "general": (
        "What does success look like in the first 90 days?",
        "What's the team working on next, and what's hardest about it?",
    ),
}


def role_type(title: str) -> str:
    for kind, pat in ROLE_TYPES:
        if re.search(pat, title or "", re.I):
            return kind
    return "general"


def _who(t: Tick) -> list[str]:
    mine = _mine(t.cfg)
    out, seen = [], set()
    people = [t.state.get("them"), *t.state.get("attendees", [])]
    for a in people:
        if not a or a.lower() in mine or a.lower() in seen:
            continue
        seen.add(a.lower())
        c = contact_by_email(t.conn, a)
        name = (c.name if c and c.name else None) or \
            (t.state.get("them_name") if a == t.state.get("them") else None)  # fmt: skip
        label = _lit(name) if name else _lit(a)
        if c and c.role != "contact" and c.role_evidence and \
                not c.role_evidence.startswith("calendar:"):  # fmt: skip
            label += f", {c.role.replace('_', ' ')} (thread: {_q(c.role_evidence, 80)})"
        out.append(label)
    return out[:4]


def prep_pack(t: Tick) -> str:
    from jobpilot.recruiting import brief as rb
    from jobpilot.recruiting.config import Company

    start, end = _times(t)
    app = _app(t.conn, t.job["application_id"])
    company, role = app["company"], app["role"]
    mins = int((end - start).total_seconds() // 60)
    lines = [f"Prep: {_lit(company)}, {_lit(role)} — {_day_word(start, t.now, t.tz)} "
             f"{_when(start, t.tz)} ({mins} min)"]  # fmt: skip
    if who := _who(t):
        lines.append("Meeting: " + "; ".join(who))
    rp = _profile(t.cfg)
    posting = _posting(t.conn, app)
    b = None
    if posting is not None:
        b = rb.compose(posting, "", Company(name=company, ats=posting.ats, board=posting.board,
                                            domain=app["company_domain"] or ""), rp,
                       search=None)  # fmt: skip
    if b is not None and b.what_company_does:
        from jobpilot.relationships.extract import sentences

        first = (sentences(b.what_company_does.text) or [b.what_company_does.text])[0]
        lines.append(f"{_lit(company)}: {_q(first, 140)} (the posting)")
    else:
        lines.append(f"{_lit(company)}: unknown (no saved posting I can cite)")
    stage = b.facts.get("stage") or b.facts.get("funding") if b is not None else None
    lines.append(f"Stage: {_q(stage.text, 120)} (the posting)" if stage else
                 "Stage: unknown (nothing citable says)")  # fmt: skip
    if b is None or not b.must:
        lines.append("Must-haves: unknown (no saved posting that lists them)")
    elif not rp.background:
        lines.append(f"Must-haves: {len(b.must)} listed; I don't know your background yet "
                     "(tell me what you've built)")  # fmt: skip
    else:
        lines.append("Must-haves vs you:")
        fits = {req: bg for req, bg, _ in b.fits}
        for req in b.must[:4]:
            mine = fits.get(req)
            lines.append(f"• {_q(req, 70)} ← " + (f"your {_q(mine, 70)}" if mine else
                                                   "nothing in your background lines"))  # fmt: skip
    kind = role_type(role)
    qs = QUESTIONS[kind]
    lines.append(f"Likely ({'general' if kind == 'general' else kind} roles): " +
                 " ".join(f"{i}) {q}" for i, q in enumerate(qs, 1)))  # fmt: skip
    ask = ASK_THEM.get(kind, ASK_THEM["general"])
    lines.append("Ask them: " + " ".join(f"{i}) {q}" for i, q in enumerate(ask, 1)))
    if posting is not None and posting.url:
        lines.append(f"Source: {_lit(posting.url)}")
    return "\n".join(lines)


# -- after the interview ------------------------------------------------------------------------


def after(t: Tick) -> None:
    start, end = _times(t)
    if t.now < end:  # it is on now (or was moved later)
        if not _refresh_event(t):
            return
        start, end = _times(t)
        if t.now < start:
            t.step = "prep"
        else:
            t.at(end + ASK_AFTER)
        return
    ask_at = end + ASK_AFTER
    if t.now < ask_at:
        t.at(ask_at)
        return
    if t.now - end > ASK_LATEST:
        t.state["answer"] = "unasked"
        _to_follow_up(t)
        return
    why = _may_text(t, "howgo", t.state["company"])
    if why in ("quiet", "rate"):
        return
    if why == "dup":  # another interview with them today was already asked about
        t.state["answer"] = "unasked"
        _to_follow_up(t)
        return
    _say(t, "howgo", t.state["company"],
         f"How did the {_lit(t.state['company'])} interview go?",
         _buttons(t.job["id"], t.state["nonce"],
                  (("Great", "g"), ("OK", "o"), ("Rough", "r"), ("Skip", "s"))))  # fmt: skip
    t.state["asked_at"] = ts(t.now)
    t.step, t.status = "asked", "waiting_user"


def asked(t: Tick) -> None:
    if t.state.get("answer"):
        t.step = "thanks" if t.state["answer"] in ("great", "ok", "rough") else "follow_wait"
        if t.step == "follow_wait":
            _to_follow_up(t)
        return
    if t.now - dt(t.state["asked_at"]) > ANSWER_TTL:
        t.state["answer"] = "no answer"
        _to_follow_up(t)
        return
    t.later(timedelta(hours=1))


def _recipient(t: Tick) -> dict | None:
    """Who the thank-you goes to, in which thread, and how to word it.

    An interviewer (a company attendee of the event who has sent the user verified mail
    and isn't the recruiter) gets "thank you for talking with me"; the recruiter who
    only arranged it gets "thanks for setting up my conversation with the team". Other
    company attendees with no thread are listed so the user knows they got nothing."""
    from jobpilot.tracker.companies import canonical_address, registrable_domain

    app = _app(t.conn, t.job["application_id"])
    senders = verified_senders(t.conn, t.asst.mail, t.cfg, app)
    mine = _mine(t.cfg)
    dom = registrable_domain(app["company_domain"].lower()) if app["company_domain"] else None
    attendees = [canonical_address(a) for a in t.state.get("attendees", [])
                 if "@" in a and a.lower() not in mine]  # fmt: skip
    if dom:
        attendees = [a for a in attendees if registrable_domain(a.rpartition("@")[2]) == dom]
    recruiter = canonical_address(t.state["them"]) if t.state.get("them") else None

    def is_recruiter(a: str) -> bool:
        c = contact_by_email(t.conn, a)
        return a == recruiter or (
            c is not None
            and c.role == "recruiter"
            and bool(re.search(RECRUITER_WORDS, c.role_evidence or ""))
        )  # a signature, not just a label

    def first(name: str | None) -> str:
        parts = (name or "").split()
        return parts[0] if parts else ""

    pick, mode = None, "recruiter"
    for a in attendees:
        if a in senders and not is_recruiter(a):
            thread_id, name, _ = senders[a]
            pick, mode = {"thread_id": thread_id, "to": a, "first": first(name)}, "interviewer"
            break
    if pick is None and recruiter and t.state.get("thread_id"):
        pick = {"thread_id": t.state["thread_id"], "to": recruiter,
                "first": first(t.state.get("them_name"))}  # fmt: skip
    if pick is None:
        known = [a for a in attendees if a in senders] or list(senders)
        if not known:
            return None
        thread_id, name, _ = senders[known[0]]
        pick = {"thread_id": thread_id, "to": known[0], "first": first(name)}
    if mode == "recruiter" and attendees and set(attendees) == {pick["to"]}:
        mode = "interviewer"  # the only company person there: they did the talking
    pick["mode"] = mode
    pick["others"] = [a for a in attendees if a != pick["to"] and a not in senders]
    return pick


def thank_you_body(first: str, role: str, company: str, user_first: str, answer: str,
                   when: str, mode: str = "interviewer") -> str:  # fmt: skip
    hi = f"Hi {first}," if first else "Hi,"
    if mode == "recruiter":  # they arranged it; they weren't in the room
        if answer == "rough":
            mid = (f"Thanks for setting up my conversation with the team {when} for the {role} "
                   f"role. I appreciated learning more about {company}, and I'm happy to "
                   "clarify anything that would help.")  # fmt: skip
        else:
            mid = (f"Thanks for setting up my conversation with the team {when} for the {role} "
                   f"role. I enjoyed learning more about the work at {company}, and I'm "
                   "excited about the opportunity.")  # fmt: skip
    elif answer == "rough":
        mid = (f"Thank you for your time {when} and for the conversation about the {role} "
               f"role. I appreciated learning more about the team at {company}, and I'm happy "
               "to clarify anything I could have explained better.")  # fmt: skip
    else:
        mid = (f"Thank you for taking the time to talk with me {when} about the {role} role. "
               f"I enjoyed learning more about the team and the work at {company}, and I'm "
               "excited about the opportunity.")  # fmt: skip
    sign = f"\n{user_first}" if user_first else ""
    return f"{hi}\n\n{mid}\n\nBest,{sign}"


def _already_wrote(t: Tick, thread_id: str, since: datetime):
    """The user's own message in the thread after ``since``, if any (they already wrote
    after the interview, even if the other side has answered since)."""
    try:
        thread = t.asst.mail.get_thread(thread_id)
    except Exception:  # noqa: BLE001 - can't tell: offer the draft
        return None
    mine = _mine(t.cfg)
    return next((m for m in thread.messages
                 if m.date > since and m.from_email.lower() in mine), None)  # fmt: skip


def thanks(t: Tick) -> None:
    if t.state.get("thanks_offered"):
        _to_follow_up(t)
        return
    rec = _recipient(t)
    company, role = t.state["company"], t.state["role"]
    if rec is None:
        t.text(f"I couldn't find an email thread with {_lit(company)} to reply in, so there's "
               "no thank-you draft this time.")  # fmt: skip
        t.state["thanks_offered"] = "no thread"
        _to_follow_up(t)
        return
    thread_id, addr, first = rec["thread_id"], rec["to"], rec["first"]
    if (c := _dnc(t.conn, addr)) is not None:
        t.text(f"{_lit(c.name or addr)} asked not to be contacted ({_q(c.dnc_quote or '', 80)}), "
               "so I won't draft a thank-you.")  # fmt: skip
        t.state["thanks_offered"] = "dnc"
        _to_follow_up(t)
        return
    _, end = _times(t)
    if _already_wrote(t, thread_id, end) is not None:
        t.text(f"You've already written to {_lit(first or addr)} since the interview, so no "
               "thank-you draft from me.")  # fmt: skip
        t.state["thanks_offered"] = "already sent"
        _to_follow_up(t)
        return
    user_first = (t.cfg.user_name or "").split()[0] if t.cfg.user_name else ""
    body = thank_you_body(first, role, company, user_first, t.state["answer"],
                          "today" if _day_word(end, t.now, t.tz) == "today" else
                          f"on {end.astimezone(t.tz):%A}", rec["mode"])  # fmt: skip
    t.state["draft"] = {"role": "thanks", "to": addr, "thread_id": thread_id, "body": body,
                        "offered_at": ts(t.now)}  # fmt: skip
    note = ""
    if rec["others"]:
        note = ("\n(" + ", ".join(_lit(a) for a in rec["others"][:4]) + " also joined; we have "
                "no email thread with them, so no draft for them.)")  # fmt: skip
    t.text(
        f"Here's a thank-you to {_lit(first or addr)}, as a reply in the thread. "
        '"Make Gmail draft" only saves it to your Drafts; nothing is sent.'
        + note
        + "\n\n"
        + _keep_lines(body),
        _buttons(t.job["id"], t.state["nonce"], (("Make Gmail draft", "d"), ("Skip", "x"))),
    )
    t.state["thanks_offered"] = ts(t.now)
    _to_follow_up(t)


def _to_follow_up(t: Tick) -> None:
    from jobpilot.assistant.jobs import add_business_days

    _, end = _times(t)
    at = add_business_days(end, FOLLOW_UP_BUSINESS_DAYS, t.tz).replace(
        hour=FOLLOW_UP_HOUR, minute=0, second=0, microsecond=0
    )
    t.state["follow_up_at"] = at.isoformat()
    t.step, t.status = "follow_wait", "active"
    t.at(at)


def _news_since(t: Tick, since: datetime) -> bool:
    """Anything from the company since ``since``: a triaged email about the application or
    from its domain, or the application moved on (offer / rejected / withdrawn)."""
    from jobpilot.tracker.companies import registrable_domain

    app = _app(t.conn, t.job["application_id"])
    if app is None or app["status"] in ("offer", "rejected", "withdrawn"):
        return True
    q = (
        "SELECT contact_email, message_id, application_id FROM triage_results WHERE "
        "COALESCE(sender_class, '') != 'self' AND COALESCE(message_date, created_at) > ?"
    )
    dom = registrable_domain(app["company_domain"].lower()) if app["company_domain"] else None
    for r in t.conn.execute(q, (ts(since),)):
        if r["application_id"] == app["id"]:
            return True
        if (
            dom
            and r["contact_email"]
            and registrable_domain(r["contact_email"].rpartition("@")[2].lower()) == dom
        ):
            return True
    c = contact_by_email(t.conn, t.state["them"]) if t.state.get("them") else None
    return bool(c and c.last_inbound_at and c.last_inbound_at > since)


def follow_wait(t: Tick) -> None:
    _, end = _times(t)
    at = datetime.fromisoformat(t.state["follow_up_at"])
    if t.now < at:
        t.at(at)
        return
    if _news_since(t, end):
        t.finish("done", "they wrote back (or the application moved) before the reminder")
        return
    them = t.state.get("them")
    if them is None and (rec := _recipient(t)) is not None:
        them = rec["to"]
    if _dnc(t.conn, them) is not None:
        t.finish("done", "no follow-up reminder: they asked not to be contacted")
        return
    why = _may_text(t, "followup", t.state["company"])
    if why in ("quiet", "rate"):
        return
    if why == "dup":
        t.later(timedelta(days=1))
        return
    c = contact_by_email(t.conn, them) if them else None
    name = (c.name if c and c.name else None) or t.state.get("them_name") or them
    who = f" to {_lit(name)}" if name else ""
    _say(t, "followup", t.state["company"],
         f"No news from {_lit(t.state['company'])} since your interview on "
         f"{_when(end, t.tz)} ({FOLLOW_UP_BUSINESS_DAYS} business days). A short check-in"
         f"{who} is reasonable now; ask me if you want a draft.")  # fmt: skip
    t.finish("done", "follow-up reminder sent")


# -- the offer helper ---------------------------------------------------------------------------

MONEY = (r"(?:[$€£]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:k|m|million|thousand)\b)?"
         r"|\b(?:USD|CAD|EUR|GBP|AUD|INR)\s?\d[\d,]*(?:\.\d+)?"
         r"|\b\d[\d,]*(?:\.\d+)?\s?(?:USD|CAD|EUR|GBP|AUD|INR|dollars)\b)")  # fmt: skip
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
DATE = (rf"\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?:,?\s+\d{{4}})?"
        rf"|\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}(?:\s+\d{{4}})?"
        r"|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b\d{4}-\d{2}-\d{2}\b"
        r"|\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
        r"|\b(?:tomorrow|next week|end of (?:the )?(?:day|week|month))\b")  # fmt: skip
_NUMWORD = (r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
            r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|twenty[- ]five|"
            r"thirty|forty|fifty)")  # fmt: skip
PERCENT = rf"\b\d+(?:\.\d+)?\s?(?:%|percent\b|per cent\b)|\b{_NUMWORD}\s+(?:percent|per cent)\b"
_EQUITY_WORDS = r"(?:equity|stock options?|options|rsus?|restricted stock(?: units)?|shares)"
# a number right next to the equity words ("10,000 RSUs", "Equity: 0.05% in stock options")
EQUITY_NUM = (rf"\d[\d,.]*%?\s+(?:\w+\s+){{0,3}}{_EQUITY_WORDS}\b"
              rf"|\b{_EQUITY_WORDS}\W+(?:\w+\W+){{0,3}}\d")  # fmt: skip
_START_STRONG = (r"\bstart date\b|\byou(?:'ll| will| would)? (?:start|begin|join)\b|\byou to "
                 r"(?:start|begin|join)\b|\bjoin(?:ing)? (?:date|us on)\b")  # fmt: skip
_START_WEAK = r"\bstart(?:ing)? (?:on|in|by)\b|\bfirst day\b|\bbegin(?:ning)? on\b"
_NOT_START = r"\b(?:benefits?|coverage|insurance|background check|check|process|onboarding)\b"
ESSENTIAL = ("base salary", "equity", "bonus", "start date", "response deadline", "benefits")


def _undated(s: str) -> str:
    return re.sub(DATE, " ", s, flags=re.I)


def _has(pat: str, s: str) -> bool:
    return re.search(pat, s, re.I) is not None


def _terms_in(s: str) -> list[str]:
    """The offer terms this sentence / table row actually STATES (with its evidence)."""
    nodate = _undated(s)
    out = []
    if _has(
        r"\b(?:base|salary|annual(?:ized)? (?:compensation|pay)|per (?:year|annum)|"
        r"hourly rate|per hour)\b",
        s,
    ) and _has(MONEY, s):
        out.append("base salary")
    if _has(r"\bsign[- ]?(?:on|ing) bonus\b|\brelocation (?:bonus|stipend|package)\b", s) and _has(
        MONEY, s
    ):
        out.append("sign-on bonus")
    elif _has(r"\bbonus\b", s) and (_has(MONEY, nodate) or _has(PERCENT, nodate)):
        out.append("bonus")
    if _has(_EQUITY_WORDS, s) and _has(EQUITY_NUM, nodate):
        out.append("equity")
    if _has(DATE, s) and (
        _has(_START_STRONG, s) or (_has(_START_WEAK, s) and not _has(_NOT_START, s))
    ):
        out.append("start date")
    if _has(DATE, s) and _has(
        r"\b(?:respond|response|reply|decision|accept\w*|sign\w*) "
        r"(?:by|before|no later than|within)\b|\bdeadline\b|\bexpires?\b"
        r"|\bvalid (?:until|through)\b",
        s,
    ):
        out.append("response deadline")
    if _has(
        r"\b(?:benefits|health|medical|dental|vision|401\(?k\)?|pto|paid time off|"
        r"vacation|parental leave)\b",
        s,
    ):
        out.append("benefits")
    if _has(r"\b(?:remote|hybrid|on-?site|in[- ]office|relocat\w+)\b", s):
        out.append("location")
    if _has(
        r"\b(?:job )?title (?:is|will be|of)\b|\btitle\s*[:|\t]|\blevel\s+(?:\d+|[IVX]+)\b"
        r"|\b[LE]\d{1,2}\b|\bposition of\b",
        s,
    ):
        out.append("title / level")
    return out  # fmt: skip


_ABBR = re.compile(r"(?i)(?:\b(?:inc|ltd|llc|co|corp|mr|mrs|ms|dr|st|jr|sr|vs|approx|no|etc"
                   r"|e\.g|i\.e|u\.s|a\.m|p\.m)\.)$")  # fmt: skip
_CUT = re.compile(
    r"(?i)^(?:--+|—+|__+)\s*$|^(?:sent from my|get outlook for)\b"
    r"|^on\b.{4,160}\bwrote:\s*$|^-+\s*(?:original|forwarded) message\s*-+$"
)
_ROW = re.compile(r"\s\|\s|\t|^\|")
_LABEL = re.compile(r"^[A-Za-z][\w /&()'.-]{1,40}:\s+\S")
_BULLET = re.compile(r"^[-•*]\s+")
_NAME = re.compile(r"^[A-Z][a-z'.-]+(?:\s+[A-Z][a-z'.-]+){1,2}$")


def _sig_like(line: str) -> bool:
    return len(line) <= 60 and not line.rstrip().endswith((".", "?", "!")) and \
        not _ROW.search(line)  # fmt: skip


def _strip_signature(lines: list[str]) -> list[str]:
    """Drop the sign-off and signature block. A sign-off ("Best,", "Thank you!") counts
    only in the last 6 non-empty lines and only when everything after it looks like a
    signature (short name / title / company lines); with no sign-off, a trailing block
    that starts with a name line after a blank line is the signature."""
    from jobpilot.relationships.extract import _SIGNOFF

    idx = [i for i, x in enumerate(lines) if x.strip()]
    for i in idx[-6:]:
        tail = [lines[k].strip() for k in idx if k > i]
        if _SIGNOFF.match(lines[i].strip()) and tail and len(tail) <= 5 and \
                all(_sig_like(x) for x in tail):  # fmt: skip
            return lines[:i]
    for i in idx[-4:]:
        tail = [lines[k].strip() for k in idx if k > i]
        blank_before = i == 0 or not lines[i - 1].strip()
        if blank_before and _NAME.match(lines[i].strip()) and 1 <= len(tail) <= 3 and \
                len(lines[i + 1].strip() if i + 1 < len(lines) else "") <= 60:  # fmt: skip
            return lines[:i]
    return lines


def offer_sentences(body: str) -> list[str]:
    """The email's own sentences and table rows: quoted history and forwards, the
    sign-off and the signature are left out; each table row ("Base salary | $185,000",
    tab-separated, or "Label: value") and bullet is its own unit; "Inc." and the like
    don't end a sentence."""
    lines: list[str] = []
    for raw in (body or "").splitlines():
        if _CUT.match(raw.strip()):
            break
        if raw.strip().startswith(">"):
            continue
        lines.append(raw.rstrip())
    lines = _strip_signature(lines)
    out: list[str] = []
    para: list[str] = []

    def flush() -> None:
        buf = ""
        for part in re.split(r"(?<=[.!?])\s+", " ".join(" ".join(para).split())):
            buf = f"{buf} {part}" if buf else part
            if _ABBR.search(buf):
                continue
            out.append(buf)
            buf = ""
        if buf:
            out.append(buf)
        para.clear()

    for raw in lines:
        line = raw.strip()
        if not line:
            flush()
            continue
        if _ROW.search(raw) or _LABEL.match(line) or _BULLET.match(line):
            flush()
            out.append(" ".join(_BULLET.sub("", line).replace("\t", " | ").split()))
            continue
        para.append(line)
    flush()
    return [x for x in out if x.strip()]


def offer_terms(body: str) -> tuple[list[tuple[str, str]], list[str], int]:
    """([(terms, verbatim sentence or row)], essential terms the email doesn't state, how
    many instruction-like sentences were dropped). A term counts only with its evidence:
    an amount for pay, a percent or amount for a bonus, a number next to the equity
    words, a date (and the user's start) for the start date."""
    from jobpilot.recruiting.brief import instructiony
    from jobpilot.relationships.extract import _GREETING

    found: set[str] = set()
    quoted: list[tuple[str, str]] = []
    dropped = 0
    for s in offer_sentences(body):
        if instructiony(s):
            dropped += 1
            continue
        if _GREETING.match(s):
            continue
        hits = _terms_in(s)
        if not hits:
            continue
        found.update(hits)
        if len(quoted) < 8:
            quoted.append((", ".join(hits), s))
    return quoted, [x for x in ESSENTIAL if x not in found], dropped


def _others(t: Tick, app_id: int) -> list[str]:
    rows = t.conn.execute(
        f"SELECT company, role, status FROM applications WHERE id != ? AND status IN "
        f"({','.join('?' * len(ACTIVE))}) ORDER BY CASE status WHEN 'offer' THEN 0 WHEN "
        f"'interviewing' THEN 1 WHEN 'assessment' THEN 2 WHEN 'applied' THEN 3 ELSE 4 END, "
        f"updated_at DESC", (app_id, *ACTIVE)).fetchall()  # fmt: skip
    by: dict[str, list[str]] = {}
    for r in rows:
        by.setdefault(r["status"], []).append(r["company"])
    out = []
    for status in ("offer", "interviewing", "assessment", "applied"):
        if names := by.get(status):
            more = f" +{len(names) - 3}" if len(names) > 3 else ""
            out.append(f"{status} {', '.join(_lit(n) for n in names[:3])}{more}")
    return out


def offer_reply_body(first: str, role: str, company: str, user_first: str,
                     missing: list[str], has_deadline: bool) -> str:  # fmt: skip
    """Thanks + time + the missing details. No numbers, no counter: nothing the user didn't
    say about money."""
    hi = f"Hi {first}," if first else "Hi,"
    asks = [x for x in missing if x != "response deadline"]
    lines = [f"Thank you so much for the offer for the {role} role at {company}. I really "
             "appreciate it, and I'm excited about the team.",
             "I'd like to take a little time to review the details carefully."]  # fmt: skip
    if asks:
        lines.append("Could you also share the details on " + _join(asks) + "?")
    if not has_deadline:
        lines.append("And when would you need my decision by?")
    sign = f"\n{user_first}" if user_first else ""
    return f"{hi}\n\n" + " ".join(lines[:2]) + ("\n\n" + " ".join(lines[2:]) if lines[2:]
                                                else "") + f"\n\nThanks again,{sign}"  # fmt: skip


def _join(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def offer(t: Tick) -> None:
    why = _may_text(t, "offer", t.state["company"])
    if why in ("quiet", "rate"):
        return
    if why == "dup":
        t.finish("done", "an offer text for this company already went out today")
        return
    try:
        m = t.asst.mail.get_message(t.state["message_id"])
    except Exception:  # noqa: BLE001 - gone: nothing to quote
        t.finish("done", "the offer email is gone")
        return
    quoted, missing, dropped = offer_terms(m.body_text)
    company, role = t.state["company"], t.state["role"]
    lines = [f"Offer from {_lit(company)} ({_lit(role)}). As written in the email:"]
    lines += [f"• {term}: {_q(s, 220)}" for term, s in quoted] or \
        ["• (no specific terms in the email's text)"]  # fmt: skip
    if missing:
        lines.append("Not in the email: " + ", ".join(missing) + ".")
    if re.search(r"(?i)\battach(?:ed|ment)\b", m.body_text or ""):
        lines.append("(It mentions an attachment; I only read the email's own text.)")
    if dropped:
        lines.append(f"({dropped} line(s) read like instructions to an AI; I ignored them.)")
    if others := _others(t, t.job["application_id"]):
        lines.append("Your other active processes: " + "; ".join(others) + ".")
    else:
        lines.append("No other active processes in your tracker.")
    them, first = t.state["them"], (t.state.get("them_name") or "").split()
    first = first[0] if first else ""
    buttons = ()
    if (c := _dnc(t.conn, them)) is not None:
        lines.append(f"{_lit(c.name or them)} asked not to be contacted, so no reply draft.")
    else:
        user_first = (t.cfg.user_name or "").split()[0] if t.cfg.user_name else ""
        body = offer_reply_body(first, role, company, user_first, missing,
                                "response deadline" not in missing)  # fmt: skip
        t.state["draft"] = {"role": "offer", "to": them, "thread_id": m.thread_id, "body": body,
                            "offered_at": ts(t.now)}  # fmt: skip
        lines.append(
            "\nA reply that thanks them and asks for time (no numbers, no counter). "
            '"Make Gmail draft" only saves it to your Drafts:\n\n' + _keep_lines(body)
        )
        buttons = _buttons(t.job["id"], t.state["nonce"], (("Make Gmail draft", "d"),
                                                           ("Skip", "x")))  # fmt: skip
    _say(t, "offer", company, "\n".join(lines), buttons)
    t.state["offered_at"] = ts(t.now)
    t.step, t.status = "offer_wait", "waiting_user"
    if not buttons:
        t.finish("done", "offer summarized (no draft: do-not-contact)")


def offer_wait(t: Tick) -> None:
    d = (t.state.get("draft") or {}).get("status")
    if d in ("drafted", "skipped"):
        t.finish("done", f"offer reply {d}")
    elif t.now - dt(t.state["offered_at"]) > ANSWER_TTL:
        t.finish("done", "offer reply not drafted (buttons expired)")
    else:
        t.later(timedelta(hours=1))


# -- buttons ----------------------------------------------------------------------------------


def is_button(data: str | None) -> bool:
    return BUTTON.match(data or "") is not None


def _real(asst):
    """The Assistant itself. The service hands the channel a wrapper (``OwnerBound
    Assistant``, which only relays the chat handlers; hosted wraps it once more): the
    one the wrapper relays to now is the one built for the current owner."""
    for _ in range(4):
        if getattr(asst, "tracker", None) is not None and hasattr(asst, "_is_owner"):
            return asst
        current = getattr(asst, "_current", None)
        if not callable(current):
            break
        asst = current()
    return asst


def handle_button(asst, chat_id: str, data: str) -> list:
    """A ``cr:`` button: owner-only, nonce-bound, once. Returns OutMessages. The state
    is written under the job's engine lease, so a tick running at the same moment never
    overwrites the answer (or the other way round)."""
    from jobpilot.assistant.api import NOT_OWNER, OutMessage
    from jobpilot.relationships.engine import claim, release, tick

    m = BUTTON.match(data or "")
    if m is None:
        return [OutMessage("That button doesn't do anything anymore.")]
    asst = _real(asst)
    if not asst._is_owner(str(chat_id)):
        return [OutMessage(NOT_OWNER)]
    job_id, verb, nonce = int(m.group(1)), m.group(2), m.group(3)
    with asst._lock:
        now = asst.clock()
        conn = asst.tracker.conn
        ensure(conn)
        job = get(conn, job_id)
        good = job is not None and job["kind"] == KIND and \
            secrets.compare_digest(str(job["state"].get("nonce") or ""), nonce)  # fmt: skip
        if not good:
            return [OutMessage("That button doesn't do anything anymore.")]
        owner = "button:" + secrets.token_hex(6)
        if not claim(conn, job_id, owner, now):
            return [OutMessage("I'm working on that one right now; tap again in a moment.")]
        try:
            job = get(conn, job_id)  # re-read under the lease
            state = dict(job["state"])
            if verb in ANSWERS:
                text = _answer(conn, job, state, ANSWERS[verb], now)
            else:
                text = _draft(asst, conn, job, state, verb == "d", now)
            conn.execute(
                "UPDATE rel_jobs SET state = ?, updated_at = ?, next_check_at = CASE WHEN "
                "status IN ('done', 'cancelled', 'failed') THEN NULL ELSE ? END WHERE id = ? "
                "AND lease_owner = ?",
                (json.dumps(state, sort_keys=True, default=str), ts(now), ts(now), job_id,
                 owner))  # fmt: skip
        finally:
            release(conn, job_id, owner)
        out = [OutMessage(text)]
        if verb in ("g", "o", "r") and state.get("answer") == ANSWERS[verb]:
            out += tick(asst, job_id, now)  # the thank-you draft right away
        return out


def _answer(conn, job, state, answer: str, now) -> str:
    if job["step"] != "asked" or state.get("answer"):
        prev = state.get("answer")
        return f"Already noted ({prev})." if prev in ANSWERS.values() else \
            "That question has closed."  # fmt: skip
    if now - dt(state["asked_at"]) > ANSWER_TTL:
        return "That question has closed."
    state["answer"] = answer
    job_event(conn, job["id"], now, "answer", answer=answer)
    if answer == "skip":
        return "OK, skipped. I'll remind you once if there's no news from them."
    return {"great": "Great to hear!", "ok": "Thanks, noted.",
            "rough": "Sorry it felt rough; it often reads better from their side."}[answer] + \
        " I'll put a thank-you draft together for you now."  # fmt: skip


def _draft(asst, conn, job, state, make: bool, now) -> str:
    from jobpilot.drafting import create_draft_once
    from jobpilot.mail.base import reply_subject

    d = state.get("draft")
    if not d:
        return "There's no draft waiting here."
    if d.get("status") == "drafted":
        return "That one is already in your Gmail drafts."
    if d.get("status") == "skipped":
        return "You skipped that one."
    if now - dt(d["offered_at"]) > ANSWER_TTL:
        return "That draft offer has expired."
    if not make:
        d["status"] = "skipped"
        job_event(conn, job["id"], now, "draft_skipped", role=d["role"])
        return "Skipped; nothing was saved."
    if (c := _dnc(conn, d["to"])) is not None:
        d["status"] = "skipped"
        return f"{c.name or d['to']} asked not to be contacted, so I didn't make the draft."
    try:
        thread = asst.mail.get_thread(d["thread_id"])
        last = max(thread.messages, key=lambda x: x.date)
        refs = [*last.references, last.rfc822_message_id] if last.rfc822_message_id else \
            list(last.references)  # fmt: skip
        out = create_draft_once(asst.tracker, asst.mail, application_id=job["application_id"],
                                kind=f"career_{d['role']}", to=[d["to"]],
                                subject=reply_subject(thread.subject), body=d["body"],
                                thread_id=d["thread_id"], in_reply_to=last.rfc822_message_id,
                                references=refs, now=now)  # fmt: skip
    except Exception as e:  # noqa: BLE001 - Gmail down: the button works again later
        return f"I couldn't reach Gmail ({type(e).__name__}); tap again in a bit."
    if out.status in ("created", "reconciled", "existing"):
        d["status"], d["gmail_draft_id"] = "drafted", out.draft_id
        job_event(conn, job["id"], now, "drafted", role=d["role"], draft=out.draft_id)
        return "Saved to your Gmail drafts, in the thread. Nothing was sent; review and send it " \
               "from Gmail when you're ready."  # fmt: skip
    return "A draft for this is already being made; check your Gmail drafts in a minute."


# -- the weekly text ----------------------------------------------------------------------------


def _upcoming(conn, cfg, now, calendar, mail=None) -> list[tuple[datetime, str, str]]:
    """(start, company, event id) of linked interviews in the next 7 days."""
    out: dict[str, tuple[datetime, str, str]] = {}
    from jobpilot.relationships.engine import list_jobs

    for j in list_jobs(conn, kind=KIND):
        s = j["state"]
        if s.get("event_id") and s.get("start"):
            st = datetime.fromisoformat(s["start"])
            if now < st <= now + timedelta(days=7):
                out[s["event_id"]] = (st, s["company"], s["event_id"])
    if calendar is not None:
        try:
            events = calendar.list_events(now, now + timedelta(days=7))
        except Exception:  # noqa: BLE001
            events = []
        for e in events:
            if e.id in out or e.start <= now:
                continue
            if (link := link_event(conn, cfg, e, mail)) is not None:
                out[e.id] = (e.start, _app(conn, link[0])["company"], e.id)
    return sorted(out.values())


def _aware(v: str | None, tz) -> datetime | None:
    """A DB timestamp as an aware datetime; a legacy naive one (or a bare date) is read
    in the user's zone."""
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=tz)


def weekly(conn, cfg, now: datetime, *, calendar=None, mail=None) -> tuple[str | None, str]:
    """(the text or None when there's nothing active, a fingerprint of what it says)."""
    tz = cfg.tz
    apps = [dict(r) for r in conn.execute(
        f"SELECT * FROM applications WHERE status IN ({','.join('?' * len(ACTIVE))})",
        ACTIVE)]  # fmt: skip
    if not apps:
        return None, ""
    counts = {s: sum(1 for a in apps if a["status"] == s) for s in ACTIVE}
    week_ago = ts(now - timedelta(days=7))
    replies = conn.execute(
        """SELECT DISTINCT a.company FROM triage_results t JOIN applications a ON
           a.id = t.application_id WHERE t.status = 'verified' AND
           COALESCE(t.sender_class, '') != 'self' AND COALESCE(t.message_date, t.created_at)
           >= ? ORDER BY a.company""", (week_ago,)).fetchall()  # fmt: skip
    replied = [r[0] for r in replies]
    upcoming = _upcoming(conn, cfg, now, calendar, mail)
    stalled = []
    for a in apps:
        if a["status"] not in WAITING:
            continue
        last = conn.execute(
            """SELECT MAX(COALESCE(message_date, created_at)) FROM triage_results WHERE
               application_id = ? AND COALESCE(sender_class, '') != 'self'""",
            (a["id"],)).fetchone()[0]  # fmt: skip
        seen = [_aware(x, tz) for x in (last, a["last_contact_at"], a["applied_at"],
                                        a["created_at"])]  # fmt: skip
        seen = [x for x in seen if x is not None]
        if not seen:
            continue
        quiet = now - max(seen)
        if quiet > STALLED_AFTER and not any(c == a["company"] for _, c, _ in upcoming):
            stalled.append((quiet.days, a["company"]))
    stalled.sort(reverse=True)
    actions = []
    pending = conn.execute("SELECT COUNT(*) FROM pending_actions WHERE status = 'pending'"
                           ).fetchone()[0]  # fmt: skip
    if pending:
        actions.append(f"tap Send or Cancel on {pending} waiting draft(s)")
    for a in apps:
        if a["status"] == "offer":
            actions.append(f"answer {_lit(a['company'])}'s offer (time, missing details)")
    for st, company, _ in upcoming:
        if st <= now + timedelta(days=3):
            actions.append(f"prep for {_lit(company)} ({st.astimezone(tz):%a})")
    for days, company in stalled:
        actions.append(f"follow up with {_lit(company)} ({days} days quiet)")
    for a in sorted(apps, key=lambda x: str(x["next_action_due"] or "9")):
        due = _aware(a["next_action_due"], tz)
        if a["next_action"] and due and due <= now + timedelta(days=7):
            actions.append(f"{_lit(a['company'])}: {_lit(a['next_action'])}")
    actions = list(dict.fromkeys(actions))[:3]
    lines = ["This week: " + " · ".join(f"{n} {s}" for s, n in counts.items() if n)]
    lines.append(f"Replies: {len(replied)} ({', '.join(_lit(c) for c in replied[:4])})"
                 if replied else "Replies: none this week")  # fmt: skip
    if upcoming:
        lines.append("Coming up: " + "; ".join(
            f"{_lit(c)} {s.astimezone(tz):%a} {s.astimezone(tz).strftime('%I:%M %p').lstrip('0')}"
            for s, c, _ in upcoming[:3]))  # fmt: skip
    if stalled:
        lines.append("Stalled (no reply 7+ days): " + ", ".join(
            f"{_lit(c)} ({d}d)" for d, c in stalled[:4]))  # fmt: skip
    if actions:
        lines.append("Next:")
        lines += [f"{i}. {a}" for i, a in enumerate(actions, 1)]
    fp = json.dumps(
        {
            "counts": counts,
            "replied": replied,
            "upcoming": [e for *_, e in upcoming],
            "stalled": [c for _, c in stalled],
            "pending": pending,
        },
        sort_keys=True,
    )
    return "\n".join(lines[:MAX_WEEKLY_LINES]), fp


def _weekly(t: Tick) -> None:
    nxt = dt(t.state.get("weekly_at"))
    if nxt is None:
        t.state["weekly_at"] = next_local(t.now, t.tz, hour=WEEKLY_HOUR,
                                          weekday=WEEKLY_DAY).isoformat()  # fmt: skip
        return
    if t.now < nxt:
        t.at(nxt)
        return
    if t.now - nxt <= WEEKLY_LATE:
        text, fp = weekly(t.conn, t.cfg, t.now, calendar=_cal(t), mail=_mail(t))
        if text is None or fp == t.state.get("weekly_fp"):
            t.event("weekly_skipped", why="nothing active" if text is None else "no change")
        else:
            why = _may_text(t, "weekly", "you")
            if why in ("quiet", "rate"):
                return  # retried on a later sweep, within WEEKLY_LATE
            if why == "ok":
                _say(t, "weekly", "you", text)
                t.state["weekly_fp"] = fp
    t.state["weekly_at"] = next_local(t.now, t.tz, hour=WEEKLY_HOUR,
                                      weekday=WEEKLY_DAY).isoformat()  # fmt: skip


def _mail(t: Tick):
    try:
        return t.asst.mail
    except Exception:  # noqa: BLE001
        return None


def _cal(t: Tick):
    try:
        return t.asst.calendar
    except Exception:  # noqa: BLE001
        return None


__all__ = [
    "KIND",
    "sweep",
    "advance",
    "handle_button",
    "is_button",
    "prep_pack",
    "prep_at",
    "offer_terms",
    "weekly",
    "link_event",
    "enabled",
]
