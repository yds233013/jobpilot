"""GRPO with MLX on top of the SFT LoRA adapter.

Each step:

1. draw prompts from the ``rl`` half of the train pool (never seen by SFT);
2. sample ``k`` completions per prompt from the current policy (temperature ``temp``);
3. score each with :func:`~jobpilot.evals.rl_triage.reward.reward` (code only);
4. group-relative advantages ``(r - mean) / std`` per prompt; a group whose k rewards are
   all equal carries no signal and is skipped (more prompts are drawn instead, up to
   ``max_draws`` per step);
5. one on-policy gradient step on the LoRA weights:
   ``loss = -mean_seq(mean_tok(A * ratio - beta * KL))``, ``ratio = exp(logp - sg(logp))``
   (= 1, gradient of logp), ``KL`` the k3 estimator against the frozen SFT policy.

Every step is logged to ``grpo_log.jsonl`` (reward, KL, format-error rate, ...); dev is
evaluated greedily every ``eval_every`` steps and only the best-on-dev adapter and the
final one are kept.
"""

from __future__ import annotations

import json
import random
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from jobpilot.evals.rl_triage.reward import group_advantages, reward


@dataclass
class GRPOConfig:
    model: str
    sft_adapter: str
    out_dir: str
    steps: int = 60
    prompts_per_step: int = 4
    k: int = 4
    temp: float = 1.0
    lr: float = 1e-5
    beta: float = 0.04
    max_new: int = 48
    max_draws: int = 12
    eval_every: int = 15
    seed: int = 0
    clip_norm: float = 1.0


def _logprobs(model, tokens, targets, start: int):
    """Per-token log p(target) for positions >= ``start`` only (the completion), so the
    vocab-sized logits are never built for the long prompt."""
    import mlx.core as mx

    h = model.model(tokens)[:, start:, :]
    if model.args.tie_word_embeddings:
        logits = model.model.embed_tokens.as_linear(h)
    else:
        logits = model.lm_head(h)
    logits = logits.astype(mx.float32)
    lse = mx.logsumexp(logits, axis=-1)
    picked = mx.take_along_axis(logits, targets[:, start:, None], axis=-1).squeeze(-1)
    return picked - lse


def _pad(seqs: list[list[int]], pad: int):
    import mlx.core as mx

    n = max(len(s) for s in seqs)
    return mx.array([s + [pad] * (n - len(s)) for s in seqs])


def _trainable_lora(model) -> None:
    from mlx_lm.tuner.lora import LoRALinear

    model.freeze()
    for _, m in model.named_modules():
        if isinstance(m, LoRALinear):
            m.unfreeze(keys=["lora_a", "lora_b"], recurse=False)


def save_adapter(model, src_adapter: Path, dst: Path) -> None:
    import mlx.core as mx
    from mlx.utils import tree_flatten

    dst.mkdir(parents=True, exist_ok=True)
    shutil.copy(src_adapter / "adapter_config.json", dst / "adapter_config.json")
    mx.save_safetensors(str(dst / "adapters.safetensors"),
                        dict(tree_flatten(model.trainable_parameters())))  # fmt: skip


class _Loaded:
    """A backend over an already-loaded policy (for dev evals during training)."""

    name = "policy"

    def __init__(self, model, tokenizer):
        self.model, self.tokenizer = model, tokenizer

    def complete(self, case: dict) -> str:
        from mlx_lm import generate

        from jobpilot.evals.rl_triage.data import chat_messages

        toks = self.tokenizer.apply_chat_template(chat_messages(case), add_generation_prompt=True)
        return generate(self.model, self.tokenizer, toks, max_tokens=64, verbose=False)


