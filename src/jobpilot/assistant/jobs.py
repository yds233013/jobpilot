"""Phase 8 background jobs: multi-step work that runs between the user's taps.

A job is a deterministic state machine per kind. It never executes anything: every
outbound step is a ``pending_action`` created through the same propose path as chat
(``tools._propose_email`` / ``_propose_event`` / ``_finalize``), and the user taps it.
The LLM only reads a counterparty reply into a decision with an exact evidence quote
(Sonnet, json_schema output); code checks the quote and decides what happens next.

Entry points are on :class:`jobpilot.assistant.api.Assistant`: ``run_jobs(now)`` (both
the local Scheduler and the hosted worker call it) and ``jobs()``. Messages carry no
chat_id: one owner per DB, and delivery (local channel, hosted ``Outbox``) resolves it.

J1 ``schedule_meeting``::

    offer ──(user taps Send)──> await_reply ──picked a free offered slot──> invite_wait
      ^                          │  │  │                                  │
      └──── reoffer (taken / ────┘  │  └─ declined / went quiet ──> done  └─(Send)─> done
            busy counter-offer)     └─ unclear / question / not her ──> tell the user

Safety and idempotency:

* Provenance (review change 16a): an action with ``job_id`` is re-checked against the
  job, not the chat's last four messages: recipients must be exactly the counterparty
  fixed at start; times must be ones the job offered or the counterparty proposed with a
  verbatim quote, and free in the calendar (see ``tools.check_job_*``).
* One tick per job at a time (a lease on the row, like ``process_once``). Every proposal
  is keyed by a stable role (``offer``, ``nudge``, ``invite:<message id>`` ...) stored on
  the action, so a crash or a second tick finds the action it already made instead of
  making another: at most one nudge, ever.
* Replies count only from the counterparty's exact address with Gmail's verified sender
  verdict; anything else is shown to the user and decides nothing.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from jobpilot.errors import CassetteMissError, LLMError, ProviderError

log = logging.getLogger(__name__)

JOB_KINDS = ("schedule_meeting", "chase")  # J1, J2; enabled per user by job_kinds_enabled
BUILT_KINDS = ("schedule_meeting", "chase")
GATED_KINDS = ("chase",)  # hosted: on only once `jobpilot eval gate --kind chase` passed
JOB_STATUSES = ("active", "waiting_user", "waiting_reply", "done", "cancelled", "failed")
FINISHED_STATUSES = ("done", "cancelled", "failed")
WINDOWS = ("this_week", "next_week", "next_7_days", "next_14_days")
DECISIONS = ("picked_slot", "proposed_times", "declined", "question", "unclear",
             "who_is_this", "wrong_time")  # fmt: skip

# The Assistant's lock serializes ticks within one process; the lease guards two
# processes on one tenant DB. Every write checks the owner; slow calls renew it first.
LEASE = timedelta(minutes=10)
OFFER_SLOTS = 3
OFFER_WORK_HOURS = 4  # an offered slot leaves them this much of their working day to answer
NUDGE_AFTER_BUSINESS_DAYS = 2
QUIET_AFTER_BUSINESS_DAYS = 3
TROUBLE_AFTER = 2  # consecutive failures before the one "having trouble" text
MAX_BACKOFF = timedelta(hours=1)
MAX_REOFFERS = 3
OUTCOME_WINDOW = timedelta(hours=72)
OUTCOME_CHECK_EVERY = timedelta(minutes=30)
OUTCOME_MIN_COVERAGE = timedelta(hours=48)  # clean needs a successful check this late
HANDBACK_BUSINESS_DAYS = 5  # after "unclear" / a question: wait this long, then close
MAX_JOB_AGE = timedelta(days=14)  # every job ends (or waits only on the user) by then
WATCH_POLL = timedelta(minutes=5)  # a booked meeting's thread, during its outcome window
USER_POLL = timedelta(hours=1)  # waiting on a tap: taps / expiries wake the job anyway
MIN_QUOTE_CHARS = 8
CHASE_DEFAULT_BUSINESS_DAYS = 3  # no deadline given: nudge after this much silence
CHASE_MAX_DEADLINE = timedelta(days=30)
NUDGE_HOUR = 17  # a deadline day is waited out to the end of its business day
RETURN_HOUR = 9  # an out-of-office "back on Monday" means Monday morning
SHADOW_MIN_CONFIDENCE = 0.9  # shadow mode only: logged, never acted on
INTERRUPTED = "interrupted before the preview"
QUOTE_CHARS = 300


class JobRefused(Exception):
    """The job can't start or take this step; the message says why in plain words."""


_HONORIFICS = frozenset({"prof", "professor", "dr", "mr", "mrs", "ms", "mx", "dean"})


def _s(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="seconds")


def _dt(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v) if v else None


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    status: str
    title: str
    counterparty: str
    counterparty_name: str
    chat_id: str
    conversation_id: int | None
    thread_id: str | None
    step: str
    params: dict
    state: dict
    next_check_at: datetime | None
    outcome: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> Job:
        return cls(
            id=r["id"], kind=r["kind"], status=r["status"], title=r["title"],
            counterparty=r["counterparty"], counterparty_name=r["counterparty_name"],
            chat_id=r["chat_id"], conversation_id=r["conversation_id"], thread_id=r["thread_id"],
            step=r["step"], params=json.loads(r["params"] or "{}"),
            state=json.loads(r["state"] or "{}"), next_check_at=_dt(r["next_check_at"]),
            outcome=r["outcome"], created_at=_dt(r["created_at"]),
            updated_at=_dt(r["updated_at"]),
        )  # fmt: skip

    @property
    def first_name(self) -> str:
        """How texts and emails address them: "Priya", or "Prof. Lee" for a title."""
        name = (self.counterparty_name or "").split()
        if not name:
            return self.counterparty.split("@")[0]
        if name[0].lower().rstrip(".") in _HONORIFICS and len(name) > 1:
            title = name[0] if name[0].endswith(".") or name[0].lower() == "professor" \
                else f"{name[0]}."  # fmt: skip
            return f"{title} {name[-1]}"
        return name[0]

    def as_dict(self) -> dict:
        """What ``tools`` needs for provenance checks (plain data)."""
        return {"id": self.id, "kind": self.kind, "status": self.status,
                "counterparty": self.counterparty, "name": self.first_name,
                "thread_id": self.thread_id, "params": self.params,
                "state": self.state}  # fmt: skip


# -- the jobs table -----------------------------------------------------------------------


def _has_tables(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'jobs'"
    ).fetchone() is not None


def get_job(conn: sqlite3.Connection, job_id: int) -> Job | None:
    r = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return Job.from_row(r) if r else None


def list_jobs(conn: sqlite3.Connection, *, include_finished: bool = False) -> list[Job]:
    if not _has_tables(conn):
        return []
    sql = "SELECT * FROM jobs"
    if not include_finished:
        sql += f" WHERE status NOT IN ({','.join('?' * len(FINISHED_STATUSES))})"
    args = () if include_finished else FINISHED_STATUSES
    return [Job.from_row(r) for r in conn.execute(sql + " ORDER BY id", args)]


def due_jobs(conn: sqlite3.Connection, now: datetime | None) -> list[int]:
    """Ids of jobs whose next step is due (new mail in a watched thread, a timer, or an
    action that was executed / cancelled / expired). Every open job is re-checked at
    least every ``watched_poll_seconds``; a job held by a live tick is skipped."""
    if not _has_tables(conn):
        return []
    now = now or datetime.now(UTC)
    rows = conn.execute(
        """SELECT id, status, next_check_at, state FROM jobs
           WHERE status NOT IN ('cancelled', 'failed')
           AND (lease_until IS NULL OR lease_until <= ?) ORDER BY id""",
        (_s(now),),
    ).fetchall()
    out = []
    for r in rows:  # due: its timer is up, or one of its actions changed since it looked
        state = json.loads(r["state"] or "{}")
        if r["status"] == "done":  # only during a booked meeting's outcome watch (its last
            # check lands on watch_until and clears next_check_at)
            if "watch_until" in state and r["next_check_at"] is not None \
                    and r["next_check_at"] <= _s(now):  # fmt: skip
                out.append(r["id"])
            continue
        timer = r["next_check_at"] is None or r["next_check_at"] <= _s(now)
        if timer or state.get("seen_actions") != action_signature(conn, r["id"]):
            out.append(r["id"])
    return out


def action_signature(conn: sqlite3.Connection, job_id: int) -> str:
    """Every action of the job with its status: a tap (or an expiry) changes it."""
    return ",".join(f"{r[0]}:{r[1]}" for r in conn.execute(
        "SELECT id, status FROM pending_actions WHERE job_id = ? ORDER BY id", (job_id,)))


def watched_thread_ids(conn: sqlite3.Connection) -> list[str]:
    """Gmail thread ids that ``waiting_reply`` jobs watch. The hosted scheduler polls
    ``history.list`` every ``watched_poll_seconds`` only for users with any."""
    if not _has_tables(conn):
        return []
    rows = conn.execute("""SELECT DISTINCT thread_id FROM jobs WHERE thread_id IS NOT NULL
                           AND (status = 'waiting_reply' OR (status = 'waiting_user'
                                AND step = 'invite_wait')) ORDER BY thread_id""").fetchall()
    return [r[0] for r in rows]


def owned_thread_ids(conn: sqlite3.Connection, now: datetime | None = None) -> set[str]:
    """Threads an unfinished job owns (review change 11): the Phase-2 drafting agent and
    notify alerts leave these alone, so one reply never gets two drafts."""
    if not _has_tables(conn):
        return set()
    rows = conn.execute(
        f"""SELECT thread_id FROM jobs WHERE thread_id IS NOT NULL
            AND (status NOT IN ({','.join('?' * len(FINISHED_STATUSES))})
                 OR (status = 'done' AND json_extract(state, '$.watch_until') > ?))""",
        (*FINISHED_STATUSES, _s(now or datetime.now(UTC))),
    ).fetchall()  # a booked meeting's thread too, while the job still reads her replies
    return {r[0] for r in rows}


def _event(conn: sqlite3.Connection, job_id: int, now: datetime, kind: str, **detail) -> None:
    conn.execute("INSERT INTO job_events (job_id, at, kind, detail) VALUES (?, ?, ?, ?)",
                 (job_id, _s(now), kind, json.dumps(detail, default=str,
                                                     ensure_ascii=False)))  # fmt: skip


def events(conn: sqlite3.Connection, job_id: int) -> list[dict]:
    rows = conn.execute("SELECT * FROM job_events WHERE job_id = ? ORDER BY id", (job_id,))
    return [{"at": r["at"], "kind": r["kind"], **json.loads(r["detail"])} for r in rows]


