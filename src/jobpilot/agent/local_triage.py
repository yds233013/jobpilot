"""``triage_backend = "local"``: triage on this Mac with the RL-trained 0.5B model.

Opt-in only (the default stays ``"api"``) and refused in hosted mode. See
RL_TRIAGE_RESULTS.md for what it passed and what it did not measure.

The local model answers only label, action_needed, company and role. It gives no
evidence quotes, confidence, dates, contact or summary, so every job label comes back
``unverified_evidence`` from :func:`~jobpilot.agent.triage.parse_triage` and the rules
turn it into a suggestion: the local backend never auto-applies a tracker change.
An unparseable answer raises :class:`LLMOutputError`, like bad JSON from the API.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from jobpilot.agent.triage import TriageOutcome, parse_triage, render_email
from jobpilot.errors import LLMOutputError
from jobpilot.mail.models import Message, Thread

LOCAL_MODEL = "mlx-community/Qwen2.5-0.5B-Instruct-4bit"
MAX_NEW_TOKENS = 64
_lock = threading.Lock()
_loaded: dict = {}


def adapter_path() -> Path:
    """``$JOBPILOT_TRIAGE_ADAPTER``, else the best-on-dev GRPO adapter."""
    if v := os.environ.get("JOBPILOT_TRIAGE_ADAPTER"):
        return Path(v).expanduser()
    from jobpilot.evals.rl_triage import rl_home

    return rl_home() / "grpo-0.5b" / "best"


def _generate(messages: list[dict]) -> str:
    """Greedy decode; the model loads once per process. MLX is not thread-safe, so one
    call at a time."""
    from mlx_lm import generate, load

    with _lock:
        if "model" not in _loaded:
            _loaded["model"], _loaded["tok"] = load(LOCAL_MODEL, adapter_path=str(adapter_path()))
        model, tok = _loaded["model"], _loaded["tok"]
        prompt = tok.apply_chat_template(messages, add_generation_prompt=True)
        return generate(model, tok, prompt, max_tokens=MAX_NEW_TOKENS, verbose=False)


def local_triage(
    message: Message, thread: Thread | None, *, now: datetime, tz: ZoneInfo, generate_fn=None
) -> TriageOutcome:
    from jobpilot.evals.rl_triage.data import local_messages, message_turn, parse_output

    user = message_turn(message, thread, now=now, tz=tz)
    text = (generate_fn or _generate)(local_messages(user))
    out = parse_output(text)
    if out is None:
        raise LLMOutputError(f"triage:{message.id}: local model output is not a triage object")
    data = {"label": out["label"], "action_needed": out["action_needed"],
            "company": out["company"], "role": out["role"], "confidence": None,
            "evidence": [], "summary": None}  # fmt: skip
    return parse_triage(data, message, shown=render_email(message, tz))
