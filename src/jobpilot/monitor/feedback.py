"""Implicit feedback -> label candidates for the eval lab (``jobpilot monitor feedback``).

What the user did is evidence about what JobPilot did:

* accepted suggestion        -> triage was probably right (confirm it)
* rejected suggestion        -> triage or rules were wrong (correct the labels)
* auto-apply later reversed  -> triage was wrong (correct the labels)
* draft sent with small edit -> draft pass; large edit or deleted -> draft fail
  (a medium edit is "unsure": the human decides)

Candidates go to ``~/.jobpilot/evals/feedback_candidates.jsonl`` (merged by id; a
candidate's ``status`` is pending | confirmed | skipped). Nothing becomes a label until a
human confirms it with ``jobpilot eval label --source feedback``: triage candidates
become cases in ``triage_real.jsonl`` (the real golden set), draft candidates become
human pass/fail rows in ``drafting_feedback.jsonl``.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from jobpilot.monitor.store import MonitorStore, has_tables, now_s
from jobpilot.monitor.textdiff import edit_band


def feedback_path() -> Path:
    from jobpilot.evals.store import evals_home

    return evals_home() / "feedback_candidates.jsonl"


def drafting_feedback_path() -> Path:
    from jobpilot.evals.store import evals_home

    return evals_home() / "drafting_feedback.jsonl"


def _model_triage(conn, triage_id) -> dict | None:
    if not triage_id:
        return None
    t = conn.execute("SELECT * FROM triage_results WHERE id = ?", (triage_id,)).fetchone()
    if t is None:
        return None
    return {k: t[k] for k in ("label", "company", "role", "action_needed", "confidence")}


def build_candidates(
    conn: sqlite3.Connection, *, now: datetime, since: datetime | None = None
) -> list[dict]:
    """Every feedback candidate derivable from the DB (since ``since``, if given)."""
    lo = now_s(since) if since else ""
    out: list[dict] = []
    for s in conn.execute(
        """SELECT * FROM suggestions WHERE status IN ('accepted', 'rejected')
           AND ifnull(decided_at, '') >= ? ORDER BY id""",
        (lo,),
    ):
        if s["kind"] == "domain" or not s["message_id"]:
            continue  # a domain decision says nothing about the triage
        proposed = json.loads(s["proposed"] or "{}")
        accepted = s["status"] == "accepted"
        out.append(
            {
                "id": f"fb-sugg-{s['id']}",
                "kind": "triage",
                "status": "pending",
                "signal": f"suggestion_{s['status']}",
                "verdict": "correct" if accepted else "wrong",
                "message_id": s["message_id"],
                "triage_id": s["triage_id"],
                "suggestion": {
                    "id": s["id"],
                    "kind": s["kind"],
                    "reason": s["reason"],
                    "label": proposed.get("label"),
                },
                "model_triage": _model_triage(conn, s["triage_id"]),
                "decided_at": s["decided_at"],
            }
        )
    if has_tables(conn):
        for f in conn.execute(
            """SELECT * FROM monitor_findings WHERE detector = 'auto_apply_reversed'
               AND last_seen >= ? ORDER BY id""",
            (lo,),
        ):
            d = json.loads(f["details"] or "{}")
            if not f["message_id"]:
                continue
            out.append(
                {
                    "id": f"fb-rev-{d.get('auto_event_id', f['id'])}",
                    "kind": "triage",
                    "status": "pending",
                    "signal": "auto_apply_reversed",
                    "verdict": "wrong",
                    "message_id": f["message_id"],
                    "triage_id": d.get("triage_id"),
                    "reversal": {
                        "event": d.get("reversal_event"),
                        "summary": d.get("reversal_summary"),
                        "auto_status": d.get("auto_status"),
                    },
                    "model_triage": _model_triage(conn, d.get("triage_id")),
                }
            )
        for o in MonitorStore(conn).outcomes() if has_tables(conn) else []:
            if o["outcome"] not in ("sent", "deleted") or (lo and o["checked_at"] < lo):
                continue
            band = edit_band(o["edit_distance"]) if o["outcome"] == "sent" else "deleted"
            if band == "unknown":
                continue
            verdict = {"small": "pass", "medium": "unsure"}.get(band, "fail")
            out.append(
                {
                    "id": f"fb-draft-{o['draft_row_id']}",
                    "kind": "draft",
                    "status": "pending",
                    "signal": "draft_deleted" if band == "deleted" else f"draft_sent_{band}_edit",
                    "verdict": verdict,
                    "task_key": o["task_key"],
                    "thread_id": o["thread_id"],
                    "application_id": o["application_id"],
                    "edit_distance": o["edit_distance"],
                    "draft_body": o["draft_body"],
                    "sent_body": o["sent_body"],
                }
            )
    return out


def merge_candidates(path: Path, new: list[dict]) -> tuple[int, int]:
    """Add candidates not in the file yet (an existing one keeps its status). Returns
    (added, total)."""
    from jobpilot.evals.datasets import read_jsonl, write_jsonl

    rows = read_jsonl(path)
    seen = {r["id"] for r in rows}
    added = [c for c in new if c["id"] not in seen]
    write_jsonl(path, [*rows, *added])
    return len(added), len(rows) + len(added)


def stats(rows: list[dict]) -> dict:
    from collections import Counter

    return {
        "by_signal": dict(Counter(r["signal"] for r in rows)),
        "by_status": dict(Counter(r["status"] for r in rows)),
    }


# -- human confirmation (jobpilot eval label --source feedback) -----------------------------


def candidate_for(conn: sqlite3.Connection, message_id: str, note: str = ""):
    """A labeling Candidate for one cached message (its earlier thread, stored triage)."""
    from jobpilot.evals.labeling import Candidate
    from jobpilot.mail.mime import parse_message

    r = conn.execute(
        """SELECT c.thread_id, c.data, t.label, t.company, t.role, t.action_needed, t.confidence
           FROM message_cache c LEFT JOIN triage_results t
             ON t.message_id = c.message_id AND t.source = 'inbox'
           WHERE c.message_id = ? AND c.format = 'full'""",
        (message_id,),
    ).fetchone()
    if r is None:
        return None
    msg = parse_message(json.loads(r["data"]))
    earlier = [
        parse_message(json.loads(x["data"]))
        for x in conn.execute(
            "SELECT data FROM message_cache WHERE thread_id = ? AND message_id != ? "
            "AND format = 'full'",
            (r["thread_id"], message_id),
        )
    ]
    earlier = sorted((m for m in earlier if m.date < msg.date), key=lambda m: m.date)[-3:]
    triage = {k: r[k] for k in ("label", "company", "role", "action_needed", "confidence")}
    return Candidate(msg, earlier, triage, note=note)


def real_case(conn, cand, expected: dict, user: dict, extra: dict | None = None) -> dict:
    """A ``triage_real.jsonl`` row, in exactly the shape ``eval label`` writes."""
    from jobpilot.evals.labeling import email_dict, world_snapshot

    row = {
        "id": f"real-{cand.message.id}",
        "source": "real",
        "message_id": cand.message.id,
        "now": (cand.message.date + timedelta(hours=1)).isoformat(),
        "user": user,
        "email": email_dict(cand.message),
        "thread": [email_dict(m) for m in cand.thread],
        "world": world_snapshot(conn, expected["company"]),
        "expected": expected,
        "model_triage": cand.triage,
    }
    if extra:
        row.update(extra)
    return row


def save_real_case(row: dict, path: Path | None = None) -> None:
    """Insert or replace (by id) a case in the real golden set."""
    from jobpilot.evals.datasets import read_jsonl, triage_real_path, write_jsonl

    path = path or triage_real_path()
    rows = [r for r in read_jsonl(path) if r.get("id") != row["id"]]
    write_jsonl(path, [*rows, row])


def _note(c: dict) -> str:
    if c["signal"] == "suggestion_accepted":
        return (
            f"You ACCEPTED suggestion #{c['suggestion']['id']} ({c['suggestion']['kind']}): "
            "the triage was probably right. Confirm or fix."
        )
    if c["signal"] == "suggestion_rejected":
        return (
            f"You REJECTED suggestion #{c['suggestion']['id']} ({c['suggestion']['kind']}: "
            f"{c['suggestion']['reason']}). Fix what the triage got wrong."
        )
    r = c.get("reversal") or {}
    return (
        f"JobPilot auto-applied '{r.get('auto_status')}' from this email and you later "
        f"undid it ({r.get('event')}). Fix what the triage got wrong."
    )


def label_feedback(
    db_path: Path,
    labeler,
    n: int,
    *,
    getkey: Callable[[], str],
    show: Callable[[str], None],
    path: Path | None = None,
) -> tuple[int, int]:
    """Walk pending candidates; returns (triage cases saved, draft labels saved)."""
    from jobpilot.evals.datasets import read_jsonl, write_jsonl
    from jobpilot.evals.labeling import open_readonly

    path = path or feedback_path()
    rows = read_jsonl(path)
    todo = [r for r in rows if r.get("status") == "pending"][:n]
    saved_triage = saved_draft = 0
    conn = open_readonly(db_path)
    try:
        for i, c in enumerate(todo, 1):
            show(f"\n=== feedback {i}/{len(todo)}: {c['id']} ({c['signal']}) ===")
            if c["kind"] == "triage":
                cand = candidate_for(conn, c["message_id"], _note(c))
                if cand is None:
                    show("The email is no longer in the local cache; skipped.")
                    c["status"] = "skipped"
                    write_jsonl(path, rows)
                    continue
                exp = labeler.label_one(cand)
                if exp == "quit":
                    break
                if exp is None:
                    c["status"] = "skipped"
                else:
                    save_real_case(
                        real_case(
                            conn,
                            cand,
                            exp,
                            labeler.user,
                            {"feedback": {"candidate": c["id"], "signal": c["signal"]}},
                        )
                    )
                    c["status"] = "confirmed"
                    saved_triage += 1
            else:
                show(
                    f"Edit distance: {c.get('edit_distance')}  signal says: {c['verdict']}\n"
                    f"{'-' * 60}\nOUR DRAFT:\n{c.get('draft_body') or '(not recorded)'}\n"
                    f"{'-' * 60}\nWHAT YOU SENT:\n{c.get('sent_body') or '(deleted, not sent)'}"
                    f"\n{'-' * 60}\nWas our draft good enough? [p]ass [f]ail [s]kip [q]uit"
                )
                k = getkey().lower()
                if k == "q":
                    break
                if k in ("p", "f"):
                    labels = [
                        r for r in read_jsonl(drafting_feedback_path()) if r.get("id") != c["id"]
                    ]
                    labels.append(
                        {
                            "id": c["id"],
                            "source": "real",
                            "task_key": c.get("task_key"),
                            "thread_id": c.get("thread_id"),
                            "draft_body": c.get("draft_body"),
                            "sent_body": c.get("sent_body"),
                            "edit_distance": c.get("edit_distance"),
                            "signal": c["signal"],
                            "signal_verdict": c["verdict"],
                            "human_pass": k == "p",
                        }
                    )
                    write_jsonl(drafting_feedback_path(), labels)
                    c["status"] = "confirmed"
                    saved_draft += 1
                else:
                    c["status"] = "skipped"
            write_jsonl(path, rows)  # after every item: quitting never loses work
    finally:
        conn.close()
    return saved_triage, saved_draft