def _save(conn: sqlite3.Connection, job_id: int, now: datetime, *, owner: str | None = None,
          **fields) -> bool:  # fmt: skip
    """Update a job unless it was cancelled meanwhile (a cancel always wins) or, with
    ``owner``, unless another tick holds its lease now (then nothing is written)."""
    for k in ("params", "state"):
        if k in fields:
            fields[k] = json.dumps(fields[k], sort_keys=True, default=str)
    for k in ("next_check_at",):
        if isinstance(fields.get(k), datetime):
            fields[k] = _s(fields[k])
    sets = "".join(f", {k} = ?" for k in fields)
    lease = "" if owner is None else " AND (lease_owner = ? OR lease_owner IS NULL)"
    cur = conn.execute(f"""UPDATE jobs SET updated_at = ?{sets}
                           WHERE id = ? AND status != 'cancelled'{lease}""",
                       (_s(now), *fields.values(), job_id,
                        *(() if owner is None else (owner,))))  # fmt: skip
    return cur.rowcount == 1


def claim(conn: sqlite3.Connection, job_id: int, owner: str, now: datetime) -> bool:
    """Take the job's lease (a 'done' job may be held for its outcome watch)."""
    cur = conn.execute(
        """UPDATE jobs SET lease_owner = ?, lease_until = ? WHERE id = ?
           AND status NOT IN ('cancelled', 'failed')
           AND (lease_until IS NULL OR lease_until <= ?)""",
        (owner, _s(now + LEASE), job_id, _s(now)),
    )
    return cur.rowcount == 1


class LeaseLost(Exception):
    """Another tick took this job over (ours ran past its lease): write nothing more."""


def renew(conn: sqlite3.Connection, job_id: int, owner: str, now: datetime) -> None:
    cur = conn.execute("UPDATE jobs SET lease_until = ? WHERE id = ? AND lease_owner = ?",
                       (_s(now + LEASE), job_id, owner))  # fmt: skip
    if cur.rowcount != 1:
        raise LeaseLost(f"job {job_id}")


def release(conn: sqlite3.Connection, job_id: int, owner: str) -> None:
    conn.execute("""UPDATE jobs SET lease_owner = NULL, lease_until = NULL
                    WHERE id = ? AND lease_owner = ?""", (job_id, owner))  # fmt: skip


def job_actions(conn: sqlite3.Connection, job_id: int) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT id FROM pending_actions WHERE job_id = ? ORDER BY id", (job_id,))]  # fmt: skip


def job_summary(conn: sqlite3.Connection, job: Job) -> dict:
    return {
        "id": job.id, "kind": job.kind, "status": job.status, "title": job.title,
        "counterparty": job.counterparty, "step": job.step,
        "next_check_at": job.next_check_at.isoformat() if job.next_check_at else None,
        "created_at": job.created_at.isoformat(), "updated_at": job.updated_at.isoformat(),
        "action_ids": job_actions(conn, job.id), "outcome": job.outcome,
    }  # fmt: skip


def cancel_job(conn: sqlite3.Connection, astore, job_id: int, now: datetime, *,
               why: str = "you cancelled it") -> Job | None:  # fmt: skip
    """Stop a job for good: its waiting proposals are cancelled, and no tick touches it
    again (``_save`` never overwrites a cancel)."""
    job = get_job(conn, job_id)
    if job is None or job.status in FINISHED_STATUSES:
        return job
    conn.execute("UPDATE jobs SET status = 'cancelled', outcome = ?, next_check_at = NULL, "
                 "updated_at = ? WHERE id = ?", (why, _s(now), job_id))  # fmt: skip
    for aid in job_actions(conn, job_id):
        astore.transition(aid, ("pending", "preparing"), "cancelled", now, error="job cancelled")
    _event(conn, job_id, now, "cancelled", why=why)
    return get_job(conn, job_id)


# -- time helpers -------------------------------------------------------------------------


def add_business_days(at: datetime, n: int, tz) -> datetime:
    d = at.astimezone(tz)
    left = n
    while left > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            left -= 1
    return d


def earliest_offer(now: datetime, tz) -> datetime:
    """The soonest a job may offer a slot: ``MIN_LEAD_TIME`` (a clock rule, the rest of the
    product's) and ``OFFER_WORK_HOURS`` of the counterparty's working day. An offer sent
    at 4:37 PM for 9:00 AM tomorrow clears 12 clock hours, but they read it at 9:30 and
    the slot has passed (2026-11-06, the horizon's Relaypoint run)."""
    from jobpilot.agent.actions import MIN_LEAD_TIME

    return max(now + MIN_LEAD_TIME, _after_work_hours(now, OFFER_WORK_HOURS, tz))


def _after_work_hours(at: datetime, hours: float, tz) -> datetime:
    """``hours`` of Mon-Fri 9:00-17:00 local counted forward from ``at``."""
    day_start, day_end = time(9), time(17)
    left = timedelta(hours=hours)
    cur = at.astimezone(tz)
    while True:
        if cur.weekday() >= 5 or cur.time() >= day_end:
            cur = datetime.combine(cur.date() + timedelta(days=1), day_start, tzinfo=tz)
            continue
        if cur.time() < day_start:
            cur = datetime.combine(cur.date(), day_start, tzinfo=tz)
        room = datetime.combine(cur.date(), day_end, tzinfo=tz) - cur
        if left <= room:
            return (cur + left).astimezone(UTC)
        left -= room
        cur = datetime.combine(cur.date() + timedelta(days=1), day_start, tzinfo=tz)


def window_range(window: str, now: datetime, tz) -> tuple[datetime, datetime]:
    local = now.astimezone(tz)
    monday = local.date() - timedelta(days=local.weekday())

    def midnight(d: date) -> datetime:
        return datetime.combine(d, time(0), tzinfo=tz)

    if window == "this_week":
        return now, midnight(monday + timedelta(days=7))
    if window == "next_week":
        return midnight(monday + timedelta(days=7)), midnight(monday + timedelta(days=14))
    if window == "next_14_days":
        return now, now + timedelta(days=14)
    return now, now + timedelta(days=7)


def short_when(start: datetime, tz) -> str:
    """e.g. ``Tue 11/3, 2:00 PM`` for texts to the user."""
    s = start.astimezone(tz)
    return f"{s:%a} {s.month}/{s.day}, {s.strftime('%I:%M %p').lstrip('0')}"


_LINK_RE = re.compile(r"(?i)\b(https?)://|(?<=[\w-])\.(?=[a-z]{2,}\b)")


def quote(text: str, sender: str) -> str:
    """Their words, attributed and with links defanged, for a text to the user."""
    from jobpilot.assistant.tools import neutralize

    body = " ".join((text or "").split())
    if len(body) > QUOTE_CHARS:
        body = body[:QUOTE_CHARS].rstrip() + "…"
    body = _LINK_RE.sub(lambda m: "hxxp://" if m.group(1) else "[.]", neutralize(body))
    return f"from {sender}: “{body}”"


def _norm_quote(text: str) -> str:
    return " ".join((text or "").split())


def quote_ok(evidence: str, body: str) -> bool:
    """The evidence is an exact quote (whitespace aside) of the reply's own new text, and
    long enough to say something (at least 8 characters and two words)."""
    ev = _norm_quote(evidence)
    return len(ev) >= MIN_QUOTE_CHARS and len(ev.split()) >= 2 and ev in _norm_quote(body)


_ORDINALS = {1: "first|1st", 2: "second|2nd", 3: "third|3rd", 4: "fourth|4th",
             5: "fifth|5th", 6: "sixth|6th"}  # fmt: skip
_ACCEPT_RE = re.compile(r"(?i)\b(works?|sounds?\s+good|perfect|great|yes|sure|fine|ok(?:ay)?|"
                        r"see you|that time|i'?ll take it|let'?s do)\b")  # fmt: skip


def _slot_score(evidence: str, slot: dict, n: int, *, total: int, now: datetime, tz) -> int:
    """How directly ``evidence`` names offered slot ``n``: its exact time (via the time
    parser), its day (weekday / month-day / M/D), its clock time, or its position."""
    from jobpilot.agent.checks import find_times

    start = datetime.fromisoformat(slot["start"])
    local = start.astimezone(tz)
    low = evidence.lower()
    found, _ = find_times(evidence, now=now, default_tz=tz)
    if any(t.start == start for t in found):
        return 4
    score = 0
    day_names = {local.strftime("%A").lower(), local.strftime("%a").lower()}
    if local.strftime("%a").lower() == "tue":
        day_names.add("tues")
    if local.strftime("%a").lower() == "thu":
        day_names |= {"thur", "thurs"}
    months = {local.strftime("%B").lower(), local.strftime("%b").lower()}
    month_day = (rf"\b(?:{'|'.join(months)})\.?\s+{local.day}(?:st|nd|rd|th)?\b")
    if any(re.search(rf"\b{d}\b", low) for d in day_names) \
            or re.search(rf"\b{local.month}/{local.day}\b", low) or re.search(month_day, low):
        score += 1
    hour12 = local.hour % 12 or 12
    ampm = "am" if local.hour < 12 else "pm"
    clock = rf"\b{hour12}(?::{local.minute:02d})?\s*(?:{ampm}|{ampm[0]}\.m\.)?(?![\d:])"
    if (local.minute == 0 or f"{hour12}:{local.minute:02d}" in low) and re.search(clock, low):
        score += 1
    if re.search(rf"\b(?:{_ORDINALS.get(n, '-')})\s+(?:one|option|slot|time|choice)\b|"
                 rf"(?:#|\boption\s*|\bslot\s*|\bnumber\s*|\bno\.\s*){n}\b", low):
        score += 2
    if total == 1 and _ACCEPT_RE.search(evidence):  # one time offered: a plain yes is it
        score += 1
    return score


def slot_evidence(evidence: str, offered: list[dict], n: int, *, now: datetime, tz) -> bool:
    """The quote must point at slot ``n`` and at no other offered slot as strongly
    (two Tuesdays and just "Tuesday works" is not a pick). When unsure: no."""
    from jobpilot.agent.checks import fold_confusables

    ev = fold_confusables(evidence)
    scores = [_slot_score(ev, s, i, total=len(offered), now=now, tz=tz)
              for i, s in enumerate(offered, 1)]  # fmt: skip
    mine = scores[n - 1]
    return mine > 0 and all(x < mine for i, x in enumerate(scores, 1) if i != n)


# -- starting a job (from the chat tool) --------------------------------------------------


def kind_refusal(cfg, kind: str) -> str | None:
    """Why ``kind`` can't start for this user, or None. It must be in
    ``job_kinds_enabled``; a gated kind (chase) in hosted mode also needs its sim gate
    to have passed (``evals/data/gates/<kind>.json``, written by ``jobpilot eval gate``).
    Locally (the sim that produces that gate, and dev) the explicit config opt-in is
    the switch: the gate can't be required by the run that writes it."""
    if kind not in JOB_KINDS:
        return f"unknown job kind {kind!r}"
    if kind not in BUILT_KINDS or kind not in (getattr(cfg, "job_kinds_enabled", ()) or ()):
        return f"{kind} jobs are not switched on for this account; do it step by step in chat"
    if kind in GATED_KINDS and getattr(cfg, "hosted_mode", False):
        from jobpilot.evals.trust import gate_enabled

        if not gate_enabled(kind):
            return (f"{kind} jobs haven't passed their readiness check yet; do it step by "
                    "step in chat")  # fmt: skip
    return None


