"""The rule-based fake LLM lives in ``jobpilot.evals.fake_llm`` (the demo builder uses it
too); tests import it from here."""

from jobpilot.evals.fake_llm import (  # noqa: F401
    RULES,
    FakeLLM,
    agent_answer,
    generator_answer,
    judge_answer,
    triage_answer,
)
