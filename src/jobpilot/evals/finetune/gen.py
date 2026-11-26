"""Spend for the experiment: synthetic emails, teacher labels, the Opus annotator.

* ``generate``: gen-triage tuples (coverage-first sampling, labels from code) written
  as emails by the generator model. The default generator is Haiku to fit the $15 cap
  (Sonnet would cost ~$25 for 1,200); the report says so. Ids are ``ft-NNNN`` and the
  threads ``t-ft-NNNN``, so they cannot collide with the repo's 80 ``syn-`` cases.
* ``teach``: production triage (``triage_message`` with production's model, effort
  and prompt) on each synthetic email: the distillation target.
* ``annotate``: Opus with the production prompt on the 300 held-out founder emails,
  the third party of the three-way agreement.

Every call is cassette-first (a rerun is free); a real call goes through
:class:`MeteredTransport`, which reserves its worst case under the hard cap first.
Rows are appended as they finish, so a run stopped by the cap keeps what it paid for.
"""

from __future__ import annotations

import dataclasses
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from jobpilot.errors import JobPilotError
from jobpilot.evals.finetune.budget import Budget, BudgetExceeded, MeteredTransport

GENERATOR_MODEL = "claude-haiku-5-5"
ANNOTATOR_MODEL = "claude-opus-5-5"
GEN_SEED = 1030
TRANSPORT = None  # tests: the inner transport the metered one wraps (None = the SDK)


def _llm(cfg, cassettes: Path, budget: Budget, step: str, roles_over: dict | None = None):
    """Cassette-first; a real call goes through the metered transport (hard cap)."""
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.llm import RoleConfig

    roles = eval_roles(cfg)
    for role, (model, effort) in (roles_over or {}).items():
        roles[role] = RoleConfig(model, effort, roles[role].max_tokens)
    return make_eval_llm(roles, mode="live", cassette_dir=cassettes,
                         transport=MeteredTransport(budget, step=step, inner=TRANSPORT))  # fmt: skip


def _append(path: Path, row: dict, lock: threading.Lock) -> None:
    from jobpilot.evals.finetune.data import append_private

    with lock:
        append_private(path, json.dumps(row, ensure_ascii=False) + "\n")


def _done_ids(path: Path, key: str) -> set[str]:
    from jobpilot.evals.datasets import read_jsonl

    return {r[key] for r in read_jsonl(path)} if path.exists() else set()


def _pool(fn, items, concurrency: int, log) -> dict:
    stats = {"ok": 0, "errors": 0, "stopped": None}
    stop = threading.Event()

    def one(item):
        if stop.is_set():
            return
        try:
            fn(item)
            stats["ok"] += 1
        except BudgetExceeded as e:
            stats["stopped"] = str(e)
            stop.set()
        except Exception as e:  # noqa: BLE001 - one bad email never stops the run
            stats["errors"] += 1
            log(f"! {type(e).__name__}: {e}")

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        list(pool.map(one, items))
    return stats


def generate(cfg, home: Path, budget: Budget, *, n: int, model: str = GENERATOR_MODEL,
             concurrency: int = 8, log=print) -> dict:  # fmt: skip
    """Synthetic emails into ``synthetic.jsonl`` (no labels: see :func:`teach`)."""
    from jobpilot.evals.finetune.data import refuse_unsafe
    from jobpilot.evals.gen_triage import generate_case, sample_tuples

    refuse_unsafe(inputs=[], output=home, cfg=cfg)
    out = home / "synthetic.jsonl"
    done = _done_ids(out, "id")
    lock = threading.Lock()
    tuples = [dataclasses.replace(t, id=t.id.replace("syn-", "ft-")) for t in
              sample_tuples(n, GEN_SEED)]  # fmt: skip
    llm = _llm(cfg, home / "cassettes" / "generate", budget, f"generate:{model}",
               {"generator": (model, "low")})

    def one(t):
        case = generate_case(llm, t)
        case["id"] = t.id
        case["generator_model"] = model
        _append(out, {"id": t.id, "case": case}, lock)

    stats = _pool(one, [t for t in tuples if t.id not in done], concurrency, log)
    stats["rows"] = len(_done_ids(out, "id"))
    return stats