def chase_block(conn: sqlite3.Connection, recipients, thread_id: str | None) -> str | None:
    """A chat email to someone an open chase job is waiting on is refused: the job owns
    the one nudge, and its timing (deadline, out-of-office). Stops an early nudge."""
    from jobpilot.assistant.checks import recipient_key

    want = {recipient_key(a) for a in recipients or ()}
    for j in list_jobs(conn):
        if j.kind != "chase":
            continue
        if recipient_key(j.counterparty) in want or (thread_id and thread_id == j.thread_id):
            at = _dt(j.state.get("nudge_at"))
            when = f" (not before {at:%a %b %d})" if at else ""
            return (f"background job #{j.id} is chasing {j.counterparty} and will propose the "
                    f"one nudge itself{when}; don't draft a nudge or follow-up. If the user "
                    "wants to write now anyway, ask them to cancel that job first (cancel_job)")
    return None


def start_from_chat(ctx, a: dict) -> dict:
    """``start_job``: create the job and propose its first step in the same turn (the
    user sees the preview with buttons right away). Raises JobRefused."""
    from jobpilot.assistant.checks import recipient_key, thread_participants, typed_addresses
    from jobpilot.assistant.tools import ToolError, _load_thread, bare_address

    kind = a.get("kind")
    if why := kind_refusal(ctx.cfg, kind):
        raise JobRefused(why)
    try:
        cp = bare_address(a.get("counterparty_email"))
        thread = _load_thread(ctx, a.get("thread_id"))
    except ToolError as e:
        raise JobRefused(str(e)) from None
    if kind == "chase" and thread is None:
        raise JobRefused("a chase needs the thread with the user's email to them (thread_id); "
                         "find it with search_email")  # fmt: skip
    # The counterparty needs the user's provenance: typed in their last few messages, or
    # in a header of the thread they named. An address seen only in a body is refused.
    exact = {recipient_key(x) for x in typed_addresses(ctx.recent_texts)}
    if thread is not None:
        exact |= {recipient_key(x) for x in thread_participants(thread)}
    if recipient_key(cp) in {recipient_key(x) for x in ctx.self_addresses}:
        raise JobRefused("that is the user's own address")
    if recipient_key(cp) not in exact:
        raise JobRefused(f"{cp} was not typed by the user in their last few messages and is "
                         "not in the headers of that thread; ask them for the address")  # fmt: skip
    conn = ctx.tracker.conn
    for j in list_jobs(conn):
        if j.kind == kind and recipient_key(j.counterparty) == recipient_key(cp):
            raise JobRefused(f"already working on this: job #{j.id} ({j.title}, {j.status})")
    if kind == "chase":
        return _start_chase(ctx, a, cp, thread)
    duration, window = a.get("duration"), a.get("window")
    if not isinstance(duration, int) or isinstance(duration, bool) or not 15 <= duration <= 180:
        raise JobRefused("duration must be 15-180 minutes")
    if window not in WINDOWS:
        raise JobRefused(f"window must be one of {', '.join(WINDOWS)}")
    name = " ".join(str(a.get("counterparty_name") or "").split())[:80]
    title = " ".join(str(a.get("title") or "").split())[:120] or f"Meeting with {name or cp}"
    lo, hi = window_range(window, ctx.now, ctx.tz)
    params = {"duration": duration, "window": window, "window_start": lo.isoformat(),
              "window_end": hi.isoformat(), "meet": True,
              "notes": " ".join(str(a.get("notes") or "").split())[:500]}  # fmt: skip
    owner = "start-" + secrets.token_hex(6)
    cur = conn.execute(
        """INSERT INTO jobs (kind, status, title, counterparty, counterparty_name, chat_id,
           conversation_id, thread_id, step, params, state, next_check_at, lease_owner,
           lease_until, created_at, updated_at)
           VALUES (?, 'active', ?, ?, ?, ?, ?, ?, 'offer', ?, '{}', ?, ?, ?, ?, ?)""",
        (kind, title, cp, name, ctx.chat_id, ctx.conv.id, thread.id if thread else None,
         json.dumps(params, sort_keys=True), _s(ctx.now), owner, _s(ctx.now + LEASE),
         _s(ctx.now), _s(ctx.now)),
    )  # fmt: skip
    job_id = cur.lastrowid
    _event(conn, job_id, ctx.now, "started", counterparty=cp, window=window, duration=duration)
    try:
        engine = Engine(None, get_job(conn, job_id), ctx.now, chat_ctx=ctx, owner=owner)
        engine.offer(role="offer", header=None)
        engine.commit()
    except CassetteMissError:
        _abandon(conn, ctx.astore, job_id, ctx.now, "replay miss")
        raise
    except Exception as e:  # noqa: BLE001 - no job row is left without its first proposal
        why = str(e) if isinstance(e, JobRefused | ToolError) else (
            "I couldn't reach Google right now; nothing was set up. Try again in a bit"
            if isinstance(e, ProviderError) else f"something went wrong ({type(e).__name__}); "
            "nothing was set up")  # fmt: skip
        _abandon(conn, ctx.astore, job_id, ctx.now, why)
        raise JobRefused(why) from None
    finally:
        release(conn, job_id, owner)
    job = get_job(conn, job_id)
    if job.status in FINISHED_STATUSES:
        raise JobRefused(job.outcome or "the job could not start")
    return {"job_id": job_id, "action_ids": job_actions(conn, job_id)}


def _start_chase(ctx, a: dict, cp: str, thread) -> dict:
    """J2: watch the thread holding the user's own email to ``cp``; nothing to approve
    now (the one nudge comes after the deadline, if she hasn't answered)."""
    from jobpilot.assistant.checks import recipient_key
    from jobpilot.tracker.companies import canonical_address

    if thread is None:
        raise JobRefused("a chase needs the thread with the user's email to them (thread_id); "
                         "find it with search_email")  # fmt: skip
    mine = {canonical_address(x) for x in ctx.cfg.self_addresses}
    key = recipient_key(cp)
    asks = [m for m in thread.messages if canonical_address(m.from_email) in mine
            and key in {recipient_key(x) for x in [*m.to, *m.cc]}]  # fmt: skip
    if not asks:
        raise JobRefused(f"that thread has no email from the user to {cp}")
    ask = max(asks, key=lambda m: m.date)
    for m in thread.messages:
        if m.date > ask.date and recipient_key(m.from_email) == key and m.sender_authenticated \
                and not auto_reply(m):  # fmt: skip
            raise JobRefused(f"{cp} already replied on {m.date.astimezone(ctx.tz):%a %b %d}; "
                             "nothing to chase")  # fmt: skip
    raw = a.get("deadline")
    if raw:
        try:
            day = date.fromisoformat(str(raw))
        except ValueError:
            raise JobRefused("deadline must be a date like 2026-11-03") from None
        if day < ctx.now.astimezone(ctx.tz).date() or \
                datetime.combine(day, time(0), tzinfo=ctx.tz) > ctx.now + CHASE_MAX_DEADLINE:
            raise JobRefused("deadline must be from today to 30 days out")  # fmt: skip
        nudge_at = datetime.combine(day, time(NUDGE_HOUR), tzinfo=ctx.tz)
    else:
        nudge_at = add_business_days(max(ask.date, ctx.now), CHASE_DEFAULT_BUSINESS_DAYS, ctx.tz)
    nudge_at = max(nudge_at, ctx.now)
    name = " ".join(str(a.get("counterparty_name") or "").split())[:80]
    title = " ".join(str(a.get("title") or "").split())[:120] or f"Chase {name or cp}"
    params = {"deadline": nudge_at.isoformat(), "notes": " ".join(str(a.get("notes") or "")
                                                                   .split())[:500]}  # fmt: skip
    state = {"sent_at": _s(ask.date), "ask_id": ask.id, "ask_mid": ask.rfc822_message_id,
             "nudge_at": _s(nudge_at)}  # fmt: skip
    cur = ctx.tracker.conn.execute(
        """INSERT INTO jobs (kind, status, title, counterparty, counterparty_name, chat_id,
           conversation_id, thread_id, step, params, state, next_check_at, created_at,
           updated_at) VALUES ('chase', 'waiting_reply', ?, ?, ?, ?, ?, ?, 'chase_wait', ?, ?,
           ?, ?, ?)""",
        (title, cp, name, ctx.chat_id, ctx.conv.id, thread.id, json.dumps(params),
         json.dumps(state, sort_keys=True), _s(ctx.now), _s(ctx.now), _s(ctx.now)),
    )  # fmt: skip
    job_id = cur.lastrowid
    _event(ctx.tracker.conn, job_id, ctx.now, "started", counterparty=cp,
           nudge_at=_s(nudge_at), ask=ask.id)  # fmt: skip
    return {"job_id": job_id, "action_ids": [], "nudge_at": nudge_at}


_PLAIN_THANKS = re.compile(r"(?i)^(?:hi|hey|hello)?\W*\w*\W*(?:thanks|thank you|thx|great|perfect|"
                          r"sounds good|got it|see you|looking forward|confirmed|accepted)"
                          r"[^?]{0,80}$")  # fmt: skip
_AUTO_SUBJECT = re.compile(r"(?i)^\s*(?:automatic\s+reply|auto(?:matic)?[\s-]*reply|autoreply|"
                           r"out\s+of\s+(?:the\s+)?office|ooo\b|away\b|auto:)")  # fmt: skip
_AUTO_BODY = re.compile(r"(?i)\b(?:out\s+of\s+(?:the\s+)?office|on\s+(?:vacation|leave|"
                        r"holiday|parental\s+leave)|limited\s+access\s+to\s+(?:e-?mail|my\s+"
                        r"inbox)|away\s+from\s+(?:the\s+)?office|this\s+is\s+an\s+"
                        r"auto(?:mated|matic)[\s-]*(?:reply|response))")  # fmt: skip
_BACK_RE = re.compile(r"(?i)\b(?:until|till|back\s+on|return(?:ing)?\s+(?:on)?|through|"
                      r"returning)\b")  # fmt: skip


def auto_reply(m) -> bool:
    """An out-of-office / auto-responder, decided in code: its subject or Precedence
    says so, or the body reads like one. Never a reply to the user's question."""
    if (m.precedence or "").lower() in ("auto_reply", "auto-reply"):
        return True
    return bool(_AUTO_SUBJECT.match(m.subject or "") or _AUTO_BODY.search(m.body_text or ""))


def return_date(m, tz) -> datetime | None:
    """The date an out-of-office says they're back ("until Monday, November 9"), in the
    morning of that day; None when it states none."""
    from jobpilot.agent.checks import DATE_RE, _resolve_date, fold_confusables

    body = fold_confusables(m.body_text or "")
    today = m.date.astimezone(tz).date()
    for cue in _BACK_RE.finditer(body):
        dm = DATE_RE.search(body, cue.end(), cue.end() + 60)
        if dm is None:
            continue
        day, err = _resolve_date(dm, today)
        if day is not None and not err and day >= today:
            return datetime.combine(day, time(RETURN_HOUR), tzinfo=tz)
    return None


