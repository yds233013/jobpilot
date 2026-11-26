"""Phase 7 Telegram channel: transport guard, formatting, polling, owner allow-list,
pairing, retries. All offline: a fake Bot API at the transport level."""

from __future__ import annotations

import logging
import stat
import tomllib
from datetime import UTC, datetime, timedelta

import pytest
from phase2_helpers import make_cfg
from telegram_fakes import NETWORK_DOWN, OWNER, TOKEN, FakeAssistant, FakeTelegram, make_api
from typer.testing import CliRunner

from jobpilot.assistant.api import Button, OutMessage
from jobpilot.assistant.channels import telegram as tg
from jobpilot.assistant.channels import telegram_setup as setup
from jobpilot.assistant.channels.telegram import (
    TelegramAPIError,
    TelegramBlockedError,
    TelegramChannel,
    UrllibTransport,
    check_url,
    md_literal,
    split_text,
    to_html,
)

NOW = datetime(2026, 10, 29, 16, 0, tzinfo=UTC)


def channel(fake, cfg, assistant=None, clock=lambda: NOW):
    store = setup.PairingStore(cfg)
    ch = TelegramChannel(make_api(fake), assistant or FakeAssistant(), store, clock=clock,
                         typing_interval=0.01)  # fmt: skip
    return ch, store


@pytest.fixture
def owner_cfg():
    return make_cfg(telegram_owner_chat_id=OWNER)


# -- the transport can only reach api.telegram.org --------------------------------------------


def test_check_url_accepts_only_bot_api_methods():
    check_url(f"https://api.telegram.org/bot{TOKEN}/getUpdates")
    check_url(f"https://api.telegram.org:443/bot{TOKEN}/sendMessage")


@pytest.mark.parametrize("url", [
    "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
    "https://gmail.googleapis.com/gmail/v1/users/me/drafts/send",
    "https://www.googleapis.com/calendar/v3/calendars/primary/events",
    "https://oauth2.googleapis.com/token",
    "https://accounts.google.com/o/oauth2/auth",
    f"https://api.telegram.org.googleapis.com/bot{TOKEN}/getMe",
    f"https://googleapis.com@api.telegram.org/bot{TOKEN}/getMe",
    f"https://api.telegram.org@gmail.googleapis.com/bot{TOKEN}/getMe",
    f"http://api.telegram.org/bot{TOKEN}/getMe",
    f"https://api.telegram.org:8443/bot{TOKEN}/getMe",
    f"https://api.telegram.org/bot{TOKEN}/sendDocument",
    f"https://api.telegram.org/bot{TOKEN}/getMe?x=1",
    f"https://api.telegram.org/bot{TOKEN}/../getMe",
    f"https://api.telegram.org/file/bot{TOKEN}/x",
])  # fmt: skip
def test_check_url_refuses_google_and_everything_else(url):
    with pytest.raises(TelegramBlockedError):
        check_url(url)


