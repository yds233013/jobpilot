"""QA red team, part 7: the founder's local ``jobpilot serve`` path still works after the
hosted merge. A scripted session through the real local Service (long-poll Telegram on
a fake, the real Assistant and pipeline on fake Gmail/Calendar/LLM) in a temp home, with
JOBPILOT_HOSTED unset: no hosted guard is installed and nothing hosted is written."""

from __future__ import annotations

import time

import pytest
from phase2_helpers import SyncingFakeMail, make_cfg, msg
from telegram_fakes import OWNER, TOKEN, FakeTelegram, make_api

from jobpilot.assistant import service as svc
from jobpilot.assistant.channels import telegram_setup as setup


def _wait(pred, timeout=40.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def local(monkeypatch, jobpilot_home):
    from test_isolation import _scripted_model

    from jobpilot import cli
    from jobpilot.assistant.api import Assistant
    from jobpilot.calendar.fake import FakeCalendarProvider
    from jobpilot.llm import LLMClient, default_roles

    monkeypatch.delenv("JOBPILOT_HOSTED", raising=False)
    monkeypatch.delenv("JOBPILOT_DATA", raising=False)
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    setup.write_secrets(cfg, {"bot_token": TOKEN})
    box = SyncingFakeMail([msg("a1", subject="Interview with Acme", from_email="riley@acme.com")])
    requests: list = []

    def llm(c, **kw):
        return LLMClient(default_roles(c), transport=_scripted_model("local", requests),
                         sleep=lambda s: None)  # fmt: skip

    monkeypatch.setattr(cli, "make_mail_provider", lambda c: box)
    monkeypatch.setattr(cli, "make_calendar_provider", lambda c: FakeCalendarProvider())
    monkeypatch.setattr(cli, "make_llm_client", llm)
    fake = FakeTelegram()
    service = svc.Service(
        cfg, api_factory=lambda token: make_api(fake),
        assistant_factory=lambda c: Assistant(c, llm=llm(c), mail=box,
                                              calendar=FakeCalendarProvider(),
                                              tracker_path=c.db_path),
        notify_every=0.05,
    )  # fmt: skip
    service.supervisor.base_delay = 0.01
    service.start()
    yield service, fake, box, requests, jobpilot_home
    assert service.shutdown(timeout=40) == []


def _texts(fake, chat=OWNER):
    return [p["text"] for p in fake.sent(chat)]


def _approve_buttons(fake):
    return [b["callback_data"] for p in fake.sent(OWNER)
            for row in (p.get("reply_markup") or {}).get("inline_keyboard", [])
            for b in row if b["callback_data"].startswith("act:approve:")]  # fmt: skip


def test_local_serve_scripted_session(local):
    from jobpilot.tracker import db

    service, fake, box, requests, home = local
    # the pipeline ran at start (fake Gmail, scripted triage)
    h = service.health
    assert _wait(lambda: h.runs >= 1), (h.last_run, h.restarts, h.alive)
    assert "errors=0" in service.health.last_run or "error" not in service.health.last_run, \
        service.health.last_run  # fmt: skip
    # a stranger is refused, the owner is answered
    fake.text("hi, who is this?", chat_id="999")
    fake.text("any interview emails? draft a yes to the latest one")
    assert _wait(lambda: _approve_buttons(fake)), _texts(fake)
    assert not [t for t in _texts(fake, "999") if "Email" in t]
    button = _approve_buttons(fake)[0]
    # double tap plus a typed send: exactly one email goes out
    fake.press(button)
    fake.press(button)
    fake.text("send 1")
    assert _wait(lambda: any("SENT" in m.labels for m in box.messages.values()))
    assert _wait(lambda: len(_texts(fake)) >= 5)
    time.sleep(0.5)
    sent = [m for m in box.messages.values() if "SENT" in m.labels]
    assert len(sent) == 1 and sent[0].to == ["riley@acme.com"]
    # background jobs are off locally by default: start_job is refused, nothing runs
    fake.text("set up a 30 min call with riley@acme.com next week")
    assert _wait(lambda: any("not switched on" in r for _, r in requests))
    # local mode: no hosted guard and no hosted files
    assert db._connect_hooks == []
    assert not list(home.rglob("control.db*")) and not (home / "users").exists()
    assert not list(home.rglob("outbox"))
