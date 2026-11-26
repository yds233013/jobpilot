"""The demo's LLM: recorded responses where they exist, the rule-based fake elsewhere.

* Cassettes (``--cassettes-from DIR``) are read-only: every ``<request hash>.json``
  under DIR is indexed once and served when the exact request comes up. Nothing is ever
  recorded, and the network is never touched.
* Every other request goes to :class:`DemoFakeLLM`, the eval suite's rule-based fake
  with a few extras so the demo shows the whole product: interview times, deadlines,
  a follow-up worded like one, and one ``ask_user`` question (an offer asking for a
  start date the profile does not have).

Costs are the model cost of the (fake) token usage, exactly as the eval lab reports
them; building the demo itself costs $0.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from jobpilot.evals.fake_llm import (
    FakeLLM,
    agent_answer,
    json_response,
    tool_response,
    triage_answer,
)
from jobpilot.evals.llm import EvalLLMClient, overloaded_error
from jobpilot.evals.world import COMPANIES, USER_TZ

_HASH = re.compile(r"^[0-9a-f]{64}$")
_SLOT = re.compile(
    r"confirmed for (?:\w{3}) (\w{3}) (\d{1,2}), (\d{1,2}:\d{2} [AP]M) - [^.]*?(P[DS]T|E[DS]T)"
)
_DEADLINE = re.compile(r"\bby (?:\w+day), (\w+) (\d{1,2})\b")
START_DATE_ASK = "earliest start date"
START_DATE_OPTIONS = ["Two weeks after I sign", "Monday, January 4, 2027", "I need to check first"]


SUMMARIES = {
    "application_received": "{company} confirmed your application for {role}.",
    "rejection": "{company} decided not to move forward with your {role} application.",
    "interview_invite": "{company} wants to schedule an interview for {role}.",
    "interview_scheduled": "{company} confirmed your interview time.",
    "assessment": "{company} sent a coding assessment for {role}.",
    "offer": "{company} made you an offer for {role}.",
    "recruiter_outreach": "{company}'s recruiter replied about {role}.",
    "application_followup_from_company": "{company}'s recruiter acknowledged your note.",
}


def index_cassettes(root: Path | None) -> dict[str, Path]:
    """request hash -> cassette file, for every recording under ``root`` (read-only)."""
    if root is None:
        return {}
    root = Path(root).expanduser()
    if not root.is_dir():
        return {}
    return {p.stem: p for p in sorted(root.rglob("*.json")) if _HASH.match(p.stem)}


def _year_of(req: dict) -> int:
    m = re.search(r"Today: \w+ (\d{4})-", json.dumps(req))
    return int(m.group(1)) if m else 2026


def _interview_at(body: str, year: int) -> str | None:
    m = _SLOT.search(body)
    if not m:
        return None
    month, day, clock, _ = m.groups()
    local = datetime.strptime(f"{year} {month} {day} {clock}", "%Y %b %d %I:%M %p")
    return local.replace(tzinfo=ZoneInfo(USER_TZ)).isoformat()


def _deadline(body: str, year: int) -> str | None:
    m = _DEADLINE.search(body)
    if not m:
        return None
    try:
        local = datetime.strptime(f"{year} {m.group(1)} {m.group(2)} 17:00", "%Y %B %d %H:%M")
    except ValueError:
        return None
    return local.replace(tzinfo=ZoneInfo(USER_TZ)).isoformat()


def demo_triage(req: dict) -> dict:
    out = triage_answer(req)
    content = req["messages"][0]["content"]
    year = _year_of(req)
    if out["label"] in ("interview_scheduled", "interview_rescheduled"):
        out["interview_at"] = _interview_at(content, year)
    if out["label"] == "assessment":
        out["deadline"] = _deadline(content, year)
    if (template := SUMMARIES.get(out["label"])) and out.get("company"):
        out["summary"] = template.format(company=out["company"], role=out.get("role") or "the role")
    return out


def _tool_results(req: dict) -> list[str]:
    texts = []
    for m in req["messages"]:
        if m["role"] == "user" and not isinstance(m["content"], str):
            texts += [str(b.get("content")) for b in m["content"] if b.get("type") == "tool_result"]
    return texts


def _company(task: str) -> str | None:
    m = re.search(r"Application #\d+: (.*?) / ", task)
    return m.group(1) if m else next((c.name for c in COMPANIES if c.name in task), None)


def demo_agent(req: dict) -> dict:
    task = req["messages"][0]["content"]
    turns = sum(m["role"] == "assistant" for m in req["messages"])
    if turns == 0:
        return agent_answer(req)
    results = _tool_results(req)
    last = req["messages"][-1]["content"]
    last_text = " ".join(
        str(b.get("content"))
        for b in last
        if isinstance(b, dict) and b.get("type") == "tool_result"
    )
    if "draft_id" in last_text:  # like the real agent: leave a note for the tracker
        what = "a follow-up" if "has had no reply" in task else "a reply"
        return tool_response(("add_note", {"text": f"Drafted {what}; review it in Gmail."}))
    if "noted" in last_text or "finished" in last_text:
        return tool_response(("finish", {"summary": "Drafted a reply."}))
    answered = next((t for t in results if t.startswith("The user answered:")), None)
    asks = any(START_DATE_ASK in t.lower() for t in results)
    company = _company(task) or "the company"
    if asks and answered is None and not any('"status": "asked"' in t for t in results):
        return tool_response(
            (
                "ask_user",
                {
                    "question": f"{company} asked for your earliest start date. What should "
                    "I tell them?",
                    "options": START_DATE_OPTIONS,
                    "why": "The offer email asks for a start date, and your profile has none.",
                },
            )
        )
    if answered is not None:
        answer = answered.removeprefix("The user answered:").strip().splitlines()[0]
        body = (
            f"Hi,\n\nThank you so much, I'm thrilled about the offer! On the start date: "
            f"{answer}\n\nBest,\nCasey"
        )
        return tool_response(("create_draft", {"to": [], "cc": [], "body": body}))
    if "has had no reply" in task and not any(
        b.get("is_error") for b in last if isinstance(b, dict)
    ):
        body = (
            "Hi,\n\nI wanted to follow up on my earlier note. I'm still very interested in "
            "the role and happy to share anything else that would help.\n\nBest,\nCasey"
        )
        return tool_response(("create_draft", {"to": [], "cc": [], "body": body}))
    return agent_answer(req)


class DemoFakeLLM(FakeLLM):
    """The eval fake plus the demo's extras (see the module docstring)."""

    def __call__(self, req: dict) -> dict:
        prompt = req["system"][0]["text"]
        if prompt.startswith("You classify one email"):
            self.calls += 1
            return json_response(demo_triage(req))
        if prompt.startswith("You are JobPilot's drafting assistant"):
            self.calls += 1
            return demo_agent(req)
        return super().__call__(req)


@dataclass
class DemoLLMClient(EvalLLMClient):
    """Faults like the eval client; cassette hits from the index; misses go to the fake
    transport. Never records, never calls the API."""

    cassettes: dict[str, Path] = field(default_factory=dict)
    fake_calls: int = field(default=0, init=False)

    def _raw_call(self, req: dict, digest: str) -> dict:
        self._injected_last = bool(self.fault_rate) and self._fault_rng.random() < self.fault_rate
        if self._injected_last:
            self.faults_injected += 1
            raise overloaded_error()
        path = self.cassettes.get(digest)
        if path is not None:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))["response"]
                self.cassette_hits += 1
                return raw
            except (OSError, ValueError, KeyError):
                pass  # unreadable recording: answer like a miss
        self.fake_calls += 1
        return self.transport(req)
