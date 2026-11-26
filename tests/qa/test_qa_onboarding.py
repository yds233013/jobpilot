"""QA red team, part 6: onboarding against a fake Google with a 2,000-message inbox.

A new user signs in (first sync due at once), links Telegram with ``/start <token>``, and
the real worker runs: ingress, the first pipeline (real sync, triage, digest) and the
minute ticks with the real Notifier. The fake model answers each triage call after
``QA_LLM_LATENCY`` seconds (default 0.05; set 3 for a Sonnet-like run).

Measured over 10 runs: time from the link to the first text (target <= 10 s), the first
sync's cost bounds (review change 7: at most 40 triaged, at most 150 fetched) and time to
the first sync finishing; and time from the link to the promised "short brief"
(target p90 <= 120 s)."""

from __future__ import annotations

import os
import statistics
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

LATENCY = float(os.environ.get("QA_LLM_LATENCY", "0.05"))
RUNS = int(os.environ.get("QA_ONBOARDING_RUNS", "10"))


def _big_inbox(now, n=2000):
    """60 days of mail, 70% lists, 20% people, 10% recruiters. Ids grow with time, like
    Gmail's (so "oldest id first" and "oldest first" agree)."""
    from phase2_helpers import SyncingFakeMail, msg

    class GoogleLikeMail(SyncingFakeMail):
        def __init__(self, messages):
            super().__init__(messages)
            self.fetched = 0

        def sync(self, since_history_id, *, full_sync_days=30, max_full_results=2000):
            from jobpilot.mail.gmail import SyncResult

            self.syncs += 1
            cutoff = self.now - timedelta(days=full_sync_days)
            newest = sorted((m for m in self.messages.values()
                             if "INBOX" in m.labels and m.date >= cutoff),
                            key=lambda m: m.date, reverse=True)[:max_full_results]  # fmt: skip
            return SyncResult(history_id=str(100 + self.syncs), added=[m.id for m in newest],
                              full=True)  # fmt: skip

        def get_message(self, id):
            self.fetched += 1
            return super().get_message(id)

    msgs = []
    for i in range(n):
        when = now - timedelta(minutes=43 * i + 7)
        if i % 10 < 7:
            m = msg(f"{(n - i) * 16 + 1:08x}", subject=f"Newsletter #{i}", date=when,
                    from_email=f"n{i % 40}@lists.example", body="This week's links.",
                    list_id=f"<l{i % 40}.lists.example>")  # fmt: skip
        elif i % 10 < 9:
            m = msg(f"{(n - i) * 16 + 2:08x}", subject=f"Re: plans {i}", date=when,
                    from_email=f"friend{i % 25}@gmail.com", from_name=f"Friend {i % 25}",
                    body="Are we still on for Saturday? Let me know.")  # fmt: skip
        else:
            m = msg(f"{(n - i) * 16 + 3:08x}", subject=f"Interview with Acme{i % 9}", date=when,
                    from_email=f"riley{i % 9}@acme{i % 9}.com", from_name="Riley Recruiter",
                    body="Hi Casey, we would love to schedule an interview for the Backend "
                         "Engineer role.")  # fmt: skip
        msgs.append(m)
    box = GoogleLikeMail(msgs)
    box.now = now
    return box


def _slow_model(log):
    from phase2_helpers import json_response, response, triage_obj

    def transport(req):
        log.append(time.monotonic())
        time.sleep(LATENCY)
        if (req.get("output_config") or {}).get("format"):
            return json_response(triage_obj(action_needed="reply"))
        return response([{"type": "text", "text": "ok"}], model=req["model"])

    return transport


