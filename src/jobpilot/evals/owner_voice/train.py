"""MLX training for the owner-voice student, in-process (src spawns no processes).

* :func:`sft`: LoRA SFT with mlx-lm's own trainer (prompt masked). It calls
  ``lora.train_model`` directly rather than ``lora.run``: in mlx-lm 0.32.2 ``run()``
  replaces the caller's ``training_callback`` with ``get_reporting_callbacks(...)``
  (None without ``--report-to``), which is why the triage experiment's smoke/train JSON
  recorded no it/s, memory or loss. Here every report is appended to ``progress.jsonl``.
* :func:`orpo`: ORPO (Hong et al. 2024, odds-ratio preference optimisation) on top of
  the SFT adapter. mlx-lm has no DPO/ORPO, so this is a custom loss passed to mlx-lm's
  ``trainer.train``: NLL on the chosen email plus ``lam * -log sigmoid(log-odds(chosen) -
  log-odds(rejected))`` from length-normalised log-probs. No reference model is needed
  (DPO's frozen reference would double memory on a 16 GB laptop).
* :func:`pref_accuracy`: share of held-out pairs where the model gives the chosen email a
  higher mean token log-prob than the rejected one.

Modest by default (battery): 1.5B 4-bit, 8 LoRA layers, batch 2, 640 tokens. Run long jobs
detached with an owner-only umask so their logs are private too::

    umask 077; nohup caffeinate -i uv run --group finetune jobpilot eval voice train \\
        --data real > ~/jobpilot-voice-data/real/train-sft.log 2>&1 &
"""

from __future__ import annotations

from jobpilot.evals.owner_voice import write_private

import json
import time
from pathlib import Path

from jobpilot.evals.finetune.data import append_private

MODELS = {"1.5b": "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
          "0.5b": "mlx-community/Qwen2.5-0.5B-Instruct-4bit"}  # fmt: skip
BATCH = 2
MAX_SEQ = 640
MIN_ANSWER_TOKENS = 48  # rows whose prompt leaves less room are dropped, not truncated
LAYERS = 8
LR = 5e-5
ORPO_LAMBDA = 0.5


