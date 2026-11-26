"""The REL background jobs: rows in ``rel_jobs``, ticked under a lease like Phase 8 jobs.

Kinds (each switched on per user in ``job_kinds_enabled``; hosted mode also needs the
kind's gate flag, ``evals/data/gates/<kind>.json`` written by ``jobpilot rel gate``):

* ``contacts``  - refresh relationship memory (read-only; no proposals);
* ``interview`` - an invite -> times offered (via a ``schedule_meeting`` job) -> the
  invite on the calendar -> a day-before prep brief -> a thank-you draft + tracker update;
* ``keep_warm`` - who needs a touch, and a short draft to them;
* ``status``    - a weekly "what's happening" text;
* ``career``    - prep pack, "how did it go?" + thank-you draft + one follow-up nudge, the
  Sunday pipeline text and the offer helper (:mod:`.career`; Gmail drafts only).

Each kind has one *sweep* row (key ``sweep:<kind>``) that finds work and creates item
rows (one per interview thread / per touch, deduped by ``key``). Nothing here executes
anything: every email or invite is a ``pending_action`` made through the assistant's
own propose path (``tools._propose_email`` and its checks), shown with Send / Cancel,
and only the user's tap delivers it (``approval.py`` / ``executor.py``, untouched).

Entry point: :func:`run_due` (the local service and the hosted worker call it right
after ``Assistant.run_jobs``).
"""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta

from jobpilot.errors import CassetteMissError, LLMError, ProviderError
from jobpilot.relationships.store import FINISHED, dt, ensure, job_event, ts

log = logging.getLogger(__name__)

REL_KINDS = ("contacts", "interview", "keep_warm", "status", "career")
# they draft to other people (career: Gmail drafts behind its own Make-draft button)
PROPOSING_KINDS = ("interview", "keep_warm", "career")
LEASE = timedelta(minutes=10)
TROUBLE_BACKOFF = timedelta(minutes=30)


def enabled_kinds(cfg) -> tuple[str, ...]:
    """The REL kinds that run for this user. Every kind reads relationship memory, so
    ``contacts`` comes along with any other. Hosted mode: EVERY kind (contacts included)
    also needs its gate flag passing and current; a kind without one stays off."""
    on = set(getattr(cfg, "job_kinds_enabled", ()) or ())
    kinds = [k for k in REL_KINDS if k in on]
    if kinds and "contacts" not in kinds:
        kinds.insert(0, "contacts")
    if getattr(cfg, "hosted_mode", False):
        from jobpilot.relationships.gate import gate_enabled

        kinds = [k for k in kinds if gate_enabled(k)]
        if "contacts" not in kinds:  # no memory, nothing that reads it
            kinds = []
    return tuple(kinds)


# -- rows -----------------------------------------------------------------------------------


