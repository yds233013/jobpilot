"""Review change 7 / QA-11, QA-13: the drain takes the NEWEST queued mail first and triages
it ``triage_concurrency`` at a time (hosted default 4), while every write still happens in
date order on the run's own thread, through the same LLM gate (budget, global slot)."""

from __future__ import annotations

import contextvars
import json
import threading
import time
from datetime import timedelta

import pytest
from phase2_helpers import NOW, SyncingFakeMail, json_response, make_cfg, msg, triage_obj

from jobpilot.agent import pipeline
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.errors import LLMUnavailableError
from jobpilot.llm import LLMClient, default_roles
from jobpilot.tracker.repo import Tracker

TENANT = contextvars.ContextVar("tenant", default=None)


class SlowModel:
    """Answers by the message in the request (order-independent), slowly; records how
    many calls were in flight at once and which tenant each call ran under."""

    def __init__(self, latency=0.15):
        self.latency, self.lock = latency, threading.Lock()
        self.inflight = self.peak = 0
        self.tenants: list = []

    def __call__(self, req):
        with self.lock:
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
            self.tenants.append(TENANT.get())
        time.sleep(self.latency)
        with self.lock:
            self.inflight -= 1
        return json_response(triage_obj("other", company=None, role=None, evidence=[],
                                        action_needed="none"))  # fmt: skip


def _world(tmp_path, n=8, **cfg):
    c = make_cfg(**cfg)
    t = Tracker.open(c.db_path)
    mail = SyncingFakeMail([
        msg(f"m{i:02d}", from_email=f"p{i}@people{i}.example", from_name=f"Person {i}",
            subject=f"Hello {i}", body="Are we still on for Saturday?",
            date=NOW - timedelta(hours=n - i))  # m00 oldest .. m07 newest
        for i in range(n)])  # fmt: skip
    model = SlowModel()
    llm = LLMClient(default_roles(c), transport=model, sleep=lambda s: None)
    return c, t, mail, llm, model


def _order(t):
    return [r[0] for r in t.conn.execute("SELECT message_id FROM triage_results ORDER BY id")]


def test_hosted_triage_runs_four_at_a_time_and_writes_in_date_order(tmp_path):
    c, t, mail, llm, model = _world(tmp_path, triage_concurrency=4)
    token = TENANT.set("alice")
    started = time.monotonic()
    try:
        report = pipeline.run(c, t, mail, FakeCalendarProvider(), llm, now=NOW)
    finally:
        TENANT.reset(token)
    took = time.monotonic() - started
    assert report.stats["triaged"] == 8 and report.errors == []
    assert model.peak == 4  # four calls overlapped
    assert took < 8 * model.latency + 5  # (sanity bound only; the whole run, not triage)
    assert _order(t) == [f"m{i:02d}" for i in range(8)]  # writes: oldest first, in order
    assert set(model.tenants) == {"alice"}  # every call ran in the tenant's context
    rows = t.conn.execute("SELECT llm_call_id FROM triage_results").fetchall()
    calls = t.conn.execute("SELECT count(*) FROM llm_calls").fetchone()[0]
    assert all(r[0] for r in rows) and calls == 8  # traces written, on the run's thread
    t.close()


def test_local_default_stays_one_at_a_time(tmp_path, monkeypatch):
    monkeypatch.delenv("JOBPILOT_HOSTED", raising=False)
    c, t, mail, llm, model = _world(tmp_path)
    assert c.triage_concurrency == 1
    pipeline.run(c, t, mail, FakeCalendarProvider(), llm, now=NOW)
    assert model.peak == 1 and _order(t) == [f"m{i:02d}" for i in range(8)]
    t.close()


def test_the_newest_mail_is_read_first(tmp_path):
    c, t, mail, llm, model = _world(tmp_path, triage_concurrency=4)
    pipeline.run(c, t, mail, FakeCalendarProvider(), llm, now=NOW, limit=3)
    assert _order(t) == ["m05", "m06", "m07"]  # the newest three, applied oldest first
    assert sorted(t.pending_message_ids()) == [f"m{i:02d}" for i in range(5)]  # the rest wait
    t.close()


def test_the_budget_gate_still_refuses_each_call(tmp_path):
    """Over the cap mid-batch: the refused calls fail at their turn (stopping the drain
    as before), and the gate saw every call; nothing past the gate reached the model."""

    class CapGate:
        def __init__(self, allow):
            self.allow, self.lock, self.seen = allow, threading.Lock(), 0
            self.slots = threading.BoundedSemaphore(2)  # the global slot, narrower than 4

        def slot(self):
            import contextlib

            @contextlib.contextmanager
            def held():
                with self.slots:
                    yield

            return held()

        def before(self, role, req):
            with self.lock:
                self.seen += 1
                if self.seen > self.allow:
                    raise LLMUnavailableError("over the daily cap")

        def after(self, role, cost):
            pass

    c, t, mail, llm, model = _world(tmp_path, triage_concurrency=4)
    llm.gate = CapGate(allow=3)
    report = pipeline.run(c, t, mail, FakeCalendarProvider(), llm, now=NOW)
    assert len(model.tenants) == 3  # the model was called only for what the gate let pass
    assert model.peak <= 2  # and never more at once than the gate's slots
    assert len(_order(t)) == 3 and report.stats["triaged"] == 3
    assert len(t.pending_message_ids()) == 5  # the rest stay queued for after the reset
    t.close()


@pytest.mark.parametrize("ids,limit,want", [
    (["a", "b", "c"], None, ["a", "b", "c"]), (["a", "b", "c"], 2, ["b", "c"]),
    (["a"], 5, ["a"]),
])  # fmt: skip
def test_newest_batch(ids, limit, want):
    assert pipeline.newest_batch(ids, limit) == want
    assert json  # noqa: B018