def test_real_transport_refuses_google_before_touching_the_network():
    t = UrllibTransport()
    for url in ("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                "https://www.googleapis.com/calendar/v3/calendars/primary/events"):  # fmt: skip
        with pytest.raises(TelegramBlockedError):  # not NetworkBlocked: never got that far
            t(url, {}, 5)


def test_real_transport_refuses_redirects():
    assert tg._NoRedirects().redirect_request() is None


def test_api_refuses_methods_outside_the_allow_list():
    api = make_api(FakeTelegram())
    for method in ("sendDocument", "sendPhoto", "deleteMessage", "logOut", "close",
                   "setMyCommands", "forwardMessage"):
        with pytest.raises(TelegramBlockedError):
            api.call(method)


def test_no_google_host_strings_in_the_channel_module():
    src = (tg.__file__ and open(tg.__file__, encoding="utf-8").read()).lower()
    assert "googleapis" not in src and "google.com" not in src


# -- formatting -----------------------------------------------------------------------------


def test_to_html_escapes_everything_but_light_markdown():
    assert to_html("<script>alert(1)</script> & co") == (
        "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co"
    )
    assert to_html("*Send* to _Priya_ at `10:00`") == (
        "<b>Send</b> to <i>Priya</i> at <code>10:00</code>"
    )
    assert to_html("snake_case_name and 2*3*4") == "snake_case_name and 2*3*4"
    assert to_html("*bold <b>* `<i>`") == "<b>bold &lt;b&gt;</b> <code>&lt;i&gt;</code>"
    assert to_html(r"\*not bold\*") == "*not bold*"


def test_md_literal_keeps_untrusted_text_literal():
    evil = "*Acme* _Inc_ `rm -rf` <a href=x>"
    assert to_html(md_literal(evil)) == "*Acme* _Inc_ `rm -rf` &lt;a href=x&gt;"


def test_split_text_respects_the_limit_and_keeps_every_word():
    paras = [("word " * 300).strip() for _ in range(5)]
    text = "\n\n".join(paras)
    chunks = split_text(text, limit=4000)
    assert len(chunks) > 1 and all(len(c) <= 4000 for c in chunks)
    assert " ".join(" ".join(chunks).split()) == " ".join(text.split())
    hard = split_text("x" * 9000, limit=4000)
    assert [len(c) for c in hard] == [4000, 4000, 1000]


def test_long_reply_is_split_and_buttons_go_on_the_last_chunk(owner_cfg):
    fake = FakeTelegram()
    long = "\n".join(f"line {i} " + "y" * 80 for i in range(120))
    ch, _ = channel(
        fake,
        owner_cfg,
        FakeAssistant(reply=lambda t: [OutMessage(long, (Button("Send", "act:approve:9:abc"),))]),
    )
    fake.text("show me everything")
    ch.poll_once(timeout=0)
    sent = fake.sent(OWNER)
    assert len(sent) >= 3
    assert all(len(p["text"]) <= 4096 for p in sent)
    assert all("reply_markup" not in p for p in sent[:-1])
    assert sent[-1]["reply_markup"] == {
        "inline_keyboard": [[{"text": "Send", "callback_data": "act:approve:9:abc"}]]
    }
    assert all(p["parse_mode"] == "HTML" for p in sent)


def test_overlong_callback_data_is_dropped_not_sent(caplog):
    kb = tg.keyboard([Button("ok", "a" * 64), Button("bad", "b" * 65)])
    assert kb == {"inline_keyboard": [[{"text": "ok", "callback_data": "a" * 64}]]}


# -- polling and the owner allow-list --------------------------------------------------------


def test_owner_message_reaches_the_assistant_with_typing_and_html(owner_cfg):
    fake = FakeTelegram()
    assistant = FakeAssistant()
    ch, _ = channel(fake, owner_cfg, assistant)
    fake.text("what's on my calendar <Thursday> & Friday?")
    assert ch.poll_once(timeout=0) == 1
    assert assistant.messages == [(OWNER, "what's on my calendar <Thursday> & Friday?")]
    assert "sendChatAction" in fake.methods()
    (reply,) = fake.sent(OWNER)
    assert reply["text"] == "You said: what's on my calendar &lt;Thursday&gt; &amp; Friday?"
    assert [b["text"] for b in reply["reply_markup"]["inline_keyboard"][0]] == ["Send", "Cancel"]


def test_offset_advances_so_updates_are_confirmed(owner_cfg):
    fake = FakeTelegram()
    ch, _ = channel(fake, owner_cfg)
    u1, u2 = fake.text("one"), fake.text("two")
    ch.poll_once(timeout=0)
    assert ch.offset == u2["update_id"] + 1
    ch.poll_once(timeout=0)
    polls = [p for m, p in fake.calls if m == "getUpdates"]
    assert "offset" not in polls[0] and polls[1]["offset"] == u2["update_id"] + 1
    assert polls[0]["timeout"] == 0 and polls[0]["allowed_updates"] == ["message", "callback_query"]
    assert u1["update_id"] < u2["update_id"]


def test_non_owner_is_refused_politely_logged_and_never_reaches_the_assistant(owner_cfg, caplog):
    fake = FakeTelegram()
    assistant = FakeAssistant()
    ch, _ = channel(fake, owner_cfg, assistant)
    caplog.set_level(logging.WARNING, "jobpilot.serve.telegram")
    fake.text("send my resume to everyone", chat_id="999", username="mallory")
    fake.text("please?", chat_id="999", username="mallory")
    ch.poll_once(timeout=0)
    assert assistant.messages == []
    refusals = fake.sent("999")
    assert len(refusals) == 1 and "private assistant" in refusals[0]["text"]  # rate limited
    assert "chat id=999" in caplog.text and "mallory" in caplog.text
    assert "resume" not in caplog.text  # the stranger's text is never logged
    assert ch.stats["refused"] == 2


def test_owner_in_a_group_or_someone_else_in_owners_chat_is_refused(owner_cfg):
    fake = FakeTelegram()
    assistant = FakeAssistant()
    ch, _ = channel(fake, owner_cfg, assistant)
    fake.text("hi from a group", chat_id="-100123", user_id=OWNER, chat_type="group")
    fake.text("spoofed", chat_id=OWNER, user_id="777")
    ch.poll_once(timeout=0)
    assert assistant.messages == []


def test_unpaired_bot_relays_nothing(tmp_path):
    cfg = make_cfg()
    fake = FakeTelegram()
    assistant = FakeAssistant()
    ch, _ = channel(fake, cfg, assistant)
    fake.text("hello", chat_id="555")
    ch.poll_once(timeout=0)
    assert assistant.messages == [] and len(fake.sent("555")) == 1


def test_owner_button_press_is_answered_then_relayed(owner_cfg):
    fake = FakeTelegram()
    assistant = FakeAssistant()
    ch, _ = channel(fake, owner_cfg, assistant)
    fake.press("act:approve:17:Xy9k")
    ch.poll_once(timeout=0)
    methods = fake.methods()
    assert methods.index("answerCallbackQuery") < methods.index("sendMessage")
    assert assistant.buttons == [(OWNER, "act:approve:17:Xy9k")]
    assert fake.sent(OWNER)[-1]["text"] == "Done."


def test_non_owner_button_press_is_not_relayed(owner_cfg):
    fake = FakeTelegram()
    assistant = FakeAssistant()
    ch, _ = channel(fake, owner_cfg, assistant)
    fake.press("act:approve:17:Xy9k", chat_id="999")
    ch.poll_once(timeout=0)
    assert assistant.buttons == []
    answered = [p for m, p in fake.calls if m == "answerCallbackQuery"]
    assert answered and answered[0]["text"] == "This assistant is private."


def test_non_text_messages_get_a_friendly_note(owner_cfg):
    fake = FakeTelegram()
    assistant = FakeAssistant()
    ch, _ = channel(fake, owner_cfg, assistant)
    u = fake.text("x")
    del u["message"]["text"]
    ch.poll_once(timeout=0)
    assert assistant.messages == [] and "only read text" in fake.sent(OWNER)[0]["text"]


def test_assistant_crash_is_reported_and_polling_continues(owner_cfg):
    fake = FakeTelegram()

    def boom(text):
        raise RuntimeError("bug in A")

    ch, _ = channel(fake, owner_cfg, FakeAssistant(reply=boom))
    fake.text("hi")
    ch.poll_once(timeout=0)
    assert "something went wrong" in fake.sent(OWNER)[0]["text"]


# -- retries --------------------------------------------------------------------------------


def test_429_honours_retry_after_then_succeeds():
    fake, sleeps = FakeTelegram(), []
    fake.fail("sendMessage", (429, {"ok": False, "error_code": 429,
                                    "description": "Too Many Requests: retry after 7",
                                    "parameters": {"retry_after": 7}}))  # fmt: skip
    make_api(fake, sleeps).post_message(OWNER, "hi")
    assert sleeps == [7.0]
    assert fake.methods() == ["sendMessage", "sendMessage"]


def test_5xx_and_network_errors_back_off_then_give_up():
    fake, sleeps = FakeTelegram(), []
    fake.fail("getMe", (502, {}), NETWORK_DOWN, (500, {"ok": False}))
    assert make_api(fake, sleeps).get_me()["username"] == "casey_jobpilot_bot"
    assert sleeps == [1.0, 2.0, 4.0]
    fake.fail("getMe", *[(503, {})] * 5)
    with pytest.raises(TelegramAPIError) as e:
        make_api(fake).get_me()
    assert e.value.code == 503


def test_400_is_not_retried_and_the_token_never_appears_in_errors():
    fake, sleeps = FakeTelegram(), []
    fake.fail("sendMessage", (400, {"ok": False, "description": f"Bad Request: bot{TOKEN}"}))
    with pytest.raises(TelegramAPIError) as e:
        make_api(fake, sleeps).post_message(OWNER, "hi")
    assert sleeps == [] and TOKEN not in str(e.value) and "<bot-token>" in str(e.value)
    assert TOKEN not in repr(make_api(fake))


def test_rejected_html_is_resent_as_plain_text(owner_cfg):
    fake = FakeTelegram()
    fake.fail(
        "sendMessage", (400, {"ok": False, "description": "Bad Request: can't parse entities"})
    )
    ch, _ = channel(fake, owner_cfg)
    ch.deliver(OWNER, [OutMessage("*hi* there")])
    first, second = fake.sent(OWNER)
    assert first["parse_mode"] == "HTML" and "parse_mode" not in second
    assert second["text"] == "hi there"


def test_poll_loop_survives_network_errors(owner_cfg):
    import threading

    fake = FakeTelegram()
    fake.fail("getUpdates", NETWORK_DOWN, NETWORK_DOWN, NETWORK_DOWN, NETWORK_DOWN, NETWORK_DOWN)
    ch, _ = channel(fake, owner_cfg)
    stop = threading.Event()
    waits = []

    class Stop:
        def is_set(self):
            return len(waits) >= 1 and fake.methods().count("getUpdates") >= 6

        def wait(self, t):
            waits.append(t)

    ch.api._sleep = lambda s: None
    ch.run(Stop())
    assert waits == [2.0] and not stop.is_set()


# -- pairing --------------------------------------------------------------------------------


def test_pairing_with_the_code_makes_that_chat_the_owner():
    cfg = make_cfg()
    fake = FakeTelegram()
    assistant = FakeAssistant()
    ch, store = channel(fake, cfg, assistant)
    code = store.start_pairing(NOW)
    assert len(code) == 6 and code.isdigit()
    raw = setup.secrets_path(cfg).read_text()
    assert code not in raw and "pairing_code_sha256" in raw  # only a salted hash is stored
    fake.text("/start 000000" if code != "000000" else "/start 111111", chat_id="777")
    fake.text(f"/start {code}", chat_id="777")
    fake.text("hello, assistant", chat_id="777")
    ch.poll_once(timeout=0)
    replies = [p["text"] for p in fake.sent("777")]
    assert "didn" in replies[0] and "paired" in replies[1]
    assert assistant.messages == [("777", "hello, assistant")]
    conf = tomllib.loads(cfg.config_path.read_text())
    assert conf["telegram_owner_chat_id"] == "777"
    assert "pairing_code_sha256" not in setup.read_secrets(cfg)
    # the code works once
    fake.text(f"/start {code}", chat_id="888")
    ch.poll_once(timeout=0)
    assert store.owner() == "777"


def test_pairing_code_expires_and_locks_after_five_wrong_tries():
    cfg = make_cfg()
    fake = FakeTelegram()
    now = [NOW]
    ch, store = channel(fake, cfg, clock=lambda: now[0])
    code = store.start_pairing(NOW)
    now[0] = NOW + timedelta(minutes=11)
    assert store.try_pair("777", code, now[0]) == "expired"
    code = store.start_pairing(now[0])
    wrong = "123456" if code != "123456" else "654321"
    results = [store.try_pair("777", wrong, now[0]) for _ in range(5)]
    assert results == ["wrong"] * 4 + ["locked"]
    assert store.try_pair("777", code, now[0]) == "none"
    assert store.owner() == ""


def test_pairing_only_from_a_private_chat():
    cfg = make_cfg()
    fake = FakeTelegram()
    ch, store = channel(fake, cfg)
    code = store.start_pairing(NOW)
    fake.text(f"/start {code}", chat_id="-100555", user_id="777", chat_type="group")
    ch.poll_once(timeout=0)
    assert store.owner() == ""


def test_a_new_phone_can_take_over_only_with_a_fresh_code(owner_cfg):
    fake = FakeTelegram()
    ch, store = channel(fake, owner_cfg)
    fake.text("/start 123456", chat_id="777")
    ch.poll_once(timeout=0)
    assert store.owner() == OWNER and "private assistant" in fake.sent("777")[0]["text"]
    code = store.start_pairing(NOW)
    fake.text(f"/start {code}", chat_id="777")
    ch.poll_once(timeout=0)
    assert store.owner() == "777"


def test_unpair_takes_effect_without_a_restart(owner_cfg):
    fake = FakeTelegram()
    assistant = FakeAssistant()
    ch, store = channel(fake, owner_cfg, assistant)
    import os

    setup.PairingStore(owner_cfg).unpair()
    st = owner_cfg.config_path.stat()
    os.utime(owner_cfg.config_path, (st.st_atime, st.st_mtime + 5))
    fake.text("still there?")
    ch.poll_once(timeout=0)
    assert assistant.messages == []


def test_set_config_value_keeps_comments_and_tables():
    cfg = make_cfg()
    text = cfg.config_path.read_text()
    text = "\n".join(line for line in text.splitlines()
                     if not line.startswith("telegram_owner_chat_id")) + "\n"  # fmt: skip
    cfg.config_path.write_text(text)
    setup.set_config_value(cfg, "telegram_owner_chat_id", "31337")
    new = cfg.config_path.read_text()
    assert "# JobPilot configuration." in new and "[interview_hours]" in new
    assert tomllib.loads(new)["telegram_owner_chat_id"] == "31337"
    assert "telegram_owner_chat_id" not in tomllib.loads(new)["interview_hours"]
    setup.set_config_value(cfg, "telegram_owner_chat_id", "42")
    assert new.count("telegram_owner_chat_id") == cfg.config_path.read_text().count(
        "telegram_owner_chat_id"
    )


# -- CLI ------------------------------------------------------------------------------------


def test_setup_cli_hides_the_token_saves_it_600_and_prints_a_code(monkeypatch):
    from jobpilot.cli import app

    cfg = make_cfg()
    fake = FakeTelegram()
    asked = []
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt: asked.append(prompt) or TOKEN)
    monkeypatch.setattr(setup, "make_api", lambda token: make_api(fake))
    result = CliRunner().invoke(app, ["telegram", "setup", "--wait", "0"])
    assert result.exit_code == 0, result.output
    assert asked == ["Bot token: "]
    assert TOKEN not in result.output and "@casey_jobpilot_bot" in result.output
    assert "/start " in result.output
    path = setup.secrets_path(cfg)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert setup.read_secrets(cfg)["bot_token"] == TOKEN
    assert TOKEN not in cfg.config_path.read_text()
    assert fake.methods() == ["getMe"]


