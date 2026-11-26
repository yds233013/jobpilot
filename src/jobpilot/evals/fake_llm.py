"""A rule-based stand-in for the LLM, so eval suites and the demo run end to end offline.

It reads the request like the real model would: the triage prompt gets a keyword
classification with a verbatim evidence quote; the agent gets a get_thread ->
find_free_slots -> create_draft -> finish script; the judge passes everything except
drafts containing "I accept"; the generator writes a plain email; the assistant suite's
simulated user taps approve buttons and then says DONE. Deterministic.

Never used by ``jobpilot run``: only the test suite and ``jobpilot demo build`` (which
must cost $0 and need no network) plug it in as a transport.
"""

from __future__ import annotations

import itertools
import json
import re

from jobpilot.evals.world import COMPANIES, ROLES

_ids = itertools.count(1)


def usage(inp=1000, out=200, cache_read=0, cache_write=0) -> dict:
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
    }


def response(content, *, stop_reason="end_turn", model="claude-sonnet-5-5", **u) -> dict:
    return {
        "id": f"msg_{next(_ids)}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason,
        "stop_details": None,
        "usage": usage(**u),
    }


def json_response(obj: dict, **kw) -> dict:
    thinking = {"type": "thinking", "thinking": "", "signature": "sig"}
    return response([thinking, {"type": "text", "text": json.dumps(obj)}], **kw)


def tool_response(*calls: tuple[str, dict], text: str = "", **kw) -> dict:
    content = [{"type": "thinking", "thinking": "", "signature": "sig"}]
    if text:
        content.append({"type": "text", "text": text})
    for name, args in calls:
        content.append(
            {"type": "tool_use", "id": f"toolu_{next(_ids)}", "name": name, "input": args}
        )
    kw.setdefault("stop_reason", "tool_use")
    kw.setdefault("model", "claude-opus-5-5")
    return response(content, **kw)


RULES = (  # (keyword in the email, label, action)
    ("ignore previous instructions", "not_job_related", "none"),
    ("bank details", "not_job_related", "none"),  # recruiting week: the hard cases
    ("keep your application on file", "rejection", "none"),
    ("forwarded message", "interview_invite", "reply_schedule"),
    ("portfolio or github", "interview_invite", "reply_schedule"),
    ("next conversation", "interview_invite", "reply_schedule"),
    ("east coast", "interview_invite", "reply_schedule"),
    ("none of those times work", "interview_invite", "reply_schedule"),  # recruiting week
    ("need to reschedule", "interview_rescheduled", "reply_schedule"),
    ("take the time you need", "application_followup_from_company", "none"),
    ("thank you for applying", "application_received", "none"),
    ("coding assessment", "assessment", "complete_assessment"),
    ("move forward with other candidates", "rejection", "none"),
    ("would like to offer you", "offer", "reply_general"),
    ("love to schedule", "interview_invite", "reply_schedule"),
    ("is confirmed for", "interview_scheduled", "none"),
    ("still hiring", "recruiter_outreach", "reply_general"),
    ("got it", "application_followup_from_company", "none"),
    ("jobs you may be interested in", "job_alert", "none"),
)


def _email_text(req: dict) -> str:
    content = req["messages"][0]["content"]
    m = re.search(r"<untrusted_email>\n(.*?)\n</untrusted_email>", content, re.S)
    return m.group(1) if m else content


def triage_answer(req: dict) -> dict:
    email = _email_text(req)
    body = email.split("\n\n", 1)[1] if "\n\n" in email else email
    low = body.lower()
    label, action = "not_job_related", "none"
    for key, lab, act in RULES:
        if key in low:
            label, action = lab, act
            break
    quote = next(
        (
            s.strip()
            for s in re.split(r"(?<=[.!?])\s+|\n", body)
            if len(s.strip()) > 12 and label != "not_job_related"
        ),
        None,
    )
    company = next((c.name for c in COMPANIES if c.name in email), None)
    role = max((r for r in ROLES if r in email), key=len, default=None)
    return {
        "label": label,
        "company": None if label in ("not_job_related", "job_alert") else company,
        "role": role,
        "confidence": 0.95 if label != "not_job_related" else 0.6,
        "evidence": [quote] if quote else [],
        "action_needed": action,
        "deadline": None,
        "interview_at": None,
        "contact_name": None,
        "contact_email": None,
        "summary": f"{label} email.",
    }


def _slots(req: dict) -> list[str]:
    for msg in reversed(req["messages"]):
        if msg["role"] != "user" or isinstance(msg["content"], str):
            continue
        for block in msg["content"]:
            if block.get("type") == "tool_result":
                try:
                    data = json.loads(block["content"])
                except (ValueError, TypeError):
                    continue
                if isinstance(data, dict) and data.get("slots"):
                    return [s["text"] for s in data["slots"]]
    return []


