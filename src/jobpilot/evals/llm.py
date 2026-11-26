"""The LLM client evals use: Phase 2's client plus cassette-first caching and faults.

* ``live``   - cassette first; on a miss call the API and record. An identical rerun
  of an experiment is therefore free and gives identical results.
* ``replay`` - cassettes only; a miss is an error (offline, CI, tests).

Cassettes are per suite and per trial (``<cassettes>/<suite>/trial-<k>/``): trials
of the same case are independent samples, while a rerun of the same trial replays.
They live under ``~/.jobpilot/evals/cassettes`` because they contain the emails.

Costs are always the model cost of the calls (what a live run costs), so variants are
comparable however many calls came from cassettes; ``cassette_hits`` says how many did.
"""

from __future__ import annotations

import json
import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from jobpilot.config import Config
from jobpilot.llm import LLMClient, RoleConfig, default_roles

EVAL_MODES = ("live", "replay")
_DIR_LOCK = threading.Lock()  # cases start in parallel; create cassette dirs once
JUDGE_MODEL = "claude-sonnet-5-5"
JUDGE_EFFORT = "low"
GENERATOR_MODEL = "claude-sonnet-5-5"
SIM_USER_MODEL = "claude-sonnet-5-5"  # the assistant suite's simulated job seeker
SIM_USER_EFFORT = "low"


def eval_roles(
    cfg: Config,
    *,
    judge_model: str = JUDGE_MODEL,
    judge_effort: str = JUDGE_EFFORT,
    sim_user_model: str = SIM_USER_MODEL,
) -> dict[str, RoleConfig]:
    """Product roles from the (variant-applied) config, plus the eval-only roles. The
    judge is pinned separately from the variant: changing the system under test must
    never change the grader."""
    roles = dict(default_roles(cfg))
    if "assistant" not in roles and hasattr(cfg, "assistant_model"):  # Phase 7 assistant
        roles["assistant"] = RoleConfig(cfg.assistant_model, cfg.assistant_effort, 16000)
    roles["sim_user"] = RoleConfig(sim_user_model, SIM_USER_EFFORT, 4000)  # assistant suite
    roles["judge"] = RoleConfig(judge_model, judge_effort, 6000)
    roles["generator"] = RoleConfig(GENERATOR_MODEL, "medium", 8000)  # gen-triage, sim
    roles["analyst"] = RoleConfig(GENERATOR_MODEL, "low", 8000)  # taxonomy, anonymize
    return roles


def overloaded_error() -> Exception:
    """An Anthropic 529 'overloaded' error, exactly as the SDK raises it."""
    import anthropic
    import httpx2  # the SDK's HTTP library; only a Request/Response object is built

    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(529, request=request)
    body = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    return anthropic.APIStatusError(
        "Overloaded (injected by the eval)", response=response, body=body
    )


@dataclass
class EvalLLMClient(LLMClient):
    """``fault_rate``: probability that an API attempt fails with a 529 before it is
    made (the client's normal retries then kick in). Seeded, so runs are repeatable."""

    fault_rate: float = 0.0
    fault_seed: int = 0
    cassette_hits: int = field(default=0, init=False)
    # replay: requests with no recording. The agent turns an LLM error into a failed
    # task (not an exception), so the runner reads this to report the case as errored.
    cassette_misses: int = field(default=0, init=False)
    faults_injected: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        super().__post_init__()
        self._fault_rng = random.Random(self.fault_seed)
        self._injected_last = False
        self._real_sleep, self.sleep = self.sleep, self._backoff

    def _backoff(self, seconds: float) -> None:
        """Real errors get the client's normal backoff; injected ones need none."""
        if not self._injected_last:
            self._real_sleep(seconds)

    def _raw_call(self, req: dict, digest: str) -> dict:
        self._injected_last = bool(self.fault_rate) and self._fault_rng.random() < self.fault_rate
        if self._injected_last:
            self.faults_injected += 1
            raise overloaded_error()
        path = self.cassette_dir / f"{digest}.json"
        if path.exists():
            self.cassette_hits += 1
            if self.mode == "record":
                return json.loads(path.read_text(encoding="utf-8"))["response"]
        elif self.mode == "replay":
            self.cassette_misses += 1
        return super()._raw_call(req, digest)


def make_eval_llm(
    roles: dict[str, RoleConfig],
    *,
    mode: str,
    cassette_dir: Path,
    transport=None,
    tracer=None,
    fault_rate: float = 0.0,
    fault_seed: int = 0,
) -> EvalLLMClient:
    if mode not in EVAL_MODES:
        raise ValueError(f"mode must be one of {EVAL_MODES}")
    if mode == "live":
        with _DIR_LOCK:  # parents inherit privacy from ~/.jobpilot (700)
            Path(cassette_dir).mkdir(mode=0o700, parents=True, exist_ok=True)
    return EvalLLMClient(
        roles,
        mode="record" if mode == "live" else "replay",
        cassette_dir=cassette_dir,
        transport=transport,
        tracer=tracer,
        fault_rate=fault_rate,
        sleep=time.sleep if mode == "live" else (lambda s: None),
        fault_seed=fault_seed,
    )