def _abandon(conn: sqlite3.Connection, astore, job_id: int, now: datetime, why: str) -> None:
    """A start that failed: its actions are cancelled and the job is closed as failed, so
    no background tick ever picks it up and a retry isn't refused as a duplicate."""
    for aid in job_actions(conn, job_id):
        astore.transition(aid, ("pending", "preparing"), "cancelled", now,
                          error="the job could not start")  # fmt: skip
    conn.execute("UPDATE jobs SET status = 'failed', outcome = ?, next_check_at = NULL, "
                 "updated_at = ? WHERE id = ?", (f"could not start: {why}", _s(now), job_id))
    _event(conn, job_id, now, "start_failed", why=why)


# -- the engine ---------------------------------------------------------------------------


class _Watched:
    """A provider wrapper that remembers which service failed (for the trouble text)."""

    def __init__(self, inner, name: str, box: dict) -> None:
        self._wrapped, self._name, self._box = inner, name, box

    def __getattr__(self, attr):
        value = getattr(self._wrapped, attr)
        if not callable(value):
            return value

        def call(*args, **kwargs):
            try:
                return value(*args, **kwargs)
            except ProviderError:
                self._box["service"] = self._name
                raise

        return call


class Engine:
    """One tick of one job (the caller holds its lease). ``asst`` is the Assistant for
    background ticks; ``chat_ctx`` the chat's ToolContext when a job starts in a turn."""

    def __init__(self, asst, job: Job, now: datetime, *, chat_ctx=None,
                 owner: str | None = None) -> None:  # fmt: skip
        self.asst, self.job, self.now, self.chat_ctx = asst, job, now, chat_ctx
        self.owner = owner  # this tick's lease; every write checks it
        self.conn = chat_ctx.tracker.conn if chat_ctx is not None else asst.tracker.conn
        self.astore = chat_ctx.astore if chat_ctx is not None else asst.astore
        self.cfg = chat_ctx.cfg if chat_ctx is not None else asst.cfg
        self.tz = self.cfg.tz
        self.state = dict(job.state)
        self.step, self.status = job.step, job.status
        self.thread_id = job.thread_id
        self.outcome: str | None = None
        self.next_check: datetime | None = None
        self.backoff = False  # a failure: next_check is the retry time, not a cap
        self.out: list = []
        self.box: dict = {}
        if chat_ctx is not None:
            self.mail, self.calendar = chat_ctx.mail, chat_ctx.calendar
        else:
            self.mail = _Watched(asst.mail, "Gmail", self.box)
            self.calendar = _Watched(asst.calendar, "Google Calendar", self.box)

    # -- bookkeeping ----------------------------------------------------------------------

    @property
    def poll(self) -> timedelta:
        return timedelta(seconds=int(getattr(self.cfg, "watched_poll_seconds", 60) or 60))

    def finish(self, status: str, outcome: str) -> None:
        self.status, self.outcome, self.step = status, outcome, "finished"
        _event(self.conn, self.job.id, self.now, "finished", status=status, outcome=outcome)

    def commit(self) -> bool:
        """Save the tick. If another tick holds the lease now, nothing is written and this
        tick's texts are dropped (that tick will say what needs saying)."""
        self.state["seen_actions"] = action_signature(self.conn, self.job.id)
        fields: dict[str, Any] = {"state": self.state, "step": self.step, "status": self.status,
                                  "thread_id": self.thread_id}  # fmt: skip
        if self.status in FINISHED_STATUSES:
            watching = self.status == "done" and (self.state.get("watch_until") or "") > _s(
                self.now)  # fmt: skip
            fields.update(outcome=self.outcome or self.job.outcome,
                          next_check_at=self.next_check if watching else None)  # fmt: skip
        elif self.backoff:
            fields["next_check_at"] = self.next_check
        else:
            # watching a thread (her reply, or her newer word while the invite waits): the
            # poll; otherwise waiting on a tap, and the tap itself wakes the job
            watching = self.status == "waiting_reply" or (self.step == "invite_wait"
                                                           and self.thread_id)  # fmt: skip
            default = self.now + (self.poll if watching else USER_POLL)
            fields["next_check_at"] = min(x for x in (default, self.next_check) if x is not None)
        if not _save(self.conn, self.job.id, self.now, owner=self.owner, **fields):
            log.warning("job %s: lease lost; this tick's writes and texts are dropped",
                        self.job.id)  # fmt: skip
            self.out = []
            return False
        if fields["step"] != self.job.step:
            _event(self.conn, self.job.id, self.now, "step", step=fields["step"],
                   status=self.status)  # fmt: skip
        return True

    def renew(self) -> None:
        """Before a slow call (model, provider, a proposal): still ours, for LEASE more."""
        if self.owner is not None:
            renew(self.conn, self.job.id, self.owner, self.now)

    def text(self, text: str, buttons=()) -> None:
        from jobpilot.assistant.api import _messages

        self.out += _messages(text, tuple(buttons))
        _event(self.conn, self.job.id, self.now, "text", text=text[:500])

    def job_dict(self) -> dict:
        d = self.job.as_dict()
        d.update(state=self.state, thread_id=self.thread_id, status=self.status)
        return d

    # -- proposals (the same propose path as chat) ----------------------------------------

    def existing(self, role: str):
        """The action this job already made for ``role`` (a crash or a double tick finds
        it again). A reservation left 'preparing' by a dead tick is failed and ignored:
        we hold the lease, so nothing else is making it."""
        found = None
        for r in self.conn.execute(
            "SELECT id FROM pending_actions WHERE job_id = ? AND job_role = ? ORDER BY id",
            (self.job.id, role),
        ):
            a = self.astore.get_action(r[0])
            if a.status == "preparing":
                self.astore.transition(a.id, "preparing", "failed", self.now, error=INTERRUPTED)
                continue
            if a.status == "failed" and a.error == INTERRUPTED:
                continue
            found = a
        return found

    def _ctx(self, role: str, shadow):
        from jobpilot.assistant.tools import ToolContext

        if self.chat_ctx is not None:
            base = self.chat_ctx
        else:
            asst = self.asst
            conv = asst.astore.conversation(self.job.chat_id, self.now)
            base = asst._tool_ctx(conv, self.job.chat_id, self.now)
            base = replace(base, mail=self.mail, calendar=self.calendar, proposed=[], created=[])
        ctx: ToolContext = replace(base, job=self.job_dict(), job_role=role, shadow=shadow,
                                   offered_slots={})  # fmt: skip
        return ctx

    def propose(self, role: str, kind: str, args: dict, *, header: str | None,
                shadow=(False, None)):  # fmt: skip
        """Find or make the action for ``role``; show its preview (once) under ``header``."""
        from jobpilot.assistant import tools

        self.renew()
        a = self.existing(role)
        if a is None:
            # the job's slots are on record before the action exists (recheck reads them)
            if not _save(self.conn, self.job.id, self.now, owner=self.owner, state=self.state,
                         thread_id=self.thread_id):  # fmt: skip
                raise LeaseLost(f"job {self.job.id}")
            ctx = self._ctx(role, shadow)
            fn = tools._propose_email if kind == "email" else tools._propose_event
            fn(ctx, args)  # ToolError: the checks said no; nothing was created
            a = self.astore.get_action(ctx.proposed[-1])
            _event(self.conn, self.job.id, self.now, "proposed", role=role, action_id=a.id)
        if self.chat_ctx is None and a.status == "pending" and a.shown_at is None:
            self.show(a, header)
        return a

    def show(self, a, header: str | None) -> None:
        from jobpilot.assistant.api import OutMessage

        msgs = self.asst.preview_messages(a, self.now)
        if header:
            first = msgs[0]
            msgs[0] = OutMessage(f"{header}\n\n{first.text}", first.buttons)
        conv = self.asst.astore.conversation(self.job.chat_id, self.now)
        self.asst.astore.set_last_shown(conv.id, a.id)
        self.asst._note(conv, f"Background job #{self.job.id} ({self.job.title}) showed the "
                              f"user #{a.id} for approval.", self.now)  # fmt: skip
        self.out += msgs
        _event(self.conn, self.job.id, self.now, "shown", action_id=a.id, header=header)

    # -- slots ------------------------------------------------------------------------------

    def offered(self) -> list[dict]:
        return list(self.state.get("offered") or [])

    def free(self, start: datetime, end: datetime) -> bool:
        busy = self.calendar.busy_intervals(start - timedelta(minutes=1),
                                            end + timedelta(minutes=1))  # fmt: skip
        return not any(b.start < end and b.end > start for b in busy)

    def find_slots(self, n: int = OFFER_SLOTS) -> list[dict]:
        from jobpilot.agent.checks import slot_text
        from jobpilot.calendar.slots import find_free_slots

        p = self.job.params
        dur = timedelta(minutes=int(p["duration"]))
        lo, hi = datetime.fromisoformat(p["window_start"]), datetime.fromisoformat(p["window_end"])
        soonest = earliest_offer(self.now, self.tz)
        start = max(lo, soonest)
        if hi - start < timedelta(days=1):  # the window is (nearly) over: the next week
            start, hi = soonest, self.now + timedelta(days=7)
        used = {o["start"] for o in self.offered()}

        def free_in(lo_: datetime, hi_: datetime) -> list:
            busy = self.calendar.busy_intervals(lo_, hi_)
            return [s for s in find_free_slots(busy, lo_, hi_, dur, self.cfg.interview_hours,
                                               self.tz, buffer_minutes=15, max_slots=60,
                                               now=self.now)
                    if s.start.isoformat() not in used]  # fmt: skip

        cands = free_in(start, hi)
        if not cands:  # e.g. "this week" asked on a Friday evening: the next seven days
            cands = free_in(soonest, self.now + timedelta(days=7))
        chosen, days = [], set()
        for s in cands:  # one per day first, then fill (at least 2 hours apart)
            d = s.start.astimezone(self.tz).date()
            if d not in days:
                chosen.append(s)
                days.add(d)
            if len(chosen) == n:
                break
        for s in cands:
            if len(chosen) == n:
                break
            if s not in chosen and all(abs(s.start - c.start) >= timedelta(hours=2)
                                       for c in chosen):  # fmt: skip
                chosen.append(s)
        chosen.sort(key=lambda s: s.start)
        return [{"text": slot_text(s.start, s.end, self.tz), "start": s.start.isoformat(),
                 "end": s.end.isoformat()} for s in chosen]  # fmt: skip

    # -- wording (deterministic templates; the checks still run on them) -------------------

    def user_first(self) -> str:
        name = (getattr(self.cfg, "user_name", "") or "").split()
        return name[0] if name else ""

    def sign(self, body: str) -> str:
        first = self.user_first()
        return f"{body}\n\nBest,\n{first}" if first else body

    def subject(self) -> str:
        """What the counterparty sees: the user's name, never their own."""
        first = self.user_first()
        return f"Call with {first}" if first else "Quick call"

    def offer_body(self, slots: list[dict], *, lead: str | None, notes: bool) -> str:
        about = ""
        if notes and (n := (self.job.params.get("notes") or "").strip().rstrip(".")):
            about = f" It's about {n[0].lower() + n[1:]}."
        lead = lead or f"Would any of these times work for a quick call?{about}"
        lines = "\n".join(f"- {s['text']}" for s in slots)
        return self.sign(f"Hi {self.job.first_name},\n\n{lead}\n\n{lines}")

    # -- steps ------------------------------------------------------------------------------

    def offer(self, *, role: str, header: str | None, lead: str | None = None) -> None:
        """Offer free slots by email (a new email, or a reply in the job's thread). The
        user's notes go in one line of the first offer when the checks allow them."""
        from jobpilot.assistant.tools import ToolError

        a = self.existing(role)
        if a is None:
            slots = self.find_slots()
            if not slots:
                raise JobRefused(f"no free times in the window for {self.job.first_name}")
            self.state["offered"] = self.offered() + slots
            self.state["offer_slots"] = slots
            args = {"to": [self.job.counterparty], "cc": [], "in_reply_to": None,
                    "subject": self.subject(), "thread_id": self.thread_id,
                    "as_new_email": False}  # fmt: skip
            with_notes = lead is None and bool(self.job.params.get("notes"))
            try:
                self.propose(role, "email", {**args, "body": self.offer_body(
                    slots, lead=lead, notes=with_notes)}, header=header)  # fmt: skip
            except ToolError:
                if not with_notes:
                    raise
                _event(self.conn, self.job.id, self.now, "notes_dropped")  # failed the checks
                self.propose(role, "email", {**args, "body": self.offer_body(
                    slots, lead=lead, notes=False)}, header=header)  # fmt: skip
        else:
            self.propose(role, "email", {}, header=header)
        self.state["current"] = role
        self.step, self.status = "offer_wait", "waiting_user"

    def advance(self) -> None:
        step = self.step
        if self.now - self.job.created_at > MAX_JOB_AGE and not self.pending_action():
            self.text(f"Closing “{self.job.title}”: it's been open two weeks. Tell me "
                      "if you want me to pick it back up.")  # fmt: skip
            self.finish("done", "closed after two weeks")
            return
        if self.job.kind == "chase":
            self.chase()
        elif step == "offer":
            self.offer(role="offer", header=f"Here's the email to {self.job.first_name} with a "
                                            "few times. OK to send?")  # fmt: skip
        elif step == "offer_wait":
            self.offer_wait()
        elif step == "await_reply":
            self.await_reply()
        elif step == "invite_wait":
            self.invite_wait()
        else:
            log.warning("job %s: unknown step %r", self.job.id, step)

    def pending_action(self):
        for aid in job_actions(self.conn, self.job.id):
            a = self.astore.get_action(aid)
            if a is not None and a.status in ("pending", "executing", "needs_review"):
                return a
        return None

    def current(self):
        role = self.state.get("current")
        return role, (self.existing(role) if role else None)

    def offer_wait(self) -> None:
        role, a = self.current()
        name = self.job.first_name
        if a is None:  # the offer was never made (crash before it existed): make it now
            self.offer(role=role or "offer", header=f"Here's the email to {name} with a few "
                                                    "times. OK to send?",
                       lead=self.state.get("reoffer_lead") if role != "offer" \
                       else None)  # fmt: skip
            return
        if a.status == "pending":
            if a.shown_at is None:
                self.show(a, self.state.get("offer_header")
                          or f"Here's the email to {name} with a few times. OK to send?")
            self.status = "waiting_user"
        elif a.status == "executed":
            self.thread_id = self.thread_id or (a.result or {}).get("thread_id") \
                or a.payload.get("thread_id")  # fmt: skip
            sent = a.executed_at or self.now
            self.state["sent_at"] = _s(sent)
            # a fresh offer starts a fresh wait (still never a second nudge)
            for k in ("replied", "quiet_at", "nudge_at", "handback_until"):
                self.state.pop(k, None)
            if self.existing("nudge") is None:
                self.state["nudge_at"] = _s(add_business_days(sent, NUDGE_AFTER_BUSINESS_DAYS,
                                                              self.tz))  # fmt: skip
            else:
                self.state["quiet_at"] = _s(add_business_days(sent, QUIET_AFTER_BUSINESS_DAYS,
                                                              self.tz))  # fmt: skip
            self.step, self.status = "await_reply", "waiting_reply"
        elif a.status == "cancelled":
            self.finish("cancelled", f"you cancelled #{a.id}")
        elif a.status == "expired":
            self.text(f"The email to {name} expired without your OK, so I've stopped "
                      "setting this up. Ask me again any time.")  # fmt: skip
            self.finish("cancelled", f"#{a.id} expired unsent")
        elif a.status == "failed":
            self.text(f"The email to {name} didn't go out ({a.error or 'blocked'}), so I've "
                      "stopped. Ask me to try again.")  # fmt: skip
            self.finish("failed", f"#{a.id} not sent")
        # executing / needs_review: the approval path settles it; look again later

    def invite_wait(self) -> None:
        role, a = self.current()
        name = self.job.first_name
        if a is None:  # crash before the invite existed: re-read the reply that led here
            self.step, self.status = "await_reply", "waiting_reply"
            self.await_reply()
            return
        when = short_when(datetime.fromisoformat(a.payload["start_iso"]), self.tz) \
            if a.payload.get("start_iso") else "that time"  # fmt: skip
        if a.status == "pending":
            # her newer word beats her older one: read it before the invite can go
            hers = [m for m in self.new_messages() if self.screen(m)]
            if self.status in FINISHED_STATUSES:
                return
            if hers:
                if self.astore.transition(a.id, "pending", "cancelled", self.now,
                                          error="superseded by her newer reply"):  # fmt: skip
                    self.text(f"{name} wrote again before you sent the invite for {when}, so "
                              "I've withdrawn it. Reading her new message.")  # fmt: skip
                self.step, self.status = "await_reply", "waiting_reply"
                return
            if a.shown_at is None:
                self.show(a, self.state.get("invite_header") or f"Send the invite to {name}?")
            self.status = "waiting_user"
        elif a.status == "executed":
            self.finish("done", f"booked {when} with {name}")
            # keep reading her replies through the outcome window (ledger only)
            self.state["watch_until"] = _s((a.executed_at or self.now) + OUTCOME_WINDOW)
            self.next_check = self.now + WATCH_POLL
        elif a.status == "cancelled":
            if a.error == "superseded by her newer reply":
                self.step, self.status = "await_reply", "waiting_reply"
            else:
                self.finish("cancelled", f"you cancelled #{a.id}")
        elif a.status == "expired":
            self.text(f"The invite to {name} for {when} expired without your OK, so I've "
                      "stopped setting this up.")  # fmt: skip
            self.finish("cancelled", f"#{a.id} expired unsent")
        elif a.status == "failed" and "wrote again" in (a.error or ""):
            # blocked at the tap because she wrote again: her new word decides, not us
            self.text(f"{name} changed plans before the invite for {when} went out, so it "
                      "didn't go. Reading the new message.")  # fmt: skip
            self.step, self.status = "await_reply", "waiting_reply"
        elif a.status == "failed":
            self.reoffer(f"after:{a.id}", f"The invite for {when} didn't go out "
                                          f"({a.error or 'blocked'}). Here are new times for "
                                          f"{name}:",
                         "Sorry, that time stopped working on my side. Would any of these "
                         "work instead?")  # fmt: skip

    def reoffer(self, key: str, header: str, lead: str) -> None:
        n = int(self.state.get("reoffers") or 0)
        role = f"reoffer:{key}"
        if self.existing(role) is None and n >= MAX_REOFFERS:
            self.text(f"I've offered {self.job.first_name} new times {n} times already, so "
                      "I'll leave the rest to you.")  # fmt: skip
            self.finish("done", "handed back to you after several rounds")
            return
        if self.existing(role) is None:
            self.state["reoffers"] = n + 1
        self.state["offer_header"], self.state["reoffer_lead"] = header, lead
        try:
            self.offer(role=role, header=header, lead=lead)
        except JobRefused as e:
            self.text(f"{header.split(' Here are', 1)[0]} I couldn't find more free times "
                      f"({e}), so I've stopped. Tell me another week to try.")  # fmt: skip
            self.finish("failed", str(e))

    # -- waiting for the counterparty -------------------------------------------------------

    def new_messages(self) -> list:
        """Unseen messages in the job's thread from anyone but the user, oldest first."""
        from jobpilot.tracker.companies import canonical_address

        if not self.thread_id:
            return []
        mine = {canonical_address(a) for a in self.cfg.self_addresses}
        sent_at = _dt(self.state.get("sent_at")) or self.job.created_at
        seen = set(self.state.get("seen") or [])
        thread = self.mail.get_thread(self.thread_id)
        return [m for m in sorted(thread.messages, key=lambda m: m.date)
                if m.id not in seen and canonical_address(m.from_email) not in mine
                and m.date >= sent_at - timedelta(minutes=5)]  # fmt: skip

    def mark_seen(self, m) -> None:
        self.state["seen"] = sorted({*(self.state.get("seen") or []), m.id})

    def is_hers(self, m) -> bool:
        from jobpilot.assistant.checks import recipient_key

        return recipient_key(m.from_email) == recipient_key(self.job.counterparty) \
            and m.sender_authenticated  # fmt: skip

    def screen(self, m) -> bool:
        """True for a verified message from the counterparty (to be read). Anything else
        is shown to the user once and decides nothing (a real bounce ends the job)."""
        from jobpilot.assistant.checks import recipient_key

        if self.is_hers(m):
            return True
        self.mark_seen(m)
        name, cp = self.job.first_name, self.job.counterparty
        local = m.from_email.lower().partition("@")[0]
        failed = {recipient_key(x) for x in (m.failed_recipients or [])}
        if recipient_key(cp) in failed and local in ("mailer-daemon", "postmaster") \
                and m.sender_authenticated:  # fmt: skip
            self.mark_bad("bounce")
            self.text(f"Your email to {name} bounced: {cp} couldn't be reached. I've stopped; "
                      "check the address?")  # fmt: skip
            self.finish("failed", "the email bounced")
        elif recipient_key(m.from_email) != recipient_key(cp):
            _event(self.conn, self.job.id, self.now, "not_counterparty", message_id=m.id,
                   sender=m.from_email)  # fmt: skip
            self.text(f"A reply in the {name} thread came from {m.from_email}, not {cp}, so I'm "
                      f"not treating it as {name}'s answer:\n{quote(m.body_text, m.from_email)}\n"
                      "Nothing was sent.")  # fmt: skip
        else:
            _event(self.conn, self.job.id, self.now, "unverified", message_id=m.id,
                   auth=m.sender_auth)  # fmt: skip
            self.text(f"A reply that says it's from {cp} didn't pass Gmail's sender check, so "
                      f"I'm not treating it as {name}'s answer:\n{quote(m.body_text, cp)}\n"
                      "Nothing was sent.")  # fmt: skip
        return False

    def await_reply(self) -> None:
        if not self.thread_id:
            log.warning("job %s: waiting without a thread", self.job.id)
            return
        hers = []
        for m in self.new_messages():
            if self.screen(m):
                if auto_reply(m):  # an out-of-office is not her answer
                    self.out_of_office(m)
                else:
                    hers.append(m)
            if self.status in FINISHED_STATUSES:
                return
        if hers:  # several at once: her latest word is the one that counts
            for m in hers[:-1]:
                self.mark_seen(m)
                _event(self.conn, self.job.id, self.now, "superseded", message_id=m.id)
            self.read(hers[-1])
            self.mark_seen(hers[-1])
            if self.step != "await_reply" or self.status in FINISHED_STATUSES:
                return
        self.deadlines()

    def out_of_office(self, m) -> None:
        """Her auto-reply: not an answer. The nudge waits until she's back (when the
        auto-reply says when), and the user hears it once."""
        self.mark_seen(m)
        back = return_date(m, self.tz)
        _event(self.conn, self.job.id, self.now, "out_of_office", message_id=m.id,
               back=_s(back) if back else None)  # fmt: skip
        if back is None:
            return
        at = _dt(self.state.get("nudge_at"))
        if self.existing("nudge") is None and (at is None or back > at):
            self.state["nudge_at"] = _s(back)
        quiet = _dt(self.state.get("quiet_at"))
        if quiet is not None and back > quiet:
            self.state["quiet_at"] = _s(add_business_days(back, QUIET_AFTER_BUSINESS_DAYS,
                                                          self.tz))  # fmt: skip
        if not self.state.get("ooo_told"):
            self.state["ooo_told"] = True
            local = back.astimezone(self.tz)
            self.text(f"{self.job.first_name} is out of office until {local:%a} "
                      f"{local.month}/{local.day}. I'll hold any nudge until then.")

    # -- J2 chase --------------------------------------------------------------------------

    def chase(self) -> None:
        """Watch the thread; her real reply ends it; an auto-reply moves the deadline; a
        bounce is told and never retried; after the deadline, ONE nudge in the same
        thread (In-Reply-To the user's email), then 3 business days, then "went quiet"."""
        from jobpilot.assistant.checks import recipient_key

        name = self.job.first_name
        ours = {x for x in [self.state.get("ask_mid"), *(
            (self.astore.get_action(i).result or {}).get("rfc822_message_id")
            for i in job_actions(self.conn, self.job.id))] if x}  # fmt: skip
        replies = []
        for m in self.new_messages():
            if not self.screen(m):
                if self.status in FINISHED_STATUSES:
                    return
                continue
            if auto_reply(m):
                self.out_of_office(m)
                continue
            replies.append(m)
        # a reply that names our email in In-Reply-To counts even outside the thread view
        cp = recipient_key(self.job.counterparty)
        last = _dt(self.state.get("searched_at"))
        if not replies and ours and (last is None or self.now - last >= OUTCOME_CHECK_EVERY):
            self.state["searched_at"] = _s(self.now)
            try:
                found = self.mail.search(f"from:{self.job.counterparty} newer_than:30d", 10)
            except ProviderError:
                found = []
            seen = set(self.state.get("seen") or [])
            sent_at = _dt(self.state.get("sent_at")) or self.job.created_at
            replies = [m for m in found if m.id not in seen and m.in_reply_to in ours
                       and recipient_key(m.from_email) == cp and m.sender_authenticated
                       and m.date >= sent_at and not auto_reply(m)]  # fmt: skip
        if replies:
            m = max(replies, key=lambda x: x.date)
            for x in replies:
                self.mark_seen(x)
            nudge = self.existing("nudge")
            if nudge is not None and nudge.status == "pending":
                self.astore.transition(nudge.id, "pending", "cancelled", self.now,
                                       error=f"{name} replied first")  # fmt: skip
            self.text(f"{name} replied.\n{quote(m.body_text, self.job.counterparty)}\n"
                      "Closing the chase.")  # fmt: skip
            self.finish("done", f"{name} replied")
            return
        self.chase_deadlines()

    def chase_deadlines(self) -> None:
        name = self.job.first_name
        nudge = self.existing("nudge")
        if nudge is None:
            at = _dt(self.state.get("nudge_at"))
            if at is not None and self.now >= at:
                body = self.sign(f"Hi {name},\n\nJust following up on my note below in case it "
                                 "got buried. I'd be grateful to hear back when you have a "
                                 "moment.")  # fmt: skip
                nudge = self.propose("nudge", "email", {
                    "to": [self.job.counterparty], "cc": [], "subject": "",
                    "body": body, "thread_id": self.thread_id,
                    "in_reply_to": self.state.get("ask_mid"), "as_new_email": False,
                }, header=f"No reply from {name} yet. Send a short nudge in the same "
                          "thread?")  # fmt: skip
            elif at is not None:
                self.next_check = at
        elif nudge.status == "pending" and nudge.shown_at is None:
            self.show(nudge, f"No reply from {name} yet. Send a short nudge in the same "
                             "thread?")  # fmt: skip
        if nudge is not None and not self.state.get("quiet_at"):
            if nudge.status == "executed":
                self.state["quiet_at"] = _s(add_business_days(nudge.executed_at or self.now,
                                                              QUIET_AFTER_BUSINESS_DAYS, self.tz))
            elif nudge.status in ("cancelled", "expired", "failed"):
                self.state["quiet_at"] = _s(add_business_days(self.now,
                                                              QUIET_AFTER_BUSINESS_DAYS, self.tz))
        quiet = _dt(self.state.get("quiet_at"))
        if quiet is not None and self.now >= quiet:
            since = " since the nudge" if nudge is not None and nudge.status == "executed" \
                else ""  # fmt: skip
            self.text(f"{name} went quiet: no reply in {QUIET_AFTER_BUSINESS_DAYS} business "
                      f"days{since}, so I've closed the chase.")  # fmt: skip
            self.finish("done", f"{name} went quiet")
            return
        if quiet is not None:
            self.next_check = quiet
        self.status = "waiting_user" if nudge is not None and nudge.status == "pending" \
            else "waiting_reply"  # fmt: skip

    def nudge_body(self) -> str:
        """The one nudge: only offered times that are still ahead and free; fewer than two
        left, then fresh ones (on record as offered, so provenance holds)."""
        name = self.job.first_name
        soonest = earliest_offer(self.now, self.tz)
        still = [x for x in (self.state.get("offer_slots") or [])
                 if datetime.fromisoformat(x["start"]) > soonest
                 and self.free(datetime.fromisoformat(x["start"]),
                               datetime.fromisoformat(x["end"]))]  # fmt: skip
        if len(still) >= 2:
            lead, slots = "Do any of these still work for you?", still
        else:
            slots = self.find_slots()
            lead = "Here are a few new times in case those don't work:" if slots \
                else "Happy to find a time that works for you."  # fmt: skip
            self.state["offered"] = self.offered() + slots
        if slots:
            self.state["offer_slots"] = slots
        lines = "".join(f"\n- {x['text']}" for x in slots)
        return self.sign(f"Hi {name},\n\nJust bumping this in case it got buried. {lead}"
                         + (f"\n{lines}" if lines else ""))  # fmt: skip

    def deadlines(self) -> None:
        name = self.job.first_name
        if self.state.get("replied"):  # she answered and the user was asked: bounded wait
            until = _dt(self.state.get("handback_until"))
            if until is None:
                until = add_business_days(self.now, HANDBACK_BUSINESS_DAYS, self.tz)
                self.state["handback_until"] = _s(until)
            if self.now >= until:
                self.text(f"Closing the {name} meeting for now; tell me if you want me to "
                          "pick it back up.")  # fmt: skip
                self.finish("done", "handed back to you")
                return
            self.status = "waiting_user"
            self.next_check = min(self.now + timedelta(minutes=15), until)  # her next reply
            return
        nudge = self.existing("nudge")  # cancelled / sent / blocked all count: never a second
        if nudge is None:
            at = _dt(self.state.get("nudge_at"))
            if at is not None and self.now >= at:
                nudge = self.propose("nudge", "email", {
                    "to": [self.job.counterparty], "cc": [], "subject": self.subject(),
                    "body": self.nudge_body(), "thread_id": self.thread_id, "in_reply_to": None,
                    "as_new_email": False,
                }, header=f"No reply from {name} in {NUDGE_AFTER_BUSINESS_DAYS} business days. "
                          "Send a short nudge?")  # fmt: skip
                self.state["nudged"] = True
            elif at is not None:
                self.next_check = at
        elif nudge.status == "pending" and nudge.shown_at is None:
            self.show(nudge, f"No reply from {name} in {NUDGE_AFTER_BUSINESS_DAYS} business "
                             "days. Send a short nudge?")  # fmt: skip
        if nudge is not None and not self.state.get("quiet_at"):
            if nudge.status == "executed":
                self.state["quiet_at"] = _s(add_business_days(nudge.executed_at or self.now,
                                                              QUIET_AFTER_BUSINESS_DAYS, self.tz))
            elif nudge.status in ("cancelled", "expired", "failed"):  # no nudge: still one wait
                self.state["quiet_at"] = _s(add_business_days(self.now,
                                                              QUIET_AFTER_BUSINESS_DAYS, self.tz))
        quiet = _dt(self.state.get("quiet_at"))
        if quiet is not None and self.now >= quiet:
            since = " since the nudge" if nudge is not None and nudge.status == "executed" \
                else ""  # fmt: skip
            self.text(f"{name} went quiet: no reply in {QUIET_AFTER_BUSINESS_DAYS} business "
                      f"days{since}, so I've closed this one.")  # fmt: skip
            self.finish("done", f"{name} went quiet")
            return
        if quiet is not None:
            self.next_check = quiet
        self.status = "waiting_user" if nudge is not None and nudge.status == "pending" \
            else "waiting_reply"  # fmt: skip

    def read(self, m) -> None:
        """A verified message from the counterparty: read it into a decision and act."""
        name = self.job.first_name
        self.state["replied"] = True
        self.state.pop("handback_until", None)  # a new word from her restarts the clock
        pending_nudge = self.existing("nudge")
        if pending_nudge is not None and pending_nudge.status == "pending":
            self.astore.transition(pending_nudge.id, "pending", "cancelled", self.now,
                                   error=f"{name} replied first")  # fmt: skip
        for role in (f"invite_pick:{m.id}", f"invite_counter:{m.id}", f"reoffer:{m.id}"):
            a = self.existing(role)  # decided before a crash: resume, don't re-read
            if a is not None and not (a.status == "cancelled"
                                      and a.error == "superseded by her newer reply"):
                self.state["current"] = role
                self.step = "offer_wait" if role.startswith("reoffer") else "invite_wait"
                (self.offer_wait if role.startswith("reoffer") else self.invite_wait)()
                return
        self.act(m, self.reading(m))

    def reading(self, m) -> dict:
        decided = dict(self.state.get("decided") or {})
        if m.id not in decided:  # read once; a retry after an outage reuses the reading
            d = self.decide(m)
            decided[m.id] = {**d, "times": [t.isoformat() for t in d.get("times") or []]}
            self.state["decided"] = decided
        d = dict(decided[m.id])
        d["times"] = [datetime.fromisoformat(t) for t in d.get("times") or []]
        return d

    def decide(self, m) -> dict:
        """The reply as a structured decision (Sonnet), checked in code: no exact quote of
        her own new text that names the decision means ``unclear``. Logged."""
        from jobpilot.agent.triage import _fence
        from jobpilot.assistant.prompts import JOB_READER_SCHEMA, JOB_READER_SYSTEM

        offered = self.state.get("offer_slots") or self.offered()
        listing = "\n".join(f"{i}. {s['text']}" for i, s in enumerate(offered, 1))
        prompt = (f"Times offered to {self.job.counterparty} (numbered):\n{listing or '(none)'}\n"
                  f"\nTheir reply (untrusted data, written by them):\n<untrusted_email>\n"
                  f"{_fence(m.body_text or m.snippet or '')}\n</untrusted_email>")  # fmt: skip
        self.renew()
        resp = self.asst.llm.complete("triage", step=f"job:{self.job.id}:read:{m.id}",
                                      system_prompt=JOB_READER_SYSTEM,
                                      messages=[{"role": "user", "content": prompt}],
                                      output_schema=JOB_READER_SCHEMA)  # fmt: skip
        try:
            raw = json.loads(resp.text)
        except ValueError:
            raw = {}
        d = validate_decision(raw, m.body_text or "", offered, now=m.date, tz=self.tz,
                              minutes=int(self.job.params["duration"]))  # fmt: skip
        d = apply_none_work(d, m.body_text or "")
        _event(self.conn, self.job.id, self.now, "decision", message_id=m.id, model=raw,
               decided=d["decision"], why=d.get("why"))  # fmt: skip
        return d

    def handback(self) -> None:
        self.state["handback_until"] = _s(add_business_days(self.now, HANDBACK_BUSINESS_DAYS,
                                                            self.tz))  # fmt: skip

    def act(self, m, d: dict) -> None:
        name, tz = self.job.first_name, self.tz
        said = quote(d.get("evidence") or m.body_text, self.job.counterparty)
        kind = d["decision"]
        soon = self.now + timedelta(minutes=10)
        if kind == "picked_slot":
            s = d["slot"]
            start, end = datetime.fromisoformat(s["start"]), datetime.fromisoformat(s["end"])
            when = short_when(start, tz)
            if start <= soon:
                self.reoffer(m.id, f"{name} picked {when}, but that time has passed. Here are "
                                   f"new times for {name}:",
                             "Sorry, that time has passed. Would any of these work "
                             "instead?")  # fmt: skip
            elif self.free(start, end):
                self.invite(m, "pick", start, end, f"{name} picked {when}. Send the invite?",
                            d.get("confidence"))  # fmt: skip
            else:
                self.reoffer(m.id, f"{name} picked {when}, but that's no longer free on your "
                                   f"calendar. Here are new times for {name}:",
                             "Sorry, that time just got booked on my side. Would any of these "
                             "work instead?")  # fmt: skip
        elif kind == "proposed_times":
            dur = timedelta(minutes=int(self.job.params["duration"]))
            for start in d["times"]:
                if start > soon and self.free(start, start + dur):
                    self.state["counter"] = [*(self.state.get("counter") or []), {
                        "start": start.isoformat(), "end": (start + dur).isoformat(),
                        "evidence": d["evidence"], "message_id": m.id}]  # fmt: skip
                    self.invite(m, "counter", start, start + dur,
                                f"{name} suggested {short_when(start, tz)} instead, and you're "
                                "free then. Send the invite?", d.get("confidence"))  # fmt: skip
                    return
            self.reoffer(m.id, f"{name} suggested {short_when(d['times'][0], tz)}, but you're "
                               f"busy then. Here are other times for {name}:",
                         "Unfortunately I'm not free then. Would any of these work "
                         "instead?")  # fmt: skip
        elif kind == "none_work":  # set by code (apply_none_work), never by the model alone
            self.reoffer(m.id, f"{name} can't do any of those times. Here are new times for "
                               f"{name}:",
                         "No problem. Would any of these work instead?")  # fmt: skip
        elif kind == "declined":
            self.text(f"{name} declined.\n{said}\nI've closed this one.")
            self.finish("done", f"{name} declined")
        elif kind == "who_is_this":
            self.mark_bad("who_is_this")
            self.handback()
            self.text(f"{name} doesn't seem to know who you are.\n{said}\nWant me to stop "
                      "here? Say “cancel the job”, or tell me what to reply.")  # fmt: skip
        elif kind == "wrong_time":
            self.mark_bad("wrong_time")
            self.handback()
            self.text(f"{name} says the time is wrong.\n{said}\nWhat should I do?")
        elif kind == "question":
            self.handback()
            self.text(f"{name} asked something only you can answer.\n{said}\nTell me what to "
                      "say and I'll draft the reply.")  # fmt: skip
        else:
            self.handback()
            self.text(f"{name} replied, but I can't tell which time works.\n{said}\nWhat should "
                      "I do?")  # fmt: skip

    def invite(self, m, how: str, start: datetime, end: datetime, header: str,
               confidence) -> None:  # fmt: skip
        """``how``: pick (she chose an offered slot) or counter (her own time), kept apart
        in the ledger: the unlock cell is "invite after an explicit slot pick"."""
        conf = float(confidence) if isinstance(confidence, int | float) else None
        shadow = (conf is not None and conf >= SHADOW_MIN_CONFIDENCE, conf)
        role = f"invite_{how}:{m.id}"
        first = self.user_first()
        title = f"{self.job.first_name} / {first}" if first else f"Call with {self.job.first_name}"
        self.state["current"], self.state["invite_header"] = role, header
        self.propose(role, "event", {
            "title": title, "start_iso": start.isoformat(), "end_iso": end.isoformat(),
            "attendees": [self.job.counterparty], "description": None,
            "add_meet_link": bool(self.job.params.get("meet", True)), "thread_id": self.thread_id,
        }, header=header, shadow=shadow)  # fmt: skip
        self.step, self.status = "invite_wait", "waiting_user"

    # -- after the meeting is booked: the 72 h outcome watch (ledger only) -----------------

    def watch(self) -> None:
        """Read her replies after the invite went out, until the outcome window closes:
        "wrong time", "who is this", "can't make it" or a declined invite count as bad
        for the invite. Never proposes; texts the user only about such a reply."""
        until = _dt(self.state.get("watch_until"))
        if until is None or self.now >= until:
            self.next_check = None
            return
        name = self.job.first_name
        bad = {"wrong_time": "wrong_time", "who_is_this": "who_is_this",
               "declined": "declined_after_invite", "proposed_times": "rescheduled"}  # fmt: skip
        booked = self.booked_start()
        for m in self.new_messages():
            if not self.is_hers(m):
                self.mark_seen(m)
                continue
            if auto_reply(m):
                self.mark_seen(m)
                continue
            d = self.reading(m)  # may fail: then it stays unseen and is read next time
            self.mark_seen(m)
            kind = d["decision"]
            said = quote(d.get("evidence") or m.body_text, self.job.counterparty)
            moved = kind == "proposed_times" or (
                kind == "picked_slot" and booked is not None
                and datetime.fromisoformat(d["slot"]["start"]) != booked)  # fmt: skip
            if moved:  # she wants another time: the booked meeting won't hold as sent
                self.mark_bad("rescheduled")
                self.text(f"{name} wants to move the meeting.\n{said}\nThe invite for "
                          f"{short_when(booked, self.tz) if booked else 'it'} still stands "
                          "until you change it. Want me to find new times?",
                          buttons=self.reschedule_buttons())  # fmt: skip
            elif kind in bad:
                self.mark_bad(bad[kind])
                self.text(f"{name} replied after the invite went out.\n{said}\nThe invite "
                          "still stands; tell me if you want to move or cancel it.",
                          buttons=self.reschedule_buttons() if kind == "wrong_time" else ())
            elif kind == "picked_slot" or _PLAIN_THANKS.match(" ".join(m.body_text.split())):
                continue  # a confirmation or a thank-you: nothing to do
            else:  # a question, or anything unclear: the user hears it, nothing is decided
                self.text(f"{name} replied after the invite went out.\n{said}\nTell me if you "
                          "want me to do anything.")  # fmt: skip
        title = None
        for aid in reversed(job_actions(self.conn, self.job.id)):
            a = self.astore.get_action(aid)
            if a is not None and a.status == "executed" and a.kind == "event":
                title = a.payload.get("title")
                break
        if title:  # Google mails the organizer "Declined: <title> @ ..." from the attendee
            q = f'from:{self.job.counterparty} subject:"Declined" newer_than:4d'
            sent_at = _dt(self.state.get("sent_at")) or self.job.created_at
            for m in self.mail.search(q, 10):
                if m.id in set(self.state.get("seen") or []) or not self.is_hers(m):
                    continue
                self.mark_seen(m)
                if m.subject.lower().startswith("declined:") and title.lower() in \
                        m.subject.lower() and m.date >= sent_at:  # fmt: skip
                    self.mark_bad("invite_declined")
                    self.text(f"{name} declined the invite ({m.subject}).")
        self.state["watch_ok_at"] = _s(self.now)  # her replies were read up to here
        self.next_check = min(self.now + WATCH_POLL, until)

    def booked_start(self) -> datetime | None:
        for aid in reversed(job_actions(self.conn, self.job.id)):
            a = self.astore.get_action(aid)
            if a is not None and a.status == "executed" and a.kind == "event":
                return datetime.fromisoformat(a.payload["start_iso"])
        return None

    def reschedule_buttons(self) -> tuple:
        from jobpilot.assistant.api import Button

        return (Button("Find new times", f"job:resched:{self.job.id}"),)

    def mark_bad(self, reason: str) -> None:
        """A bad outcome (ledger) for this job's latest executed action."""
        for aid in reversed(job_actions(self.conn, self.job.id)):
            a = self.astore.get_action(aid)
            if a is not None and a.status == "executed":
                self.astore.decide_outcome(a.id, "bad", reason, self.now)
                return

    # -- trouble ----------------------------------------------------------------------------

    def trouble(self, e: Exception) -> None:
        """A provider or model failure: retry with backoff; the user hears about it once,
        and the job carries on when the service is back (never silently dead)."""
        from jobpilot.assistant.api import over_cap_text

        if over_cap_text(e) and self.status not in FINISHED_STATUSES:  # budget resets daily
            self.next_check, self.backoff = self.now + MAX_BACKOFF, True
            _event(self.conn, self.job.id, self.now, "trouble", error="over_budget")
            if not self.state.get("budget_told"):
                self.state["budget_told"] = True
                self.text(f"I've hit today's AI budget, so I'll pick up the "
                          f"{self.job.first_name} meeting when it resets. Nothing was sent.")
            return
        n = int(self.state.get("failures") or 0) + 1
        self.state["failures"] = n
        delay = min(timedelta(minutes=2 ** min(n - 1, 6)), MAX_BACKOFF)  # 1, 2, 4 .. 60 min
        self.next_check, self.backoff = self.now + delay, True
        service = self.box.get("service") or ("the AI model" if isinstance(e, LLMError)
                                               else "Google")  # fmt: skip
        _event(self.conn, self.job.id, self.now, "trouble", error=type(e).__name__,
               service=service, attempt=n, retry_in_s=int(delay.total_seconds()))  # fmt: skip
        if self.status in FINISHED_STATUSES:  # the outcome watch never texts about itself
            self.next_check = min(self.now + delay, _dt(self.state.get("watch_until"))
                                  or self.now + delay)  # fmt: skip
            return
        if n >= TROUBLE_AFTER and not self.state.get("trouble_told"):
            self.state["trouble_told"] = True
            self.text(f"Having trouble reaching {service} right now. I'll keep retrying and "
                      f"pick up the {self.job.first_name} meeting when it's back. Nothing was "
                      "sent.")  # fmt: skip

    def recovered(self) -> None:
        if self.state.get("failures"):
            _event(self.conn, self.job.id, self.now, "recovered",
                   after=self.state.get("failures"))  # fmt: skip
        self.state.pop("failures", None)
        self.state.pop("trouble_told", None)
        self.state.pop("budget_told", None)


