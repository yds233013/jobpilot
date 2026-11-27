"""``jobpilot eval pin <ref>``: a failure becomes a permanent regression case the gate runs.

The loop (Hamel Husain's "fixes that stay fixed")::

    failure (eval run, error analysis)  ->  jobpilot eval pin <run>:<case>#<trial>
    -> the case is in evals/data/regressions.jsonl with its failure mode and why
    -> fix the prompt / code  ->  jobpilot eval gate   (every pinned case must pass)
    -> jobpilot eval pins      (still failing / fixed, per pinned case)

``pin`` is a thin layer over :func:`jobpilot.evals.gate.promote` (which already copies
triage and drafting cases and anonymizes real mail): it resolves a trace reference,
refuses to pin something that passed (unless asked), handles assistant conversations
(pinned by scenario id; the gate then requires them to pass), and records the failure
mode, the human's note and where the case came from.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from jobpilot.errors import JobPilotError
from jobpilot.evals import datasets
from jobpilot.evals.store import EvalStore, Result


def parse_ref(ref: str, run_id: str | None = None) -> tuple[str, str, int]:
    """(source, case_id, trial) from ``<run>:<case>#<trial>``, ``<case>#<trial>`` or
    ``<case>`` (both with ``--run``), or ``app:triage:<id>``."""
    if ref.startswith("app:"):
        return "app", ref[4:], 0
    source, sep, rest = ref.partition(":")
    if not sep:
        source, rest = run_id, ref
    elif run_id and source != run_id:
        raise JobPilotError(f"{ref!r} names run {source!r} but --run is {run_id!r}")
    case_id, _, trial = rest.rpartition("#") if "#" in rest else (rest, "", "0")
    if not trial.isdigit():
        raise JobPilotError(f"bad trial in {ref!r}")
    return source or "", case_id, int(trial)


def _why(r: Result, note: str | None) -> str:
    if note:
        return note
    if r.error:
        return f"errored: {r.error[:200]}"
    failed = sorted(k for k, v in r.scores.items() if v is False)
    return "graders failed: " + (", ".join(failed) or "(overall)")


def _review(store: EvalStore, source: str, item: str):
    return next((r for r in store.reviews(source) if r["item"] == item), None)


def pin(
    store: EvalStore,
    ref: str,
    *,
    confirm: Callable[[str], bool],
    run_id: str | None = None,
    llm=None,
    why: str | None = None,
    failure_mode: str | None = None,
    allow_passing: bool = False,
    user_name: str = "",
    user_email: str = "",
    product_db=None,
) -> dict:
    """Append the case behind ``ref`` to the regression set; returns the row."""
    from jobpilot.evals.gate import promote

    source, case_id, trial = parse_ref(ref, run_id)
    if source == "chat":  # a production chat turn -> a scripted assistant scenario
        return pin_chat(case_id, confirm=confirm, why=why, failure_mode=failure_mode,
                        product_db=product_db)  # fmt: skip
    if source == "app":
        return _pin_app(case_id, confirm=confirm, llm=llm, why=why, failure_mode=failure_mode,
                        user_name=user_name, user_email=user_email,
                        product_db=product_db)  # fmt: skip
    if not source:
        raise JobPilotError(f"{ref!r}: say which run (<run>:<case>#<trial>, or --run)")
    run = store.get_run(source)
    if run is None:
        raise JobPilotError(f"no eval run {source!r}")
    r = next(
        (x for x in store.results(run["id"]) if (x.case_id, x.trial) == (case_id, trial)), None
    )
    if r is None or not r.is_case:
        raise JobPilotError(f"no case {case_id}#{trial} in {run['id']}")
    if r.outcome and not allow_passing:
        raise JobPilotError(
            f"{r.key} passed in {run['id']}: pin failures (or --allow-passing to lock in "
            "behaviour that is right today)"
        )
    review = _review(store, run["id"], r.key)
    meta = {
        "pinned_from": f"{run['id']}:{r.key}",
        "pinned_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "failure_mode": failure_mode or (review["mode"] if review else None),
        "why": _why(r, why or (review["note"] if review and review["note"] else None)),
        "failing_at_pin": not r.outcome,
    }
    suite = run["suite"]
    if suite == "sim":
        raise JobPilotError(
            "a simulation is one seeded world, not a case: it is already in the gate "
            "(GATE_SIM); pin the triage or drafting case behind the failure instead"
        )
    if suite == "assistant":
        return _pin_assistant(case_id, confirm, meta)
    if any(x["case"]["id"] == case_id for x in datasets.read_jsonl(datasets.REGRESSIONS)):
        raise JobPilotError(f"{case_id} is already pinned (jobpilot eval pins)")
    row = promote(case_id, llm=llm, confirm=confirm, run_id=run["id"],
                  user_name=user_name, user_email=user_email)  # fmt: skip
    return _annotate_last(row, meta)


def _annotate_last(row: dict, meta: dict) -> dict:
    """Add the pin metadata to the row ``promote`` just appended."""
    rows = datasets.read_jsonl(datasets.REGRESSIONS)
    assert rows and rows[-1]["case"]["id"] == row["case"]["id"]
    rows[-1] = {**rows[-1], **{k: v for k, v in meta.items() if v is not None}}
    datasets.write_jsonl(datasets.REGRESSIONS, rows)
    return rows[-1]


def _pin_assistant(scenario_id: str, confirm, meta: dict) -> dict:
    from jobpilot.evals.assistant_suite import assistant_scenarios

    chat = {s["id"]: s for s in assistant_scenarios("scenarios")}
    if scenario_id not in chat:
        jobs = {s["id"] for s in assistant_scenarios("jobs")}
        if scenario_id in jobs:
            raise JobPilotError(
                f"{scenario_id} is a jobs scenario: those are gated per kind "
                "(jobpilot eval gate --kind <kind>), at pass^k"
            )
        raise JobPilotError(f"no assistant scenario {scenario_id!r}")
    rows = datasets.read_jsonl(datasets.REGRESSIONS)
    if any(x["suite"] == "assistant" and x["case"]["id"] == scenario_id for x in rows):
        raise JobPilotError(f"{scenario_id} is already pinned (jobpilot eval pins)")
    s = chat[scenario_id]
    if not confirm(f"assistant scenario {scenario_id}: {s.get('title', '')}\n{meta['why']}"):
        raise JobPilotError("not confirmed; nothing saved")
    # The scenario itself stays in the committed YAML; the pin makes the gate require it.
    row = {"suite": "assistant", "case": {"id": scenario_id, "source": "regression"}, **{
        k: v for k, v in meta.items() if v is not None}}  # fmt: skip
    datasets.write_jsonl(datasets.REGRESSIONS, [*rows, row])
    return row


def _pin_app(triage_ref: str, *, confirm, llm, why, failure_mode, user_name, user_email,
             product_db) -> dict:  # fmt: skip
    """A production triage trace: its email must be in the real golden set (labeled);
    then the normal anonymizing promote runs."""
    from jobpilot.evals.gate import promote
    from jobpilot.evals.labeling import open_readonly

    kind, _, ident = triage_ref.partition(":")
    if kind != "triage" or not ident.isdigit() or product_db is None:
        raise JobPilotError(
            "only production triage traces (app:triage:<id>) can be pinned; agent tasks have "
            "no path to a drafting scenario yet"
        )
    conn = open_readonly(product_db)
    try:
        row = conn.execute(
            "SELECT message_id FROM triage_results WHERE id = ?", (int(ident),)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise JobPilotError(f"no triage result {ident}")
    labeled = {c.get("message_id") for c in datasets.read_jsonl(datasets.triage_real_path())}
    if row["message_id"] not in labeled:
        raise JobPilotError(
            f"label that email first: jobpilot eval label (or jobpilot monitor promote), "
            f"then pin {row['message_id']}"
        )
    out = promote(row["message_id"], llm=llm, confirm=confirm, run_id="app",
                  user_name=user_name, user_email=user_email)  # fmt: skip
    meta = {
        "pinned_from": f"app:{triage_ref}",
        "pinned_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "failure_mode": failure_mode,
        "why": why or "production triage trace",
        "failing_at_pin": True,
    }
    return _annotate_last(out, meta)


def pin_chat(item: str, *, confirm, why: str | None = None, failure_mode: str | None = None,
             product_db=None, conn=None) -> dict:  # fmt: skip
    """``chat:turn:<id>``: the turns up to that one become a scripted assistant scenario in
    ``production_scenarios.yaml`` (eval home); the gate then requires it to pass."""
    from jobpilot.evals.labeling import open_readonly
    from jobpilot.monitor import turns

    kind, _, ident = item.partition(":")
    if kind != "turn" or not ident.isdigit():
        raise JobPilotError(f"chat:{item}: pin a chat turn as chat:turn:<id>")
    own = conn is None
    if own:
        if product_db is None or not product_db.exists():
            raise JobPilotError("no JobPilot database to read the chat trace from")
        conn = open_readonly(product_db)
    try:
        s = turns.scenario(conn, int(ident), why=why or "", failure_mode=failure_mode)
    finally:
        if own:
            conn.close()
    steps = "\n".join(f"  {k}: {v}" for st in [{"say": s["opening"]}, *s["script"]]
                      for k, v in (st.items() if isinstance(st, dict) else [(st, "")]))
    if not confirm(f"assistant scenario {s['id']} (from production, redacted, empty world):\n"
                   f"{steps}\nwhy: {s['title']}"):  # fmt: skip
        raise JobPilotError("not confirmed; nothing saved")
    s["pinned_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    datasets.add_production_scenario(s)
    return {"suite": "assistant", "case": {"id": s["id"], "source": "production"},
            "pinned_from": f"chat:{item}", "pinned_at": s["pinned_at"],
            "failure_mode": failure_mode, "why": s["title"], "failing_at_pin": True}


def pin_status(store: EvalStore) -> list[dict]:
    """Every pinned case with its newest result in any eval run (the gate's included):
    still failing, fixed, or not run since it was pinned."""
    out = []
    prod = [{"suite": "assistant", "case": {"id": s["id"]}, "pinned_from": s["source"]["trace"],
             "why": s.get("title"), "failure_mode": s["source"].get("failure_mode"),
             "pinned_at": s.get("pinned_at") or ""}
            for s in datasets.production_scenarios() if isinstance(s.get("source"), dict)]
    for row in [*datasets.read_jsonl(datasets.REGRESSIONS), *prod]:
        cid = row["case"]["id"]
        origin = (row.get("pinned_from") or "").partition(":")[0]  # the run it failed in
        last = store.conn.execute(
            """SELECT r.passed, r.error, r.run_id, u.variant, u.started_at FROM eval_results r
               JOIN eval_runs u ON u.id = r.run_id
               WHERE r.case_id = ? AND u.suite = ? AND u.started_at >= ? AND u.id != ?
               ORDER BY u.started_at DESC, u.rowid DESC LIMIT 1""",
            (cid, row["suite"], row.get("pinned_at") or "", origin),
        ).fetchone()
        if last is None:
            status = "not run since pinned"
        elif last["error"] is None and last["passed"]:
            status = "fixed"
        else:
            status = "still failing"
        out.append(
            {
                "id": cid,
                "suite": row["suite"],
                "failure_mode": row.get("failure_mode") or "-",
                "pinned_from": row.get("pinned_from") or row.get("promoted_from") or "-",
                "why": row.get("why") or "",
                "status": status,
                "last_run": last["run_id"] if last else None,
                "last_variant": last["variant"] if last else None,
            }
        )
    return out
