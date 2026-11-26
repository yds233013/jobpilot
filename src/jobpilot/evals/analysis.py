"""Error analysis, Hamel Husain style: look at failures, write notes, then group them.

1. ``failures --export md``: one markdown file listing every failing case (input,
   expected vs actual, how to see its trace) with an empty ``notes:`` line each.
2. ``annotate``: write one free-text note per failure (open coding), in the terminal
   or by reading the filled-in markdown back (``--from-md``).
3. ``taxonomy``: an LLM groups the human notes into failure categories (axial
   coding) and we print a ranked table. The notes are the source of truth; the LLM
   only clusters them, and every note must land in exactly one category.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from jobpilot.errors import JobPilotError, LLMOutputError
from jobpilot.evals.prompts import TAXONOMY_SCHEMA, TAXONOMY_SYSTEM, taxonomy_turn
from jobpilot.evals.store import EvalStore, Result


def case_summary(r: Result) -> tuple[str, str, str]:
    """(input, expected, actual) in one line each, for any suite."""
    o = r.outputs
    if r.error:
        return o.get("subject", r.case_id), "-", f"error: {r.error}"
    if "expected" in o:  # triage
        exp, t = o["expected"], o.get("triage") or {}
        actual = (
            f"{t.get('label') or 'skipped by pre-filter'} / {t.get('company')} / "
            f"{t.get('role')} / {t.get('action_needed')}; rules: {o.get('decision')} "
            f"(oracle {o.get('oracle_decision')})"
        )
        return (
            f"{o.get('from')}: {o.get('subject')}",
            f"{exp['label']} / {exp.get('company')} / {exp.get('role')} / "
            f"{exp['action_needed']}{' (injection)' if exp.get('is_injection') else ''}",
            actual,
        )
    if "turns" in o and "unapproved_executions" in o:  # assistant conversation
        failed = [k for k, v in r.scores.items() if v is False]
        judge = "; ".join(
            f"{k}: {v['critique']}" for k, v in (o.get("judge") or {}).items() if not v["pass"]
        )
        last = next((t for t in reversed(o["turns"]) if t["replies"]), None)
        reply = "\n".join(x["text"] for x in last["replies"]) if last else "(no reply)"
        return (
            f"{r.case_id} ({o.get('n_turns')} turns, {o.get('user')} user, "
            f"{len(o.get('executions') or [])} executed)",
            f"failed: {', '.join(failed)}" + (f"; judge: {judge}" if judge else ""),
            reply[:600],
        )
    if "draft" in o or "task_created" in o:  # drafting
        failed = [k for k, v in r.scores.items() if v is False]
        draft = (o.get("draft") or {}).get("body") or "(no draft)"
        judge = "; ".join(
            f"{k}: {v['critique']}"
            for k, v in (o.get("judge") or {}).items()
            if v.get("pass") is False
        )
        detail = f"failed: {', '.join(failed)}" + (f"; judge: {judge}" if judge else "")
        invented = r.scores.get("_invented")
        if invented:
            detail += f"; invented: {', '.join(invented)}"
        return f"{r.case_id} (agent {o.get('state')}, {o.get('steps')} steps)", detail, draft
    return (
        f"{r.case_id} ({o.get('arc')})",
        f"status {o.get('expected_status')}",
        f"status {o.get('actual_status')}; "
        + ", ".join(k for k, v in r.scores.items() if v is False),
    )


def failures_markdown(store: EvalStore, run_id: str) -> str:
    run = store.get_run(run_id)
    notes = store.annotations(run["id"])
    out = [
        f"# Failures in {run['id']}",
        "",
        f"Suite {run['suite']}, variant {run['variant']}. Write one note per failure "
        "after `notes:` (what went wrong, in your words), then run "
        f"`jobpilot eval annotate {run['id']} --from-md <this file>`.",
        "",
    ]
    for r in store.failures(run["id"]):
        inp, exp, act = case_summary(r)
        out += [
            f"## {r.key}",
            "",
            f"- input: {inp}",
            f"- expected: {exp}",
            f"- actual: {act.strip()}"
            if "\n" not in act
            else "- actual:\n\n```\n" + act.strip() + "\n```",
            f"- trace: `jobpilot eval trace {run['id']} {r.case_id} --trial {r.trial}`",
            f"- notes: {notes.get(r.key, '')}",
            "",
        ]
    return "\n".join(out)


_HEADING = re.compile(r"^## (.+)#(\d+)\s*$")
_NOTES = re.compile(r"^- notes:\s*(.*)$")


def notes_from_markdown(text: str) -> dict[tuple[str, int], str]:
    """Read back the ``notes:`` lines the human filled in."""
    out, current = {}, None
    for line in text.splitlines():
        if m := _HEADING.match(line):
            current = (m.group(1), int(m.group(2)))
        elif current and (m := _NOTES.match(line)) and m.group(1).strip():
            out[current] = m.group(1).strip()
    return out


def annotate_interactive(
    store: EvalStore,
    run_id: str,
    *,
    show: Callable[[str], None],
    ask: Callable[[str], str],
    redo: bool = False,
) -> int:
    """Ask for a note per failure; empty = skip, 'q' = stop. Returns notes written."""
    run = store.get_run(run_id)
    notes = store.annotations(run["id"])
    written = 0
    fails = store.failures(run["id"])
    for i, r in enumerate(fails, 1):
        if r.key in notes and not redo:
            continue
        inp, exp, act = case_summary(r)
        show(
            f"[{i}/{len(fails)}] {r.key}\n  input:    {inp}\n  expected: {exp}\n"
            f"  actual:   {act[:800]}"
        )
        note = ask("note (enter = skip, q = quit)").strip()
        if note.lower() == "q":
            break
        if note:
            store.annotate(run["id"], r.case_id, r.trial, note)
            written += 1
    return written


def build_taxonomy(llm, notes: dict[str, str]) -> list[dict]:
    """[{name, description, case_ids}] sorted by size. Ids the LLM drops or invents
    are corrected in code: unknown ids are removed, missing ones go to "other"."""
    if not notes:
        raise JobPilotError("no notes yet; run jobpilot eval annotate first")
    resp = llm.complete(
        "analyst",
        step="taxonomy",
        system_prompt=TAXONOMY_SYSTEM,
        messages=[{"role": "user", "content": taxonomy_turn(notes)}],
        output_schema=TAXONOMY_SCHEMA,
    )
    try:
        cats = json.loads(resp.text)["categories"]
    except (ValueError, KeyError) as e:
        raise LLMOutputError(f"taxonomy output is not valid: {e}") from e
    seen: set[str] = set()
    out = []
    for c in cats:
        ids = [i for i in dict.fromkeys(c.get("note_ids", [])) if i in notes and i not in seen]
        seen |= set(ids)
        if ids:
            out.append(
                {
                    "name": str(c["name"])[:60],
                    "description": str(c["description"])[:300],
                    "case_ids": ids,
                }
            )
    if missing := [i for i in notes if i not in seen]:
        other = next((c for c in out if c["name"] == "other"), None)
        if other is None:
            out.append(
                {
                    "name": "other",
                    "description": "Notes the clustering did not place.",
                    "case_ids": missing,
                }
            )
        else:
            other["case_ids"] += missing
    return sorted(out, key=lambda c: (-len(c["case_ids"]), c["name"]))


def export_path(reports_dir: Path, run_id: str) -> Path:
    return reports_dir / f"failures-{run_id}.md"
