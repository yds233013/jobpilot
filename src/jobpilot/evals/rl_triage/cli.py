"""``jobpilot eval triage-local ...``: the local-model triage experiment. $0: no API calls.

jobpilot eval triage-local split                       # (re)build the frozen split
jobpilot eval triage-local run --backend fake          # offline smoke on dev
jobpilot eval triage-local run --model 1.5b --adapter ~/jobpilot-finetune/rl-triage/sft-1.5b
jobpilot eval triage-local haiku --split dev           # Haiku's stored answers
jobpilot eval triage-local sft --model 1.5b            # LoRA warm start
jobpilot eval triage-local grpo --model 1.5b           # GRPO on top of the SFT adapter
jobpilot eval triage-local run ... --split test --tag sft+grpo   # ONCE per system
jobpilot eval triage-local table --tags base,sft,sft+grpo        # test table + ship rule
"""

from __future__ import annotations

import json

import typer
from rich.console import Console
from rich.markup import escape

from jobpilot.errors import JobPilotError

console = Console()
triage_local_app = typer.Typer(
    no_args_is_help=True, help="Local-model triage (SFT + GRPO on MLX): eval and training, $0."
)


def _home():
    from jobpilot.evals.finetune.data import private_home
    from jobpilot.evals.rl_triage import rl_home

    return private_home(rl_home())


def _fail(msg: str) -> None:
    console.print(f"[red]{escape(msg)}[/red]")
    raise typer.Exit(1)


@triage_local_app.command("split")
def split_cmd(force: bool = typer.Option(False, "--force", help="Overwrite the frozen split")):
    """Build the dev/test split of the 80 syn- cases and the leakage-filtered train pool."""
    from jobpilot.evals.datasets import TRIAGE_SYNTHETIC, read_jsonl
    from jobpilot.evals.rl_triage import data

    if data.SPLIT_FILE.exists() and not force:
        _fail(f"{data.SPLIT_FILE} exists (frozen); pass --force only if you mean to re-split")
    s = data.build_split(read_jsonl(TRIAGE_SYNTHETIC), data.read_train_pool())
    data.SPLIT_FILE.write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    console.print(f"dev {len(s['dev'])}, test {len(s['test'])}, train {s['train_n']} "
                  f"({len(s['train_dropped_near_dup'])} near-duplicates dropped)")  # fmt: skip


def _print_summary(name: str, s: dict) -> None:
    from jobpilot.evals.rl_triage.report import recall_table, table

    console.print(escape(table({name: s})))
    console.print(escape(recall_table({name: s})))
    if s["errors"]:
        console.print("errors: " + ", ".join(f"{e['id']} {e['true']}->{e['pred']}"
                                             for e in s["errors"]))  # fmt: skip


@triage_local_app.command("run")
def run_cmd(
    backend: str = typer.Option("mlx", "--backend", help="mlx | fake (offline, for tests)"),
    model: str = typer.Option("1.5b", "--model", help="0.5b | 1.5b | a HF repo id"),
    adapter: str = typer.Option(None, "--adapter", help="LoRA adapter directory"),
    split: str = typer.Option("dev", "--split", help="dev | test (test runs once per --tag)"),
    tag: str = typer.Option(None, "--tag", help="Name to store results under"),
    limit: int = typer.Option(None, "--limit", min=1),
) -> None:
    """Classify the dev (or frozen test) cases with a local backend; label accuracy with a
    Wilson 95% CI, per-class recall, costly misses, latency per email."""
    from jobpilot.evals.rl_triage import backend as be
    from jobpilot.evals.rl_triage.data import eval_cases
    from jobpilot.evals.rl_triage.metrics import summarize
    from jobpilot.evals.rl_triage.report import guard_test_run

    home = _home()
    tag = tag or (backend if backend == "fake" else f"{model}{'+adapter' if adapter else ''}")
    try:
        cases = eval_cases(split)[:limit] if limit else eval_cases(split)
        if split == "test":
            if limit:
                _fail("the frozen test always runs in full")
            out = guard_test_run(home, tag)
        else:
            (home / split).mkdir(exist_ok=True)
            out = home / split / f"{tag}.json"
        if backend == "fake":
            b = be.FakeBackend()
        elif backend == "mlx":
            b = be.MlxBackend(model, adapter)
        else:
            _fail("backend must be mlx or fake")
    except JobPilotError as e:
        _fail(str(e))
    rows = be.classify(b, cases, log=lambda s: console.print(s))
    s = summarize(rows)
    meta = {"backend": backend, "model": model, "adapter": adapter, "split": split, "tag": tag}
    out.write_text(json.dumps({"meta": meta, "summary": s, "rows": rows}, indent=1))
    _print_summary(tag, s)
    console.print(f"saved {out}")