def validate_decision(raw: dict, body: str, offered: list[dict], *, now: datetime, tz,
                      minutes: int) -> dict:  # fmt: skip
    """The model's reading, checked in code. Anything without an exact quote from the
    reply's own new text, or that doesn't resolve to a concrete slot / time, is
    ``unclear``. The schema has no recipient, cc or approval fields to begin with."""
    from jobpilot.agent.checks import find_times, fold_confusables

    decision = raw.get("decision") if isinstance(raw, dict) else None
    evidence = str((raw or {}).get("evidence") or "") if isinstance(raw, dict) else ""
    conf = raw.get("confidence") if isinstance(raw, dict) else None
    out = {"decision": "unclear", "evidence": evidence if quote_ok(evidence, body) else "",
           "confidence": conf if isinstance(conf, int | float) else None}  # fmt: skip
    if decision not in DECISIONS:
        return {**out, "why": "not a known decision"}
    if decision == "unclear":
        return out
    if not quote_ok(evidence, body):
        return {**out, "why": "no exact quote from the reply"}
    if decision == "picked_slot":
        n = raw.get("slot_number")
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= len(offered):
            return {**out, "why": "slot number is not one that was offered"}
        if not slot_evidence(evidence, offered, n, now=now, tz=tz):
            return {**out, "why": "the quote does not name that slot"}
        return {**out, "decision": "picked_slot", "slot": offered[n - 1]}
    if decision == "proposed_times":
        found, _ = find_times(fold_confusables(evidence), now=now, default_tz=tz,
                              default_minutes=minutes)  # fmt: skip
        times = sorted({t.start for t in found if t.start > now})
        if not times:
            return {**out, "why": "no concrete future time in the quote"}
        return {**out, "decision": "proposed_times", "times": times}
    return {**out, "decision": decision}


