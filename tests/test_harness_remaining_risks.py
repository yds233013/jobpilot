"""Pins for the "Remaining risks" of docs/HARNESS_SAFETY.md closed on 2026-11-26:
#3 a daily cap on local chat model spend, #4 a streaming body cap for public_request,
#6 the undelivered-reply backlog survives a restart (and the user is told). Each test
failed against the code before its fix. No network, no model: fakes only."""

import gzip
import json
from datetime import UTC, datetime, timedelta

import pytest
from phase2_helpers import ScriptedTransport, make_cfg
from telegram_fakes import NETWORK_DOWN, OWNER, FakeAssistant, FakeTelegram, make_api

from jobpilot.assistant.api import Button, OutMessage
from jobpilot.assistant.channels import telegram_setup as setup
from jobpilot.assistant.channels.telegram import TelegramChannel

NOW = datetime(2026, 11, 26, 16, 0, tzinfo=UTC)


# -- #3 local chat spend: a daily cap -------------------------------------------------------------


def _local_assistant(tmp_path, *responses, cap=None, clock=lambda: NOW):
    from assistant_helpers import CHAT  # noqa: F401 - the terminal owner

    from jobpilot.assistant.api import Assistant
    from jobpilot.calendar.fake import FakeCalendarProvider
    from jobpilot.mail.fake import FakeMailProvider

    cfg = make_cfg(**({"chat_daily_usd_cap": cap} if cap is not None else {}))
    asst = Assistant.for_terminal(cfg, mail=FakeMailProvider([]), calendar=FakeCalendarProvider([]),
                                  tracker_path=tmp_path / "t.db", clock=clock)  # fmt: skip
    asst.llm.transport = ScriptedTransport(*responses)  # the production client, faked wire
    return asst


def _costly(text, inp=200_000):
    from assistant_helpers import text_response

    return text_response(text, inp=inp, out=2000)  # opus: $0.80 + $0.04


def test_local_chat_has_a_sensible_default_daily_cap():
    cfg = make_cfg()
    assert cfg.chat_daily_usd_cap == 10.0


def test_the_cap_is_validated():
    from jobpilot.errors import ConfigError

    with pytest.raises(ConfigError, match="chat_daily_usd_cap"):
        make_cfg(chat_daily_usd_cap=-1)


def test_local_chat_stops_calling_the_model_at_the_daily_cap(tmp_path):
    from assistant_helpers import CHAT

    asst = _local_assistant(tmp_path, _costly("first"), _costly("second"), cap=1.0)
    assert "first" in asst.handle_message(CHAT, "hi")[0].text
    out = asst.handle_message(CHAT, "and again")[0].text  # $0.84 spent: under $1
    assert "second" in out
    refused = asst.handle_message(CHAT, "one more?")[0].text  # $1.68 spent: over
    assert "today's chat budget" in refused and "$1.00" in refused
    assert "chat_daily_usd_cap" in refused  # tells the owner how to change it
    assert len(asst.llm.transport.requests) == 2  # the third turn never reached the model


def test_the_cap_resets_the_next_utc_day(tmp_path):
    from assistant_helpers import CHAT

    now = [NOW]
    asst = _local_assistant(tmp_path, _costly("first"), _costly("next day"), cap=0.5,
                            clock=lambda: now[0])  # fmt: skip
    asst.handle_message(CHAT, "hi")
    assert "budget" in asst.handle_message(CHAT, "more")[0].text
    now[0] = NOW + timedelta(days=1)
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).date().isoformat()  # llm_calls' clock
    asst._chat_budget.today = lambda: tomorrow
    assert "next day" in asst.handle_message(CHAT, "hello again")[0].text


def test_replayed_calls_never_count_toward_the_cap(tmp_path):
    from jobpilot.assistant.budget import LocalChatBudget

    asst = _local_assistant(tmp_path, cap=1.0)
    conn = asst.tracker.conn
    conn.execute(
        "INSERT INTO llm_calls (run_id, step, role, model, mode, request_hash, cost_usd, "
        "created_at) VALUES ('assistant', 's', 'assistant', 'm', 'replay', 'h', 5.0, ?)",
        (NOW.isoformat(),))  # fmt: skip
    gate = LocalChatBudget(conn, cap_usd=1.0, today=lambda: NOW.date().isoformat())
    gate.before("assistant", {})  # no raise: replay costs nothing


# -- #4 public_request: a streaming body cap -------------------------------------------------------


