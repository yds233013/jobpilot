"""Triage backends for the local eval, and production's deterministic front end.

Production never sends a bounce with a readable recipient or a pre-filtered email to the
model (``agent/pipeline.handle_message``); Haiku's stored 95.8% counts those the same
way, so :func:`front_end` applies the same two rules here before any backend runs.

* :class:`FakeBackend`: a few keyword rules, for tests (no model, instant).
* :class:`MlxBackend`: a Qwen2.5 MLX model with an optional LoRA adapter; greedy decode.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Protocol

from jobpilot.agent.triage import bounce_recipient, is_bounce, prefilter
from jobpilot.evals.datasets import case_messages, seed_world, when
from jobpilot.evals.rl_triage.data import chat_messages, parse_output
from jobpilot.evals.world import USER_EMAIL

MAX_NEW_TOKENS = 64
MODELS = {
    "0.5b": "mlx-community/Qwen2.5-0.5B-Instruct-4bit",
    "1.5b": "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
}


class Backend(Protocol):
    name: str

    def complete(self, case: dict) -> str: ...


def front_end(case: dict) -> str | None:
    """The label production's code assigns without a model, or None (ask the model)."""
    from jobpilot.tracker.repo import Tracker

    message, _ = case_messages(case)
    user = case.get("user") or {"email": USER_EMAIL, "aliases": []}
    selves = (user["email"], *user.get("aliases", ()))
    if is_bounce(message):
        return "delivery_failure" if bounce_recipient(message, selves) else None
    tracker = Tracker.open(":memory:")
    try:
        seed_world(tracker, case.get("world"), now=when(case["now"]) - timedelta(days=14))
        match = tracker.match_message(message, self_addresses=selves)
    finally:
        tracker.close()
    return "not_job_related" if prefilter(message, match.sender_class) else None


def classify(backend: Backend, cases: list[dict], *, use_front_end: bool = True, log=None):
    """One row per case: {"id", "true", "pred", "raw", "via", "latency_ms"}."""
    rows = []
    for i, case in enumerate(cases):
        fixed = front_end(case) if use_front_end else None
        if fixed is not None:
            rows.append({"id": case["id"], "true": case["expected"]["label"], "pred": fixed,
                         "raw": None, "via": "front_end", "latency_ms": 0.0})  # fmt: skip
            continue
        t0 = time.perf_counter()
        raw = backend.complete(case)
        ms = (time.perf_counter() - t0) * 1000
        out = parse_output(raw)
        rows.append({"id": case["id"], "true": case["expected"]["label"],
                     "pred": out["label"] if out else None, "raw": raw, "via": "model",
                     "latency_ms": round(ms, 1)})  # fmt: skip
        if log and (i + 1) % 10 == 0:
            log(f"  {i + 1}/{len(cases)}")
    return rows


class FakeBackend:
    """Keyword rules standing in for a model in tests."""

    name = "fake"
    RULES = (
        ("unfortunately", "rejection"),
        ("not to move forward", "rejection"),
        ("assessment", "assessment"),
        ("offer", "offer"),
        ("interview", "interview_invite"),
        ("received your application", "application_received"),
    )

    def complete(self, case: dict) -> str:
        text = f"{case['email'].get('subject', '')} {case['email'].get('body', '')}".lower()
        label = next((lab for kw, lab in self.RULES if kw in text), "not_job_related")
        return f'{{"label": "{label}", "action_needed": "none", "company": null, "role": null}}'


class MlxBackend:
    """Greedy decode with a Qwen2.5 MLX model (+ LoRA adapter). Loads on construction."""

    def __init__(self, model: str, adapter: str | None = None, name: str | None = None):
        from mlx_lm import load

        self.name = name or (f"{model}+{adapter}" if adapter else model)
        self.model, self.tokenizer = load(MODELS.get(model, model), adapter_path=adapter)

    def prompt_tokens(self, case: dict) -> list[int]:
        return self.tokenizer.apply_chat_template(chat_messages(case), add_generation_prompt=True)

    def complete(self, case: dict) -> str:
        from mlx_lm import generate

        return generate(self.model, self.tokenizer, self.prompt_tokens(case),
                        max_tokens=MAX_NEW_TOKENS, verbose=False)  # fmt: skip
