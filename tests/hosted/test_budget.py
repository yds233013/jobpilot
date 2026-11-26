"""The hosted LLM budget gate: per-user and global daily caps, the concurrency slot, spend
recorded per tenant, no record/replay, and no ungated hosted call."""

import threading
import time
from datetime import UTC, datetime

import pytest

from jobpilot.errors import LLMUnavailableError
from jobpilot.hosted import control as ctl
from jobpilot.hosted.budget import BudgetExceededError, BudgetGate, estimate_usd
from jobpilot.hosted.tenancy import TenantContext, TenantMismatch, tenant_scope
from jobpilot.llm import LLMClient, RoleConfig, install_gate

NOW = datetime(2026, 10, 30, 12, tzinfo=UTC)
ALICE, BOB = "u_" + "a" * 26, "u_" + "b" * 26
ROLES = {"assistant": RoleConfig("claude-sonnet-5-5", "low", 1000)}


def _reply(output_tokens=1000):
    # sonnet: $2/M in, $10/M out -> 1000 in + N out
    return {"id": "m", "model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "ok"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 1000, "output_tokens": output_tokens}}  # fmt: skip


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    c = ctl.ControlDB.open(tmp_path / "control.db")
    for uid, email, cap in ((ALICE, "a@x.com", 0.10), (BOB, "b@x.com", 25.0)):
        c.conn.execute("INSERT INTO users (user_id, google_email, status, created_at, "
                       "daily_usd_cap) VALUES (?, ?, 'active', ?, ?)",
                       (uid, email, ctl.ts(NOW), cap))  # fmt: skip
    trips = []
    gate = BudgetGate(c, global_cap=1.0, clock=lambda: NOW, on_trip=trips.append)
    remove = install_gate(gate)
    yield c, gate, trips
    remove()
    c.close()


def _ctx(uid):
    return TenantContext(uid, None, None, None)


def _ask(llm):
    return llm.complete("assistant", step="t", system_prompt="s",
                        messages=[{"role": "user", "content": "hi"}])  # fmt: skip


def test_spend_is_recorded_per_tenant_and_the_user_cap_refuses(setup):
    c, _, _ = setup
    calls = []
    llm = LLMClient(ROLES, transport=lambda r: calls.append(r) or _reply())
    day = ctl.utc_day(NOW)
    with tenant_scope(_ctx(ALICE)):
        assert _ask(llm).cost_usd == pytest.approx(0.012)
        assert c.spend_today(ALICE, day) == pytest.approx(0.012)
        with pytest.raises(BudgetExceededError) as e:
            for _ in range(20):
                _ask(llm)
        assert e.value.scope == "user" and isinstance(e.value, LLMUnavailableError)
    # 8 x $0.012 = $0.096 spent: the 9th call's upper bound (>= $0.01 of output) would
    # pass the $0.10 cap, so it never reached the API
    assert len(calls) == 8
    assert c.spend_today(ALICE, day) == pytest.approx(0.096)
    assert c.spend_today(BOB, day) == 0.0
    with tenant_scope(_ctx(BOB)):
        _ask(llm)  # Bob's cap is his own
    assert c.spend_today(BOB, day) == pytest.approx(0.012)


def test_global_cap_trips_once_and_pauses_everyone(setup):
    c, _, trips = setup
    c.record_spend(BOB, ctl.utc_day(NOW), 0.995)
    llm = LLMClient(ROLES, transport=lambda r: _reply())
    for uid in (BOB, ALICE, BOB):
        with tenant_scope(_ctx(uid)), pytest.raises(BudgetExceededError) as e:
            _ask(llm)
        assert e.value.scope == "global"
    assert trips == [ctl.utc_day(NOW)]
    events = [r[0] for r in c.conn.execute("SELECT event FROM audit")]
    assert events == ["global_cap"]


def test_no_tenant_no_call(setup):
    llm = LLMClient(ROLES, transport=lambda r: _reply())
    with pytest.raises(TenantMismatch):
        _ask(llm)


def test_hosted_refuses_ungated_calls_and_cassettes(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    llm = LLMClient(ROLES, transport=lambda r: _reply())
    with pytest.raises(LLMUnavailableError, match="no LLM budget gate"):
        _ask(llm)
    for mode in ("record", "replay"):
        with pytest.raises(ValueError, match="never records"):
            LLMClient(ROLES, mode=mode, cassette_dir=tmp_path)


def test_local_mode_is_ungated(monkeypatch):
    monkeypatch.delenv("JOBPILOT_HOSTED", raising=False)
    assert _ask(LLMClient(ROLES, transport=lambda r: _reply())).text == "ok"


def test_concurrency_slot_limits_calls_in_flight(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    c = ctl.ControlDB.open(tmp_path / "control.db")
    uids = [ctl.new_user_id() for _ in range(10)]
    for i, uid in enumerate(uids):
        c.conn.execute("INSERT INTO users (user_id, google_email, status, created_at, "
                       "daily_usd_cap) VALUES (?, ?, 'active', ?, 5)",
                       (uid, f"u{i}@x.com", ctl.ts(NOW)))  # fmt: skip
    gate = BudgetGate(c, global_cap=75, concurrency=3, clock=lambda: NOW)
    lock, state = threading.Lock(), {"now": 0, "max": 0}

    def transport(req):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.02)
        with lock:
            state["now"] -= 1
        return _reply(10)

    def work(uid):
        with tenant_scope(_ctx(uid)):
            _ask(LLMClient(ROLES, transport=transport, gate=gate))

    threads = [threading.Thread(target=work, args=(u,)) for u in uids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["max"] == 3
    assert c.conn.execute("SELECT sum(calls) FROM spend_ledger").fetchone()[0] == 10
    c.close()


def test_estimate_is_an_upper_bound():
    req = {"model": "claude-opus-5-5", "max_tokens": 16000, "messages": [{"content": "x" * 300}]}
    assert estimate_usd(req) >= 16000 * 20 / 1e6
    assert estimate_usd({**req, "model": "mystery-model-x"}) >= 16000 * 20 / 1e6


@pytest.mark.parametrize("zone,now,want", [
    ("America/Los_Angeles", datetime(2026, 10, 30, 12, tzinfo=UTC), "5 PM today"),
    ("America/Los_Angeles", datetime(2026, 11, 3, 12, tzinfo=UTC), "4 PM today"),  # PST
    ("America/New_York", datetime(2026, 10, 30, 12, tzinfo=UTC), "8 PM today"),
    ("Europe/Berlin", datetime(2026, 10, 30, 12, tzinfo=UTC), "1 AM tomorrow"),
    ("Asia/Kolkata", datetime(2026, 10, 30, 12, tzinfo=UTC), "5:30 AM tomorrow"),
    ("Asia/Tokyo", datetime(2026, 10, 30, 23, tzinfo=UTC), "9 AM today"),  # 8 AM local
    ("UTC", datetime(2026, 10, 30, 12, tzinfo=UTC), "12 AM tomorrow"),
])  # fmt: skip
def test_qs13_reset_time_is_said_in_the_users_zone(zone, now, want):
    from zoneinfo import ZoneInfo

    from jobpilot.hosted.budget import reset_time_text

    assert reset_time_text(now, ZoneInfo(zone)) == want


def test_qs13_over_cap_text_names_the_reset_time_in_the_users_zone(setup):
    import dataclasses
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from jobpilot.assistant.api import over_cap_text

    llm = LLMClient(ROLES, transport=lambda r: _reply())
    cfg = SimpleNamespace(tz=ZoneInfo("America/Los_Angeles"))
    ctx = dataclasses.replace(_ctx(ALICE), cfg=cfg)
    with tenant_scope(ctx), pytest.raises(BudgetExceededError) as e:
        for _ in range(20):
            _ask(llm)
    text = over_cap_text(e.value)
    assert "until it resets at 5 PM today (your time)" in text and "tomorrow" not in text
    assert "Buttons and `send N` still work." in text
    # no zone known: the UTC wording, never a wrong local time
    assert "midnight UTC" in over_cap_text(BudgetExceededError("x", scope="user"))