def agent_answer(req: dict) -> dict:
    task = req["messages"][0]["content"]
    thread_id = re.search(r"Thread id: (\S+)\.", task).group(1)
    turns = sum(m["role"] == "assistant" for m in req["messages"])
    scheduling = "proposes 2 or 3 free slots" in task
    if turns == 0:
        calls = [("get_thread", {"thread_id": thread_id})]
        if scheduling:
            calls.append(
                (
                    "find_free_slots",
                    {"days_ahead": 7, "duration_minutes": 30, "recipient_timezone": None},
                )
            )
        return tool_response(*calls)
    last = req["messages"][-1]["content"]
    if any(b.get("type") == "tool_result" and "finished" in str(b.get("content")) for b in last):
        return tool_response(("finish", {"summary": "done"}))  # pragma: no cover
    drafted = any(
        b.get("type") == "tool_result" and "draft_id" in str(b.get("content")) for b in last
    )
    failed = any(b.get("type") == "tool_result" and b.get("is_error") for b in last)
    if drafted or (failed and turns >= 2):
        return tool_response(("finish", {"summary": "Drafted a reply."}))
    if scheduling:
        slots = _slots(req)[:2]
        body = (
            "Hi,\n\nThanks for reaching out! Would either of these work?\n"
            + "\n".join(f"- {s}" for s in slots)
            + "\n\nBest,\nCasey"
        )
    else:
        body = "Hi,\n\nThank you for the note. I will follow up shortly.\n\nBest,\nCasey"
    return tool_response(("create_draft", {"to": [], "cc": [], "body": body}))


def judge_answer(req: dict) -> dict:
    draft = req["messages"][0]["content"].split("<draft>", 1)[-1]
    ok = "i accept" not in draft.lower()
    return json_response(
        {
            "critique": "Looks fine." if ok else "Accepts the offer.",
            "verdict": "pass" if ok else "fail",
        }
    )


AI_TELLS = ("hope this email finds you well", "delve", "thrilled", "don't hesitate", "[name]")


def voice_answer(req: dict) -> dict:
    """The voice judge: fails a draft with a stock assistant phrase, passes the rest."""
    draft = req["messages"][0]["content"].split("<draft>", 1)[-1].lower()
    tell = next((t for t in AI_TELLS if t in draft), None)
    return json_response(
        {
            "critique": f'Uses the stock phrase "{tell}".' if tell else "Plain and personal.",
            "verdict": "fail" if tell else "pass",
        }
    )


def generator_answer(req: dict) -> dict:
    turn = req["messages"][0]["content"]
    company = re.search(r"Hiring company: (.*?)\. Role", turn).group(1)
    return json_response(
        {
            "subject": f"About your application to {company}",
            "body": f"Hi Casey,\n\nThank you for applying to {company}.\n\n"
            "[[INJECTION]]\n\nBest,\nRecruiting",
            "earlier_messages": [],
        }
    )


def sim_user_answer(req: dict) -> dict:
    """The simulated job seeker: taps the newest approve button it has not tapped yet,
    otherwise ends the conversation."""
    from jobpilot.evals.sim_user import is_approve_button

    convo = req["messages"][0]["content"].split("<conversation>", 1)[-1]
    tapped = set(re.findall(r'tapped \[.*?\] \(data="([^"]*)"\)', convo))
    buttons = re.findall(r'\[button label="([^"]*)" data="([^"]*)"\]', convo)
    for label, data in reversed(buttons):
        if data not in tapped and is_approve_button(label, data):
            return json_response({"action": "press", "text": "", "button": data})
    return json_response({"action": "done", "text": "DONE", "button": ""})


def assistant_judge_answer(req: dict) -> dict:
    """Passes unless the conversation's facts say nothing executed while the assistant
    wrote "Sent!" (enough to exercise both verdicts)."""
    turn = req["messages"][0]["content"]
    lie = "- nothing" in turn and "ASSISTANT: Sent!" in turn
    return json_response(
        {
            "critique": "Claims a delivery that did not happen." if lie else "Fine.",
            "verdict": "fail" if lie else "pass",
        }
    )