def get(conn: sqlite3.Connection, job_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM rel_jobs WHERE id = ?", (job_id,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    d["state"] = json.loads(d["state"] or "{}")
    return d


def by_key(conn: sqlite3.Connection, key: str) -> dict | None:
    r = conn.execute("SELECT id FROM rel_jobs WHERE key = ?", (key,)).fetchone()
    return get(conn, r[0]) if r else None


def list_jobs(conn: sqlite3.Connection, *, kind: str | None = None,
              include_finished: bool = False, items_only: bool = True) -> list[dict]:  # fmt: skip
    ensure(conn)
    sql, args = "SELECT id FROM rel_jobs WHERE 1 = 1", []
    if kind:
        sql += " AND kind = ?"
        args.append(kind)
    if not include_finished:
        sql += f" AND status NOT IN ({','.join('?' * len(FINISHED))})"
        args += FINISHED
    if items_only:
        sql += " AND key NOT LIKE 'sweep:%'"
    return [get(conn, r[0]) for r in conn.execute(sql + " ORDER BY id", args)]


def create(conn: sqlite3.Connection, *, kind: str, key: str, title: str, step: str, now: datetime,
           contact: str | None = None, thread_id: str | None = None,
           application_id: int | None = None, state: dict | None = None) -> int | None:  # fmt: skip
    """A new job, or None when one with this key exists (ever: a finished touch is not
    made again)."""
    cur = conn.execute(
        """INSERT OR IGNORE INTO rel_jobs (kind, key, status, title, contact, thread_id,
           application_id, step, state, next_check_at, created_at, updated_at)
           VALUES (?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (kind, key, title[:160], contact, thread_id, application_id, step,
         json.dumps(state or {}, sort_keys=True, default=str), ts(now), ts(now), ts(now)),
    )  # fmt: skip
    if cur.rowcount == 0:
        return None
    job_event(conn, cur.lastrowid, now, "created", key=key)
    return cur.lastrowid


def claim(conn: sqlite3.Connection, job_id: int, owner: str, now: datetime) -> bool:
    cur = conn.execute(
        """UPDATE rel_jobs SET lease_owner = ?, lease_until = ? WHERE id = ?
           AND (lease_until IS NULL OR lease_until <= ?)""",
        (owner, ts(now + LEASE), job_id, ts(now)),
    )
    return cur.rowcount == 1


def release(conn: sqlite3.Connection, job_id: int, owner: str) -> None:
    conn.execute("UPDATE rel_jobs SET lease_owner = NULL, lease_until = NULL WHERE id = ? AND "
                 "lease_owner = ?", (job_id, owner))  # fmt: skip


def due(conn: sqlite3.Connection, now: datetime, kinds) -> list[int]:
    if not kinds:
        return []
    q = ",".join("?" * len(kinds))
    rows = conn.execute(
        f"""SELECT id FROM rel_jobs WHERE status NOT IN ('done', 'cancelled', 'failed')
            AND kind IN ({q}) AND (next_check_at IS NULL OR next_check_at <= ?)
            AND (lease_until IS NULL OR lease_until <= ?)
            ORDER BY CASE WHEN key LIKE 'sweep:%' THEN 0 ELSE 1 END, id""",
        (*kinds, ts(now), ts(now)),
    )
    return [r[0] for r in rows]


# -- one tick ---------------------------------------------------------------------------------


class Tick:
    """One tick of one job. Handlers set ``step``/``status``/``next_check``, add texts with
    :meth:`text` and proposals with :meth:`propose_email`; :meth:`commit` saves."""

    def __init__(self, asst, job: dict, now: datetime, owner: str) -> None:
        self.asst, self.job, self.now, self.owner = asst, job, now, owner
        self.conn = asst.tracker.conn
        self.cfg = asst.cfg
        self.tz = asst.cfg.tz
        self.state = dict(job["state"])
        self.step, self.status = job["step"], job["status"]
        self.next_check: datetime | None = None
        self.outcome: str | None = None
        self.out: list = []

    @property
    def chat_id(self) -> str:
        return str(getattr(self.asst, "_owner", "") or "")

    def event(self, kind: str, **detail) -> None:
        job_event(self.conn, self.job["id"], self.now, kind, **detail)

    def text(self, text: str, buttons=()) -> None:
        from jobpilot.assistant.api import _messages

        self.out += _messages(text, tuple(buttons))
        self.event("text", text=text[:500])

    def finish(self, status: str, outcome: str) -> None:
        self.status, self.outcome, self.step = status, outcome, "finished"
        self.event("finished", status=status, outcome=outcome)

    def later(self, delta: timedelta) -> None:
        at = self.now + delta
        self.next_check = at if self.next_check is None else min(self.next_check, at)

    def at(self, when: datetime) -> None:
        self.next_check = when if self.next_check is None else min(self.next_check, when)

    def commit(self) -> None:
        nxt = (
            None if self.status in FINISHED else (self.next_check or self.now + timedelta(hours=1))
        )
        cur = self.conn.execute(
            """UPDATE rel_jobs SET state = ?, step = ?, status = ?, next_check_at = ?,
               outcome = COALESCE(?, outcome), updated_at = ?
               WHERE id = ? AND lease_owner = ? AND status != 'cancelled'""",
            (json.dumps(self.state, sort_keys=True, default=str), self.step, self.status,
             ts(nxt), self.outcome, ts(self.now), self.job["id"], self.owner),
        )  # fmt: skip
        if cur.rowcount == 0:
            self.out = []  # lost the lease or cancelled meanwhile: nothing is said
        elif self.step != self.job["step"]:
            self.event("step", step=self.step, status=self.status)

    # -- the approval path (the assistant's own) -------------------------------------------

    def _ctx(self):
        conv = self.asst.astore.conversation(self.chat_id, self.now)
        base = self.asst._tool_ctx(conv, self.chat_id, self.now)
        # a background proposal has no chat provenance: only the thread's own headers vouch
        # for recipients, and no time the user typed in chat counts
        return replace(base, human_texts=[], typed_texts=[], offered_slots={}, proposed=[],
                       created=[], turn=None)  # fmt: skip

    def action(self, role: str):
        aid = (self.state.get("actions") or {}).get(role)
        return self.asst.astore.get_action(aid) if aid else None

    def propose_email(self, role: str, *, to: list[str], thread_id: str, body: str,
                      header: str):  # fmt: skip
        """Find or make the email for ``role`` (one per role, ever) and show it once.
        Raises ``tools.ToolError`` when the checks refuse it (nothing was created)."""
        from jobpilot.assistant import tools

        a = self.action(role)
        if a is None:
            a = self._adopt(role, to, thread_id)
        if a is None:
            # on record BEFORE the action exists: a crash between the proposal and this
            # tick's commit is found again by the next tick instead of proposing twice
            self.state.setdefault("proposing", {})[role] = ts(self.now)
            self.conn.execute("UPDATE rel_jobs SET state = ? WHERE id = ? AND lease_owner = ?",
                              (json.dumps(self.state, sort_keys=True, default=str),
                               self.job["id"], self.owner))  # fmt: skip
            ctx = self._ctx()
            tools._propose_email(ctx, {"to": to, "cc": [], "thread_id": thread_id,
                                       "body": body, "subject": None, "in_reply_to": None,
                                       "as_new_email": False})  # fmt: skip
            a = self.asst.astore.get_action(ctx.proposed[-1])
            self.state.setdefault("actions", {})[role] = a.id
            self.event("proposed", role=role, action_id=a.id)
        self.show(a, header)
        return a

    def _adopt(self, role: str, to: list[str], thread_id: str):
        """After a crash mid-proposal: the action this role already made, if any. A
        half-made one ('preparing') is failed; a finished one is adopted."""
        since = (self.state.get("proposing") or {}).get(role)
        if not since:
            return None
        found = None
        for (aid,) in self.conn.execute(
            "SELECT id FROM pending_actions WHERE chat_id = ? AND created_at >= ? ORDER BY id",
            (self.chat_id, since),
        ):
            a = self.asst.astore.get_action(aid)
            if a is None or a.payload.get("thread_id") != thread_id or \
                    sorted(a.payload.get("to") or []) != sorted(x.lower() for x in to):  # fmt: skip
                continue
            if a.status == "preparing":
                self.asst.astore.transition(a.id, "preparing", "failed", self.now,
                                            error="interrupted before the preview")  # fmt: skip
                continue
            found = a
        if found is not None:
            self.state.setdefault("actions", {})[role] = found.id
            self.event("adopted", role=role, action_id=found.id)
        return found

    def show(self, a, header: str | None) -> None:
        from jobpilot.assistant.api import OutMessage

        if a.status != "pending" or a.shown_at is not None:
            return
        msgs = self.asst.preview_messages(a, self.now)
        if header:
            msgs[0] = OutMessage(f"{header}\n\n{msgs[0].text}", msgs[0].buttons)
        conv = self.asst.astore.conversation(self.chat_id, self.now)
        self.asst.astore.set_last_shown(conv.id, a.id)
        self.asst._note(conv, f"Background {self.job['kind']} job #{self.job['id']} "
                              f"({self.job['title']}) showed the user #{a.id} for approval.",
                        self.now)  # fmt: skip
        self.out += msgs
        self.event("shown", action_id=a.id)

    def settle(self, role: str) -> str | None:
        """The status of the role's action, or None if there is none."""
        a = self.action(role)
        return a.status if a is not None else None


def handler(kind: str, sweep: bool):
    from jobpilot.relationships import career, interviews, status, touches

    if sweep:
        return {"contacts": touches.sweep_contacts, "interview": interviews.sweep,
                "keep_warm": touches.sweep, "status": status.sweep,
                "career": career.sweep}[kind]  # fmt: skip
    return {"interview": interviews.advance, "keep_warm": touches.advance,
            "career": career.advance}[kind]  # fmt: skip


def tick(asst, job_id: int, now: datetime) -> list:
    conn = asst.tracker.conn
    owner = secrets.token_hex(8)
    if not claim(conn, job_id, owner, now):
        return []
    try:
        job = get(conn, job_id)
        if job is None or job["status"] in FINISHED:
            return []
        t = Tick(asst, job, now, owner)
        try:
            handler(job["kind"], job["key"].startswith("sweep:"))(t)
            t.state.pop("trouble", None)
        except CassetteMissError:
            raise
        except (ProviderError, LLMError) as e:  # Google / the model is down: retry later
            log.warning("rel job %s: %s: %s", job_id, type(e).__name__, e)
            n = int(t.state.get("trouble") or 0) + 1
            t.state["trouble"] = n
            t.event("trouble", error=f"{type(e).__name__}: {str(e)[:200]}")
            t.out = []
            t.next_check = now + TROUBLE_BACKOFF * min(n, 4)
        except Exception as e:  # noqa: BLE001 - never a silent death
            from jobpilot.assistant.tools import ToolError

            if isinstance(e, ToolError):
                t.out = []
                t.text(f"I couldn't prepare the next step for “{job['title']}” ({e}). I've "
                       "stopped; you can take it from here in chat.")  # fmt: skip
                t.finish("failed", f"check failed: {str(e)[:200]}")
            else:
                log.exception("rel job %s failed", job_id)
                t.out = []
                t.event("error", error=f"{type(e).__name__}: {str(e)[:200]}")
                t.next_check = now + TROUBLE_BACKOFF
        t.commit()
        return t.out
    finally:
        release(conn, job_id, owner)


def ensure_sweeps(conn: sqlite3.Connection, kinds, now: datetime) -> None:
    for k in kinds:
        create(conn, kind=k, key=f"sweep:{k}", title=f"{k} sweep", step="sweep", now=now)
        # a kind switched off and on again: its sweep wakes
        conn.execute("UPDATE rel_jobs SET status = 'active' WHERE key = ? AND status != 'active'",
                     (f"sweep:{k}",))  # fmt: skip


def run_due(asst, now: datetime | None = None) -> list:
    """Advance every due REL job once; returns texts for the owner (previews carry
    Send / Cancel buttons; the channel must ``mark_delivered`` them, as for run_jobs)."""
    kinds = enabled_kinds(asst.cfg)
    if not kinds or not getattr(asst, "_owner", ""):
        return []
    with asst._lock:
        now = now or asst.clock()
        conn = asst.tracker.conn
        ensure(conn)
        ensure_sweeps(conn, kinds, now)
        out: list = []
        done: set[int] = set()
        for _ in range(3):  # a sweep may create items that are due right away
            ids = [i for i in due(conn, now, kinds) if i not in done]
            if not ids:
                break
            for job_id in ids:
                done.add(job_id)
                out += tick(asst, job_id, now)
        return out


def run_due_safe(asst, now: datetime | None = None) -> list:
    """:func:`run_due` for the schedulers: never raises (the next tick retries; a replay
    miss still propagates so evals never pass quietly), and a stand-in assistant without
    a tracker simply has no REL jobs."""
    if getattr(asst, "tracker", None) is None or getattr(asst, "cfg", None) is None:
        return []
    try:
        return run_due(asst, now)
    except CassetteMissError:
        raise
    except Exception:  # noqa: BLE001
        log.exception("REL jobs failed")
        return []


def cancel(conn: sqlite3.Connection, astore, job_id: int, now: datetime, why: str) -> bool:
    job = get(conn, job_id)
    if job is None or job["status"] in FINISHED:
        return False
    for aid in (job["state"].get("actions") or {}).values():
        astore.transition(aid, ("pending", "preparing"), "cancelled", now, error=why)
    conn.execute("UPDATE rel_jobs SET status = 'cancelled', outcome = ?, next_check_at = NULL, "
                 "updated_at = ? WHERE id = ?", (why, ts(now), job_id))  # fmt: skip
    job_event(conn, job_id, now, "cancelled", why=why)
    return True


def next_local(now: datetime, tz, *, hour: int, minute: int = 0, weekday: int | None = None
               ) -> datetime:  # fmt: skip
    local = now.astimezone(tz)
    cand = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    while cand <= local or (weekday is not None and cand.weekday() != weekday):
        cand = (cand + timedelta(days=1)).replace(hour=hour, minute=minute)
    return cand


__all__ = ["REL_KINDS", "run_due", "enabled_kinds", "list_jobs", "cancel", "dt"]