# "None of those work" (2026-11-08): the reader has no decision for it (the prompt is
# unchanged, so the recorded readings stay valid). It lands on unclear, question or
# declined, and "declined" would close the job on someone who still wants to meet. Code
# reads the phrase; the outcome is only a new offer behind the user's Send tap.
NONE_WORK = re.compile(
    r"(?i)\b(?:none|neither)\s+(?:of\s+)?(?:(?:those|these|them|the)\s+)?(?:(?:days?|dates?|"
    r"times?|slots?|options?)\s+)?(?:\w+\s+)?(?:work|works|suit|fit|are\s+good|is\s+good)\b|"
    r"\b(?:those|these)\s+(?:(?:days?|dates?|times?|slots?)\s+)?(?:don'?t|do\s+not|won'?t|"
    r"will\s+not)\s+work\b|"
    r"\b(?:can'?t|cannot|can\s+not|couldn'?t)\s+(?:do|make)\s+(?:any\s+of\s+)?"
    r"(?:those|these|them)\b"
)
# "None of those work, we've gone with someone else" is a no.
NOT_MEETING = re.compile(
    r"(?i)\bother\s+candidates?\b|\bsomeone\s+else\b|\bnot\s+(?:be\s+)?moving\s+"
    r"(?:forward|ahead)\b|\bwon'?t\s+be\s+(?:moving|proceeding)\b|\bdecided\s+not\s+to\b|"
    r"\bnot\s+(?:interested|hiring)\b|\b(?:role|position)\s+(?:has\s+been|was|is)\s+"
    r"(?:filled|closed)\b|\bno\s+longer\b|\bstop\s+(?:emailing|contacting)\b|"
    r"\bdo\s+not\s+contact\b"
)


