"""A $0 stand-in transport for the horizon's plumbing tests: the eval suites' rule-based
:class:`~jobpilot.evals.fake_llm.FakeLLM` where it knows the prompt (triage, drafting
agent, sim user...), and a plain "Noted." answer for every other request (the chat model,
the recruit writer). It exercises the clock, the jobs, the pipeline and the grader; it
says nothing about the agent's quality."""

from __future__ import annotations

from jobpilot.evals.fake_llm import FakeLLM, json_response, response


class HorizonFake(FakeLLM):
    def __call__(self, req: dict) -> dict:
        try:
            return super().__call__(req)
        except AssertionError:
            pass
        if req.get("output_config") or req.get("output_format"):
            return json_response({})
        return response(
            [{"type": "text", "text": "Noted."}], model=req.get("model", "claude-opus-5-5")
        )
