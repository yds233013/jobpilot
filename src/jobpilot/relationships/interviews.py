"""J-REL ``interview``: an interview, end to end.

    detected ──> scheduling (a schedule_meeting job offers free times; she picks; the
       │          invite is proposed; every email/invite waits for the user's tap)
       ├──> watch_calendar (a booking link, the user's own draft, or no schedule_meeting:
       │          we only watch the calendar)
       └──> booked ──(day before)──> prep brief ──(after it ends)──> after
                                                   thank-you draft + tracker update ──> done

Detection is the pipeline's verified triage (label ``interview_invite`` from a sender
Gmail verified); an unverified invite starts nothing (the notify alert already flags it).
The calendar is the truth once something is booked: a moved event moves the brief and
the thank-you, a deleted or declined one ends the job. Scheduling itself is NOT rebuilt:
it is a Phase 8 ``schedule_meeting`` job (its reader, provenance checks, nudge rules
and reschedule button), which this job follows (also across "Find new times").
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from jobpilot.relationships.engine import Tick, by_key, create, next_local
from jobpilot.relationships.store import contact_by_email, dt, facts, ts

DETECT_MAX_AGE = timedelta(days=10)
SWEEP_EVERY = timedelta(minutes=10)
WATCH_LIMIT = timedelta(days=21)  # no interview on the calendar by then: stop watching
BOOKED_POLL = timedelta(hours=2)
THANKS_AFTER = timedelta(hours=1)  # after the end; the draft expires 24 h after proposal
BRIEF_HOUR = 17  # the brief arrives at 5 PM local the day before
DEFAULT_MINUTES = 30
_MINUTES = re.compile(r"(?i)\b(\d{2,3})[\s-]*(?:min(?:ute)?s?)\b")
_HOURS = re.compile(r"(?i)\b(one|1|an)[\s-]*hour\b|\b(two|2)[\s-]*hours?\b|\b(1\.5|90)\b")


def duration_from(text: str) -> int | None:
    if m := _MINUTES.search(text or ""):
        n = int(m.group(1))
        return n if 15 <= n <= 180 else None
    if m := _HOURS.search(text or ""):
        return 60 if m.group(1) else 120 if m.group(2) else 90
    return None


# -- detection -------------------------------------------------------------------------------


def sweep(t: Tick) -> None:
    """Create one interview job per invite thread (verified triage, recent)."""
    from jobpilot.tracker.companies import canonical_address

    conn = t.conn
    since = ts(t.now - DETECT_MAX_AGE)
    # an invite, or (2026-11-06, horizon failure type 2) a reply to the user's approved
    # cold outreach that asks to talk: triage reads those as a networking/recruiter reply
    # needing a scheduling answer, and with no application yet nothing else picks them up
    rows = conn.execute(
        f"""SELECT t.*, a.company AS app_company, a.role AS app_role, a.status AS app_status
           FROM triage_results t LEFT JOIN applications a ON a.id = t.application_id
           WHERE (t.label = 'interview_invite' OR (t.label IN
                  ({", ".join("?" * len(OUTREACH_REPLY_LABELS))})
                  AND t.action_needed = 'reply_schedule'))
           AND t.status = 'verified'
           AND t.sender_auth = 'verified' AND COALESCE(t.sender_class, '') != 'self'
           AND COALESCE(t.message_date, t.created_at) >= ? ORDER BY t.message_date, t.id""",
        (*OUTREACH_REPLY_LABELS, since),
    ).fetchall()
    for r in rows:
        if r["app_status"] in ("rejected", "withdrawn"):
            continue
        thread = r["thread_id"] or r["message_id"]
        if by_key(conn, f"interview:{thread}") is not None:
            continue
        try:
            m = t.asst.mail.get_message(r["message_id"])
        except Exception:  # noqa: BLE001 - gone from Gmail: nothing to schedule
            continue
        outreach = None
        if not (r["label"] == "interview_invite" and _trusted(t, r, m)):
            # a look-alike or unknown employer: the user decides; unless it answers the
            # user's own approved outreach (they wrote first, with a tap)
            outreach = _outreach_reply(t, r, m)
            if outreach is None:
                continue
        company = r["app_company"] or r["company"] or (outreach or {}).get("company") or ""
        role = r["app_role"] or r["role"] or (outreach or {}).get("role_title") or ""
        state = {"invite_id": m.id, "company": company, "role": role,
                 "recruiter": m.from_email.lower(), "recruiter_name": m.from_name,
                 "minutes": duration_from(m.body_text), "triage_id": r["id"]}  # fmt: skip
        app_id = r["application_id"]
        if outreach is not None:
            state |= {"source": "outreach", "outreach_draft_id": outreach["id"]}
            app_id = app_id if r["decision"] == "applied" else None  # only a suggestion
        create(conn, kind="interview", key=f"interview:{thread}",
               title=f"{company or m.from_email} interview".strip(), step="start", now=t.now,
               contact=canonical_address(m.from_email), thread_id=m.thread_id,
               application_id=app_id, state=state)  # fmt: skip
    t.later(SWEEP_EVERY)


OUTREACH_REPLY_LABELS = ("networking_reply", "recruiter_outreach", "interview_invite")
# the reply itself must ask to talk (deterministic, on top of the triage's reading) ...
ASKS_TO_TALK = re.compile(
    r"(?i)\bwhat\s+times?\b|\bwhich\s+times?\b|\btimes?\s+(?:that\s+)?works?\b|"
    r"\byour\s+availability\b|\bwhen\s+(?:are|would|will)\s+you\s+(?:be\s+)?(?:free|available)|"
    r"\b(?:are|would)\s+you\s+(?:be\s+)?(?:free|available)\b|"
    r"\b(?:set\s+up|schedule|find|book|grab)\s+(?:a|some)\s+(?:time|call|chat|meeting)\b|"
    r"\bhop\s+on\s+a\s+call\b|\b(?:quick|short|\d{2}[\s-]*min(?:ute)?s?)\s+(?:call|chat)\b|"
    r"\binterview\s+(?:you|with\s+us)\b"
)
# ... and not be a no ("we'll keep your note on file" asks nothing either)
NOT_MOVING = re.compile(
    r"(?i)\bother\s+candidates\b|\bnot\s+(?:be\s+)?moving\s+(?:forward|ahead)\b|"
    r"\bwon'?t\s+be\s+(?:moving|proceeding)\b|\bdecided\s+not\s+to\b|\bnot\s+hiring\b|"
    r"\b(?:role|position)\s+(?:has\s+been|was|is)\s+(?:filled|closed)\b"
)


def _outreach_reply(t: Tick, r, m) -> dict | None:
    """The approved outreach email ``m`` answers when it is a Gmail-verified reply in
    that outreach's thread from its recipient (or a colleague at their company domain)
    that asks to talk and isn't a no; else None. Someone else's thread, a "thanks!", a
    rejection, or a do-not-contact person starts nothing."""
    from jobpilot.recruiting import followup

    if m.sender_auth != "verified" or r["label"] == "rejection":
        return None
    body = m.body_text or ""
    if NOT_MOVING.search(body) or not ASKS_TO_TALK.search(body):
        return None
    c = contact_by_email(t.conn, m.from_email)
    if c is not None and c.do_not_contact:
        return None
    try:
        thread = t.asst.mail.get_thread(m.thread_id)
    except Exception:  # noqa: BLE001 - gone from Gmail: nothing to schedule
        return None
    return followup.outreach_in_thread(
        t.conn, thread, sender=m.from_email, self_addresses=t.cfg.self_addresses, before=m.date
    )


def _trusted(t: Tick, r, m) -> bool:
    """Only an invite from a tracked employer starts anything by itself: triage that
    auto-applied it (a Gmail-verified person at the company's domain), or a sender at an
    application's recorded domain. Anything else is left to the user (notify alerts)."""
    from jobpilot.tracker.companies import registrable_domain

    if m.sender_auth != "verified":
        return False
    if r["application_id"] and r["decision"] == "applied":
        return True
    dom = registrable_domain(m.from_email.rpartition("@")[2].lower())
    return t.conn.execute("SELECT 1 FROM applications WHERE lower(company_domain) = ? AND "
                          "status NOT IN ('rejected', 'withdrawn')", (dom,)).fetchone() \
        is not None  # fmt: skip


# -- the item job ------------------------------------------------------------------------------


def _name(t: Tick) -> str:
    n = (t.state.get("recruiter_name") or "").split()
    return n[0] if n else t.state["recruiter"]


def advance(t: Tick) -> None:
    if t.now - dt(t.job["created_at"]) > timedelta(days=45) and t.step != "thanks_wait":
        t.finish("done", "closed after 45 days")
        return
    for _ in range(3):  # a step may unlock the next one in the same tick
        before = t.step
        {
            "start": start,
            "scheduling": scheduling,
            "watch_calendar": watch_calendar,
            "booked": booked,
            "after": after,
            "thanks_wait": thanks_wait,
        }[t.step](t)
        if t.step == before or t.status in ("done", "cancelled", "failed"):
            return


def _thread(t: Tick):
    return t.asst.mail.get_thread(t.job["thread_id"])


def _event_match(t: Tick, e) -> bool:
    """Is this calendar event the interview? Anyone can put an event on your calendar,
    so a title alone ("Acme interview - confirm here") never counts unless you accepted
    it; otherwise the recruiter, or someone at the recruiter's own (non-free-mail)
    domain, must be on it."""
    from jobpilot.tracker.companies import classify_sender, registrable_domain

    if e.status == "cancelled" or e.all_day:
        return False
    who = {a.lower() for a in e.attendees}
    recruiter = t.state["recruiter"].lower()
    if recruiter in who:
        return True
    if classify_sender(recruiter) == "employer":
        dom = registrable_domain(recruiter.rpartition("@")[2])
        if any(registrable_domain(a.rpartition("@")[2]) == dom for a in who):
            return True
    company = (t.state.get("company") or "").lower()
    return e.my_response == "accepted" and bool(company) and len(company) >= 3 \
        and company in (e.summary or "").lower() \
        and "interview" in (e.summary or "").lower()  # fmt: skip


def _find_on_calendar(t: Tick):
    events = t.asst.calendar.list_events(t.now, t.now + timedelta(days=45))
    hits = [e for e in events if _event_match(t, e) and e.end > t.now]
    return min(hits, key=lambda e: e.start) if hits else None


def _book(t: Tick, e, source: str) -> None:
    if e.my_response == "declined":
        t.text(f"You declined the {t.state.get('company') or ''} interview invite on your "
               "calendar, so I've stopped tracking it.".replace("  ", " "))  # fmt: skip
        t.finish("cancelled", "you declined the invite")
        return
    t.state["booked"] = {"event_id": e.id, "start": e.start.isoformat(),
                         "end": e.end.isoformat(), "title": e.summary, "source": source,
                         "attendees": list(e.attendees)}  # fmt: skip
    t.step, t.status = "booked", "active"
    t.event("booked", event_id=e.id, start=e.start.isoformat(), source=source)


def start(t: Tick) -> None:
    _start(t)
    if t.state.get("source") == "outreach" and not t.job.get("application_id") and \
            not t.state.get("card_offered"):  # fmt: skip
        _offer_tracker_card(t)


def _offer_tracker_card(t: Tick) -> None:
    """A reply to the user's outreach, no application yet: the tracker's Add / Not now
    card (the chat's suggest_tracker_update one), "add <company> as interviewing",
    quoting the line that asked to talk. Only the user's Add tap writes the tracker."""
    offer = getattr(t.asst, "offer_tracker_card", None)
    company = t.state.get("company") or ""
    if offer is None or not company:
        return
    try:
        m = t.asst.mail.get_message(t.state["invite_id"])
    except Exception:  # noqa: BLE001 - gone from Gmail: no quote, no card
        return
    quote = _ask_quote(m.body_text or "")
    if not quote:
        return
    t.state["card_offered"] = ts(t.now)
    t.out += offer(t.chat_id, company=company, role=t.state.get("role") or "",
                   status="interviewing", message=m, quote=quote, now=t.now)  # fmt: skip
    t.event("tracker_card", company=company)


def _ask_quote(body: str) -> str:
    """The sentence of ``body`` that asks to talk, verbatim (whitespace collapsed)."""
    flat = " ".join(body.split())
    for s in re.split(r"(?<=[.!?])\s+", flat):
        if ASKS_TO_TALK.search(s):
            return s[:200]
    return ""


def _start(t: Tick) -> None:
    from jobpilot.agent.actions import SCHEDULING_LINK_RE
    from jobpilot.assistant import jobs

    if (e := _find_on_calendar(t)) is not None:  # her invite is already on the calendar
        _book(t, e, "calendar")
        return
    thread = _thread(t)
    company = t.state.get("company") or "they"
    name = _name(t)
    if any(SCHEDULING_LINK_RE.search(f"{m.body_text}\n{m.quoted_text}") for m in thread.messages):
        t.text(f"{company} invited you to interview; {name}'s email has a booking link, so "
               "pick a time there. I'll watch your calendar and send you a prep brief the day "
               "before.")  # fmt: skip
        t.step, t.status = "watch_calendar", "waiting_user"
        t.state["watch_since"] = ts(t.now)
        return
    mine = {a.lower() for a in t.cfg.self_addresses}
    invite = next((m for m in thread.messages if m.id == t.state["invite_id"]), None)
    replied = invite is not None and any(m.from_email.lower() in mine and m.date > invite.date
                                         for m in thread.messages)  # fmt: skip
    drafted = t.conn.execute("SELECT 1 FROM drafts WHERE thread_id = ? AND gmail_draft_id IS "
                             "NOT NULL", (t.job["thread_id"],)).fetchone() is not None  # fmt: skip
    pending = t.conn.execute("SELECT 1 FROM pending_actions WHERE status IN ('pending', "
                             "'executing') AND json_extract(payload, '$.thread_id') = ?",
                             (t.job["thread_id"],)).fetchone() is not None  # fmt: skip
    if replied or drafted or pending:  # one reply per thread: never a second draft
        why = "you've already replied" if replied else "there's already a reply draft waiting"
        t.text(f"{company} invited you to interview ({name}). {why[0].upper() + why[1:]}, so "
               "I'll just watch your calendar and send a prep brief the day before.")  # fmt: skip
        t.step, t.status = "watch_calendar", "waiting_user"
        t.state["watch_since"] = ts(t.now)
        return
    if jobs.kind_refusal(t.cfg, "schedule_meeting"):
        t.text(f"{company} invited you to interview ({name}). Reply with times that work; "
               "I'll watch your calendar and send a prep brief the day before. (Turn on "
               "schedule_meeting jobs and I'll offer your free times myself.)")  # fmt: skip
        t.step, t.status = "watch_calendar", "waiting_user"
        t.state["watch_since"] = ts(t.now)
        return
    _start_scheduling(t)


def _start_scheduling(t: Tick) -> None:
    from jobpilot.assistant import jobs

    role = t.state.get("role")
    minutes = t.state.get("minutes")
    args = {"kind": "schedule_meeting", "counterparty_email": t.state["recruiter"],
            "counterparty_name": t.state.get("recruiter_name") or "",
            "thread_id": t.job["thread_id"], "duration": int(minutes or DEFAULT_MINUTES),
            "window": "next_7_days", "deadline": None,
            "title": f"{t.state.get('company') or 'Interview'} interview",
            "notes": f"interviewing for the {role} role" if role else None}  # fmt: skip
    ctx = t._ctx()
    try:
        started = jobs.start_from_chat(ctx, args)
        sm_id = started["job_id"]
    except jobs.JobRefused as e:
        m = re.search(r"already working on this: job #(\d+)", str(e))
        if not m:
            raise _refused(str(e)) from None
        sm_id = int(m.group(1))  # the user already asked for it in chat: follow that job
    t.state["sm_job_id"] = sm_id
    t.step, t.status = "scheduling", "waiting_user"
    t.event("scheduling", sm_job_id=sm_id)
    company, name = t.state.get("company") or "They", _name(t)
    length = "" if minutes else f" (the email doesn't say how long, so I offered " \
                                f"{DEFAULT_MINUTES}-minute slots)"  # fmt: skip
    what = (f"{name} at {company} replied to your outreach"
            f"{' about ' + role if role else ''} and asked to set up a call"
            if t.state.get("source") == "outreach"
            else f"{company} invited you to interview{' for ' + role if role else ''}")
    header = (
        f"{what}. Here's a "
        f"reply to {name} with free times in your interview hours{length}. OK to send?"
    )
    sm = jobs.get_job(t.conn, sm_id)
    eng = jobs.Engine(t.asst, sm, t.now)
    for aid in jobs.job_actions(t.conn, sm_id):
        a = t.asst.astore.get_action(aid)
        if a is not None and a.status == "pending":
            eng.show(a, header)
    t.out += eng.out


def _refused(msg: str):
    from jobpilot.assistant.tools import ToolError

    return ToolError(msg)


def _current_sm(t: Tick):
    """The schedule_meeting job now in charge (a reschedule starts a new one)."""
    from jobpilot.assistant import jobs

    j = jobs.get_job(t.conn, int(t.state["sm_job_id"]))
    hops = 0
    while j is not None and j.state.get("rescheduled_as") and hops < 5:
        j = jobs.get_job(t.conn, int(j.state["rescheduled_as"]))
        hops += 1
    if j is not None and j.id != t.state["sm_job_id"]:
        t.state["sm_job_id"] = j.id
    return j


def scheduling(t: Tick) -> None:
    from jobpilot.assistant import jobs

    sm = _current_sm(t)
    if sm is not None:
        for aid in reversed(jobs.job_actions(t.conn, sm.id)):
            a = t.asst.astore.get_action(aid)
            if a is not None and a.kind == "event" and a.status == "executed":
                e = _event_by_id(t, a.payload["event_id"], datetime.fromisoformat(
                    a.payload["start_iso"]))  # fmt: skip
                if e is not None:
                    _book(t, e, "invite")
                    return
    if sm is not None and _they_send_invite(t, sm):
        return
    cal_at = dt(t.state.get("cal_checked_at"))
    if cal_at is None or t.now - cal_at >= timedelta(minutes=15):
        t.state["cal_checked_at"] = ts(t.now)
        if (e := _find_on_calendar(t)) is not None:  # she sent her own invite
            _book(t, e, "calendar")
            return
    if sm is None or sm.status in ("cancelled", "failed"):
        why = (sm.outcome if sm else None) or "scheduling stopped"
        t.finish("cancelled", f"scheduling ended: {why}")
        return
    if sm.status == "done":
        out = (sm.outcome or "").lower()
        if "declined" in out:
            t.finish("done", f"{_name(t)} declined")
        elif "quiet" in out or "no reply" in out:
            t.state["ghosted"] = ts(t.now)
            t.finish("done", f"{_name(t)} went quiet after the times were offered")
        else:  # booked by the job but not visible yet: look again soon
            t.later(timedelta(minutes=30))
        return
    t.status = "waiting_reply" if sm.status == "waiting_reply" else "waiting_user"
    t.later(timedelta(minutes=1))  # cheap (the DB); the calendar is read every 15 min


THEY_INVITE = re.compile(
    r"(?i)\b(?:i'?ll|i\s+will|we'?ll|we\s+will|(?:he|she|they)'?ll|(?:he|she|they)\s+will|"
    r"colleague\s+(?:\w+\s+)?will|coordinator\s+(?:\w+\s+)?will|team\s+will)\s+"
    r"(?:be\s+)?(?:send|sending|forward|share)\w*\s+(?:you\s+|over\s+)?(?:a|an|the)?\s*"
    r"(?:calendar\s+)?(?:invite|invitation|hold)|\byou'?ll\s+(?:get|receive)\s+(?:a|an)\s+"
    r"(?:calendar\s+)?invit|\binvite\s+(?:is|will\s+be)\s+(?:coming|on\s+its\s+way)"
)


def _they_send_invite(t: Tick, sm) -> bool:
    """She (or a colleague) says THEY will send the calendar invite: an invite from us
    would be a second one for the same interview. Withdraw ours if the scheduling job
    just proposed it, tell the user, and watch the calendar for theirs instead."""
    from jobpilot.assistant import jobs
    from jobpilot.tracker.companies import canonical_address

    pend = [a for aid in jobs.job_actions(t.conn, sm.id)
            if (a := t.asst.astore.get_action(aid)) is not None and a.kind == "event"
            and a.status == "pending"]  # fmt: skip
    if not pend:
        return False
    thread = _thread(t)
    hers = [m for m in thread.messages if canonical_address(m.from_email) ==
            canonical_address(t.state["recruiter"]) and m.sender_auth == "verified"]  # fmt: skip
    last = max(hers, key=lambda m: m.date) if hers else None
    if last is None or not THEY_INVITE.search(" ".join((last.body_text or "").split())):
        return False
    from jobpilot.relationships.extract import key_sentence

    for a in pend:
        t.asst.astore.transition(a.id, "pending", "cancelled", t.now,
                                 error="they are sending the calendar invite")  # fmt: skip
        t.event("withdrew_invite", action_id=a.id)
    jobs.cancel_job(t.conn, t.asst.astore, sm.id, t.now,
                    why="they are sending the calendar invite")  # fmt: skip
    quote = key_sentence(last.body_text, r"invit")
    t.text(f"{_name(t)} says they'll send the calendar invite (“{quote}”), so I withdrew "
           f"ours (#{', #'.join(str(a.id) for a in pend)}) to avoid two invites. I'll watch "
           "your calendar for theirs.")  # fmt: skip
    t.step, t.status = "watch_calendar", "waiting_user"
    t.state["watch_since"] = ts(t.now)
    return True


def watch_calendar(t: Tick) -> None:
    if (e := _find_on_calendar(t)) is not None:
        _book(t, e, "calendar")
        return
    since = dt(t.state.get("watch_since")) or dt(t.job["created_at"])
    if t.now - since > WATCH_LIMIT:
        t.finish("done", "no interview showed up on the calendar")
        return
    t.later(timedelta(hours=1))


def _event_by_id(t: Tick, event_id: str, near: datetime):
    lo = min(near, t.now) - timedelta(days=1)
    for e in t.asst.calendar.list_events(lo, max(near, t.now) + timedelta(days=60)):
        if e.id == event_id:
            return e
    return None


def _brief_at(start: datetime, tz, booked_at: datetime) -> datetime:
    local = start.astimezone(tz)
    at = (local - timedelta(days=1)).replace(hour=BRIEF_HOUR, minute=0, second=0, microsecond=0)
    return max(at, booked_at) if at > booked_at else booked_at


def booked(t: Tick) -> None:
    b = t.state["booked"]
    start = datetime.fromisoformat(b["start"])
    e = _event_by_id(t, b["event_id"], start)
    if e is None or e.status == "cancelled" or e.my_response == "declined":
        if t.now < datetime.fromisoformat(b["end"]):
            when = _when(start, t.tz)
            t.text(f"The {t.state.get('company') or ''} interview on {when} is no longer on "
                   "your calendar, so I won't send a brief or a thank-you for it. Tell me if "
                   "it was moved and I'll pick it back up.".replace("  ", " "))  # fmt: skip
            t.finish("cancelled", "the event was removed or declined")
            return
    elif e.start != start or e.end != datetime.fromisoformat(b["end"]):
        old = start
        b.update(start=e.start.isoformat(), end=e.end.isoformat(), title=e.summary)
        start = e.start
        t.state["booked"] = b
        t.state.pop("brief_sent", None)
        t.event("moved", old=old.isoformat(), new=e.start.isoformat())
        t.text(f"Heads up: the {t.state.get('company') or ''} interview moved from "
               f"{_when(old, t.tz)} to {_when(start, t.tz)}. I've moved your prep brief "
               "too.".replace("  ", " "))  # fmt: skip
    end = datetime.fromisoformat(b["end"])
    booked_at = dt(t.state.get("booked_at")) or t.now
    t.state.setdefault("booked_at", ts(booked_at))
    brief_at = _brief_at(start, t.tz, booked_at)
    if not t.state.get("brief_sent") and _career_owns(t):  # its prep pack replaces the brief
        t.state["brief_sent"] = "career"
    if not t.state.get("brief_sent") and t.now >= brief_at and t.now < start:
        t.text(prep_brief(t))
        t.state["brief_sent"] = ts(t.now)
    if t.now >= end + THANKS_AFTER:
        t.step = "after"
        return
    nxt = [x for x in (brief_at, end + THANKS_AFTER) if x > t.now]
    t.at(min(nxt + [t.now + BOOKED_POLL]))
    t.status = "active"


def _when(at: datetime, tz) -> str:
    from jobpilot.agent.checks import zone_label

    local = at.astimezone(tz)
    return f"{local:%a %b} {local.day}, {local:%I:%M %p}".replace(" 0", " ") + \
        f" {zone_label(local)}"  # fmt: skip


def prep_brief(t: Tick) -> str:
    """Company, role, when, who (thread + invite attendees), what was said, your notes.
    Everything is from the tracker, the calendar or a verbatim quote."""
    b = t.state["booked"]
    start = datetime.fromisoformat(b["start"])
    company, role = t.state.get("company") or "", t.state.get("role") or ""
    lines = [
        f"Prep brief: {company or 'your'} interview"
        f"{' for ' + role if role else ''}, {_when(start, t.tz)}."
    ]
    mine = {a.lower() for a in t.cfg.self_addresses}
    who = []
    for a in [t.state["recruiter"], *b.get("attendees", [])]:
        if a.lower() in mine or a.lower() in [w[0] for w in who]:
            continue
        c = contact_by_email(t.conn, a)
        label = (
            (c.name if c and c.name else None)
            or (t.state.get("recruiter_name") if a == t.state["recruiter"] else None)
            or a
        )
        what = f" ({c.role.replace('_', ' ')})" if c and c.role != "contact" else ""
        who.append((a.lower(), f"{label}{what}"))
    if who:
        lines.append("Who: " + "; ".join(x for _, x in who[:6]))
    if t.job.get("application_id"):
        r = t.conn.execute("SELECT status, notes, job_url FROM applications WHERE id = ?",
                           (t.job["application_id"],)).fetchone()  # fmt: skip
        if r is not None:
            lines.append(f"Stage: {r['status']}")
            if r["notes"]:
                lines.append(f"Your notes: {r['notes'][:300]}")
            if r["job_url"]:
                lines.append(f"Posting: {r['job_url']}")
    try:
        thread = _thread(t)
        invite = next((m for m in thread.messages if m.id == t.state["invite_id"]), None)
    except Exception:  # noqa: BLE001 - the brief still goes without the thread
        invite = None
    if invite is not None:
        from jobpilot.relationships.extract import key_sentence

        if g := key_sentence(invite.body_text, r"interview|call|chat|meet|panel|round"):
            lines.append(f"From the invite: “{g}”")
    c = contact_by_email(t.conn, t.state["recruiter"])
    if c is not None:
        for f in facts(t.conn, c.id, kind="my_promise", status="open"):
            lines.append(f"You promised: “{f['quote']}”")
    lines.append("I'll draft a thank-you after it ends.")
    return "\n".join(lines)


def after(t: Tick) -> None:
    """The interview ended: tracker update (once), then the thank-you draft."""
    from jobpilot.relationships.style import Brief, habits, style_source
    from jobpilot.tracker.repo import Status, Tracker, can_transition

    b = t.state["booked"]
    app_id = t.job.get("application_id")
    status = None
    if app_id and not t.state.get("tracked"):
        tr = Tracker(t.conn)
        app = tr.get(app_id)
        status = app.status
        tr.record_event(app_id, "interview_completed", occurred_at=datetime.fromisoformat(b["end"]),
                        summary=f"Interview ({b.get('title') or 'calendar'}) ended",
                        thread_id=t.job["thread_id"])  # fmt: skip
        if can_transition(app.status, Status.INTERVIEWING) and app.status != Status.INTERVIEWING:
            tr.transition(app_id, Status.INTERVIEWING, at=t.now,
                          summary="interview happened (calendar)")  # fmt: skip
            status = Status.INTERVIEWING
        t.state["tracked"] = ts(t.now)
    elif app_id:
        status = t.conn.execute("SELECT status FROM applications WHERE id = ?",
                                (app_id,)).fetchone()[0]  # fmt: skip
    if getattr(status, "value", status) in ("rejected", "withdrawn"):
        t.finish("done", "interview done; no thank-you (application closed)")
        return
    end = datetime.fromisoformat(b["end"])
    if t.now - end > timedelta(hours=24) and t.action("thanks") is None:
        t.finish("done", "interview done; too late for a thank-you draft")
        return
    if _career_owns(t):  # "how did it go?" + a Gmail-draft thank-you come from the career job
        t.finish("done", "interview done; the career job offers the thank-you draft")
        return
    c = contact_by_email(t.conn, t.state["recruiter"])
    if c is not None and c.do_not_contact:
        t.finish("done", "interview done; they asked not to be followed up with")
        return
    brief = Brief(
        "thank_you",
        first_name=_name(t) if t.state.get("recruiter_name") else "",
        user_first=(t.cfg.user_name or "").split()[0] if t.cfg.user_name else "",
        company=t.state.get("company") or None,
        role=t.state.get("role") or None,
    )
    body = style_source(t.asst, habits(t.conn)).write(brief)
    others = [a for a in b.get("attendees", []) if a.lower() not in
              {t.state["recruiter"], *(x.lower() for x in t.cfg.self_addresses)}]  # fmt: skip
    note = (f"\n(Your other interviewers ({', '.join(others[:4])}) aren't in this email "
            "thread, so I didn't draft to them; tell me if you want notes for them too.)"
            if others else "")  # fmt: skip
    t.propose_email(
        "thanks",
        to=[t.state["recruiter"]],
        thread_id=t.job["thread_id"],
        body=body,
        header=f"Your {t.state.get('company') or ''} interview is done. Here's a "
        f"thank-you to {_name(t)}; OK to send?{note}".replace("  ", " "),
    )
    t.step, t.status = "thanks_wait", "waiting_user"


def _career_owns(t: Tick) -> bool:
    """A ``career`` job follows this booked interview (career on, and it linked the
    event): its prep pack and Gmail-draft thank-you replace this job's brief and
    Send/Cancel thank-you. Otherwise this job keeps doing both."""
    from jobpilot.relationships.career import enabled
    from jobpilot.relationships.store import FINISHED

    b = t.state.get("booked") or {}
    if not b.get("event_id") or not enabled(t.cfg):
        return False
    j = by_key(t.conn, f"career:iv:{b['event_id']}")
    return j is not None and j["status"] not in FINISHED  # a cancelled one hands it back


def thanks_wait(t: Tick) -> None:
    s = t.settle("thanks")
    c = contact_by_email(t.conn, t.state["recruiter"])
    if c is not None and c.do_not_contact and s in ("pending", "cancelled"):
        a = t.action("thanks")
        if t.asst.astore.transition(a.id, ("pending", "preparing"), "cancelled", t.now,
                                    error="they asked not to be contacted") or \
                a.error == "they asked not to be contacted":  # fmt: skip
            t.text(f"{c.name or c.email} asked not to be contacted (“{c.dnc_quote}”), so I "
               f"withdrew the thank-you (#{a.id}).")  # fmt: skip
        t.finish("done", "interview done; they asked not to be contacted")
        return
    if s == "executed":
        t.finish("done", "interview done; thank-you sent")
    elif s == "cancelled":
        t.finish("done", "interview done; you skipped the thank-you")
    elif s == "expired":
        t.finish("done", "interview done; the thank-you expired unsent")
    elif s == "failed":
        t.finish("failed", "the thank-you didn't go out")
    else:
        t.later(timedelta(hours=1))


__all__ = ["sweep", "advance", "prep_brief", "duration_from", "next_local"]