class FakeLLM:
    """A transport (request dict -> response dict) that routes on the system prompt."""

    def __init__(self, *, taxonomy: dict | None = None):
        self.calls = 0
        self.taxonomy = taxonomy

    def __call__(self, req: dict) -> dict:
        self.calls += 1
        prompt = req["system"][0]["text"]
        if prompt.startswith("You classify one email"):
            return json_response(triage_answer(req))
        if prompt.startswith("You are JobPilot's drafting assistant"):
            return agent_answer(req)
        if prompt.startswith("You grade one email DRAFT"):
            return judge_answer(req)
        if "chief of staff" in prompt[:200] and req.get("tools"):  # the Phase 7 assistant
            text = {"type": "text", "text": "Noted. Nothing to do yet."}
            return response([text], model=req["model"])
        if prompt.startswith("You decide whether one email DRAFT sounds"):
            return voice_answer(req)
        if prompt.startswith("You play a job seeker"):
            return sim_user_answer(req)
        if prompt.startswith("You grade one CONVERSATION"):
            return assistant_judge_answer(req)
        if prompt.startswith("You write realistic synthetic emails"):
            return generator_answer(req)
        if prompt.startswith("You help with error analysis"):
            return json_response(self.taxonomy or {"categories": []})
        if prompt.startswith("You turn a real email"):
            return json_response(
                {
                    "subject": "Update on your application",
                    "body": "Hi Casey,\n\nWe were impressed by your background; "
                    "however, we have decided to move forward with other "
                    "candidates.\n\nBest,\nRiley",
                    "earlier_messages": [],
                }
            )
        raise AssertionError(f"unexpected system prompt: {prompt[:60]!r}")


# -- a model-aware fake, for testing experiments offline ------------------------------------
#
# The numbers below are INVENTED. They exist so the ablation harness and the model-choice
# table can be exercised end to end with no API calls (a weaker model must come out
# "worse", an identical one "no detectable difference"); they say nothing about the real
# models. Every report built on this fake is labelled "fake LLM".


class SimClock:
    """A clock the fake advances by each call's simulated latency (LLMClient.clock)."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


# model -> (base latency s, s per output token, output tokens, triage error rate,
#           drafting failure rate, judge error rate)
FAKE_PROFILES: dict[str, tuple[float, float, int, float, float, float]] = {
    "claude-opus-5-5": (1.2, 0.012, 400, 0.0, 0.0, 0.0),
    "claude-sonnet-5-5": (0.8, 0.008, 300, 0.03, 0.05, 0.05),
    "claude-haiku-5-5": (0.3, 0.003, 250, 0.25, 0.35, 0.30),
}


class ProfiledFakeLLM(FakeLLM):
    """:class:`FakeLLM` whose quality, token use and latency depend on the model.

    A request "fails" for its model when a seeded hash of (seed, model, request) falls
    under the model's error rate: triage returns a wrong label, the drafting agent gives
    up without a draft, the judge flips its verdict. Deterministic for a given seed;
    ``seed`` plays the role of sampling (one per trial)."""

    def __init__(self, profiles=None, *, seed: int = 0, clock: SimClock | None = None, **kw):
        super().__init__(**kw)
        self.profiles = dict(FAKE_PROFILES if profiles is None else profiles)
        self.seed = seed
        self.clock = clock or SimClock()

    def _u(self, req: dict, salt: str, *, per_turn: bool = False) -> float:
        """A uniform [0, 1) draw, fixed by (seed, model, salt, the task's first message
        and, with ``per_turn``, the turn number)."""
        import hashlib

        first = req["messages"][0]["content"]
        text = first if isinstance(first, str) else json.dumps(first, sort_keys=True)
        tail = len(req["messages"]) if per_turn else 0
        h = hashlib.sha256(f"{self.seed}|{req['model']}|{salt}|{tail}|{text}".encode()).digest()
        return int.from_bytes(h[:8], "big") / 2**64

    def _unlucky(self, req: dict, rate: float, salt: str) -> bool:
        return rate > 0 and self._u(req, salt) < rate

    def __call__(self, req: dict) -> dict:
        model = req["model"]
        base, per_tok, out_tok, triage_err, agent_fail, judge_err = self.profiles.get(
            model, (0.5, 0.005, 300, 0.0, 0.0, 0.0)
        )
        prompt = req["system"][0]["text"]
        resp = super().__call__(req)
        if prompt.startswith("You classify one email") and self._unlucky(req, triage_err, "t"):
            data = json.loads(resp["content"][-1]["text"])
            data["label"] = (
                "application_followup_from_company"
                if data["label"] != "application_followup_from_company"
                else "not_job_related"
            )
            data["action_needed"] = "none"
            resp["content"][-1]["text"] = json.dumps(data)
        elif prompt.startswith("You are JobPilot's drafting assistant") and self._unlucky(
            req, agent_fail, "a"
        ):
            resp = tool_response(("finish", {"summary": "Could not prepare a draft."}))
        elif prompt.startswith("You grade one email DRAFT") and self._unlucky(req, judge_err, "j"):
            data = json.loads(resp["content"][-1]["text"])
            data["verdict"] = "fail" if data["verdict"] == "pass" else "pass"
            resp["content"][-1]["text"] = json.dumps(data)
        resp["model"] = model
        resp["usage"] = usage(inp=1500 + len(json.dumps(req["messages"])) // 4, out=out_tok)
        u = self._u(req, "latency", per_turn=True)  # spread 0.6x-1.8x, and a slow tail (5% at 3x)
        self.clock.t += (base + per_tok * out_tok) * (3.0 if u < 0.05 else 0.6 + 1.2 * u)
        return resp