def sft_args(model: str, data_dir: Path, adapter: Path, iters: int, *, lr: float = LR) -> list[str]:
    return ["--model", model, "--train", "--data", str(data_dir), "--adapter-path", str(adapter),
            "--iters", str(iters), "--batch-size", str(BATCH), "--num-layers", str(LAYERS),
            "--max-seq-length", str(MAX_SEQ), "--mask-prompt", "--grad-checkpoint",
            "--learning-rate", str(lr), "--steps-per-report", "10",
            "--steps-per-eval", str(max(50, iters // 4)), "--val-batches", "8",
            "--save-every", str(max(50, iters // 4))]  # fmt: skip


def _callback(progress: Path, phase: str, log):
    from mlx_lm.tuner.callbacks import TrainingCallback

    class Progress(TrainingCallback):
        def _put(self, d: dict) -> None:
            d = {"phase": phase, "at": time.strftime("%H:%M:%S"), **d}
            append_private(progress, json.dumps(d) + "\n")
            log(json.dumps(d))

        def on_train_loss_report(self, info):
            self._put({k: (round(v, 4) if isinstance(v, float) else v) for k, v in info.items()})

        def on_val_loss_report(self, info):
            self._put({"val": {k: (round(v, 4) if isinstance(v, float) else v)
                               for k, v in info.items()}})  # fmt: skip

    return Progress()


def _namespace(args: list[str]):
    import types

    from mlx_lm import lora

    ns = vars(lora.build_parser().parse_args(args))
    for k, v in lora.CONFIG_DEFAULTS.items():
        if ns.get(k) is None:
            ns[k] = v
    return types.SimpleNamespace(**ns)


def _n_tokens(tok, messages: list[dict]) -> int:
    ids = tok.apply_chat_template(messages, add_generation_prompt=True, tokenize=True)
    return len(ids["input_ids"] if hasattr(ids, "keys") else ids)


def fit_to_length(home: Path, tok, max_seq: int = MAX_SEQ) -> dict:
    """Copy ``sft/`` to ``sft-fit/`` keeping only rows whose prompt leaves at least
    ``MIN_ANSWER_TOKENS`` of room (exact token counts). A prompt that fills the window
    leaves zero answer tokens under ``--mask-prompt``; mlx-lm then divides by zero and
    the loss turns NaN for the rest of the run (seen on the real mail at iteration ~95)."""
    from jobpilot.evals.owner_voice.dataset import read_jsonl, write_jsonl

    out = home / "sft-fit"
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    stats = {}
    for name in ("train", "valid", "test"):
        rows = read_jsonl(home / "sft" / f"{name}.jsonl")
        keep = [r for r in rows if _n_tokens(tok, r["messages"][:2]) + MIN_ANSWER_TOKENS <= max_seq]
        write_jsonl(out / f"{name}.jsonl", keep)
        stats[name] = {"kept": len(keep), "dropped_long_prompt": len(rows) - len(keep)}
    return stats


def sft(home: Path, *, model_key: str = "1.5b", iters: int = 200, log=print) -> dict:
    """LoRA SFT on ``home/sft`` (length-checked into ``sft-fit``); adapter in
    ``home/adapters/sft-<key>``."""
    from mlx_lm import load, lora

    model, tok = load(MODELS[model_key])
    fit = fit_to_length(home, tok)
    args = _namespace(sft_args(MODELS[model_key], home / "sft-fit", home / "adapters" /
                               f"sft-{model_key}", iters))  # fmt: skip
    train_set, valid_set, _ = lora.load_dataset(args, tok)
    t0 = time.monotonic()
    lora.train_model(args, model, train_set, valid_set, _callback(home / "progress.jsonl",
                                                                   f"sft-{model_key}", log))  # fmt: skip
    out = {"model": args.model, "iters": iters, "seconds": round(time.monotonic() - t0, 1),
           "n_train": len(train_set), "adapter": str(Path(args.adapter_path)), "lr": args.learning_rate,
           "max_seq": args.max_seq_length, "length_filter": fit}  # fmt: skip
    out.update(_curve(home / "progress.jsonl", f"sft-{model_key}"))
    _private_tree(Path(args.adapter_path))
    write_private(home / f"train-sft-{model_key}.json", json.dumps(out, indent=1))
    return out


def _private_tree(path: Path) -> None:
    """mlx-lm writes adapters with the default umask: make them owner-only (they are a
    compressed copy of the owner's mail)."""
    import os

    for p in [Path(path), *Path(path).rglob("*")]:
        os.chmod(p, 0o700 if p.is_dir() else 0o600)


def _curve(progress: Path, phase: str) -> dict:
    rows = [json.loads(ln) for ln in progress.read_text().splitlines() if ln.strip()]
    rows = [r for r in rows if r.get("phase") == phase]
    tr = [r for r in rows if "train_loss" in r]
    return {"train_loss": [(r["iteration"], r["train_loss"]) for r in tr],
            "val_loss": [(r["val"].get("iteration"), r["val"].get("val_loss")) for r in rows
                         if "val" in r],
            "it_per_s": round(sum(r["iterations_per_second"] for r in tr) / len(tr), 4) if tr else None,
            "peak_mem_gb": max((r.get("peak_memory") or 0 for r in tr), default=None)}  # fmt: skip


# -- ORPO -------------------------------------------------------------------------------------


def encode_pair(tok, p: dict, max_seq: int = MAX_SEQ) -> tuple | None:
    """(chosen ids, prompt length, rejected ids, prompt length), or None when the prompt
    alone does not fit."""
    prompt = tok.apply_chat_template(p["prompt"], add_generation_prompt=True, tokenize=True)
    if hasattr(prompt, "input_ids"):
        prompt = prompt["input_ids"]
    prompt = list(prompt)
    if len(prompt) >= max_seq - 16:
        return None
    end = [tok.eos_token_id] if tok.eos_token_id is not None else []

    def full(answer: str) -> list[int]:
        return (prompt + list(tok.encode(answer, add_special_tokens=False)) + end)[:max_seq]

    return full(p["chosen"]), len(prompt), full(p["rejected"]), len(prompt)


def iterate_pairs(dataset, batch_size, max_seq_length, loop=False, seed=None, comm_group=None):
    import mlx.core as mx
    import numpy as np

    if len(dataset) < batch_size:
        raise ValueError(f"need at least {batch_size} pairs, have {len(dataset)}")
    rng = np.random.default_rng(seed)

    def pad(seqs):
        width = 1 + 32 * ((max(len(s) for s in seqs) + 31) // 32)
        width = min(width, max_seq_length)
        arr = np.zeros((len(seqs), width), np.int32)
        for i, s in enumerate(seqs):
            arr[i, : min(len(s), width)] = s[:width]
        return mx.array(arr)

    while True:
        order = rng.permutation(len(dataset))
        for i in range(0, len(order) - batch_size + 1, batch_size):
            b = [dataset[j] for j in order[i:i + batch_size]]
            yield (pad([x[0] for x in b]), mx.array([[x[1], min(len(x[0]), max_seq_length)] for x in b]),
                   pad([x[2] for x in b]), mx.array([[x[3], min(len(x[2]), max_seq_length)] for x in b]))  # fmt: skip
        if not loop:
            break


def _seq_logp(model, batch, lengths):
    """Per-sequence mean log-prob of the answer tokens, summed NLL, answer token count."""
    import mlx.core as mx
    import mlx.nn as nn

    logits = model(batch[:, :-1])
    targets = batch[:, 1:]
    steps = mx.arange(1, targets.shape[1] + 1)
    mask = mx.logical_and(steps >= lengths[:, 0:1], steps <= lengths[:, 1:]).astype(mx.float32)
    nll = nn.losses.cross_entropy(logits, targets).astype(mx.float32) * mask
    ntok = mask.sum(axis=1)
    return -nll.sum(axis=1) / mx.maximum(ntok, 1), nll.sum(), ntok.sum()


def orpo_loss_fn(lam: float = ORPO_LAMBDA):
    import mlx.core as mx
    import mlx.nn as nn

    def loss(model, chosen, c_len, rejected, r_len):
        lp_c, nll_c, ntok = _seq_logp(model, chosen, c_len)
        lp_r, _, _ = _seq_logp(model, rejected, r_len)
        lp_c, lp_r = mx.minimum(lp_c, -1e-4), mx.minimum(lp_r, -1e-4)
        log_odds = (lp_c - mx.log1p(-mx.exp(lp_c))) - (lp_r - mx.log1p(-mx.exp(lp_r)))
        return nll_c / ntok + lam * (-nn.log_sigmoid(log_odds)).mean(), ntok

    return loss


def _load_with_lora(model_name: str, adapter: Path | None):
    from mlx_lm import load
    from mlx_lm.tuner.utils import linear_to_lora_layers

    model, tok = load(model_name)
    model.freeze()
    cfg = json.loads((adapter / "adapter_config.json").read_text()) if adapter else {}
    linear_to_lora_layers(model, cfg.get("num_layers", LAYERS),
                          cfg.get("lora_parameters") or {"rank": 8, "dropout": 0.0, "scale": 20.0})
    if adapter:
        model.load_weights(str(adapter / "adapters.safetensors"), strict=False)
    return model, tok, cfg


def orpo(home: Path, *, model_key: str = "1.5b", iters: int = 60, init: Path | None = None,
         lam: float = ORPO_LAMBDA, lr: float = 2e-5, log=print) -> dict:  # fmt: skip
    """ORPO from the SFT adapter (``init``) on ``home/prefs``; adapter in
    ``home/adapters/orpo-<key>``."""
    import mlx.optimizers as optim
    from mlx_lm.tuner.trainer import TrainingArgs, train
    from mlx_lm.utils import save_config

    from jobpilot.evals.owner_voice.dataset import read_jsonl

    model, tok, cfg = _load_with_lora(MODELS[model_key], init)
    enc = lambda name: [e for p in read_jsonl(home / "prefs" / f"{name}.jsonl")  # noqa: E731
                        if (e := encode_pair(tok, p)) is not None]
    tr, va = enc("train"), enc("valid")
    out_dir = home / "adapters" / f"orpo-{model_key}"
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    save_config({**cfg, "num_layers": cfg.get("num_layers", LAYERS),
                 "lora_parameters": cfg.get("lora_parameters") or
                 {"rank": 8, "dropout": 0.0, "scale": 20.0}, "fine_tune_type": "lora",
                 "model": MODELS[model_key], "orpo_lambda": lam}, out_dir / "adapter_config.json")
    args = TrainingArgs(batch_size=BATCH, iters=iters, val_batches=8, steps_per_report=5,
                        steps_per_eval=max(20, iters // 3), steps_per_save=iters,
                        adapter_file=out_dir / "adapters.safetensors", max_seq_length=MAX_SEQ,
                        grad_checkpoint=True)  # fmt: skip
    t0 = time.monotonic()
    phase = f"orpo-{model_key}"
    train(model=model, optimizer=optim.Adam(learning_rate=lr), train_dataset=tr,
          val_dataset=va or None, args=args, loss=orpo_loss_fn(lam), iterate_batches=iterate_pairs,
          training_callback=_callback(home / "progress.jsonl", phase, log))  # fmt: skip
    out = {"model": MODELS[model_key], "iters": iters, "lambda": lam, "lr": lr,
           "init": str(init) if init else None, "n_train_pairs": len(tr), "n_valid_pairs": len(va),
           "seconds": round(time.monotonic() - t0, 1), **_curve(home / "progress.jsonl", phase)}  # fmt: skip
    _private_tree(out_dir)
    write_private(home / f"train-orpo-{model_key}.json", json.dumps(out, indent=1))
    return out


def pref_accuracy(home: Path, *, model_key: str, adapter: Path | None, split: str = "test") -> dict:
    """Held-out pairs where mean log p(chosen) > mean log p(rejected)."""
    import mlx.core as mx

    from jobpilot.evals.owner_voice.dataset import read_jsonl
    from jobpilot.evals.trust import wilson

    if adapter is None:
        from mlx_lm import load

        model, tok = load(MODELS[model_key])
    else:
        model, tok, _ = _load_with_lora(MODELS[model_key], adapter)
    model.eval()
    hits: list[int] = []
    ids: list[str] = []
    for p in read_jsonl(home / "prefs" / f"{split}.jsonl"):
        e = encode_pair(tok, p)
        if e is None:
            continue
        lc, _, _ = _seq_logp(model, mx.array([e[0]]), mx.array([[e[1], len(e[0])]]))
        lr, _, _ = _seq_logp(model, mx.array([e[2]]), mx.array([[e[3], len(e[2])]]))
        hits.append(int(lc.item() > lr.item()))
        ids.append(p.get("id"))
    wins, n = sum(hits), len(hits)
    lo, hi = wilson(wins, n) if n else (0.0, 1.0)
    sources = sorted({p.get("source") for p in read_jsonl(home / "prefs" / f"{split}.jsonl")})
    return {"k": wins, "n": n, "rate": wins / n if n else None, "ci95": [round(lo, 3), round(hi, 3)],
            "split": split, "rejected_source": sources, "hits": hits, "ids": ids}