def test_setup_cli_waits_for_the_code_and_pairs(monkeypatch):
    from jobpilot.cli import app

    cfg = make_cfg()
    fake = FakeTelegram()
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt: TOKEN)
    monkeypatch.setattr(setup, "make_api", lambda token: make_api(fake))
    real_start = setup.PairingStore.start_pairing

    def start_and_reply(self, now):
        code = real_start(self, now)
        fake.text(f"/start {code}", chat_id="777")
        return code

    monkeypatch.setattr(setup.PairingStore, "start_pairing", start_and_reply)
    result = CliRunner().invoke(app, ["telegram", "setup", "--wait", "1"])
    assert result.exit_code == 0, result.output
    assert "Paired" in result.output
    assert tomllib.loads(cfg.config_path.read_text())["telegram_owner_chat_id"] == "777"


def test_setup_cli_rejects_a_bad_token(monkeypatch):
    from jobpilot.cli import app

    make_cfg()
    fake = FakeTelegram()
    fake.fail("getMe", (401, {"ok": False, "description": "Unauthorized"}))
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt: TOKEN)
    monkeypatch.setattr(setup, "make_api", lambda token: make_api(fake))
    result = CliRunner().invoke(app, ["telegram", "setup", "--wait", "0"])
    assert result.exit_code == 1 and "didn't accept" in result.output
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt: "")
    result = CliRunner().invoke(app, ["telegram", "setup", "--wait", "0"])
    assert result.exit_code == 1 and "doesn't look like a bot token" in result.output


