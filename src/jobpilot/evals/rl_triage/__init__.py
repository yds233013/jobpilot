"""RL (GRPO, verifiable reward) of a small local model for inbox triage.

Question: can an on-device model replace the paid Haiku triage call? Nothing here
changes production by itself; ``RL_TRIAGE_RESULTS.md`` at the repo root is the output.

* :mod:`.data`: the frozen split (train = the 1,200 code-labelled ``ft-`` emails from the
  distillation experiment, minus near-duplicates of eval cases; dev / test = a stratified
  half each of the repo's 80 ``syn-`` cases), the compact local prompt and the parser.
* :mod:`.reward`: the reward, computed by code only (format, exact label, costly-miss
  penalty).
* :mod:`.metrics`: accuracy with Wilson CIs, per-class recall, costly-mistake rate.
* :mod:`.backend`: the triage backends (a tiny fake for tests, MLX for real runs) and the
  deterministic front end production runs before any model (bounce shortcut, pre-filter).
* :mod:`.sft` / :mod:`.grpo`: the MLX training loops (mlx is imported lazily, so the test
  suite never needs it).

Large artifacts (adapters, logs) live in :func:`rl_home`, outside the repo.
"""

from __future__ import annotations

import os
from pathlib import Path


def rl_home() -> Path:
    """``$JOBPILOT_RL_TRIAGE_HOME``, else ``~/jobpilot-finetune/rl-triage``."""
    if v := os.environ.get("JOBPILOT_RL_TRIAGE_HOME"):
        return Path(v).expanduser()
    return Path("~/jobpilot-finetune/rl-triage").expanduser()