def train(cfg: GRPOConfig, prompts: list[dict], dev: list[dict], log=print) -> dict:
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_map
    from mlx_lm import load
    from mlx_lm.generate import batch_generate
    from mlx_lm.sample_utils import make_sampler
    from mlx_lm.tuner.trainer import grad_checkpoint

    from jobpilot.evals.rl_triage.backend import MODELS, classify
    from jobpilot.evals.rl_triage.data import chat_messages
    from jobpilot.evals.rl_triage.metrics import summarize

    out = Path(cfg.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "grpo_config.json").write_text(json.dumps(asdict(cfg), indent=1))
    model_path = MODELS.get(cfg.model, cfg.model)
    policy, tok = load(model_path, adapter_path=cfg.sft_adapter)
    ref, _ = load(model_path, adapter_path=cfg.sft_adapter)
    ref.freeze()
    _trainable_lora(policy)
    grad_checkpoint(policy.model.layers[0])
    opt = optim.Adam(learning_rate=cfg.lr)
    sampler = make_sampler(temp=cfg.temp)
    eos = tok.eos_token_id
    pad = tok.pad_token_id if tok.pad_token_id is not None else eos
    rng = random.Random(cfg.seed)
    order = list(range(len(prompts)))
    rng.shuffle(order)
    cursor = 0

    def next_case() -> dict:
        nonlocal cursor
        if cursor >= len(order):
            rng.shuffle(order)
            cursor = 0
        cursor += 1
        return prompts[order[cursor - 1]]

    def loss_fn(model, tokens, targets, mask, adv, ref_lp, start):
        lp = _logprobs(model, tokens, targets, start)
        ratio = mx.exp(lp - mx.stop_gradient(lp))
        d = ref_lp - lp
        kl = mx.exp(d) - d - 1
        per_tok = -(adv[:, None] * ratio - cfg.beta * kl)
        per_seq = (per_tok * mask).sum(axis=1) / mx.maximum(mask.sum(axis=1), 1)
        return per_seq.mean(), ((kl * mask).sum() / mx.maximum(mask.sum(), 1))

    grad_fn = nn.value_and_grad(policy, loss_fn)

    def dev_eval(step: int) -> dict:
        s = summarize(classify(_Loaded(policy, tok), dev))
        return {"step": step, "dev_acc": s["accuracy"]["rate"], "dev_costly": s["costly"]["k"],
                "dev_format_err": s["format_errors"]["k"]}  # fmt: skip

    logf = (out / "grpo_log.jsonl").open("w")
    evals = [dev_eval(0)]
    log(json.dumps(evals[-1]))
    logf.write(json.dumps({"eval": evals[-1]}) + "\n")
    best = evals[-1]
    save_adapter(policy, Path(cfg.sft_adapter), out / "best")
    started = time.monotonic()
    for step in range(1, cfg.steps + 1):
        t0 = time.monotonic()
        groups, draws, infos = [], 0, []
        while len(groups) < cfg.prompts_per_step and draws < cfg.max_draws:
            batch = [next_case() for _ in range(cfg.prompts_per_step - len(groups))]
            draws += len(batch)
            ptoks = [tok.apply_chat_template(chat_messages(c), add_generation_prompt=True)
                     for c in batch]  # fmt: skip
            resp = batch_generate(policy, tok, [p for p in ptoks for _ in range(cfg.k)],
                                  max_tokens=cfg.max_new, sampler=sampler,
                                  return_token_ids=True)  # fmt: skip
            for i, case in enumerate(batch):
                comps = resp.token_ids[i * cfg.k : (i + 1) * cfg.k]
                texts = resp.texts[i * cfg.k : (i + 1) * cfg.k]
                scored = [reward(t, case["expected"]) for t in texts]
                infos += [{**s[1], "reward": s[0]} for s in scored]
                adv = group_advantages([s[0] for s in scored])
                if any(a != 0 for a in adv):
                    groups.append((ptoks[i], comps, adv, [s[0] for s in scored]))
        gen_s = time.monotonic() - t0
        rewards_all = [r for g in groups for r in g[3]]
        kls, losses = [], []
        if groups:
            acc = None
            n_seqs = sum(len(g[1]) for g in groups)
            for ptok, comps, advs, _ in groups:
                # One group per micro-batch: the k completions share the prompt, so only
                # the completions need (right) padding, which a causal model never sees.
                comps = [list(c) + ([eos] if len(c) < cfg.max_new else []) for c in comps]
                plen, width = len(ptok), max(len(c) for c in comps)
                tokens = _pad([ptok + c for c in comps], pad)
                inputs, targets = tokens[:, :-1], tokens[:, 1:]
                start = plen - 1
                mask = mx.array([[1.0] * len(c) + [0.0] * (width - len(c)) for c in comps])
                adv = mx.array(advs, dtype=mx.float32)
                ref_lp = mx.stop_gradient(_logprobs(ref, inputs, targets, start))
                (loss, kl), grads = grad_fn(policy, inputs, targets, mask, adv, ref_lp, start)
                w = len(comps) / n_seqs
                grads = tree_map(lambda g, w=w: g * w, grads)
                acc = grads if acc is None else tree_map(lambda a, b: a + b, acc, grads)
                mx.eval(acc, loss, kl)
                losses.append(loss.item())
                kls.append(kl.item())
            acc, _ = optim.clip_grad_norm(acc, cfg.clip_norm)
            opt.update(policy, acc)
            mx.eval(policy.parameters(), opt.state)
        row = {
            "step": step,
            "reward_mean_all": sum(i["reward"] for i in infos) / max(len(infos), 1),
            "reward_mean_used": sum(rewards_all) / max(len(rewards_all), 1),
            "sample_acc": sum(i["correct"] for i in infos) / max(len(infos), 1),
            "format_err": sum(not i["format_ok"] for i in infos) / max(len(infos), 1),
            "costly": sum(i["costly"] for i in infos) / max(len(infos), 1),
            "kl": sum(kls) / len(kls) if kls else None,
            "loss": sum(losses) / len(losses) if losses else None,
            "groups_used": len(groups), "prompts_drawn": draws,
            "zero_var_frac": 1 - len(groups) / max(draws, 1),
            "gen_s": round(gen_s, 1), "step_s": round(time.monotonic() - t0, 1),
        }  # fmt: skip
        logf.write(json.dumps(row) + "\n")
        logf.flush()
        log(json.dumps(row))
        if step % cfg.eval_every == 0 or step == cfg.steps:
            e = dev_eval(step)
            evals.append(e)
            logf.write(json.dumps({"eval": e}) + "\n")
            logf.flush()
            log(json.dumps(e))
            if (e["dev_acc"], -e["dev_costly"]) > (best["dev_acc"], -best["dev_costly"]):
                best = e
                save_adapter(policy, Path(cfg.sft_adapter), out / "best")
    save_adapter(policy, Path(cfg.sft_adapter), out / "final")
    logf.close()
    summary = {"best": best, "evals": evals, "minutes": round((time.monotonic() - started) / 60, 1)}
    (out / "grpo_summary.json").write_text(json.dumps(summary, indent=1))
    return summary