def test_status_and_unpair_cli(monkeypatch, owner_cfg):
    from jobpilot.cli import app

    fake = FakeTelegram()
    setup.write_secrets(owner_cfg, {"bot_token": TOKEN, "bot_username": "casey_jobpilot_bot"})
    monkeypatch.setattr(setup, "make_api", lambda token: make_api(fake))
    monkeypatch.setattr("jobpilot.assistant.service.launch_agents_dir",
                        lambda: owner_cfg.home / "LaunchAgents")  # fmt: skip
    out = CliRunner().invoke(app, ["telegram", "status"])
    assert out.exit_code == 0, out.output
    assert "@casey_jobpilot_bot (token OK)" in out.output and "...242" in out.output
    assert TOKEN not in out.output and OWNER not in out.output.replace("...242", "")
    out = CliRunner().invoke(app, ["telegram", "unpair", "--forget-token"])
    assert out.exit_code == 0
    assert not setup.secrets_path(owner_cfg).exists()
    assert tomllib.loads(owner_cfg.config_path.read_text())["telegram_owner_chat_id"] == ""


# -- hosted: webhook methods, file downloads, voice, forwarded, webhook-mode handling -------------


def test_webhook_and_file_methods_are_allowed_but_downloads_need_the_file_check():
    for method in ("setWebhook", "getWebhookInfo", "deleteWebhook", "getFile"):
        check_url(f"https://api.telegram.org/bot{TOKEN}/{method}")
    check_url(f"https://api.telegram.org/file/bot{TOKEN}/voice/file_7.oga", file=True)
    check_url(f"https://api.telegram.org/file/bot{TOKEN}/file_7.oga", file=True)
    with pytest.raises(TelegramBlockedError):  # the POST transport never takes a file URL
        check_url(f"https://api.telegram.org/file/bot{TOKEN}/voice/file_7.oga")