def _one_run(tmp_path, monkeypatch, k: int):
    from test_worker import World

    from jobpilot import cli
    from jobpilot.calendar.fake import FakeCalendarProvider
    from jobpilot.hosted import linking
    from jobpilot.hosted.worker import materialize_home, run_pipeline
    from jobpilot.llm import LLMClient, default_roles

    root = tmp_path / f"run{k}"
    root.mkdir()
    monkeypatch.setenv("JOBPILOT_DATA", str(root))
    w = World(root, n=1)  # an existing, linked user (the founder) shares the worker
    # a friend signing up at 3 PM in Los Angeles: not quiet hours, after the morning brief
    w.clock.now = datetime(2026, 10, 31, 22, 0, tzinfo=UTC)
    from jobpilot.hosted.crypto import KeyRing
    from jobpilot.hosted.worker import install

    remove = install(w.control, keys=KeyRing.parse("k1:" + "A" * 43 + "="), clock=w.clock)
    box, calls = _big_inbox(w.clock()), []
    monkeypatch.setattr(cli, "make_mail_provider", lambda cfg: box)
    monkeypatch.setattr(cli, "make_calendar_provider", lambda cfg: FakeCalendarProvider())
    monkeypatch.setattr(cli, "make_llm_client", lambda cfg, **kw: LLMClient(
        default_roles(cfg), transport=_slow_model(calls), sleep=lambda s: None))  # fmt: skip
    w.worker.pipeline_runner = run_pipeline
    w.worker.notifier_factory = None  # the real Notifier
    from jobpilot.assistant.api import Assistant

    w.worker.assistant_factory = lambda cfg: Assistant(
        cfg, llm=cli.make_llm_client(cfg), mail=box, calendar=FakeCalendarProvider(),
        tracker_path=cfg.db_path, clock=w.clock)  # fmt: skip
    w.control.record_pipeline(w.users[0], now=w.clock(), next_at=w.clock() + timedelta(hours=9))

    # sign-in (the web): the user row, first sync due now
    w.control.add_invite("new@x.com", invited_by="qa", now=w.clock())
    uid = w.control.upsert_user("new@x.com", timezone="America/Los_Angeles", daily_usd_cap=5,
                                now=w.clock()).user_id  # fmt: skip
    materialize_home(w.control, uid, root)
    token = linking.issue_link_token(w.control, uid, "telegram_link", now=w.clock())
    chat = "9100"

    stop = threading.Event()

    def loop():  # the worker's own threads, at a fast cadence
        while not stop.is_set():
            w.worker.ingress_once()
            w.worker.schedule_once()
            w.clock.advance(seconds=1)  # the scheduler's clock moves on with real time
            time.sleep(0.02)

    t0 = time.monotonic()
    linking.store_update(w.control, w.fake.text(f"/start {token}", chat_id=chat), now=w.clock())
    th = threading.Thread(target=loop, daemon=True)
    th.start()
    first = brief = synced = None
    deadline = t0 + 150
    while time.monotonic() < deadline:
        texts = w.sent_texts(chat)
        now = time.monotonic() - t0
        if first is None and texts:
            first = now
        if synced is None and (w.control.schedule(uid) or {"last_ok_at": None})["last_ok_at"]:
            synced = now
        if brief is None and len(texts) >= 2:
            brief = now
        if first is not None and synced is not None and (
                brief is not None or now - synced > 8):  # fmt: skip
            # 8 s real is ~400 s of scheduler time after the sync (~6 minute ticks): a
            # brief that is coming has come by then
            break
        time.sleep(0.05)
    stop.set()
    th.join(5)
    w.worker.units.wait_idle(30)
    triaged = len(calls)
    import sqlite3

    conn = sqlite3.connect(root / "users" / uid / "jobpilot.db")
    try:
        done = [r[0] for r in conn.execute("SELECT message_id FROM triage_results")]
    finally:
        conn.close()
    newest = sorted(box.messages.values(), key=lambda m: m.date, reverse=True)
    out = {"first": first, "synced": synced, "brief": brief, "triaged": triaged,
           "fetched": box.fetched, "texts": w.sent_texts(chat), "processed": set(done),
           "newest40": [m.id for m in newest[:40]],
           "newest_people": [m.id for m in newest if m.list_id is None][:10]}  # fmt: skip
    remove()
    w.close()
    return out


_RESULTS: list = []  # measured once (numbers only), under the per-test guards


@pytest.fixture
def runs(tmp_path, monkeypatch):
    if not _RESULTS:
        monkeypatch.setenv("JOBPILOT_HOSTED", "1")
        monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s" * 32)
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobpilot.test")
        _RESULTS.extend(_one_run(tmp_path, monkeypatch, k) for k in range(RUNS))
    return _RESULTS


def _p90(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))]


def test_first_text_within_10s_and_first_sync_is_bounded(runs, record_property):
    firsts = [r["first"] for r in runs]
    synced = [r["synced"] for r in runs]
    assert all(f is not None for f in firsts), runs
    assert _p90(firsts) <= 10, firsts
    assert all(s is not None for s in synced), [r["texts"] for r in runs]
    assert _p90(synced) <= 120, synced
    for r in runs:
        assert r["triaged"] <= 45, r["triaged"]  # newest ~40 (+ a chat turn or two)
        assert r["fetched"] <= 160, r["fetched"]
    record_property("first_text_p90_s", round(_p90(firsts), 2))
    record_property("first_sync_p90_s", round(_p90(synced), 2))
    record_property("first_sync_median_s", round(statistics.median(synced), 2))
    print(
        f"\nQA onboarding: latency={LATENCY}s runs={len(runs)} first-text p90="
        f"{_p90(firsts):.2f}s first-sync p90={_p90(synced):.2f}s "
        f"triaged={[r['triaged'] for r in runs]} fetched={[r['fetched'] for r in runs]}"
    )


def test_the_first_sync_reads_the_newest_mail_first(runs):
    for r in runs:
        missing = [m for m in r["newest_people"] if m not in r["processed"]]
        assert not missing, (len(missing), "of the 10 newest non-list messages unread")


def test_the_promised_mini_brief_arrives_within_120s_p90(runs):
    briefs = [r["brief"] for r in runs]
    print("\nQA onboarding: texts of run 0:", runs[0]["texts"])
    assert all(b is not None for b in briefs), briefs
    assert _p90(briefs) <= 120, briefs
