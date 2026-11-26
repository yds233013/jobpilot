"""Drafts for the held-out items, one file per system: ``gen-<system>.jsonl``.

Systems (each gets the same item: intent, subject, recipient, their message, content
brief):

* ``student`` / ``student-orpo``: Qwen2.5-1.5B 4-bit + the SFT (or ORPO) LoRA adapter,
  zero-shot: the voice is in the weights.
* ``base-voiceprompt``: the same base model, no adapter, with the *voice prompt*: the
  owner's style examples in the system prompt (few-shot). Free, offline; the control
  that tells whether the adapter beats prompting at equal model size.
* ``claude-voiceprompt``: Claude with the same voice prompt: the real competitor. Live
  API spend: only with an explicit cap (``budget approved: $X``), metered and capped by
  :class:`~jobpilot.evals.finetune.budget.MeteredTransport` in ``spend.json`` next to
  the data.
* ``owner``: the owner's real email (written by :func:`owner_file`).
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

from jobpilot.evals.finetune.data import append_private
from jobpilot.evals.owner_voice.dataset import SYSTEM, prompt_messages, read_jsonl

N_EXAMPLES = 6
MAX_TOKENS = 300
CLAUDE_MODEL = "claude-sonnet-5-5"
# Thinking is adaptive (always on) for these models and counts against max_tokens: with
# 300 tokens a third of the first run's drafts came back as thinking only (empty text).
CLAUDE_MAX_TOKENS = 3000
CLAUDE_EFFORT = "low"
TRANSPORT = None  # tests: the inner transport the metered one wraps (None = the SDK)


def voice_system(train_rows: list[dict], intent: str, k: int = N_EXAMPLES, seed: int = 0) -> str:
    """The voice prompt: the instructions plus ``k`` of the owner's training emails
    (same intent first)."""
    rng = random.Random(f"{seed}:{intent}")
    same = [r for r in train_rows if r["intent"] == intent]
    other = [r for r in train_rows if r["intent"] != intent]
    pick = rng.sample(same, min(k, len(same)))
    pick += rng.sample(other, min(k - len(pick), len(other)))
    ex = "\n\n".join(f"<example>\n{r['text']}\n</example>" for r in pick)
    return (f"{SYSTEM}\n\nMatch my voice exactly. Real emails I wrote (copy the style, not "
            f"the content):\n\n{ex}")  # fmt: skip


def _out(home: Path, arm: str) -> Path:
    return home / f"gen-{arm}.jsonl"


def _done(path: Path) -> set[str]:
    return {r["id"] for r in read_jsonl(path)}


def owner_file(home: Path, rows: list[dict]) -> Path:
    out = _out(home, "owner")
    if out.exists():
        out.unlink()
    for r in rows:
        append_private(out, json.dumps({"id": r["id"], "text": r["text"]}, ensure_ascii=False) + "\n")
    return out


def clean_output(text: str) -> str:
    t = (text or "").strip()
    for tag in ("<|im_end|>", "<|endoftext|>"):
        t = t.split(tag)[0]
    if t.lower().startswith("subject:"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
    return t.strip()


def local(home: Path, rows: list[dict], *, arm: str, model: str, adapter: Path | None,
          train_rows: list[dict] | None = None, out: Path | None = None,
          log=print) -> Path:  # fmt: skip
    """MLX drafts (resumable). With ``train_rows`` the voice prompt is used (few-shot)."""
    from mlx_lm import generate, load
    from mlx_lm.sample_utils import make_sampler

    out = out or _out(home, arm)
    done = _done(out)
    mdl, tok = load(model, adapter_path=str(adapter) if adapter else None)
    sampler = make_sampler(temp=0.7, top_p=0.9)
    for i, r in enumerate(rows):
        if r["id"] in done:
            continue
        msgs = prompt_messages(r)
        if train_rows is not None:
            msgs[0]["content"] = voice_system(train_rows, r["intent"])
        prompt = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)
        t0 = time.monotonic()
        text = generate(mdl, tok, prompt=prompt, max_tokens=MAX_TOKENS, sampler=sampler,
                        verbose=False)  # fmt: skip
        append_private(out, json.dumps({"id": r["id"], "text": clean_output(text),
                                        "latency_ms": int((time.monotonic() - t0) * 1000)},
                                       ensure_ascii=False) + "\n")  # fmt: skip
        log(f"{arm}: {i + 1}/{len(rows)}")
    return out


def claude(home: Path, rows: list[dict], train_rows: list[dict], *, cap_usd: float,
           model: str = CLAUDE_MODEL, log=print) -> dict:  # fmt: skip
    """Claude drafts with the voice prompt, metered under ``cap_usd`` (``spend.json``)."""
    from jobpilot.evals.finetune.budget import Budget, BudgetExceeded, MeteredTransport

    if cap_usd <= 0:
        raise ValueError("live Claude drafts need an approved cap (budget approved: $X)")
    budget = Budget(home.parent / "spend.json", cap_usd=cap_usd)  # one ledger for all data
    meter = MeteredTransport(budget, step="voice-claude-drafts", inner=TRANSPORT)
    out = _out(home, "claude-voiceprompt")
    if out.exists():  # drop empty drafts from an earlier run so they are retried
        keep = [r for r in read_jsonl(out) if r.get("text")]
        out.unlink()
        for r in keep:
            append_private(out, json.dumps(r, ensure_ascii=False) + "\n")
    done = _done(out)
    stopped, empty = None, 0
    for r in rows:
        if r["id"] in done:
            continue
        msgs = prompt_messages(r)
        req = {"model": model, "max_tokens": CLAUDE_MAX_TOKENS,
               "output_config": {"effort": CLAUDE_EFFORT},
               "system": voice_system(train_rows, r["intent"]),
               "messages": [msgs[1]]}  # fmt: skip
        try:
            raw = meter(req)
        except BudgetExceeded as e:
            stopped = str(e)
            break
        text = "".join(b.get("text", "") for b in raw.get("content", []) if b.get("type") == "text")
        if not clean_output(text):
            empty += 1  # not written: a rerun retries it
            continue
        append_private(out, json.dumps({"id": r["id"], "text": clean_output(text)},
                                       ensure_ascii=False) + "\n")  # fmt: skip
    append_private(home / "api_sends.jsonl", json.dumps({
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model, "requests": meter.calls,
        "cost_usd": round(meter.cost, 4), "step": "voice-claude-drafts",
        "per_request": f"system: instructions + {N_EXAMPLES} of the owner's training emails "
                       "(same intent first); user: intent, subject, recipient first name, the "
                       "message being replied to (replies only, <= 1200 chars), keyword brief"}) + "\n")
    return {"calls": meter.calls, "cost_usd": round(meter.cost, 4), "stopped": stopped, "empty": empty,
            "ledger_spent_usd": budget.spent()}  # fmt: skip


def load_system(home: Path, arm: str) -> dict[str, str]:
    return {r["id"]: r["text"] for r in read_jsonl(_out(home, arm))}