class _Resp:
    def __init__(self, chunks, headers=(), status=200):
        self.status, self._chunks, self._headers = status, iter(chunks), list(headers)
        self.read_bytes = 0

    def getheaders(self):
        return self._headers

    def getheader(self, name, default=None):
        return next((v for k, v in self._headers if k.lower() == name.lower()), default)

    def read1(self, n=-1):
        try:
            c = next(self._chunks)
        except StopIteration:
            return b""
        self.read_bytes += len(c)
        return c


class _Conn:
    def __init__(self, resp):
        self.resp, self.requests, self.closed = resp, [], False

    def request(self, method, path, body=None, headers=None):
        self.requests.append((method, path, body, dict(headers or {})))

    def getresponse(self):
        return self.resp

    def close(self):
        self.closed = True


def _endless(chunk=b"x" * 65536):
    while True:
        yield chunk


URL = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


def test_public_request_stops_reading_a_body_over_the_cap(monkeypatch):
    from jobpilot import send_guard

    resp = _Resp(_endless())
    conn = _Conn(resp)
    monkeypatch.setattr(send_guard, "_public_connection", lambda host, timeout: conn)
    with pytest.raises(send_guard.ResponseTooLargeError):
        send_guard.public_request(URL, max_bytes=1_000_000)
    assert resp.read_bytes <= 1_000_000 + 65536  # stopped while streaming, not after
    assert conn.closed


def test_public_request_refuses_a_declared_oversize_body_before_reading(monkeypatch):
    from jobpilot import send_guard

    resp = _Resp(_endless(), headers=[("Content-Length", str(10**9))])
    monkeypatch.setattr(send_guard, "_public_connection", lambda host, timeout: _Conn(resp))
    with pytest.raises(send_guard.ResponseTooLargeError):
        send_guard.public_request(URL)
    assert resp.read_bytes == 0


def test_public_request_caps_a_gzip_bomb_after_decompressing(monkeypatch):
    from jobpilot import send_guard

    bomb = gzip.compress(b"0" * 5_000_000)  # ~5 KB on the wire, 5 MB unpacked
    resp = _Resp([bomb], headers=[("Content-Encoding", "gzip")])
    monkeypatch.setattr(send_guard, "_public_connection", lambda host, timeout: _Conn(resp))
    with pytest.raises(send_guard.ResponseTooLargeError):
        send_guard.public_request(URL, max_bytes=1_000_000)


def test_public_request_still_returns_a_normal_body(monkeypatch):
    from jobpilot import send_guard

    body = json.dumps({"jobs": [{"id": 1}]}).encode()
    resp = _Resp([gzip.compress(body)], headers=[("Content-Encoding", "gzip"),
                                                 ("Content-Type", "application/json")])  # fmt: skip
    conn = _Conn(resp)
    monkeypatch.setattr(send_guard, "_public_connection", lambda host, timeout: conn)
    status, headers, got = send_guard.public_request(
        URL + "?content=true", headers={"Accept": "application/json"})
    assert (status, got) == (200, body)
    assert headers["content-type"] == "application/json"
    method, path, _, sent = conn.requests[0]
    assert (method, path) == ("GET", "/v1/boards/acme/jobs?content=true")
    assert sent["Accept"] == "application/json"


def test_public_request_never_follows_a_redirect(monkeypatch):
    from jobpilot import send_guard

    resp = _Resp([b""], status=302, headers=[("Location", "https://evil.example/")])
    monkeypatch.setattr(send_guard, "_public_connection", lambda host, timeout: _Conn(resp))
    status, headers, _ = send_guard.public_request(URL)
    assert status == 302 and headers["location"] == "https://evil.example/"


def test_public_request_still_checks_the_allow_list_first(monkeypatch):
    from jobpilot import send_guard
    from jobpilot.errors import SendBlockedError

    monkeypatch.setattr(send_guard, "_public_connection",
                        lambda host, timeout: pytest.fail("connected"))  # fmt: skip
    with pytest.raises(SendBlockedError):
        send_guard.public_request("https://evil.example/v1/boards/acme/jobs")


def test_an_oversize_body_is_not_retried(monkeypatch):
    from jobpilot.recruiting.http import FetchError, fetch_json
    from jobpilot.send_guard import ResponseTooLargeError

    calls = []

    def fetch(url, method, body, headers):
        calls.append(url)
        raise ResponseTooLargeError("too big")

    with pytest.raises(FetchError) as e:
        fetch_json(URL, fetch=fetch, sleep=lambda s: None)
    assert len(calls) == 1 and not e.value.retryable


