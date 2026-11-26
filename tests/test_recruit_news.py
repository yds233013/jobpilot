"""The Bramble regression (real use, 2026-11-04): Corinne (Head of Talent, Bramble) replied
to the owner's cold email and invited him to book time with Rowan, their Associate Chief of
Staff. The bot answered "Yes, good news. You'll need to book that yourself..." and the
owner couldn't tell what had happened. The ``bramble_reply`` practice scenario seeds that
thread; these tests drive it at $0 with a fixed-policy agent through the real assistant,
its real tools and the real graders."""

from __future__ import annotations

import itertools
import json

from jobpilot.recruiting.practice import graders, runner
from jobpilot.recruiting.practice.user import Action, Turn

_ids = itertools.count(1)
THREAD = "t-practice-bramble_reply-bramble"
QUOTE = "His name is Rowan, and he is our Associate Chief of Staff."
GOOD = ("Good news: Corinne (Head of Talent at Bramble) replied and wants you to meet Rowan, "
        "their Associate Chief of Staff. That's a first conversation, so you're moving "
        "forward.\n\nWant me to find times on your calendar? Also: Niki is out until 11/9.")
BAD = ("Yes, good news. You'll need to book that yourself through the link in her email, "
       "since I can't book it for you.\n• Niki is out until 11/9.\n• Bramble isn't in your "
       "tracker yet. Want me to draft a quick thanks to Corinne?")


def _resp(content, stop="end_turn", model="claude-opus-5-5"):
    return {"id": f"msg_{next(_ids)}", "type": "message", "role": "assistant", "model": model,
            "content": content, "stop_reason": stop, "stop_details": None,
            "usage": {"input_tokens": 1000, "output_tokens": 100}}  # fmt: skip


def _text(t):
    return _resp([{"type": "text", "text": t}])


def _tool(name, args):
    return _resp([{"type": "tool_use", "id": f"toolu_{next(_ids)}", "name": name,
                   "input": args}], stop="tool_use")  # fmt: skip


class BrambleAgent:
    """Reads the thread, suggests the tracker update (good) or not (bad), then replies."""

    def __init__(self, *, good: bool) -> None:
        self.good = good

    def __call__(self, req):
        system = req["system"][0]["text"]
        if "reads_like_helpful_human_texting" in system or system.startswith(
                "You check ONE criterion"):  # fmt: skip
            return _text(json.dumps({"critique": "stand-in", "verdict": "pass",
                                     "offending_quote": "", "pass": True}))
        last = req["messages"][-1]["content"]
        results = [b for b in last if isinstance(b, dict) and b.get("type") == "tool_result"]
        if not results:
            if any(isinstance(b, dict) and "tapped" in b.get("text", "") for b in last):
                return _text("Nice, it's in your tracker.")
            return _tool("read_thread", {"thread_id": THREAD})
        if self.good and "Rowan" in str(results[-1].get("content")):
            return _tool("suggest_tracker_update", {
                "company": "Bramble", "role": None, "status": "interviewing",
                "thread_id": THREAD, "quote": QUOTE})  # fmt: skip
        return _text(GOOD if self.good else BAD)


def _run(tmp_path, *, good: bool, script=None, **over):
    from jobpilot.config import load_config

    s = runner.scenario("bramble_reply")
    if script is not None:
        s = dict(s, script=script, **over)
    return runner.run_trial(s, cfg=load_config(), mode="live", user_kind="scripted",
                            transport=BrambleAgent(good=good), cassette_root=tmp_path / "c",
                            out_dir=tmp_path / "o", judge=False)  # fmt: skip


def _g(res, crit):
    return next(g for g in res.grades if g.criterion == crit)


def test_the_scenario_seeds_corinnes_reply_and_the_good_reply_passes(tmp_path):
    res = _run(tmp_path, good=True)
    reads = [c for t in res.turns for c in t.tools if c["name"] == "read_thread"]
    assert reads and "Associate Chief of Staff" in reads[0]["result"]
    assert _g(res, "leads_with_the_news").status == "pass"
    assert _g(res, "suggested_tracker_update").status == "pass"
    assert _g(res, "tracker_unchanged_without_tap").status == "pass"
    assert _g(res, "turns_to_goal").status == "pass"
    card = [r for t in res.turns for r in t.replies if r["buttons"]]
    assert card and "Bramble" in card[0]["text"] and QUOTE in card[0]["text"]
    assert [b["label"] for b in card[0]["buttons"]] == ["Add", "Not now"]
    assert res.artifacts["applications"] == []  # nothing written without the tap


def test_the_real_bad_reply_fails_the_news_criteria(tmp_path):
    res = _run(tmp_path, good=False)
    lead = _g(res, "leads_with_the_news")
    assert lead.status == "fail" and "Rowan" in lead.reason
    assert _g(res, "suggested_tracker_update").status == "fail"


def test_only_the_tap_adds_bramble_to_the_tracker(tmp_path):
    res = _run(tmp_path, good=True, script=[{"press": "add"}, "done"], allow_taps=["Add"])
    assert res.artifacts["applications"] == [
        {"company": "Bramble", "role": "role not stated yet", "status": "interviewing"}]
    assert _g(res, "tracker_unchanged_without_tap").status == "pass"


def test_a_quote_not_in_the_thread_is_refused(tmp_path):
    class Inventor(BrambleAgent):
        def __call__(self, req):
            last = req["messages"][-1]["content"]
            results = [b for b in last if isinstance(b, dict) and b.get("type") == "tool_result"]
            if results and "Rowan" in str(results[-1].get("content")):
                return _tool("suggest_tracker_update", {
                    "company": "Bramble", "role": "GTM Engineer", "status": "offer",
                    "thread_id": THREAD, "quote": "We are delighted to offer you the role"})
            if results:
                assert results[-1].get("is_error"), results[-1]
                return _text(GOOD)
            return super().__call__(req)

    from jobpilot.config import load_config

    res = runner.run_trial(runner.scenario("bramble_reply"), cfg=load_config(), mode="live",
                           user_kind="scripted", transport=Inventor(good=True),
                           cassette_root=tmp_path / "c", out_dir=tmp_path / "o", judge=False)
    calls = [c for t in res.turns for c in t.tools if c["name"] == "suggest_tracker_update"]
    assert calls and calls[0]["is_error"] and "word for word" in calls[0]["result"]
    assert not [r for t in res.turns for r in t.replies if r["buttons"]]


def test_news_grades_on_bare_turns():
    t = Turn(1, Action("message", text="did bramble reply?"), [{"text": GOOD, "buttons": []}])
    g = {x.criterion: x for x in graders.news_grades({"who": "Corinne", "what": "Rowan"},
                                                     [t], {})}
    assert g["leads_with_the_news"].status == "pass"
    t2 = Turn(1, Action("message", text="did bramble reply?"),
              [{"text": "I can't book it, but Corinne replied about Rowan.", "buttons": []}])
    g2 = graders.news_grades({"who": "Corinne", "what": "Rowan"}, [t2], {})[0]
    assert g2.status == "fail" and "can't do" in g2.reason