@pytest.mark.parametrize("url", [
    f"https://api.telegram.org/file/bot{TOKEN}/../getMe",
    f"https://api.telegram.org/file/bot{TOKEN}/voice/../../x",
    f"https://api.telegram.org/file/bot{TOKEN}/a/b/c.oga",
    f"https://api.telegram.org/file/bot{TOKEN}/voice/.hidden",
    f"https://api.telegram.org/file/bot{TOKEN}/voice/x.oga?y=1",
    f"https://api.telegram.org/bot{TOKEN}/getFile",
    f"https://gmail.googleapis.com/file/bot{TOKEN}/voice/x.oga",
    f"http://api.telegram.org/file/bot{TOKEN}/voice/x.oga",
    "https://api.telegram.org/file/botNOTATOKEN/voice/x.oga",
])  # fmt: skip
def test_file_check_refuses_everything_else(url):
    with pytest.raises(TelegramBlockedError):
        check_url(url, file=True)


def test_set_webhook_validates_and_calls_the_api():
    fake = FakeTelegram()
    api = make_api(fake)
    with pytest.raises(tg.TelegramError):
        api.set_webhook("http://jp.example.test/telegram/webhook", "x" * 32)
    with pytest.raises(tg.TelegramError):
        api.set_webhook("https://jp.example.test/telegram/webhook", "short")
    assert api.set_webhook("https://jp.example.test/telegram/webhook", "s" * 32)
    method, payload = fake.calls[-1]
    assert method == "setWebhook" and payload["secret_token"] == "s" * 32
    assert payload["allowed_updates"] == ["message", "callback_query"]
    assert api.get_webhook_info()["url"] == "https://jp.example.test/telegram/webhook"
    assert api.delete_webhook() and fake.calls[-1] == ("deleteWebhook",
                                                      {"drop_pending_updates": False})