# -- #6 the undelivered-reply backlog survives a restart -------------------------------------------


def _channel(cfg, reply, clock=lambda: NOW):
    fake = FakeTelegram()
    asst = FakeAssistant(reply=reply)
    ch = TelegramChannel(make_api(fake), asst, setup.PairingStore(cfg), clock=clock,
                         typing_interval=0.01, backlog_path=cfg.home / "telegram_backlog.json")
    return fake, asst, ch


def test_a_backlog_survives_a_restart_and_the_user_is_told():
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    fake, _, ch = _channel(cfg, lambda t: [OutMessage(f"answer to {t}")])
    fake.text("find me roles")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)
    ch.poll_once(timeout=0)
    assert (cfg.home / "telegram_backlog.json").exists()
    # the process dies here; a new one starts with a new channel
    fake2, _, ch2 = _channel(cfg, lambda t: [OutMessage(f"answer to {t}")])
    fake2.text("hello?")
    ch2.poll_once(timeout=0)
    texts = [p["text"] for p in fake2.sent()]
    assert "restarted" in texts[0] and "reach you" in texts[0]
    assert texts[1:] == ["answer to find me roles", "answer to hello?"]
    assert not (cfg.home / "telegram_backlog.json").exists()  # posted: nothing left


def test_a_persisted_preview_is_marked_delivered_only_when_it_posts():
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    def reply(t):
        if t == "draft it":
            return [OutMessage("Email #7 (not sent)", (Button("Send", "act:approve:7:abcd"),))]
        return [OutMessage("ok")]

    fake, asst, ch = _channel(cfg, reply)
    fake.text("draft it")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)
    ch.poll_once(timeout=0)
    fake2, asst2, ch2 = _channel(cfg, reply)
    marked = []
    asst2.mark_delivered = lambda ids: marked.extend(ids)
    fake2.text("still there?")
    ch2.poll_once(timeout=0)
    assert marked == [(7, "abcd")]
    sent = fake2.sent()
    assert any("act:approve:7:abcd" in json.dumps(p.get("reply_markup") or {}) for p in sent)


def test_a_reply_during_a_still_failing_replay_is_kept_too():
    """Telegram still down while the backlog is replayed: the new reply waits behind it
    (before, it was dropped without a word)."""
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    fake, _, ch = _channel(cfg, lambda t: [OutMessage(f"answer to {t}")])
    fake.text("one")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)
    ch.poll_once(timeout=0)
    fake.text("two")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)
    ch.poll_once(timeout=0)
    failed = len(fake.sent())
    fake.text("three")
    ch.poll_once(timeout=0)
    texts = [p["text"] for p in fake.sent()[failed:]]
    assert texts[1:] == ["answer to one", "answer to two", "answer to three"]


def test_a_backlog_that_cant_be_read_is_still_admitted():
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    (cfg.home / "telegram_backlog.json").write_text("{not json")
    fake, _, ch = _channel(cfg, lambda t: [OutMessage(f"answer to {t}")])
    fake.text("hi")
    ch.poll_once(timeout=0)
    texts = [p["text"] for p in fake.sent()]
    assert any("may not have reached you" in t for t in texts)
    assert texts[-1] == "answer to hi"


def test_an_old_persisted_backlog_is_not_replayed_but_counted():
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    fake, _, ch = _channel(cfg, lambda t: [OutMessage(f"answer to {t}")])
    fake.text("one")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)
    ch.poll_once(timeout=0)
    later = NOW + timedelta(days=2)
    fake2, _, ch2 = _channel(cfg, lambda t: [OutMessage(f"answer to {t}")], clock=lambda: later)
    fake2.text("two")
    ch2.poll_once(timeout=0)
    texts = [p["text"] for p in fake2.sent()]
    assert "answer to one" not in texts
    assert any("never reached you" in t for t in texts)


def test_the_backlog_file_is_private():
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    fake, _, ch = _channel(cfg, lambda t: [OutMessage("x")])
    fake.text("one")
    fake.fail("sendMessage", *[NETWORK_DOWN] * 5)
    ch.poll_once(timeout=0)
    assert (cfg.home / "telegram_backlog.json").stat().st_mode & 0o077 == 0


def test_the_service_channel_keeps_its_backlog_on_disk(monkeypatch):
    """`jobpilot serve` builds its channel with the backlog file in JOBPILOT_HOME."""
    from jobpilot.assistant import service

    assert service.backlog_path(make_cfg()).name == "telegram_backlog.json"
