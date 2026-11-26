"""LLM-as-judge for what code cannot check, and its calibration against a human.

One call per criterion (``answers_the_ask``, ``tone_appropriate``, ``concise``,
``no_overcommitment``): binary pass/fail, critique written *before* the verdict,
structured output, rubric versioned in :mod:`jobpilot.evals.prompts`. The judge model is
pinned independently of the variant under test.

A judge is only trusted as far as it agrees with a human: ``calibrate`` compares judge
verdicts with human labels (TPR, TNR, Cohen's kappa, bootstrap CIs) and corrects the
observed pass rate for the judge's known errors (Rogan-Gladen).
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np

from jobpilot.agent.triage import render_email
from jobpilot.errors import LLMOutputError
from jobpilot.evals.prompts import (
    JUDGE_CRITERIA,
    JUDGE_RUBRIC_VERSION,
    JUDGE_SCHEMA,
    judge_system,
    judge_turn,
)
from jobpilot.evals.stats import bootstrap_ci, cohen_kappa, rogan_gladen
from jobpilot.profile import Profile


def judge_draft(
    llm, *, criterion: str, task: str, thread: str, facts: str, draft: str, step: str
) -> dict:
    """{"pass": bool, "critique": str, "rubric": version, "model": judge model}.

    Never returns "no verdict": an LLM failure (including a missing cassette or an
    unusable LLM) propagates, and invalid output raises LLMOutputError, so the runner
    records the case as an error, which counts as a failure."""
    resp = llm.complete(
        "judge",
        step=f"judge:{criterion}:{step}",
        system_prompt=judge_system(criterion),
        messages=[
            {
                "role": "user",
                "content": judge_turn(task=task, thread=thread, facts=facts, draft=draft),
            }
        ],
        output_schema=JUDGE_SCHEMA,
    )
    try:
        data = json.loads(resp.text)
    except ValueError as e:
        raise LLMOutputError(f"judge {criterion}: output is not JSON: {e}") from e
    verdict = data.get("verdict") if isinstance(data, dict) else None
    if verdict not in ("pass", "fail"):
        raise LLMOutputError(f"judge {criterion}: invalid verdict {verdict!r}")
    return {
        "pass": verdict == "pass",
        "critique": str(data.get("critique", ""))[:600],
        "rubric": JUDGE_RUBRIC_VERSION,
        "model": llm.roles["judge"].model,
    }


def judge_inputs(ctx, draft) -> dict:
    """The thread, facts and draft text the judge sees (built from an AgentContext)."""
    thread = "\n\n---\n\n".join(render_email(m, ctx.tz, 3000) for m in ctx.thread.messages)
    app = ctx.application
    known = {
        "candidate": ctx.cfg.user_name,
        "application": {"company": app.company, "role": app.role, "status": app.status.value},
        "calendar_slots_offered": sorted(ctx.offered_slots),
    }
    # The user's own statements are facts too (a draft may rely on them without
    # "overcommitting"); added only when present, so older judge inputs are unchanged.
    if ctx.profile != Profile():
        known["candidate_profile"] = ctx.profile.as_tool_output()
    if ctx.answers:
        known["candidate_answers"] = [{"question": q, "answer": a} for q, a in ctx.answers]
    facts = json.dumps(known, indent=1, ensure_ascii=False)
    text = f"To: {', '.join(draft.to)}\nCc: {', '.join(draft.cc)}\nSubject: {draft.subject}\n\n"
    return {"task": ctx.task.kind, "thread": thread, "facts": facts, "draft": text + draft.body}


def judge_all(llm, ctx, draft, *, step: str, criteria=JUDGE_CRITERIA) -> dict[str, dict]:
    inputs = judge_inputs(ctx, draft)
    return {c: judge_draft(llm, criterion=c, step=step, **inputs) for c in criteria}


# -- calibration ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Calibration:
    criterion: str
    n: int
    tpr: float  # P(judge pass | human pass)
    tnr: float  # P(judge fail | human fail)
    kappa: float
    tpr_ci: tuple[float, float]
    tnr_ci: tuple[float, float]
    kappa_ci: tuple[float, float]
    judge_pass_rate: float
    human_pass_rate: float
    corrected_pass_rate: float | None
    disagreements: list[tuple[str, bool, bool]]  # (case key, human, judge)


def _rate(x: np.ndarray, mask: np.ndarray) -> float:
    return float(x[mask].mean()) if mask.any() else float("nan")


def calibrate(
    pairs: dict[str, list[tuple[str, bool, bool]]], *, seed: int = 0, n_boot: int = 2000
) -> list[Calibration]:
    """``pairs``: criterion -> [(case key, human_pass, judge_pass)]."""
    out = []
    for criterion, rows in pairs.items():
        # resample by scenario: "<run>:<case>#<trial>" -> case (trials are correlated)
        scen = [k.partition(":")[2].rpartition("#")[0] or k for k, _, _ in rows]
        human = np.array([h for _, h, _ in rows], dtype=bool)
        judge = np.array([j for _, _, j in rows], dtype=bool)
        tpr = _rate(judge, human)
        tnr = _rate(~judge, ~human)
        jr = float(judge.mean()) if len(judge) else float("nan")
        out.append(
            Calibration(
                criterion=criterion,
                n=len(rows),
                tpr=tpr,
                tnr=tnr,
                kappa=cohen_kappa(human.tolist(), judge.tolist()),
                tpr_ci=bootstrap_ci(
                    lambda h, j: _rate(j, h), human, judge, seed=seed, n_boot=n_boot,
                    clusters=scen,
                ),
                tnr_ci=bootstrap_ci(
                    lambda h, j: _rate(~j, ~h), human, judge, seed=seed, n_boot=n_boot,
                    clusters=scen,
                ),
                kappa_ci=bootstrap_ci(
                    lambda h, j: cohen_kappa(list(h), list(j)),
                    human,
                    judge,
                    seed=seed,
                    n_boot=n_boot,
                    clusters=scen,
                ),
                judge_pass_rate=jr,
                human_pass_rate=float(human.mean()) if len(human) else jr,
                corrected_pass_rate=(
                    None if np.isnan(tpr) or np.isnan(tnr) else rogan_gladen(jr, tpr, tnr)
                ),
                disagreements=[r for r in rows if r[1] != r[2]],
            )
        )
    return out