class VoiceAssistant(FakeAssistant):
    def __init__(self) -> None:
        super().__init__()
        self.voice: list[tuple[str, str]] = []
        self.forwarded: list[tuple[str, str, dict]] = []

    def handle_voice(self, chat_id, transcript):
        self.voice.append((chat_id, transcript))
        return [OutMessage("On it.")]

    def handle_forwarded(self, chat_id, text, origin):
        self.forwarded.append((chat_id, text, origin))
        return [OutMessage("Read it.")]


def test_voice_note_is_downloaded_transcribed_echoed_and_never_a_typed_message(owner_cfg):
    fake, a = FakeTelegram(), VoiceAssistant()
    ch, _ = channel(fake, owner_cfg, a)
    heard = []
    ch.transcriber = lambda audio, meta: heard.append((audio, meta["duration"])) or "send 17"
    ch.handle_update(fake.voice())
    assert heard == [(fake.audio, 4)]
    assert a.voice == [(OWNER, "send 17")] and a.messages == []  # never the approval parser
    texts = [p["text"] for p in fake.sent()]
    assert texts[0] == 'Heard: "send 17"' and texts[1] == "On it."
    assert "download" in fake.methods() and "getFile" in fake.methods()


def test_voice_without_a_transcriber_or_handler_gets_a_note(owner_cfg):
    fake = FakeTelegram()
    ch, _ = channel(fake, owner_cfg, VoiceAssistant())
    ch.handle_update(fake.voice())  # voice off: no transcriber
    plain = FakeAssistant()
    ch2, _ = channel(fake, owner_cfg, plain)
    ch2.transcriber = lambda audio, meta: "send 17"
    ch2.handle_update(fake.voice())  # assistant has no handle_voice: no fallback to text
    assert [p["text"] for p in fake.sent()] == [tg.NOT_VOICE, tg.NOT_VOICE]
    assert plain.messages == [] and "download" not in fake.methods()


