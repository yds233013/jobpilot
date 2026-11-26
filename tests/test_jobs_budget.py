"""Over the hosted daily budget: the chat says so in the budget gate's words, while
buttons and typed ``send N`` (deterministic, no model call) keep working."""

from __future__ import annotations

import sys
import types

import pytest
from assistant_helpers import CHAT, World, propose_reply, text_response

from jobpilot.errors import LLMUnavailableError


@pytest.fixture
def budget(monkeypatch):
    """The interface of jobpilot.hosted.budget (sprint-A), when that module isn't here."""
    try:
        from jobpilot.hosted import budget as real

        return real
    except ImportError:
        pass
    mod = types.ModuleType("jobpilot.hosted.budget")
    mod.OVER_CAP_TEXT = ("You've reached today's AI budget, so I can't think about new "
                         "messages until it resets at midnight UTC. Buttons and `send N` "
                         "still work.")  # fmt: skip

    class BudgetExceededError(LLMUnavailableError):
        def __init__(self, message, *, scope):
            super().__init__(message)
            self.scope = scope

    mod.BudgetExceededError = BudgetExceededError
    monkeypatch.setitem(sys.modules, "jobpilot.hosted.budget", mod)
    return mod


def _world(tmp_path):
    w = World(tmp_path)
    w.script(propose_reply(), text_response("Ready for your OK."))
    w.say("tell priya I'm in")
    w.script(propose_reply(body="Hi Priya,\n\nI'm in, thanks!\n\nCasey"), text_response("Ready."))
    w.say("shorter please")  # #2 replaces #1 and is the preview shown last
    return w


def _over(w, budget, n=3):
    w.script(*[budget.BudgetExceededError("over the daily cap", scope="user")] * n)


def test_over_budget_chat_says_so(tmp_path, budget):
    w = _world(tmp_path)
    _over(w, budget)
    out = w.say("what's on my calendar?")
    assert budget.OVER_CAP_TEXT in w.text(out) and "model is unavailable" not in w.text(out)
    w.asst.close()


def test_over_budget_button_still_sends(tmp_path, budget):
    w = _world(tmp_path)
    _over(w, budget)
    calls = len(w.transport.requests)
    out = w.press(f"act:approve:2:{w.action(2).nonce}")
    assert "Sent to priya@acme.com" in w.text(out) and w.action(2).status == "executed"
    assert len(w.transport.requests) == calls  # no model call
    w.asst.close()


def test_over_budget_typed_send_still_sends(tmp_path, budget):
    w = _world(tmp_path)
    _over(w, budget)
    calls = len(w.transport.requests)
    out = w.say("send 2")
    assert "Sent to priya@acme.com" in w.text(out) and w.action(2).status == "executed"
    assert len(w.transport.requests) == calls
    w.asst.close()


def test_over_budget_cancel_still_works(tmp_path, budget):
    w = _world(tmp_path)
    _over(w, budget)
    w.asst.handle_button(CHAT, f"act:cancel:2:{w.action(2).nonce}")
    assert w.action(2).status == "cancelled"
    w.asst.close()


def test_plain_outage_keeps_its_own_words(tmp_path, budget):
    w = _world(tmp_path)
    w.script(LLMUnavailableError("bad key"))
    assert "model is unavailable" in w.text(w.say("hello?"))
    w.asst.close()