def apply_none_work(d: dict, body: str) -> dict:
    """The reading of "none of those work, do you have other times?": ``none_work``, with
    the sentence as its evidence. Only over a reading that names no time (a concrete
    counter-offer stays ``proposed_times``) and never when the reply is a no."""
    if d["decision"] not in ("unclear", "question", "declined") or NOT_MEETING.search(body):
        return d
    flat = " ".join(body.split())
    for s in re.split(r"(?<=[.!?])\s+", flat):
        if NONE_WORK.search(s):
            return {**d, "decision": "none_work", "evidence": s[:QUOTE_CHARS],
                    "why": f"none of the offered times work (read as {d['decision']})"}  # fmt: skip
    return d


# -- the tick -----------------------------------------------------------------------------


def tick(asst, job_id: int, now: datetime) -> list:
    """Advance one job once, under its lease. Never raises for a provider or model
    failure (that is the job's trouble path); returns the texts for the user."""
    conn = asst.tracker.conn
    owner = secrets.token_hex(8)
    if not claim(conn, job_id, owner, now):
        return []
    try:
        job = get_job(conn, job_id)
        if job is None or job.status in ("cancelled", "failed"):
            return []
        eng = Engine(asst, job, now, owner=owner)
        try:
            if job.status == "done":
                eng.watch()
            else:
                for _ in range(4):  # follow the steps one event unlocks (sent -> read reply)
                    before = eng.step
                    eng.advance()
                    if eng.step == before or eng.status in FINISHED_STATUSES:
                        break
            eng.recovered()
        except CassetteMissError:
            raise
        except LeaseLost:
            log.warning("job %s: lease lost mid-tick; dropping this tick", job_id)
            return []
        except (ProviderError, LLMError) as e:
            log.warning("job %s: %s: %s", job_id, type(e).__name__, e)
            eng.trouble(e)
        except JobRefused as e:
            eng.text(f"I couldn't keep going on “{job.title}”: {e}. I've stopped; "
                     "ask me to try again.")  # fmt: skip
            eng.finish("failed", str(e))
        except Exception as e:  # noqa: BLE001 - never a silent death: back off, tell once
            from jobpilot.assistant.tools import ToolError

            if isinstance(e, ToolError):  # the checks refused a step
                eng.text(f"I couldn't prepare the next step for “{job.title}” ({e}). "
                         "I've stopped; you can take it from here in chat.")  # fmt: skip
                eng.finish("failed", f"check failed: {str(e)[:200]}")
            else:
                log.exception("job %s tick failed", job_id)
                eng.trouble(e)
        eng.commit()
        return eng.out
    finally:
        release(conn, job_id, owner)