@triage_local_app.command("haiku")
def haiku_cmd(split: str = typer.Option("dev", "--split")) -> None:
    """Haiku + prompt v2's stored answers on the same cases (no API call)."""
    from jobpilot.evals.rl_triage.data import eval_cases
    from jobpilot.evals.rl_triage.report import haiku_summary

    try:
        s = haiku_summary(eval_cases(split))
    except JobPilotError as e:
        _fail(str(e))
    _print_summary("haiku-v2 (stored)", s)
    console.print(f"3-trial mean accuracy {100 * s['accuracy_3_trial_mean']:.1f}%")


@triage_local_app.command("table")
def table_cmd(
    tags: str = typer.Option(..., "--tags", help="Comma-separated test tags"),
    split: str = typer.Option("test", "--split"),
) -> None:
    """The comparison table against Haiku and the pre-registered ship rule per system."""
    from jobpilot.evals.rl_triage.data import eval_cases
    from jobpilot.evals.rl_triage.report import haiku_summary, recall_table, ship_decision, table

    home = _home()
    haiku = haiku_summary(eval_cases(split))
    results = {"haiku-v2 (stored)": haiku}
    for t in [t.strip() for t in tags.split(",") if t.strip()]:
        p = home / split / f"{t}.json"
        if not p.exists():
            _fail(f"no {split} results for {t!r} at {p}")
        results[t] = json.loads(p.read_text())["summary"]
    console.print(escape(table(results)))
    console.print(escape(recall_table(results)))
    for name, s in list(results.items())[1:]:
        console.print(f"{escape(name)}: {ship_decision(s, haiku)}")


@triage_local_app.command("sft")
def sft_cmd(
    model: str = typer.Option("1.5b", "--model"),
    iters: int = typer.Option(150, "--iters", min=1),
) -> None:
    """Short LoRA warm start on the sft half of the train pool (blocking, minutes)."""
    from jobpilot.evals.rl_triage import data, sft
    from jobpilot.evals.rl_triage.backend import MODELS

    home = _home()
    split = data.load_split()
    info = sft.write_sft_data(home / "sft_data", data.train_cases(split),
                              data.eval_cases("dev", split))  # fmt: skip
    out = sft.train_sft(MODELS.get(model, model), home / "sft_data", home / f"sft-{model}", iters)
    out["data"] = info
    (home / f"sft-{model}" / "sft_train.json").write_text(json.dumps(out, indent=1))
    console.print(json.dumps(out))


@triage_local_app.command("grpo")
def grpo_cmd(
    model: str = typer.Option("1.5b", "--model"),
    steps: int = typer.Option(60, "--steps", min=1),
    k: int = typer.Option(4, "--k", min=2),
    prompts_per_step: int = typer.Option(4, "--prompts-per-step", min=1),
    lr: float = typer.Option(1e-5, "--lr"),
    beta: float = typer.Option(0.04, "--beta"),
    eval_every: int = typer.Option(15, "--eval-every", min=1),
) -> None:
    """GRPO on the rl half of the train pool, starting from (and KL-anchored to) the SFT
    adapter; best-on-dev and final adapters kept under grpo-<model>/."""
    from jobpilot.evals.rl_triage import data
    from jobpilot.evals.rl_triage.grpo import GRPOConfig, train
    from jobpilot.evals.rl_triage.sft import pool_half

    home = _home()
    split = data.load_split()
    prompts = [c for c in data.train_cases(split) if pool_half(c["id"]) == "rl"]
    cfg = GRPOConfig(model=model, sft_adapter=str(home / f"sft-{model}"),
                     out_dir=str(home / f"grpo-{model}"), steps=steps, k=k,
                     prompts_per_step=prompts_per_step, lr=lr, beta=beta,
                     eval_every=eval_every)  # fmt: skip
    out = train(cfg, prompts, data.eval_cases("dev", split), log=lambda s: console.print(s))
    console.print(json.dumps(out["best"]))
