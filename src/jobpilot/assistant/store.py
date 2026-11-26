"""SQLite storage for the assistant: conversations, append-only messages, pending actions.

Tables come from tracker migration v11. ``assistant_messages`` is append-only (a trigger
refuses UPDATE): every API content block is stored exactly as it was sent or received,
so a conversation can be replayed byte-for-byte (thinking blocks included).

Trust Ledger writes (v13), all decided in code: when an action reaches a terminal status
its ``edit_class`` is set from its revision chain (``replaces_action_id``); an executed
action gets an ``action_outcomes`` row (``pending`` until the 72 h watcher in
:mod:`jobpilot.assistant.jobs` decides it, ``bad`` at once after a factual edit); a
cancel's [Wrong] / [Changed my mind] tap is stored as ``cancel_reason``. Every bad
outcome appends a candidate case to this tenant's own ``evals/candidates.jsonl``.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jobpilot.send_guard import canonical_json_sha
from jobpilot.tracker import db


def _s(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="seconds")


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True)
class Conversation:
    id: int
    chat_id: str
    memo: str | None
    memo_turn: int
    window_start_seq: int
    last_shown_action_id: int | None
    state: dict


@dataclass(frozen=True)
class StoredMessage:
    seq: int
    role: str
    kind: str  # human | tool_results | model | note | synthetic
    content: list[dict]
    turn: int
    created_at: str

    def as_api(self) -> dict:
        return {"role": self.role, "content": self.content}


@dataclass(frozen=True)
class Action:
    id: int
    conversation_id: int | None
    chat_id: str
    kind: str  # email | event
    payload: dict
    payload_raw: str
    payload_sha: str
    nonce: str
    status: str
    draft_ref: str | None
    result: dict | None
    error: str | None
    created_at: datetime
    expires_at: datetime
    executing_at: datetime | None
    executed_at: datetime | None
    shown_at: datetime | None = None  # the preview was produced for the channel
    delivered_at: datetime | None = None  # the channel confirmed it reached the user
    created_turn: int | None = None
    review_checked_at: datetime | None = None
    job_id: int | None = None  # set when a background job proposed it
    job_role: str | None = None  # offer | nudge | invite | reoffer:N
    replaces_action_id: int | None = None  # the pending action this revised
    cancel_reason: str | None = None  # wrong | changed_mind
    edit_class: str | None = None  # none | stylistic | factual (set when terminal)

    @property
    def hash_ok(self) -> bool:
        """The stored payload is byte-for-byte what was hashed when the preview was shown."""
        return bool(self.payload_raw) and canonical_json_sha(self.payload) == self.payload_sha \
            and canonical(self.payload) == self.payload_raw  # fmt: skip

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> Action:
        dt = lambda v: datetime.fromisoformat(v) if v else None  # noqa: E731
        raw = r["payload"] or ""
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {}
        return cls(
            id=r["id"], conversation_id=r["conversation_id"], chat_id=r["chat_id"],
            kind=r["kind"], payload=payload, payload_raw=raw, payload_sha=r["payload_sha"],
            nonce=r["nonce"], status=r["status"], draft_ref=r["draft_ref"],
            result=json.loads(r["result"]) if r["result"] else None, error=r["error"],
            created_at=dt(r["created_at"]), expires_at=dt(r["expires_at"]),
            executing_at=dt(r["executing_at"]), executed_at=dt(r["executed_at"]),
            shown_at=dt(r["shown_at"]), delivered_at=dt(r["delivered_at"]),
            created_turn=r["created_turn"], review_checked_at=dt(r["review_checked_at"]),
            job_id=r["job_id"], job_role=r["job_role"],
            replaces_action_id=r["replaces_action_id"], cancel_reason=r["cancel_reason"],
            edit_class=r["edit_class"],
        )  # fmt: skip


TERMINAL = ("executed", "cancelled", "expired", "failed")
DELIVERED_WINDOW = timedelta(hours=12)
CANCEL_REASONS = ("wrong", "changed_mind")


class AssistantStore:
    def __init__(self, conn: sqlite3.Connection, *, candidates_path: Path | None = None) -> None:
        self.conn = conn
        self.candidates_path = candidates_path  # this tenant's evals/candidates.jsonl
        db.migrate(conn)

    # -- conversations -------------------------------------------------------------------

    def conversation(self, chat_id: str, now: datetime) -> Conversation:
        self.conn.execute(
            """INSERT INTO assistant_conversations (chat_id, created_at, updated_at)
               VALUES (?, ?, ?) ON CONFLICT (chat_id) DO NOTHING""",
            (chat_id, _s(now), _s(now)),
        )
        r = self.conn.execute(
            "SELECT * FROM assistant_conversations WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        return Conversation(r["id"], r["chat_id"], r["memo"], r["memo_turn"],
                            r["window_start_seq"], r["last_shown_action_id"],
                            json.loads(r["state"] or "{}"))  # fmt: skip

    def get_conversation(self, conversation_id: int) -> Conversation:
        r = self.conn.execute(
            "SELECT chat_id FROM assistant_conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        return self.conversation(r["chat_id"], datetime.now(UTC))

    def _update_conv(self, conversation_id: int, **fields) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(
            f"UPDATE assistant_conversations SET {sets}, updated_at = ? WHERE id = ?",
            (*fields.values(), _s(datetime.now(UTC)), conversation_id),
        )

    def set_last_shown(self, conversation_id: int, action_id: int | None) -> None:
        self._update_conv(conversation_id, last_shown_action_id=action_id)

    def set_state(self, conversation_id: int, state: dict) -> None:
        self._update_conv(conversation_id, state=json.dumps(state, sort_keys=True))

    def set_memo(self, conversation_id: int, memo: str, *, memo_turn: int,
                 window_start_seq: int) -> None:  # fmt: skip
        self._update_conv(conversation_id, memo=memo, memo_turn=memo_turn,
                          window_start_seq=window_start_seq)  # fmt: skip

    # -- messages (append-only) ----------------------------------------------------------

    def append(self, conversation_id: int, role: str, kind: str, content: list[dict], *,
               turn: int, now: datetime) -> int:  # fmt: skip
        with db.transaction(self.conn):
            seq = self.conn.execute(
                "SELECT ifnull(max(seq), 0) + 1 FROM assistant_messages WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()[0]
            self.conn.execute(
                """INSERT INTO assistant_messages
                   (conversation_id, seq, role, kind, content, turn, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (conversation_id, seq, role, kind, json.dumps(content, ensure_ascii=False),
                 turn, _s(now)),
            )  # fmt: skip
        return seq

    def messages(self, conversation_id: int, *, from_seq: int = 0) -> list[StoredMessage]:
        rows = self.conn.execute(
            """SELECT seq, role, kind, content, turn, created_at FROM assistant_messages
               WHERE conversation_id = ? AND seq >= ? ORDER BY seq""",
            (conversation_id, from_seq),
        ).fetchall()
        return [StoredMessage(r["seq"], r["role"], r["kind"], json.loads(r["content"]),
                              r["turn"], r["created_at"]) for r in rows]  # fmt: skip

    def human_turns(self, conversation_id: int) -> int:
        return self.conn.execute(
            "SELECT count(*) FROM assistant_messages WHERE conversation_id = ? AND kind = 'human'",
            (conversation_id,),
        ).fetchone()[0]

    def human_texts(self, conversation_id: int, *, upto_turn: int | None = None,
                    last: int | None = None) -> list[str]:  # fmt: skip
        """What the user typed in this conversation (never model or tool text), oldest
        first; ``last`` keeps only the newest N user messages (up to ``upto_turn``)."""
        rows = [m for m in self.messages(conversation_id) if m.kind == "human"
                and (upto_turn is None or m.turn <= upto_turn)]  # fmt: skip
        if last is not None:
            rows = rows[-last:]
        return [b.get("text", "") for m in rows for b in m.content if b.get("type") == "text"]

    def last_message(self, conversation_id: int) -> StoredMessage | None:
        msgs = self.conn.execute(
            """SELECT seq FROM assistant_messages WHERE conversation_id = ?
               ORDER BY seq DESC LIMIT 1""",
            (conversation_id,),
        ).fetchone()
        return self.messages(conversation_id, from_seq=msgs[0])[0] if msgs else None

    def first_seq_of_turn(self, conversation_id: int, turn: int) -> int | None:
        r = self.conn.execute(
            "SELECT min(seq) FROM assistant_messages WHERE conversation_id = ? AND turn >= ?",
            (conversation_id, turn),
        ).fetchone()
        return r[0]

    # -- pending actions -----------------------------------------------------------------

    def create_action(
        self,
        *,
        conversation_id: int,
        chat_id: str,
        kind: str,
        draft_ref: str | None,
        now: datetime,
        expires_at: datetime,
        turn: int | None = None,
        job_id: int | None = None,
        job_role: str | None = None,
    ) -> int:
        """A reservation (status 'preparing') before any Gmail write, so a crash during
        draft creation can be reconciled by its draft_ref."""
        cur = self.conn.execute(
            """INSERT INTO pending_actions (conversation_id, chat_id, kind, payload, payload_sha,
               nonce, status, draft_ref, created_at, expires_at, updated_at, created_turn,
               job_id, job_role)
               VALUES (?, ?, ?, '', '', '', 'preparing', ?, ?, ?, ?, ?, ?, ?)""",
            (conversation_id, chat_id, kind, draft_ref, _s(now), _s(expires_at), _s(now), turn,
             job_id, job_role),
        )  # fmt: skip
        return cur.lastrowid

    def finalize_action(self, action_id: int, payload: dict, nonce: str, now: datetime) -> None:
        raw = canonical(payload)
        cur = self.conn.execute(
            """UPDATE pending_actions SET payload = ?, payload_sha = ?, nonce = ?,
               status = 'pending', updated_at = ? WHERE id = ? AND status = 'preparing'""",
            (raw, canonical_json_sha(payload), nonce, _s(now), action_id),
        )
        if cur.rowcount != 1:
            raise RuntimeError(f"action {action_id} is not being prepared")

    def get_action(self, action_id: int) -> Action | None:
        r = self.conn.execute("SELECT * FROM pending_actions WHERE id = ?", (action_id,)).fetchone()
        return Action.from_row(r) if r else None

    def actions(self, *, status: str | tuple[str, ...] | None = None,
                chat_id: str | None = None) -> list[Action]:  # fmt: skip
        sql, args = "SELECT * FROM pending_actions WHERE 1=1", []
        if status is not None:
            statuses = (status,) if isinstance(status, str) else status
            sql += f" AND status IN ({','.join('?' * len(statuses))})"
            args += list(statuses)
        if chat_id is not None:
            sql += " AND chat_id = ?"
            args.append(chat_id)
        return [Action.from_row(r) for r in self.conn.execute(sql + " ORDER BY id", args)]

    def transition(self, action_id: int, from_status: str | tuple[str, ...], to_status: str,
                   now: datetime, **fields) -> bool:  # fmt: skip
        """Compare-and-set: only one caller can move an action out of ``from_status``."""
        froms = (from_status,) if isinstance(from_status, str) else from_status
        extra = {k: (json.dumps(v) if k == "result" and v is not None else v)
                 for k, v in fields.items()}  # fmt: skip
        for k in ("approved_at", "executing_at", "executed_at", "expires_at", "review_checked_at"):
            if isinstance(extra.get(k), datetime):
                extra[k] = _s(extra[k])
        sets = "".join(f", {k} = ?" for k in extra)
        cur = self.conn.execute(
            f"""UPDATE pending_actions SET status = ?, updated_at = ?{sets}
                WHERE id = ? AND status IN ({",".join("?" * len(froms))})""",
            (to_status, _s(now), *extra.values(), action_id, *froms),
        )
        if cur.rowcount == 1 and to_status in TERMINAL:
            self._on_terminal(action_id, to_status, now)
        return cur.rowcount == 1

    def reshow(self, action_id: int, nonce: str, expires_at: datetime, now: datetime) -> bool:
        """A fresh nonce for a preview that is about to be shown again: old buttons stop
        working, and nothing is approvable until the new preview is delivered."""
        cur = self.conn.execute(
            """UPDATE pending_actions SET nonce = ?, expires_at = ?, shown_at = NULL,
               delivered_at = NULL, updated_at = ? WHERE id = ? AND status = 'pending'""",
            (nonce, _s(expires_at), _s(now), action_id),
        )
        return cur.rowcount == 1

    def mark_shown(self, action_id: int, now: datetime) -> None:
        self.conn.execute(
            """UPDATE pending_actions SET shown_at = ?, delivered_at = NULL, updated_at = ?
               WHERE id = ? AND status = 'pending'""",
            (_s(now), _s(now), action_id),
        )

    def mark_delivered(self, action_id: int, now: datetime, *, nonce: str) -> bool:
        """Delivery also extends the approval window to at least 12 hours from now
        (review change 5: expires = max(created + 24 h, delivered + 12 h)), never past an
        event's start: a preview held through quiet hours is not dead on arrival."""
        a = self.get_action(action_id)
        if a is None:
            return False
        expires = max(a.expires_at, now + DELIVERED_WINDOW)
        if a.kind == "event" and a.payload.get("start_iso"):
            expires = min(expires, datetime.fromisoformat(a.payload["start_iso"]))
        expires = max(expires, a.expires_at)
        cur = self.conn.execute(
            """UPDATE pending_actions SET delivered_at = ?, updated_at = ?, expires_at = ?
               WHERE id = ? AND nonce = ? AND status = 'pending' AND shown_at IS NOT NULL""",
            (_s(now), _s(now), _s(expires), action_id, nonce),
        )
        return cur.rowcount == 1

    # -- the Trust Ledger (v13) ----------------------------------------------------------

    def _on_terminal(self, action_id: int, status: str, now: datetime) -> None:
        """Ledger bookkeeping when an action is done for good; never breaks the caller."""
        try:
            a = self.get_action(action_id)
            if a is None:
                return
            if a.edit_class is None:
                self.conn.execute("UPDATE pending_actions SET edit_class = ? WHERE id = ?",
                                  (self.chain_edit_class(a), action_id))  # fmt: skip
                a = self.get_action(action_id)
            if status == "executed":
                self.conn.execute(
                    """INSERT INTO action_outcomes (action_id, outcome) VALUES (?, 'pending')
                       ON CONFLICT (action_id) DO NOTHING""",
                    (action_id,),
                )
                if a.edit_class == "factual":  # the user had to fix a fact before it went
                    self.decide_outcome(action_id, "bad", "factual_edit", now)
        except Exception:  # noqa: BLE001 - bookkeeping only
            import logging

            logging.getLogger(__name__).exception("ledger write failed for #%s", action_id)

    def set_replaces(self, new_id: int, old_id: int) -> None:
        self.conn.execute(
            "UPDATE pending_actions SET replaces_action_id = ? WHERE id = ? AND id != ?",
            (old_id, new_id, old_id),
        )

    def adopt_into_job(self, action_id: int, job_id: int, job_role: str | None) -> None:
        """A chat revision of a job's preview becomes that job step (same role)."""
        self.conn.execute(
            "UPDATE pending_actions SET job_id = ?, job_role = ? WHERE id = ? AND job_id IS NULL",
            (job_id, job_role, action_id),
        )

    def chain_edit_class(self, a: Action) -> str:
        """``factual`` if any revision in the chain changed a recipient, time, number, link
        or proper noun; ``stylistic`` if only the wording changed; ``none`` if never
        revised. Decided in code; no model judges its own error."""
        from jobpilot.assistant.checks import edit_class

        out, seen, cur = "none", {a.id}, a
        while cur.replaces_action_id and cur.replaces_action_id not in seen:
            prev = self.get_action(cur.replaces_action_id)
            if prev is None:
                break
            seen.add(prev.id)
            step = edit_class(prev.payload, cur.payload)
            if step == "factual":
                return "factual"
            if step == "stylistic":
                out = "stylistic"
            cur = prev
        return out

    def set_cancel_reason(self, action_id: int, reason: str, now: datetime) -> bool:
        """The user's [Wrong] / [Changed my mind] tap after a cancel (first answer wins).
        Only [Wrong] counts against the agent."""
        if reason not in CANCEL_REASONS:
            raise ValueError(f"unknown cancel reason {reason!r}")
        cur = self.conn.execute(
            """UPDATE pending_actions SET cancel_reason = ?, updated_at = ?
               WHERE id = ? AND status = 'cancelled' AND cancel_reason IS NULL""",
            (reason, _s(now), action_id),
        )
        if cur.rowcount != 1:
            return False
        if reason == "wrong":
            self.conn.execute(
                """INSERT INTO action_outcomes (action_id, outcome) VALUES (?, 'pending')
                   ON CONFLICT (action_id) DO NOTHING""",
                (action_id,),
            )
            self.decide_outcome(action_id, "bad", "cancel_wrong", now)
        return True

    def decide_outcome(self, action_id: int, outcome: str, reason: str | None,
                       now: datetime) -> bool:  # fmt: skip
        """Settle a pending outcome once (clean | bad). A bad one becomes a candidate case."""
        cur = self.conn.execute(
            """UPDATE action_outcomes SET outcome = ?, bad_reason = ?, decided_at = ?
               WHERE action_id = ? AND outcome = 'pending'""",
            (outcome, reason, _s(now), action_id),
        )
        if cur.rowcount == 1 and outcome == "bad":
            self._write_candidate(action_id, reason, now)
        return cur.rowcount == 1

    def pending_outcomes(self) -> list[tuple[Action, datetime | None, datetime | None]]:
        """Executed actions whose 72 h outcome is still open, with the last watcher look
        and the last look that succeeded."""
        rows = self.conn.execute(
            """SELECT action_id, checked_at, last_ok_at FROM action_outcomes
               WHERE outcome = 'pending' ORDER BY action_id"""
        ).fetchall()
        dt = lambda v: datetime.fromisoformat(v) if v else None  # noqa: E731
        out = []
        for r in rows:
            a = self.get_action(r["action_id"])
            if a is not None and a.status == "executed":
                out.append((a, dt(r["checked_at"]), dt(r["last_ok_at"])))
        return out

    def mark_outcome_checked(self, action_id: int, now: datetime, *, ok: bool) -> None:
        """A watcher look; ``ok`` only when the provider answered (a clean outcome needs a
        successful look late in the window, never just the passing of time)."""
        self.conn.execute(
            f"""UPDATE action_outcomes SET checked_at = ?{", last_ok_at = ?" if ok else ""}
                WHERE action_id = ?""",
            (_s(now), *((_s(now),) if ok else ()), action_id),
        )

    def outcome(self, action_id: int) -> tuple[str, str | None] | None:
        r = self.conn.execute("SELECT outcome, bad_reason FROM action_outcomes WHERE action_id = ?",
                              (action_id,)).fetchone()  # fmt: skip
        return (r["outcome"], r["bad_reason"]) if r else None

    def set_shadow(self, action_id: int, would: bool, confidence: float | None) -> None:
        """Shadow mode: what the agent WOULD have done without a tap. Logged, never read
        by any send path."""
        self.conn.execute(
            "UPDATE pending_actions SET shadow_would_send = ?, shadow_confidence = ? WHERE id = ?",
            (1 if would else 0, confidence, action_id),
        )

    def ledger(self) -> list:
        """Every decided-or-open ledger entry as :class:`jobpilot.evals.trust.Outcome`
        (the meter's input, per tenant). A [Wrong] cancel is a miss; [Changed my mind] is
        left out of n; a cancel with no answer is a miss (``trust.UNANSWERED``)."""
        from jobpilot.evals.trust import UNANSWERED, Outcome

        rows = self.conn.execute(
            """SELECT p.id, p.kind, p.payload, p.job_role, p.edit_class, p.cancel_reason,
                      o.outcome, o.decided_at, j.kind AS job_kind
               FROM action_outcomes o JOIN pending_actions p ON p.id = o.action_id
               LEFT JOIN jobs j ON j.id = p.job_id ORDER BY p.id"""
        ).fetchall()
        # A cancel the user never answered [Wrong] / [Changed my mind] for has no outcome
        # row: it still counts against the agent (conservative). Only the user's own
        # cancels (no engine reason recorded): a draft replaced by its revision, or a step
        # cancelled with its job, is not a verdict on that draft.
        silent = self.conn.execute(
            """SELECT p.id, p.kind, p.payload, p.job_role, p.edit_class, p.updated_at,
                      j.kind AS job_kind
               FROM pending_actions p LEFT JOIN jobs j ON j.id = p.job_id
               WHERE p.status = 'cancelled' AND p.cancel_reason IS NULL AND p.error IS NULL
                 AND p.id NOT IN (SELECT action_id FROM action_outcomes) ORDER BY p.id"""
        ).fetchall()
        out = []
        for r in silent:
            out.append(Outcome(
                action_id=r["id"], job_kind=r["job_kind"] or "chat",
                action_type=action_type(r["kind"], r["payload"], r["job_role"]),
                outcome="bad", edit_class=r["edit_class"] or "none", cancel_reason=UNANSWERED,
                decided_at=datetime.fromisoformat(r["updated_at"]) if r["updated_at"] else None,
            ))  # fmt: skip
        for r in rows:
            out.append(Outcome(
                action_id=r["id"], job_kind=r["job_kind"] or "chat",
                action_type=action_type(r["kind"], r["payload"], r["job_role"]),
                outcome=r["outcome"], edit_class=r["edit_class"] or "none",
                cancel_reason=r["cancel_reason"],
                decided_at=datetime.fromisoformat(r["decided_at"]) if r["decided_at"] else None,
            ))  # fmt: skip
        return sorted(out, key=lambda o: o.action_id)

    def _write_candidate(self, action_id: int, reason: str | None, now: datetime) -> None:
        """A candidate regression case, in THIS tenant's folder only (deleted with the
        user; never the repo, never training)."""
        if self.candidates_path is None:
            return
        a = self.get_action(action_id)
        if a is None:
            return
        row = {"action_id": a.id, "signal": reason, "kind": a.kind, "job_id": a.job_id,
               "job_role": a.job_role, "edit_class": a.edit_class, "payload": a.payload,
               "status": "unconfirmed", "created_at": _s(now)}  # fmt: skip
        path = Path(self.candidates_path)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def action_type(kind: str, payload_raw: str, job_role: str | None) -> str:
    """The meter's action type: a job's role (offer / nudge / invite / reoffer), else
    email / invite / hold."""
    if job_role:
        return job_role.split(":", 1)[0]
    if kind == "email":
        return "email"
    try:
        attendees = json.loads(payload_raw or "{}").get("attendees")
    except ValueError:
        attendees = None
    return "invite" if attendees else "hold"
