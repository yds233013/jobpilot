"""MLX-LM LoRA on the student (review change 28), in-process (src spawns no processes:
tests/test_no_send.py).

* :func:`smoke`: 50 iterations of 1.5B (and of 0.5B when 1.5B is ruled out); measures
  it/s and peak memory and decides the size: 0.5B when RAM <= 8 GB, the 1.5B run fails,
  uses > 60% of RAM, or a full epoch would take > 3 h.
* :func:`full`: 1 epoch of the training rows at ``--max-seq-length 768``, LoRA on 16
  layers with ``--mask-prompt``. Blocking and long: start it detached, on AC power::

      nohup caffeinate -i uv run jobpilot eval finetune train > ~/jobpilot-finetune/train.log 2>&1 &

The models come from Hugging Face on first use (~0.9 GB for 1.5B, ~0.3 GB for 0.5B).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

MODELS = {"1.5b": "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
          "0.5b": "mlx-community/Qwen2.5-0.5B-Instruct-4bit"}  # fmt: skip
SMOKE_ITERS = 50
BATCH = 4
MAX_SEQ = 768
LAYERS = 16
MAX_FULL_HOURS = 3.0
SMALL_RAM_GB = 8


def lora_args(model: str, data_dir: Path, adapter: Path, iters: int) -> list[str]:
    """``mlx_lm.lora`` command-line arguments (parsed in-process by its own parser)."""
    return ["--model", model, "--train", "--data", str(data_dir), "--adapter-path",
            str(adapter), "--iters", str(iters), "--batch-size", str(BATCH), "--num-layers",
            str(LAYERS), "--max-seq-length", str(MAX_SEQ), "--mask-prompt", "--grad-checkpoint",
            "--steps-per-report", "10", "--steps-per-eval", str(max(iters, 50)),
            "--val-batches", "10", "--save-every", str(max(iters // 4, 50))]  # fmt: skip


def ram_gb() -> float:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except (ValueError, OSError):
        return 0.0


def run_lora(args: list[str]) -> dict:
    """Train in this process; returns it/s, peak memory and the loss curve."""
    import types

    from mlx_lm import lora
    from mlx_lm.tuner.callbacks import TrainingCallback

    reports: list[dict] = []

    class Collect(TrainingCallback):
        def on_train_loss_report(self, info):
            reports.append(dict(info))

        def on_val_loss_report(self, info):
            reports.append({"val": dict(info)})

    ns = vars(lora.build_parser().parse_args(args))
    for k, v in lora.CONFIG_DEFAULTS.items():
        if ns.get(k) is None:
            ns[k] = v
    started = time.monotonic()
    lora.run(types.SimpleNamespace(**ns), training_callback=Collect())
    train = [r for r in reports if "val" not in r]
    its = [r.get("iterations_per_second") for r in train if r.get("iterations_per_second")]
    return {"it_per_s": sum(its[1:]) / len(its[1:]) if len(its) > 1 else (its[0] if its else None),
            "peak_mem_gb": max((r.get("peak_memory") or 0 for r in train), default=None),
            "train_loss": [r.get("train_loss") for r in train],
            "val_loss": [r["val"].get("val_loss") for r in reports if "val" in r],
            "seconds": round(time.monotonic() - started, 1)}  # fmt: skip


def choose(smokes: dict[str, dict], n_train: int, ram: float) -> tuple[str, str]:
    """(model key, why) from the smoke results."""
    big = smokes.get("1.5b") or {}
    if ram and ram <= SMALL_RAM_GB:
        return "0.5b", f"{ram:.0f} GB RAM <= {SMALL_RAM_GB} GB"
    if big.get("error") or not big.get("it_per_s"):
        return "0.5b", "the 1.5B smoke run failed"
    hours = n_train / BATCH / big["it_per_s"] / 3600
    if hours > MAX_FULL_HOURS:
        return "0.5b", f"1.5B full epoch would take {hours:.1f} h > {MAX_FULL_HOURS} h"
    if ram and big.get("peak_mem_gb") and big["peak_mem_gb"] > 0.6 * ram:
        return "0.5b", f"1.5B peak memory {big['peak_mem_gb']:.1f} GB > 60% of RAM"
    return "1.5b", f"1.5B fits: {big['it_per_s']:.2f} it/s, ~{hours:.1f} h, peak " \
                   f"{big.get('peak_mem_gb') or 0:.1f} GB"  # fmt: skip


def _smoke_one(home: Path, key: str) -> dict:
    import shutil

    adapter = home / "adapters" / f"smoke-{key}"
    shutil.rmtree(adapter, ignore_errors=True)
    try:
        return run_lora(lora_args(MODELS[key], home / "data", adapter, SMOKE_ITERS))
    except Exception as e:  # noqa: BLE001 - a failed smoke run is a result
        return {"error": f"{type(e).__name__}: {e}"}


def smoke(home: Path) -> dict:
    """The gating smoke run(s) and the decision; written to ``smoke.json``."""
    n_train = sum(1 for _ in open(home / "data" / "train.jsonl", encoding="utf-8"))
    results = {"1.5b": _smoke_one(home, "1.5b")}
    key, why = choose(results, n_train, ram_gb())
    if key == "0.5b":
        results["0.5b"] = _smoke_one(home, "0.5b")
    out = {"smokes": results, "chosen": key, "model": MODELS[key], "why": why,
           "ram_gb": round(ram_gb(), 1), "n_train": n_train,
           "full_iters": -(-n_train // BATCH)}  # fmt: skip
    (home / "smoke.json").write_text(json.dumps(out, indent=1))
    return out


def full(home: Path) -> dict:
    """One epoch of the chosen model (blocking); results in ``train.json``."""
    s = json.loads((home / "smoke.json").read_text())
    out = run_lora(lora_args(s["model"], home / "data", home / "adapters" / f"full-{s['chosen']}",
                             s["full_iters"]))  # fmt: skip
    out["model"], out["chosen"] = s["model"], s["chosen"]
    (home / "train.json").write_text(json.dumps(out, indent=1))
    return out
