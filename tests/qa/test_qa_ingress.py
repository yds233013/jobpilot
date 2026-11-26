"""QA red team, part 1c: ingress edge cases around linking and replays."""

from __future__ import annotations

import pytest

from jobpilot.hosted import linking


@pytest.fixture
def world(tmp_path, monkeypatch):
    from test_worker import World

    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s" * 32)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jobpilot.test")
    w = World(tmp_path, n=1)
    yield w
    w.close()


def _new_user(w):
    w.control.add_invite("new@x.com", invited_by="qa", now=w.clock())
    uid = w.control.upsert_user("new@x.com", timezone="UTC", daily_usd_cap=5,
                                now=w.clock()).user_id  # fmt: skip
    from jobpilot.hosted.worker import materialize_home

    materialize_home(w.control, uid, w.root)
    return uid, linking.issue_link_token(w.control, uid, "telegram_link", now=w.clock())


def test_a_text_right_after_start_is_not_answered_as_a_stranger(world):
    w = world
    uid, token = _new_user(w)
    chat = "8800"
    for text in (f"/start {token}", "hi! what can you do?"):
        assert linking.store_update(w.control, w.fake.text(text, chat_id=chat), now=w.clock())
    w.drain()
    texts = w.sent_texts(chat)
    assert w.control.chat_id_for(uid) == chat
    assert texts and texts[0].startswith("Hi, welcome to JobPilot!"), texts
    assert not any("friends-only beta" in t for t in texts), texts


def test_replayed_start_after_success_does_not_relink_or_double_welcome_another_chat(world):
    w = world
    uid, token = _new_user(w)
    up = w.fake.text(f"/start {token}", chat_id="8801")
    linking.store_update(w.control, up, now=w.clock())
    w.drain()
    assert not linking.store_update(w.control, up, now=w.clock())  # Telegram retry: deduped
    other = w.fake.text(f"/start {token}", chat_id="8802")  # the link reused elsewhere
    linking.store_update(w.control, other, now=w.clock())
    w.drain()
    assert w.control.chat_id_for(uid) == "8801"
    assert len([t for t in w.sent_texts("8801") if t.startswith("Hi, welcome to JobPilot!")]) == 1
    assert "expired or was already used" in w.sent_texts("8802")[0]


def test_an_edited_message_saying_send_1_is_never_handled(world):
    w = world
    a = w.users[0]
    up = w.fake.text("send 1", chat_id=w.chats[a])
    up["edited_message"] = up.pop("message")
    assert linking.store_update(w.control, up, now=w.clock())
    w.drain()
    assert w.calls == []


def test_a_group_chat_message_from_the_owner_is_not_their_chat(world):
    w = world
    a = w.users[0]
    up = w.fake.text("send 1", chat_id="-100123", user_id=w.chats[a], chat_type="group")
    linking.store_update(w.control, up, now=w.clock())
    w.drain()
    assert w.calls == [] and w.sent_texts("-100123") == []