def teach(cfg, home: Path, budget: Budget, *, concurrency: int = 8, log=print) -> dict:
    """Production teacher labels into ``teacher.jsonl``, in id order, until the cap.
    Rows left without a label are a code-labelled synthetic test set instead."""
    from jobpilot.evals.datasets import read_jsonl
    from jobpilot.evals.finetune.data import refuse_unsafe

    refuse_unsafe(inputs=[home / "synthetic.jsonl"], output=home, cfg=cfg)
    rows = sorted(read_jsonl(home / "synthetic.jsonl"), key=lambda r: r["id"])
    out = home / "teacher.jsonl"
    done = _done_ids(out, "id") | {r["id"] for r in rows if r.get("teacher")}
    lock = threading.Lock()
    llm = _teacher_llm(cfg, home, budget)

    def one(r):
        _append(out, {"id": r["id"], "teacher": _teacher_label(llm, r["case"])}, lock)

    stats = _pool(one, [r for r in rows if r["id"] not in done], concurrency, log)
    stats["rows"] = len(_done_ids(out, "id"))
    return stats


def teacher_labels(home: Path) -> dict[str, dict]:
    """id -> production teacher triage, from either file."""
    from jobpilot.evals.datasets import read_jsonl

    out = {r["id"]: r["teacher"] for r in read_jsonl(home / "synthetic.jsonl") if r.get("teacher")}
    out.update({r["id"]: r["teacher"] for r in read_jsonl(home / "teacher.jsonl")})
    return out


def _teacher_llm(cfg, home: Path, budget: Budget):
    return _llm(cfg, home / "cassettes" / "teacher", budget, f"teacher:{cfg.triage_model}")


def _teacher_label(llm, case: dict) -> dict:
    from jobpilot.agent.triage import triage_message
    from jobpilot.evals.datasets import case_messages, when
    from jobpilot.evals.world import USER_TZ
    from zoneinfo import ZoneInfo

    msg, thread = case_messages(case)
    out = triage_message(llm, msg, thread, now=when(case["now"]), tz=ZoneInfo(USER_TZ))
    row = out.as_row()
    row.pop("llm_call_id", None)
    return row


def annotate(cfg, home: Path, budget: Budget, *, data_dir: Path, model: str = ANNOTATOR_MODEL,
             concurrency: int = 6, log=print) -> dict:  # fmt: skip
    """The Opus annotator on the held-out rows (production prompt, full user turn)."""
    from jobpilot.agent.prompts import TRIAGE_SCHEMA, TRIAGE_SYSTEM
    from jobpilot.evals.datasets import read_jsonl
    from jobpilot.evals.finetune.data import refuse_unsafe

    refuse_unsafe(inputs=[data_dir], output=home, cfg=cfg)
    held = read_jsonl(data_dir / "heldout.jsonl")
    if not held:
        raise JobPilotError(f"no held-out rows in {data_dir}; run the builder first")
    out = home / "annotator.jsonl"
    done = _done_ids(out, "message_id")
    lock = threading.Lock()
    llm = _llm(cfg, home / "cassettes" / "annotate", budget, f"annotate:{model}",
               {"triage": (model, cfg.triage_effort)})

    def one(r):
        resp = llm.complete("triage", step=f"annotate:{r['message_id']}",
                            system_prompt=TRIAGE_SYSTEM,
                            messages=[{"role": "user", "content": r["prompt_full"]}],
                            output_schema=TRIAGE_SCHEMA)  # fmt: skip
        data = json.loads(resp.text) if resp.stop_reason != "refusal" else {"label": None}
        _append(out, {"message_id": r["message_id"], "model": model, "annotation": data,
                      "latency_ms": getattr(resp, "latency_ms", None)}, lock)  # fmt: skip

    stats = _pool(one, [r for r in held if r["message_id"] not in done], concurrency, log)
    stats["rows"] = len(_done_ids(out, "message_id"))
    return stats
