"""``jobpilot monitor promote <f12|c3>``: a finding or cluster -> the eval lab's promote.

The eval lab promotes *labeled* real cases (``triage_real.jsonl``): it anonymizes the
email with an LLM, checks the result for leftovers in code, and asks the human to
confirm the expected labels. So a production item is promoted in two steps:

1. if its email is not labeled yet, the human labels it now (same one-key labeler as
   ``jobpilot eval label``) and it is added to the real golden set;
2. :func:`jobpilot.evals.gate.promote` turns it into an anonymized regression case.

Only triage-backed items can be promoted: the eval lab has no path that turns a real
agent task into a drafting scenario yet (agent findings are refused with that reason).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable

from jobpilot.errors import JobPilotError
from jobpilot.monitor.store import MonitorStore, parse_ref


def message_to_promote(store: MonitorStore, ref: str, member: int = 0) -> tuple[str, int, str]:
    """(kind, id, message_id) for a finding/cluster reference, or a clear error."""
    kind, item_id = parse_ref(ref)
    if kind == "finding":
        f = store.get_finding(item_id)
        if f is None:
            raise JobPilotError(f"no finding f{item_id}")
        if f["category"] in ("agent", "system"):
            raise JobPilotError(
                f"f{item_id} is a {f['category']} finding ({f['detector']}); the eval lab can "
                "only promote triage cases from real mail (no drafting path from production yet)"
            )
        if not f["message_id"]:
            raise JobPilotError(f"f{item_id} ({f['detector']}) is not about one email")
        return kind, item_id, f["message_id"]
    c = store.get_cluster(item_id)
    if c is None:
        raise JobPilotError(f"no cluster c{item_id}")
    members = [
        m
        for m in json.loads(c["members"])
        if m["unit"].startswith("triage:") and m.get("message_id")
    ]
    if not members:
        raise JobPilotError(
            f"c{item_id} has only agent-task members; the eval lab can only "
            "promote triage cases from real mail"
        )
    if not 0 <= member < len(members):
        raise JobPilotError(
            f"c{item_id} has {len(members)} triage member(s); --member 0..{len(members) - 1}"
        )
    return kind, item_id, members[member]["message_id"]


def promote_item(
    conn: sqlite3.Connection,
    ref: str,
    *,
    labeler,
    confirm: Callable[[str], bool],
    llm,
    user_name: str = "",
    user_email: str = "",
    member: int = 0,
) -> dict:
    """Returns the regression row the eval lab wrote; marks the item promoted."""
    from jobpilot.evals.datasets import read_jsonl, triage_real_path
    from jobpilot.evals.gate import promote
    from jobpilot.monitor.feedback import candidate_for, real_case, save_real_case

    store = MonitorStore(conn)
    kind, item_id, message_id = message_to_promote(store, ref, member)
    case_id = f"real-{message_id}"
    if not any(r.get("id") == case_id for r in read_jsonl(triage_real_path())):
        cand = candidate_for(conn, message_id, f"Promoting {ref}: set the CORRECT labels.")
        if cand is None:
            raise JobPilotError(f"the email for {ref} is not in the local message cache")
        exp = labeler.label_one(cand)
        if not isinstance(exp, dict):
            raise JobPilotError("not labeled; nothing promoted")
        save_real_case(
            real_case(conn, cand, exp, labeler.user, {"feedback": {"candidate": f"monitor:{ref}"}})
        )
    row = promote(
        case_id,
        llm=llm,
        confirm=confirm,
        run_id=f"monitor:{ref}",
        user_name=user_name,
        user_email=user_email,
    )
    store.set_status(kind, item_id, "promoted")
    return row
