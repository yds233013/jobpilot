"""Triage distillation experiment: can a small local model replace production Sonnet for
inbox triage at lower cost and latency? (review changes 9, 20, 21, 28)

* :mod:`.data`: the data builder and its leakage exclusions. Founder mail is read only
  from the local DB (read-only) and synthetic mail only from code-labelled generation;
  never a hosted tenant. Everything derived lands in :func:`finetune_home`, outside
  the repo.
* :mod:`.budget`: the hard Anthropic spend cap for the whole experiment.
* :mod:`.gen`: synthetic emails (gen-triage tuples), production-Sonnet teacher labels,
  and the Opus annotator on the held-out set.
* :mod:`.train`: MLX-LM LoRA (smoke run decides the model size, then the full run).
* :mod:`.evaluate`: student, production, keyword and TF-IDF baselines; three-way
  agreement and the 7/25/7 golden strata; the report.

Nothing here can change production: the report is the output (review change 28).
"""

from __future__ import annotations

import os
from pathlib import Path


def finetune_home() -> Path:
    """``$JOBPILOT_FINETUNE_HOME``; else next to ``$JOBPILOT_HOME`` when that is set (tests
    and temp runs never touch the real one); else ``~/jobpilot-finetune``. Derived from
    real mail and holds the spend ledgers, so never inside the repo (create it with
    :func:`jobpilot.evals.finetune.data.private_home`: mode 700, ``.gitignore`` of ``*``)."""
    if v := os.environ.get("JOBPILOT_FINETUNE_HOME"):
        return Path(v).expanduser()
    if v := os.environ.get("JOBPILOT_HOME"):
        return Path(v).expanduser().parent / "jobpilot-finetune"
    return Path("~/jobpilot-finetune").expanduser()
