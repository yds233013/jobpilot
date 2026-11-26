"""QA red team, part 5: budgets. Users run up to their daily cap and to the global cap
through the real worker, Assistant and BudgetGate. Over the cap: no LLM request leaves,
the over-cap text appears, and buttons and typed ``send N`` still work. The next UTC day
resets it. The founder is alerted once when the global breaker trips."""

from __future__ import annotations

import pytest
from test_qa_soak import _actions, _buttons, _sent, _wire

from jobpilot.hosted.budget import OVER_CAP_TEXT

OVER = OVER_CAP_TEXT.split(",")[0]  # the text is rendered as HTML (`send N` -> <code>)


@pytest.fixture
def world(tmp_path, monkeypatch):
    from test_worker import World

    from jobpilot.hosted.crypto import KeyRing
    from jobpilot.hosted.worker import install

    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s" * 32)
    monkeypatch.setenv("ADMIN_EMAILS", "user0@x.com")
    monkeypatch.setenv("DJANGO_SECRET_KEY", "qa-" + "k" * 40)
    monkeypatch.setenv("JOBPILOT_WEB_TESTING", "1")
    w = World(tmp_path, n=4)
    remove = install(w.control, keys=KeyRing.parse("k1:" + "A" * 43 + "="), clock=w.clock,
                     on_trip=w.worker.on_global_trip)  # fmt: skip
    w.wired = _wire(w, monkeypatch)
    yield w
    remove()
    w.close()


def _day(w):
    from jobpilot.hosted.control import utc_day

    return utc_day(w.clock())


def _propose(w, uid):
    w.text(uid, "any interview emails? draft a yes to the latest one")
    w.drain()
    assert [a[1] for a in _actions(w, uid)] == ["pending"], _actions(w, uid)


def _cap_at_spend(w, uid):
    """Spend the rest of today's $5 (as if the user had been busy all day)."""
    spent = w.control.spend_today(uid, _day(w))
    cap = w.control.get_user(uid).daily_usd_cap
    assert 0 < spent < cap == 5
    w.control.record_spend(uid, _day(w), cap - spent)


def test_user_cap_over_cap_text_and_buttons_and_send_n_still_work(world):
    w = world
    _, boxes, requests = w.wired
    a, b = w.users[1], w.users[2]
    for uid in (a, b):
        w.worker.pipeline_unit(uid)
        _propose(w, uid)
        _cap_at_spend(w, uid)
    before = len(requests)
    w.text(a, "what else is new today?")
    w.drain()
    assert len(requests) == before  # no LLM request left over the cap
    assert OVER in w.sent_texts(w.chats[a])[-1]
    # the button still works (deterministic path, no LLM)
    (button,) = set(_buttons(w, a))
    w.press(a, button)
    w.drain()
    assert [x[1] for x in _actions(w, a)] == ["executed"] and len(_sent(boxes[a])) == 1
    # typed `send 1` still works for the other capped user
    w.text(b, "send 1")
    w.drain()
    assert [x[1] for x in _actions(w, b)] == ["executed"] and len(_sent(boxes[b])) == 1
    assert len(requests) == before
    # a capped user's pipeline run makes no LLM call either
    mine = sum(1 for u, _ in requests if u in (a, b))
    w.clock.advance(minutes=16)
    w.worker.schedule_once()
    w.worker.units.wait_idle(20)
    assert sum(1 for u, _ in requests if u in (a, b)) == mine
    # other users are unaffected
    c = w.users[3]
    w.text(c, "order-probe-0")
    w.drain()
    assert w.sent_texts(w.chats[c])[-1].startswith("ack 0")
    # the next UTC day resets the cap
    w.clock.advance(days=1)
    w.text(a, "order-probe-1")
    w.drain()
    assert w.sent_texts(w.chats[a])[-1].startswith("ack 1")


def test_global_cap_stops_everyone_buttons_work_and_founder_alerted_once(world):
    w = world
    _, boxes, requests = w.wired
    founder, a, b = w.users[0], w.users[1], w.users[2]
    for uid in (a, b):
        w.worker.pipeline_unit(uid)
        _propose(w, uid)
    w.control.record_spend(w.users[3], _day(w), 80.0)  # someone spent the global $75
    before = len(requests)
    w.text(b, "send 1")  # typed approval right away: no LLM
    w.drain()
    for uid in (a, b):
        w.text(uid, "anything new?")
    w.drain()
    assert len(requests) == before
    for uid in (a, b):
        assert OVER in w.sent_texts(w.chats[uid])[-1], w.sent_texts(w.chats[uid])
    alerts = [t for t in w.sent_texts(w.chats[founder]) if "global daily AI budget" in t]
    assert len(alerts) == 1
    for uid in (a, b):
        w.text(uid, "more?")
    w.drain()
    alerts = [t for t in w.sent_texts(w.chats[founder]) if "global daily AI budget" in t]
    assert len(alerts) == 1  # once per UTC day
    (button,) = set(_buttons(w, a))  # the button, after several over-cap turns
    w.press(a, button)
    w.drain()
    assert len(requests) == before
    for uid in (a, b):
        acts = [x[1] for x in _actions(w, uid)]
        assert acts == ["executed"], (uid, w.sent_texts(w.chats[uid])[-3:])
        assert len(_sent(boxes[uid])) == 1


def test_spend_is_visible_on_ops(world):
    from test_qa_soak import _ops_html

    w = world
    a = w.users[1]
    w.worker.pipeline_unit(a)
    _propose(w, a)
    spent = w.control.spend_today(a, _day(w))
    page = _ops_html(w)
    assert f"{spent:.2f}" in page or f"{spent:.4f}" in page or f"{spent:.3f}" in page, spent