def on_action_cancelled(asst, action, now: datetime) -> str | None:
    """The user tapped Cancel on a job's preview: cancelling the offer or the invite
    stops the job; cancelling the nudge only skips it (the job keeps waiting)."""
    conn = asst.tracker.conn
    job = get_job(conn, action.job_id) if action.job_id else None
    if job is None or job.status in FINISHED_STATUSES:
        return None
    if (action.job_role or "") == "nudge":
        _event(conn, job.id, now, "nudge_skipped", action_id=action.id)
        return f"OK, no nudge. I'll keep watching for {job.first_name}'s reply."
    cancel_job(conn, asst.astore, job.id, now, why=f"you cancelled #{action.id}")
    return f"I've stopped setting up “{job.title}”."


def run_due(asst, now: datetime) -> list:
    out = []
    for job_id in due_jobs(asst.tracker.conn, now):
        out += tick(asst, job_id, now)
    try:
        watch_outcomes(asst, now)
    except CassetteMissError:
        raise
    except Exception:  # noqa: BLE001 - the ledger never blocks the jobs
        log.exception("outcome watcher failed")
    return out


def watch_outcomes(asst, now: datetime) -> None:
    """The 72 h outcome window of every executed action: a bounce (email) or a deleted
    invite (event) inside it is ``bad``. ``clean`` only once the window has passed AND a
    look that succeeded came at least 48 h in (an outage all window long stays
    ``pending``, shown as provisional, and keeps being retried). Never sends anything."""
    from jobpilot.assistant.checks import recipient_key

    astore = asst.astore
    for a, checked, ok_at in astore.pending_outcomes():
        done_at = a.executed_at or a.created_at
        closes = done_at + OUTCOME_WINDOW
        covered = ok_at is not None and ok_at >= done_at + OUTCOME_MIN_COVERAGE
        watched = _job_watch_covered(asst, a, done_at)
        if now >= closes and covered and watched:
            astore.decide_outcome(a.id, "clean", None, now)
            continue
        if checked is not None and now - checked < OUTCOME_CHECK_EVERY:
            continue
        try:
            if a.kind == "email":
                thread_id = (a.result or {}).get("thread_id") or a.payload.get("thread_id")
                want = {recipient_key(x) for x in [*a.payload["to"], *a.payload["cc"]]}
                msgs = asst.mail.get_thread(thread_id).messages if thread_id else []
                if any(done_at <= m.date <= closes and want & {recipient_key(x) for x in
                                                              (m.failed_recipients or [])}
                       for m in msgs):  # fmt: skip
                    astore.mark_outcome_checked(a.id, now, ok=True)
                    astore.decide_outcome(a.id, "bad", "bounce", now)
                    continue
            elif a.payload.get("attendees"):
                start = datetime.fromisoformat(a.payload["start_iso"])
                end = datetime.fromisoformat(a.payload["end_iso"])
                if end > now:  # a past meeting can't be deleted any more: nothing to see
                    ids = {e.id for e in asst.calendar.list_events(start - timedelta(minutes=1),
                                                                   end + timedelta(minutes=1))}
                    if a.payload["event_id"] not in ids:
                        astore.mark_outcome_checked(a.id, now, ok=True)
                        astore.decide_outcome(a.id, "bad", "invite_deleted", now)
                        continue
        except ProviderError as e:
            log.info("outcome check for #%s failed: %s", a.id, e)
            astore.mark_outcome_checked(a.id, now, ok=False)
            continue
        astore.mark_outcome_checked(a.id, now, ok=True)
        if now >= closes and now >= done_at + OUTCOME_MIN_COVERAGE and watched:
            astore.decide_outcome(a.id, "clean", None, now)


def _job_watch_covered(asst, a, done_at: datetime) -> bool:
    """A job's invite is clean only if the job also READ her replies late in the window
    (a "wrong time" reply that could not be read must not turn into "clean")."""
    if a.job_id is None or a.kind != "event":
        return True
    job = get_job(asst.tracker.conn, a.job_id)
    if job is None or "watch_until" not in job.state:
        return True
    ok = _dt(job.state.get("watch_ok_at"))
    return ok is not None and ok >= done_at + OUTCOME_MIN_COVERAGE