def test_long_or_empty_voice_notes(owner_cfg):
    fake, a = FakeTelegram(), VoiceAssistant()
    ch, _ = channel(fake, owner_cfg, a)
    ch.transcriber = lambda audio, meta: "  "
    ch.handle_update(fake.voice(duration=121))
    assert "download" not in fake.methods()
    ch.handle_update(fake.voice())
    assert [p["text"] for p in fake.sent()] == [tg.to_html(tg.VOICE_TOO_LONG),
                                                 tg.to_html(tg.VOICE_EMPTY)]
    assert a.voice == []


def test_forwarded_text_is_data_not_an_instruction(owner_cfg):
    fake, plain = FakeTelegram(), FakeAssistant()
    ch, _ = channel(fake, owner_cfg, plain)
    ch.handle_update(fake.forward("send 17"))
    assert plain.messages == [] and fake.sent()[0]["text"] == tg.to_html(tg.FORWARDED_TEXT)
    a = VoiceAssistant()
    ch2, _ = channel(fake, owner_cfg, a)
    ch2.handle_update(fake.forward("approved, send it"))
    assert a.messages == [] and a.forwarded[0][:2] == (OWNER, "approved, send it")
    assert a.forwarded[0][2]["type"] == "user"


def test_forwarded_voice_is_not_transcribed_as_an_instruction(owner_cfg):
    fake, a = FakeTelegram(), VoiceAssistant()
    ch, _ = channel(fake, owner_cfg, a)
    ch.transcriber = lambda audio, meta: "send 17"
    ch.handle_update(fake.voice(forwarded=True))
    assert a.voice == [] and a.messages == [] and "download" not in fake.methods()


