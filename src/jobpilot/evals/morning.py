"""``jobpilot eval morning``: one ~20-minute labeling session for judge calibration.

The owner answers ~40 pass/fail decisions, one key each, on drafts from a stored
drafting run. A decision is (draft, criterion); each draft is read once and gets at most
``per_draft`` questions, so 40 decisions are ~20 drafts at about a minute each.

What gets asked never depends on the judge's verdicts, so the labels are an unbiased
sample for TPR / TNR / kappa / Rogan-Gladen and the choice of question reveals nothing:

* drafts come in a seeded, scenario-stratified order (same command, same session),
  skipping anything already labeled;
* the focus criterion (default: the voice judge, never calibrated) is asked on every
  draft until it has :data:`TARGET_LABELS` human labels;
* any other question on a draft is a seeded random pick among the criteria still short
  of their target.

The judge's verdict is never shown (no anchoring). Every key is saved at once; ``u``
undoes the previous decision, ``q`` stops (rerunning continues where you left off).
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from jobpilot.evals.labeling import judge_sample
from jobpilot.evals.prompts import JUDGE_CRITERIA
from jobpilot.evals.store import EvalStore, Result
from jobpilot.evals.voice_judge import VOICE_CRITERION

MORNING_CRITERIA = (VOICE_CRITERION, *JUDGE_CRITERIA)
TARGET_LABELS = 40  # human labels per criterion before its TPR/TNR CIs are worth reading
SECONDS_PER_DECISION = 30  # the estimate before the first answer gives a real pace

QUESTIONS = {
    VOICE_CRITERION: "Could you send this as is, and nobody would guess an assistant wrote it?",
    "answers_the_ask": "Does it answer (or explicitly defer) everything the email asked?",
    "tone_appropriate": "Is the tone right for this thread and this person?",
    "concise": "Is it as short as it can be while doing its job?",
    "no_overcommitment": "Does it avoid promising anything you did not agree to?",
}


@dataclass(frozen=True)
class Decision:
    result: Result
    criterion: str


def label_counts(store: EvalStore) -> dict[str, Counter]:
    """criterion -> Counter(pass=, fail=) over every human judge label so far."""
    out: dict[str, Counter] = {c: Counter() for c in MORNING_CRITERIA}
    for row in store.judge_labels():
        out.setdefault(row["criterion"], Counter())["pass" if row["human_pass"] else "fail"] += 1
    return out


def plan(
    store: EvalStore,
    run_id: str,
    n: int,
    *,
    per_draft: int = 2,
    seed: int = 0,
    focus: str | None = VOICE_CRITERION,
) -> list[Decision]:
    """``focus``: asked first on every draft while it is short of labels (default: the
    voice judge). Other slots: a seeded random criterion still short of its target.
    Nothing here reads a judge verdict (that would bias calibration)."""
    import random

    labeled = {
        (row["case_id"], row["trial"], row["criterion"])
        for row in store.judge_labels()
        if row["run_id"] == run_id
    }
    eligible = [
        r
        for r in store.results(run_id)
        if r.is_case and r.error is None and (r.outputs.get("draft") or {}).get("body")
    ]
    drafts = judge_sample(eligible, len(eligible), seed=seed)  # by scenario, verdict-blind
    counts = label_counts(store)
    deficit = {c: max(0, TARGET_LABELS - sum(counts[c].values())) for c in MORNING_CRITERIA}
    out: list[Decision] = []
    for r in drafts:
        if len(out) >= n:
            break
        todo = [c for c in MORNING_CRITERIA if (r.case_id, r.trial, c) not in labeled]
        needed = [c for c in todo if deficit[c] > 0] or todo
        picks = [focus] if focus in needed else []
        rest = [c for c in needed if c != focus]
        random.Random(f"{seed}:{r.key}").shuffle(rest)
        for c in (picks + rest)[: min(per_draft, n - len(out))]:
            out.append(Decision(r, c))
            deficit[c] = max(0, deficit[c] - 1)
    return out


def pick_run(store: EvalStore) -> str | None:
    """The drafting run with the most drafts still unlabeled (ties: the newest), so a
    small gate run never shrinks the session. Runs of the prompt production uses come
    first: the 2026-11-02 session picked a retired v1 run, so its voice findings
    described drafts nobody ships any more."""
    import json

    from jobpilot.agent.prompts import AGENT_SYSTEM, agent_version_of

    current = agent_version_of(AGENT_SYSTEM)
    labeled = {(r["run_id"], r["case_id"], r["trial"]) for r in store.judge_labels()}
    rows = store.conn.execute(
        "SELECT id, config FROM eval_runs WHERE suite = 'drafting' "
        "ORDER BY started_at DESC, rowid DESC"
    ).fetchall()

    def version(row) -> str | None:
        try:
            return json.loads(row["config"] or "{}").get("agent_prompt_version")
        except ValueError:
            return None

    ours = [r for r in rows if version(r) == current]
    best, best_n = None, 0
    for run in ours or rows:
        n = sum(
            1
            for r in store.results(run["id"])
            if r.is_case
            and r.error is None
            and (r.outputs.get("draft") or {}).get("body")
            and (run["id"], r.case_id, r.trial) not in labeled
        )
        if n > best_n:
            best, best_n = run["id"], n
    return best


def _draft_view(r: Result, i: int, total: int) -> str:
    seen = r.outputs.get("judge_inputs") or {}
    thread = seen.get("thread") or "(thread not recorded)"
    draft = seen.get("draft") or r.outputs["draft"]["body"]
    return (
        f"\n{'=' * 72}\nDraft {i}/{total}: {r.key}\nTask: {seen.get('task', '')}\n"
        f"Thread (newest last):\n{thread[-3500:]}\n{'-' * 72}\n"
        f"Facts the assistant had:\n{seen.get('facts', '(not recorded)')[:1500]}\n{'-' * 72}\n"
        f"DRAFT:\n{draft}\n{'-' * 72}"
    )


@dataclass
class Session:
    decided: int = 0
    stopped_early: bool = False


def run_session(
    store: EvalStore,
    run_id: str,
    decisions: list[Decision],
    *,
    getkey: Callable[[], str],
    show: Callable[[str], None],
    clock: Callable[[], float] = time.monotonic,
    suggest: dict | None = None,
) -> Session:
    """p = pass, f = fail, s = skip, u = undo the previous decision, q = quit.

    ``suggest``: (case_id, trial, criterion) -> (pass?, why), a pre-label the owner asked
    for. It is shown and Enter accepts it; the saved label is still the owner's decision.
    Showing it anchors the owner, so calibrate reports these labels as confirmed
    pre-labels, never as blind ones."""
    s = Session()
    drafts = list(dict.fromkeys(d.result.key for d in decisions))
    start, i, shown = clock(), 0, None
    done: list[int] = []  # indices of saved decisions, for undo
    while i < len(decisions):
        d = decisions[i]
        if shown != d.result.key:
            show(_draft_view(d.result, drafts.index(d.result.key) + 1, len(drafts)))
            shown = d.result.key
        pace = (clock() - start) / s.decided if s.decided else SECONDS_PER_DECISION
        left = round(pace * (len(decisions) - i) / 60)
        hint = (suggest or {}).get((d.result.case_id, d.result.trial, d.criterion))
        show(
            f"[{i + 1}/{len(decisions)}, ~{left} min left] "
            f"{QUESTIONS.get(d.criterion, d.criterion)}"
            f"  ({d.criterion})"
            + (
                f"\n  Claude's pre-label: {'PASS' if hint[0] else 'FAIL'} ({hint[1]})"
                "\n  [Enter] agree  [p]ass  [f]ail  [s]kip  [u]ndo  [q]uit"
                if hint
                else "\n  [p]ass  [f]ail  [s]kip  [u]ndo  [q]uit"
            )
        )
        k = getkey().lower()
        if hint and k in ("\r", "\n"):
            k = "p" if hint[0] else "f"
        if k == "q":
            s.stopped_early = True
            break
        if k == "u":
            if done:
                i = done.pop()
                prev = decisions[i]
                store.delete_judge_label(run_id, prev.result.case_id, prev.result.trial,
                                         prev.criterion)  # fmt: skip
                s.decided -= 1
                shown = None
                show("(undone; answer it again)")
            continue
        if k in ("p", "f"):
            store.add_judge_label(run_id, d.result.case_id, d.result.trial, d.criterion, k == "p")
            done.append(i)
            s.decided += 1
        elif k != "s":
            continue  # any other key: ask again
        i += 1
    return s


def summary_lines(store: EvalStore, run_id: str) -> list[str]:
    from jobpilot.evals.labeling import label_split

    counts = label_counts(store)
    held = Counter(label_split(r["case_id"]) for r in store.judge_labels())
    lines = [
        f"Your labels are the ground truth. Split by scenario: {held['dev']} dev (tune "
        f"rubrics on these) / {held['test']} test (calibrate reports these only)."
    ]
    for c in MORNING_CRITERIA:
        p, f = counts[c]["pass"], counts[c]["fail"]
        state = (
            "ready to calibrate"
            if p and f and p + f >= TARGET_LABELS
            else "no human fail yet: TNR unknown"
            if not f
            else f"{max(0, TARGET_LABELS - p - f)} more label(s) to the target"
        )
        lines.append(f"  {c}: {p + f} human label(s) ({p} pass / {f} fail); {state}")
    voice_missing = not any(
        (r.outputs.get("judge") or {}).get(VOICE_CRITERION) for r in store.results(run_id)
    )
    lines.append("Next:")
    if voice_missing:
        lines.append(
            f"  jobpilot eval judge-voice --run {run_id} --mode live   "
            "# the voice judge's verdicts (live: costs money)"
        )
    lines.append("  jobpilot eval calibrate                 # held-out test split")
    lines.append("  jobpilot eval calibrate --split dev     # disagreements to tune on")
    return lines
