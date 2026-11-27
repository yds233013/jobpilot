"""The SFT warm start: a short MLX-LM LoRA run on half of the train pool.

The train pool is split in two by salted hash: half ``sft`` (supervised targets) and half
``rl`` (GRPO prompts the SFT model never saw), so RL has prompts with something left to
learn. ``valid.jsonl`` is the dev split (validation loss only; never trained on).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from jobpilot.evals.rl_triage.data import chat_messages, target_text

SFT_ITERS = 150
SFT_BATCH = 4
SFT_LAYERS = 16
SFT_LR = 1e-4
MAX_SEQ = 1280


def pool_half(case_id: str) -> str:
    return "sft" if hashlib.sha256(f"rl-pool:{case_id}".encode()).digest()[0] % 2 == 0 else "rl"


def sft_row(case: dict) -> dict:
    return {"messages": [*chat_messages(case), {"role": "assistant", "content": target_text(case)}]}


def write_sft_data(out_dir: Path, train: list[dict], dev: list[dict]) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [sft_row(c) for c in train if pool_half(c["id"]) == "sft"]
    (out_dir / "train.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (out_dir / "valid.jsonl").write_text("".join(json.dumps(sft_row(c)) + "\n" for c in dev))
    return {"train": len(rows), "valid": len(dev)}


def lora_args(model: str, data_dir: Path, adapter: Path, iters: int = SFT_ITERS) -> list[str]:
    return ["--model", model, "--train", "--data", str(data_dir), "--adapter-path", str(adapter),
            "--iters", str(iters), "--batch-size", str(SFT_BATCH), "--num-layers",
            str(SFT_LAYERS), "--learning-rate", str(SFT_LR), "--max-seq-length", str(MAX_SEQ),
            "--mask-prompt", "--grad-checkpoint", "--steps-per-report", "10",
            "--steps-per-eval", "50", "--val-batches", "9", "--save-every", str(iters)]  # fmt: skip


def train_sft(model: str, data_dir: Path, adapter: Path, iters: int = SFT_ITERS) -> dict:
    from jobpilot.evals.finetune.train import run_lora

    out = run_lora(lora_args(model, data_dir, adapter, iters))
    for p in adapter.glob("0*_adapters.safetensors"):  # intermediate checkpoints
        p.unlink()
    return out