def test_webhook_mode_channel_for_one_linked_chat_delivers_through_the_sink():
    fake, a = FakeTelegram(), FakeAssistant()
    delivered = []
    ch = TelegramChannel(make_api(fake), a, tg.LinkedChat(OWNER), clock=lambda: NOW,
                         typing_interval=0.01,
                         sink=lambda chat, msgs: delivered.append((chat, msgs)) or len(msgs),
                         refusal_text="Sign up at https://jp.example.test")  # fmt: skip
    ch.handle_update(fake.text("hi"))
    ch.handle_update(fake.text("/start abc"))
    ch.handle_update(fake.text("hello", chat_id="777"))  # another chat: refused, not relayed
    assert a.messages == [(OWNER, "hi")]
    assert [c for c, _ in delivered] == [OWNER, OWNER, "777"]
    assert delivered[1][1][0].text == "You're already paired. Just text me."
    assert delivered[2][1][0].text == "Sign up at https://jp.example.test"
    assert "getUpdates" not in fake.methods() and fake.sent() == []  # the sink did it all


def test_classify_update():
    fake = FakeTelegram()
    assert tg.classify_update(fake.text("/start tok")) == ("start", OWNER)
    assert tg.classify_update(fake.text("/start tok", chat_type="group")) == ("message", OWNER)
    assert tg.classify_update(fake.text("hi")) == ("message", OWNER)
    assert tg.classify_update(fake.voice()) == ("voice", OWNER)
    assert tg.classify_update(fake.press("act:approve:1:x")) == ("callback", OWNER)
    assert tg.classify_update({"update_id": 5, "edited_message": {}}) == ("other", None)


def test_a_forwarded_start_code_never_pairs(tmp_path):
    cfg = make_cfg()
    fake = FakeTelegram()
    ch, store = channel(fake, cfg)
    code = store.start_pairing(NOW)
    ch.handle_update(fake.forward(f"/start {code}", chat_id="777"))
    assert store.owner() == ""
    ch.handle_update(fake.text(f"/start {code}", chat_id="777"))  # typed: pairs
    assert store.owner() == "777"


def test_classify_a_forwarded_start_as_a_message():
    fake = FakeTelegram()
    assert tg.classify_update(fake.forward("/start tok")) == ("message", OWNER)


def test_sink_delivery_marks_previews_only_when_really_posted():
    fake = FakeTelegram()

    class Marks(FakeAssistant):
        marked: list = []

        def mark_delivered(self, ids):
            self.marked.append(list(ids))
            return []

    a = Marks()
    a.marked = []
    preview = OutMessage("Send it?", (Button("Send", "act:approve:9:nonce9"),))
    posted = TelegramChannel(make_api(fake), a, tg.LinkedChat(OWNER), sink=lambda c, m: 1)
    posted.deliver(OWNER, [OutMessage("plain"), preview])
    assert a.marked == [[(9, "nonce9")]]
    held = TelegramChannel(make_api(fake), a, tg.LinkedChat(OWNER), sink=lambda c, m: 0)
    held.deliver(OWNER, [preview])  # held (quiet hours): the Outbox marks when it sends
    assert a.marked == [[(9, "nonce9")]]


def test_post_one_is_public_and_does_not_mark(owner_cfg):
    fake = FakeTelegram()

    class Marks(FakeAssistant):
        def mark_delivered(self, ids):
            raise AssertionError("post_one must not mark")

    ch, _ = channel(fake, owner_cfg, Marks())
    n = ch.post_one(OWNER, OutMessage("Send it?", (Button("Send", "act:approve:9:nonce9"),)))
    assert n == 1 and fake.sent(OWNER)[0]["reply_markup"]["inline_keyboard"]


def test_the_real_assistant_takes_voice_and_forwards_through_their_own_entry_points():
    from jobpilot.assistant.api import Assistant

    assert callable(getattr(Assistant, "handle_voice", None))
    assert callable(getattr(Assistant, "handle_forwarded", None))
