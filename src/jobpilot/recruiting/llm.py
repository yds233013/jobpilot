"""LLM roles for recruiting, on the shared :class:`jobpilot.llm.LLMClient` (retries,
traces in ``llm_calls``, record/replay cassettes, the hosted budget gate)."""

from __future__ import annotations

import json
import re

from jobpilot.llm import LLMClient, RoleConfig
from jobpilot.recruiting.config import RecruitingProfile

# The basic web search variant on purpose: with web_search_20260209 (dynamic filtering)
# the model searched from inside code execution and, in the live smoke (2026-11-02),
# never saw the result titles it needed, burnt its max_uses and reported nobody. The
# basic variant hands every result block straight to the model (and to our verifier).
WEB_SEARCH_TOOL = "web_search_20250305"
WEB_SEARCH_USD = 0.01  # $10 per 1,000 searches, billed on top of tokens


def roles(cfg, rp: RecruitingProfile) -> dict[str, RoleConfig]:
    return {
        "recruit_search": RoleConfig(rp.search_model, "low", 12000),
        # web_research's search: a short answer (only result blocks and citations are
        # used), so its worst case is known before it starts (research.SEARCH_WORST_USD)
        "recruit_research": RoleConfig(rp.search_model, "low", 1500),
        "recruit_writer": RoleConfig(rp.writer_model, "medium", 12000),
        # posting labels (classify.py): a small model, structured output, verified by code
        "recruit_classify": RoleConfig("claude-haiku-5-5", "low", 4000),
    }


def make_llm(
    cfg,
    rp: RecruitingProfile,
    *,
    transport=None,
    mode: str = "live",
    cassette_dir=None,
    tracer=None,
    sleep=None,
) -> LLMClient:
    kw = {"sleep": sleep} if sleep is not None else {}
    return LLMClient(
        roles(cfg, rp),
        mode=mode,
        cassette_dir=cassette_dir,
        transport=transport,
        tracer=tracer,
        run_id="recruit",
        **kw,
    )


def search_cost(usage: dict) -> float:
    n = ((usage or {}).get("server_tool_use") or {}).get("web_search_requests") or 0
    return round(int(n) * WEB_SEARCH_USD, 4)


_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def json_from_text(text: str) -> dict | None:
    """The last fenced JSON object in ``text``, else the last top-level {...}."""
    blocks = _FENCE.findall(text or "")
    candidates = list(reversed(blocks))
    if not candidates:
        start = (text or "").find("{")
        end = (text or "").rfind("}")
        if 0 <= start < end:
            candidates = [text[start : end + 1]]
    for c in candidates:
        try:
            v = json.loads(c)
        except ValueError:
            continue
        if isinstance(v, dict):
            return v
    return None


def fence(label: str, text: str) -> str:
    """Untrusted text (postings, search snippets) for a prompt: clearly delimited, with
    any copy of the delimiter defused."""
    tag = f"untrusted_{label}"
    clean = (text or "").replace(f"<{tag}>", "").replace(f"</{tag}>", "")
    return f"<{tag}>\n{clean}\n</{tag}>"
