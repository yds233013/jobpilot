"""J-REL ``keep_warm`` (and the ``contacts`` refresh sweep).

The sweep finds who needs a touch, from relationship memory only:

* ``thank_you``       a meeting with them ended in the last 24 h (not one an interview job
                      already thanks for);
* ``referrer_update`` they referred you (their words, or your "thanks for the referral")
                      and that application has since moved to interviewing / offer;
* ``congrats``        news in THEIR verified mail in the last 14 days ("I just joined...");
* ``check_in``        a two-way relationship gone quiet for ``CHECK_IN_WEEKS`` weeks.

Never: someone who asked not to be contacted, someone you wrote to last who hasn't
answered (that's a nag), someone whose latest message asks you something (that's
waiting on you, not a check-in), someone an open job or a pending draft already covers,
anyone with no thread to reply in (recipients come only from a thread's headers), and
never twice for the same reason (a cancelled touch is not re-proposed for 30 days).
At most ``MAX_NEW_PER_DAY`` new touches a day. Each touch is its own job: one draft, the
user's tap, done. Promises the user made ("I'll send my portfolio Friday") are reminders
to the user, never drafts.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from jobpilot.relationships import contacts as contacts_mod
from jobpilot.relationships.engine import Tick, create, list_jobs
from jobpilot.relationships.store import (
    FINISHED,
    contact_by_email,
    contacts,
    dt,
    facts,
    meta_get,
    meta_set,
    ts,
)

CONTACTS_EVERY = timedelta(hours=6)
SWEEP_EVERY = timedelta(hours=1)
CHECK_IN_WEEKS = 4
CHECK_IN_MAX_DAYS = 120
NEWS_MAX_AGE = timedelta(days=14)
THANKS_WINDOW = timedelta(hours=24)
COOLDOWN = timedelta(days=30)
MAX_NEW_PER_DAY = 2
REASONS = ("thank_you", "referrer_update", "congrats", "check_in")


def sweep_contacts(t: Tick) -> None:
    contacts_mod.refresh(t.conn, t.cfg, mail=t.asst.mail, calendar=t.asst.calendar, now=t.now)
    t.later(CONTACTS_EVERY)


# -- detection -------------------------------------------------------------------------------


def _busy_contacts(t: Tick) -> set[str]:
    """Addresses an open job, a pending action or an interview job already covers."""
    from jobpilot.assistant import jobs
    from jobpilot.tracker.companies import canonical_address

    out = {canonical_address(j.counterparty) for j in jobs.list_jobs(t.conn)}
    for j in list_jobs(t.conn):
        if j.get("contact"):
            out.add(canonical_address(j["contact"]))
    for a in t.asst.astore.actions(status=("pending", "executing", "needs_review")):
        out |= {canonical_address(x) for x in a.payload.get("to", []) + a.payload.get("cc", [])}
    return out


def _cooled(t: Tick, email: str) -> bool:
    """A touch for them finished in the last 30 days (whatever its outcome)."""
    r = t.conn.execute(
        """SELECT 1 FROM rel_jobs WHERE kind = 'keep_warm' AND contact = ? AND
           status IN ('done', 'cancelled', 'failed') AND updated_at >= ?""",
        (email, ts(t.now - COOLDOWN)),
    ).fetchone()
    return r is not None


def _interview_thanked(t: Tick, email: str) -> bool:
    r = t.conn.execute(
        "SELECT 1 FROM rel_jobs WHERE kind = 'interview' AND key LIKE "
        "'interview:%' AND (contact = ? OR json_extract(state, "
        "'$.booked.attendees') LIKE ?)",
        (email, f'%"{email}"%'),
    ).fetchone()
    return r is not None


def candidates(t: Tick) -> list[dict]:
    busy = _busy_contacts(t)
    out = []
    apps = {r["id"]: dict(r) for r in t.conn.execute("SELECT * FROM applications")}
    for c in contacts(t.conn):
        if c.do_not_contact or c.email in busy or not c.last_thread_id:
            continue
        # you wrote last and they haven't answered (a meeting since doesn't count as silence)
        nag = c.last_said_by == "me" and not (
            c.last_meeting_at and c.last_outbound_at and c.last_meeting_at > c.last_outbound_at
        )
        base = {"contact": c, "thread_id": c.last_thread_id}
        # thank-you: a meeting with them just ended
        if c.last_meeting_at and timedelta(0) <= t.now - c.last_meeting_at <= THANKS_WINDOW \
                and not _interview_thanked(t, c.email) and not (
                    c.last_outbound_at and c.last_outbound_at > c.last_meeting_at):  # fmt: skip
            out.append(
                {
                    **base,
                    "reason": "thank_you",
                    "anchor": ts(c.last_meeting_at),
                    "why": "you met today",
                }
            )
            continue
        if _cooled(t, c.email):
            continue
        # referrer update
        if c.role == "referrer":
            refs = facts(t.conn, c.id, kind="referral")
            app = apps.get(c.application_id) if c.application_id else None
            if app is None:  # a referrer at gmail: the company named in their own words
                said = " ".join([f["quote"] for f in refs] + [c.last_subject or ""]).lower()
                app = next(
                    (
                        a
                        for a in apps.values()
                        if len(a["company"]) >= 3 and a["company"].lower() in said
                    ),
                    None,
                )
            if app is not None and app["status"] in ("interviewing", "offer") and refs:
                moved = t.conn.execute(
                    """SELECT occurred_at FROM application_events WHERE application_id = ? AND
                       event_type = ? ORDER BY occurred_at DESC LIMIT 1""",
                    (app["id"], f"status:{app['status']}"),
                ).fetchone()
                moved_at = dt(moved[0]) if moved else dt(app["updated_at"])
                told = c.last_outbound_at is not None and moved_at is not None and \
                    c.last_outbound_at >= moved_at  # fmt: skip
                if not told and moved_at and moved_at >= dt(refs[0]["at"]):
                    out.append({**base, "reason": "referrer_update", "anchor": app["status"],
                                "app": app, "why": f"{app['company']} moved you to "
                                                   f"{app['status']}"})  # fmt: skip
                    continue
        # congratulations, only on news in their own verified mail
        news = [f for f in facts(t.conn, c.id, kind="news")
                if t.now - dt(f["at"]) <= NEWS_MAX_AGE]  # fmt: skip
        if news and c.verified and not (c.last_outbound_at and c.last_outbound_at >
                                        dt(news[-1]["at"])):  # fmt: skip
            out.append(
                {
                    **base,
                    "reason": "congrats",
                    "anchor": news[-1]["message_id"],
                    "news": news[-1]["quote"],
                    "why": "they shared news",
                }
            )
            continue
        # check in: two-way, quiet for weeks, the ball isn't in your court, no nag
        last = c.last_touch_at
        two_way = (c.inbound_n > 0 and c.outbound_n > 0) or c.meetings_n > 0
        quiet = (t.now - last).days if last else 0
        if two_way and CHECK_IN_WEEKS * 7 <= quiet <= CHECK_IN_MAX_DAYS and not nag \
                and not c.open_question and not _rejected_last(t, c):  # fmt: skip
            out.append(
                {
                    **base,
                    "reason": "check_in",
                    "anchor": ts(last),
                    "why": f"it's been {quiet // 7} weeks",
                }
            )
    order = {r: i for i, r in enumerate(REASONS)}
    return sorted(out, key=lambda x: (order[x["reason"]], -x["contact"].warmth_score))


def _rejected_last(t: Tick, c) -> bool:
    if not c.last_message_id:
        return False
    r = t.conn.execute("SELECT label FROM triage_results WHERE message_id = ?",
                       (c.last_message_id,)).fetchone()  # fmt: skip
    return r is not None and r[0] == "rejection"


def _made_today(t: Tick) -> int:
    local = t.now.astimezone(t.tz)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return t.conn.execute(
        "SELECT COUNT(*) FROM rel_jobs WHERE kind = 'keep_warm' AND key "
        "LIKE 'touch:%' AND created_at >= ?",
        (ts(midnight),),
    ).fetchone()[0]


def sweep(t: Tick) -> None:
    room = MAX_NEW_PER_DAY - _made_today(t)
    for cand in candidates(t):
        if room <= 0:
            break
        c = cand["contact"]
        key = f"touch:{cand['reason']}:{c.email}:{cand['anchor']}"
        state = {"reason": cand["reason"], "why": cand["why"]}
        if cand.get("news"):
            state["news"] = cand["news"]
        if cand.get("app"):
            state.update(company=cand["app"]["company"], role=cand["app"]["role"],
                         stage=cand["app"]["status"])  # fmt: skip
        if create(t.conn, kind="keep_warm", key=key, step="propose", now=t.now,
                  title=f"{cand['reason'].replace('_', ' ')}: {c.name or c.email}",
                  contact=c.email, thread_id=cand["thread_id"],
                  application_id=(cand.get("app") or {}).get("id") or c.application_id,
                  state=state) is not None:  # fmt: skip
            room -= 1
    _promise_reminders(t)
    t.later(SWEEP_EVERY)


def _promise_reminders(t: Tick) -> None:
    """Your own promises due within a day (or up to 3 days late): one reminder each.
    Kept as a reminder, never a draft (it usually needs an attachment)."""
    for f in facts(t.conn, kind="my_promise", status="open"):
        due = dt(f["due_at"])
        if due is None:
            continue
        c = t.conn.execute("SELECT * FROM rel_contacts WHERE id = ?", (f["contact_id"],)).fetchone()
        later_out = c["last_outbound_at"] and c["last_outbound_at"] > f["at"] and \
            c["last_message_id"] != f["message_id"]  # fmt: skip
        if later_out:  # you wrote to them again since: treat it as kept
            t.conn.execute("UPDATE rel_facts SET status = 'done' WHERE id = ?", (f["id"],))
            continue
        key = f"promise_reminded:{f['id']}"
        if meta_get(t.conn, key) or not (
            due - timedelta(days=1) <= t.now <= due + timedelta(days=3)
        ):
            continue
        who = c["name"] or c["email"]
        late = "was due" if t.now > due else "is due"
        t.text(f"Reminder: you told {who} “{f['quote']}”. It {late} "
               f"{due.astimezone(t.tz):%a %b} {due.astimezone(t.tz).day}.")  # fmt: skip
        meta_set(t.conn, key, ts(t.now))


def _address(t: Tick, canonical: str) -> str:
    """The address as the thread's headers spell it (the contact key is canonical:
    lower case, Gmail dots and +tags dropped)."""
    from jobpilot.tracker.companies import canonical_address

    thread = t.asst.mail.get_thread(t.job["thread_id"])
    for m in reversed(thread.messages):
        for a in [m.from_email, *m.to, *m.cc]:
            if a and canonical_address(a) == canonical:
                return a.lower()
    return canonical


# -- one touch -------------------------------------------------------------------------------


def advance(t: Tick) -> None:
    from jobpilot.relationships.style import Brief, habits, style_source

    st = t.state
    c = contact_by_email(t.conn, t.job["contact"])
    if t.step == "propose":
        if c is None or c.do_not_contact:
            t.finish("cancelled", "they asked not to be contacted")
            return
        user_first = (t.cfg.user_name or "").split()[0] if t.cfg.user_name else ""
        topic = None
        reason = st["reason"]
        brief = Brief(reason if reason != "referrer_update" else "referrer_update",
                      first_name=c.first_name, user_first=user_first,
                      company=st.get("company") or c.company,
                      role=st.get("role"),
                      facts={"stage_words": {"interviewing": "moved on to interviews",
                                             "offer": "received an offer"}.get(st.get("stage", "")),
                             "news": st.get("news"), "topic": topic})  # fmt: skip
        body = style_source(t.asst, habits(t.conn)).write(brief)
        header = {
            "thank_you": f"You met {c.name or c.email} today. A short thank-you; OK to send?",
            "referrer_update": f"{c.name or c.email} referred you, and {st.get('why')}. A quick "
                               "update to them; OK to send?",
            "congrats": f"{c.name or c.email} shared news: “{st.get('news')}”. A short "
                        "congratulations; OK to send?",
            "check_in": f"You and {c.name or c.email} haven't talked in a while "
                        f"({st.get('why')}). A light check-in; OK to send?",
        }[reason]  # fmt: skip
        t.propose_email(
            "touch",
            to=[_address(t, c.email)],
            thread_id=t.job["thread_id"],
            body=body,
            header=header,
        )
        t.step, t.status = "wait", "waiting_user"
        t.later(timedelta(hours=1))
        return
    s = t.settle("touch")
    if c is not None and c.do_not_contact and s in ("pending", "cancelled"):
        a = t.action("touch")
        if t.asst.astore.transition(a.id, ("pending", "preparing"), "cancelled", t.now,
                                    error="they asked not to be contacted") or \
                a.error == "they asked not to be contacted":  # fmt: skip
            t.text(f"{c.name or c.email} asked not to be contacted (“{c.dnc_quote}”), so I "
               f"withdrew the draft (#{a.id}) and won't suggest them again.")  # fmt: skip
        t.finish("cancelled", "they asked not to be contacted")
        return
    if s == "pending" and c is not None and st["reason"] in ("check_in", "congrats") and \
            c.last_inbound_at and c.last_inbound_at > dt(t.job["created_at"]):  # fmt: skip
        a = t.action("touch")
        t.asst.astore.transition(a.id, "pending", "cancelled", t.now,
                                 error=f"{c.first_name or c.email} wrote first")  # fmt: skip
        what = st["reason"].replace("_", "-")
        t.text(f"{c.name or c.email} wrote to you, so I withdrew the {what}"
               f" draft (#{a.id}).")  # fmt: skip
        t.finish("done", "they wrote first")
        return
    if s in FINISHED or s in ("executed", "expired"):
        t.finish("done" if s != "failed" else "failed",
                 {"executed": "sent", "cancelled": "you skipped it", "expired": "expired unsent",
                  "failed": "didn't go out"}.get(s, s))  # fmt: skip
        return
    t.later(timedelta(hours=1))


__all__ = ["sweep", "sweep_contacts", "advance", "candidates", "datetime"]
