"""Variants: what an experiment changes.

A :class:`Variant` is a named set of overrides on top of the user's config: models,
effort, prompt versions and feature flags (any numeric/str config field, such as
``auto_apply_confidence``). Variants live in ``variants.yaml`` next to this file, so an
experiment is "add five lines of YAML, run, compare", never an edit to agent code.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from jobpilot.agent.prompts import (
    AGENT_SYSTEM_V1,
    AGENT_SYSTEM_V2,
    AGENT_SYSTEM_V3,
    TRIAGE_SYSTEM_V1,
)
from jobpilot.config import EFFORTS, Config
from jobpilot.errors import ConfigError
from jobpilot.evals.prompt_candidates import TRIAGE_SYSTEM_V2

VARIANTS_FILE = Path(__file__).with_name("variants.yaml")

# Prompt registry: version string -> system prompt text.
TRIAGE_PROMPTS: dict[str, str] = {"v1": TRIAGE_SYSTEM_V1, "v2": TRIAGE_SYSTEM_V2}
# Agent v2 = profile + ask_user (its tools and task wording follow the system prompt).
AGENT_PROMPTS: dict[str, str] = {"v1": AGENT_SYSTEM_V1, "v2": AGENT_SYSTEM_V2,
                                  "v3": AGENT_SYSTEM_V3}

# Feature flags a variant may set: config fields that change behavior, not identity.
FLAG_FIELDS = frozenset(
    {
        "auto_apply_confidence",
        "action_max_age_days",
        "follow_up_after_days",
    }
)
_FIELDS = (
    "triage_model",
    "triage_effort",
    "agent_model",
    "agent_effort",
    "assistant_model",
    "assistant_effort",
    "triage_prompt_version",
    "agent_prompt_version",
)
# Config fields a variant overrides (None = keep the config's value). The assistant's are
# added to Config by the Phase 7 assistant core.
_MODEL_FIELDS = (
    "triage_model",
    "triage_effort",
    "agent_model",
    "agent_effort",
    "assistant_model",
    "assistant_effort",
)


@dataclass(frozen=True)
class Variant:
    name: str
    description: str = ""
    triage_model: str | None = None  # None = keep the config's value
    triage_effort: str | None = None
    agent_model: str | None = None
    agent_effort: str | None = None
    assistant_model: str | None = None  # Phase 7 assistant (config: assistant_model)
    assistant_effort: str | None = None
    triage_prompt_version: str = "v1"
    agent_prompt_version: str = "v3"  # production (v2: variant agent-v2, v1: agent-v1)
    flags: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        for key in ("triage_effort", "agent_effort", "assistant_effort"):
            if getattr(self, key) not in (None, *EFFORTS):
                raise ConfigError(f"variant {self.name}: {key} must be one of {EFFORTS}")
        if self.triage_prompt_version not in TRIAGE_PROMPTS:
            raise ConfigError(
                f"variant {self.name}: unknown triage prompt "
                f"{self.triage_prompt_version!r}; have {sorted(TRIAGE_PROMPTS)}"
            )
        if self.agent_prompt_version not in AGENT_PROMPTS:
            raise ConfigError(
                f"variant {self.name}: unknown agent prompt "
                f"{self.agent_prompt_version!r}; have {sorted(AGENT_PROMPTS)}"
            )
        if unknown := set(self.flags) - FLAG_FIELDS:
            raise ConfigError(
                f"variant {self.name}: unknown flags {sorted(unknown)}; "
                f"allowed: {sorted(FLAG_FIELDS)}"
            )

    @property
    def triage_system(self) -> str:
        return TRIAGE_PROMPTS[self.triage_prompt_version]

    @property
    def agent_system(self) -> str:
        return AGENT_PROMPTS[self.agent_prompt_version]

    def apply(self, cfg: Config) -> Config:
        """The config this variant runs with (models, effort, flags overridden)."""
        overrides = {k: getattr(self, k) for k in _MODEL_FIELDS if getattr(self, k) is not None}
        have = {f.name for f in dataclasses.fields(cfg)}
        if missing := sorted(set(overrides) - have):
            raise ConfigError(
                f"variant {self.name}: the config has no {', '.join(missing)} "
                "(the assistant core adds it); cannot run this variant yet"
            )
        return dataclasses.replace(cfg, **overrides, **self.flags)

    def describe(self, cfg: Config) -> dict:
        """Everything that defines this run's behavior, stored with each eval run."""
        c = self.apply(cfg)
        return {
            "variant": self.name,
            "triage_model": c.triage_model,
            "triage_effort": c.triage_effort,
            "agent_model": c.agent_model,
            "agent_effort": c.agent_effort,
            **{k: getattr(c, k) for k in ("assistant_model", "assistant_effort") if hasattr(c, k)},
            "triage_prompt_version": self.triage_prompt_version,
            "agent_prompt_version": self.agent_prompt_version,
            "flags": {k: getattr(c, k) for k in sorted(FLAG_FIELDS)},
        }


def load_variants(path: Path = VARIANTS_FILE) -> dict[str, Variant]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: dict[str, Variant] = {}
    for name, spec in raw.items():
        spec = dict(spec or {})
        unknown = set(spec) - {"description", "flags", *_FIELDS}
        if unknown:
            raise ConfigError(f"variant {name}: unknown keys {sorted(unknown)}")
        out[name] = Variant(name=name, **spec)
    return out


def get_variant(name: str, path: Path = VARIANTS_FILE) -> Variant:
    variants = load_variants(path)
    if name not in variants:
        raise ConfigError(f"no variant {name!r}; have {', '.join(sorted(variants))}")
    return variants[name]
