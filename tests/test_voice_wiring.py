"""Voice accuracy wired into production (local single-user): the Telegram channel biases
the transcriber with the owner's own contacts, the Assistant matches names against its own
DB, the local service turns voice on, and a transcript still never approves anything."""

from __future__ import annotations

import json

from assistant_helpers import CHAT, World, text_response
from phase2_helpers import make_cfg
from telegram_fakes import OWNER, FakeTelegram
from test_telegram import VoiceAssistant, channel

from jobpilot import voice
from jobpilot.assistant.approval import parse_typed
from jobpilot.assistant.service import OwnerBoundAssistant


def seed_senders(conn, senders):
    for i, frm in enumerate(senders):
        res = {"id": f"m{i}", "threadId": f"t{i}", "labelIds": ["INBOX"], "snippet": "",
               "internalDate": str(1000 + i),
               "payload": {"mimeType": "text/plain", "body": {"data": "", "size": 0},
                           "headers": [{"name": "From", "value": frm},
                                       {"name": "Subject", "value": "hi"},
                                       {"name": "Date",
                                        "value": "Mon, 26 Oct 2026 10:00:00 +0000"}]}}  # fmt: skip
        conn.execute("INSERT INTO message_cache (message_id, thread_id, history_id, internal_date,"
                     " format, data, fetched_at) VALUES (?, ?, '', ?, 'full', ?, 'x')",
                     (res["id"], res["threadId"], 1000 + i, json.dumps(res)))  # fmt: skip
    conn.commit()


def _last_user_text(w):
    last = w.transport.requests[-1]["messages"][-1]["content"]
    return [b.get("text") for b in last if b.get("type") == "text"]


def test_assistant_matches_a_heard_name_to_its_own_contacts(tmp_path):
    w = World(tmp_path)
    seed_senders(w.asst.tracker.conn, ["Sofia Alvarez <s@x.example>", "Marcus Webb <m@x.example>"])
    assert set(w.asst.voice_contacts()) == {"Sofia Alvarez", "Marcus Webb"}
    w.script(text_response("Looking for 15 minutes with Sofia."))
    w.asst.handle_voice(CHAT, "Book 15 minutes with Sophia tomorrow")
    assert "(voice note) Book 15 minutes with Sofia tomorrow" in _last_user_text(w)
    w.script(text_response("ok"))
    w.asst.handle_voice(CHAT, "Replied to Marcus")  # the verb slip on the first word
    assert "(voice note) Reply to Marcus" in _last_user_text(w)
    w.asst.close()


def test_ordinary_words_reach_the_model_as_heard_and_corrections_are_echoed(tmp_path):
    """Final review S1: with contacts Sandy and Lance, "send" and "lunch" stayed words
    only in the echo while the model got "Sandy" / "Lance". Now they are never rewritten,
    and any change that is made is told to the user before the reply."""
    w = World(tmp_path)
    seed_senders(w.asst.tracker.conn, ["Sandy Brooks <s@x.example>", "Lance Hill <l@x.example>"])
    for said in ("Remind me to send the deck to Riley", "Find time for lunch with Marcus"):
        w.script(text_response("ok"))
        out = w.asst.handle_voice(CHAT, said)
        assert f"(voice note) {said}" in _last_user_text(w)
        assert "I took that as" not in w.text(out)
    w.script(text_response("Looking for a slot with Sandy."))
    out = w.asst.handle_voice(CHAT, "Find time with Sandi on Friday")
    assert "(voice note) Find time with Sandy on Friday" in _last_user_text(w)
    assert out[0].text.startswith('I took that as: "Find time with Sandy on Friday"')
    assert "Sandi → Sandy" in out[0].text and "Looking for a slot" in w.text(out[1:])
    w.asst.close()


def test_an_ambiguous_name_is_left_as_heard_and_asked(tmp_path):
    w = World(tmp_path)
    seed_senders(w.asst.tracker.conn,
                 ["Sofia Alvarez <s@x.example>", "Sophie Martin <m@x.example>"])  # fmt: skip
    calls = len(w.transport.requests)
    out = w.asst.handle_voice(CHAT, "Book 15 minutes with Sophia tomorrow")
    said = w.text(out)
    assert "Who did you mean?" in said and "Sophia: Sofia or Sophie" in said
    assert len(w.transport.requests) == calls  # nothing done until the user says who
    w.asst.close()


def test_contacts_never_turn_a_transcript_into_an_approval(tmp_path):
    w = World(tmp_path)
    seed_senders(w.asst.tracker.conn, ["Sendy Seventeen <s@x.example>", "Cancel Ito <c@x.example>"])
    calls = len(w.transport.requests)
    for said in ("send 17", "send it", "cancel 3", "Send 17."):
        out = w.asst.handle_voice(CHAT, said)
        assert "Voice notes can't approve anything" in w.text(out)
    assert len(w.transport.requests) == calls and w.sent() == []
    vi = voice.from_voice(voice.Transcript("send 17", 3.0), contacts=w.asst.voice_contacts())
    assert parse_typed(vi.text) is None
    w.asst.close()


def test_forwarded_voice_gets_no_name_correction(tmp_path):
    w = World(tmp_path)
    seed_senders(w.asst.tracker.conn, ["Sofia Alvarez <s@x.example>"])
    w.script(text_response("That's a forwarded note."))
    w.asst.handle_voice(CHAT, "meet with Sophia", forwarded=True, forward_from="X")
    assert "Sophia" in json.dumps(w.transport.requests[-1]["messages"][-1])
    w.asst.close()


class ContactsAssistant(VoiceAssistant):
    def __init__(self, names):
        super().__init__()
        self.names = names

    def voice_contacts(self):
        return self.names


class FakeVoiceNotes:
    takes_contacts = True

    def __init__(self):
        self.calls = []

    def __call__(self, audio, meta, *, contacts=()):
        self.calls.append(tuple(contacts))
        return "Book 15 minutes with Sophia tomorrow"


def test_channel_biases_the_transcriber_with_the_owners_contacts():
    cfg = make_cfg(telegram_owner_chat_id=OWNER)
    fake, a = FakeTelegram(), ContactsAssistant(("Sofia Alvarez",))
    ch, _ = channel(fake, cfg, a)
    ch.transcriber = FakeVoiceNotes()
    ch.handle_update(fake.voice())
    assert ch.transcriber.calls == [("Sofia Alvarez",)]
    assert a.voice == [(OWNER, "Book 15 minutes with Sophia tomorrow")] and a.messages == []
    # an assistant without contacts: the transcriber still runs, with none
    fake2, b = FakeTelegram(), VoiceAssistant()
    ch2, _ = channel(fake2, cfg, b)
    ch2.transcriber = FakeVoiceNotes()
    ch2.handle_update(fake2.voice())
    assert ch2.transcriber.calls == [()] and len(b.voice) == 1


def test_local_service_relays_voice_to_the_owners_assistant(tmp_path):
    seen = []

    class A:
        def __init__(self, cfg):
            self.cfg = cfg

        def handle_voice(self, chat_id, transcript):
            seen.append((self.cfg.telegram_owner_chat_id, chat_id, transcript))
            return []

        def voice_contacts(self):
            return ("Sofia Alvarez",)

    owner = OwnerBoundAssistant(make_cfg(), A, lambda: OWNER)
    owner.handle_voice(OWNER, "set up a call")
    assert seen == [(OWNER, OWNER, "set up a call")]
    assert owner.voice_contacts() == ("Sofia Alvarez",)


class _Audio:
    dtype = "float32"  # already decoded: VoiceNotes skips the decoder


class _Model:
    def __init__(self, transcript):
        self.transcript, self.calls = transcript, []

    def __call__(self, audio, *, contacts=None):
        self.calls.append(contacts)
        return self.transcript


def test_voice_notes_passes_names_per_note_and_drops_what_was_not_heard():
    m = _Model(voice.Transcript("  Book 15  minutes with Sofia ", 3.0, 0.1, -0.3))
    notes = voice.VoiceNotes(transcriber=m)
    assert notes(_Audio(), {}, contacts=["Sofia Alvarez"]) == "Book 15 minutes with Sofia"
    assert notes(_Audio(), {}) == "Book 15 minutes with Sofia"
    assert m.calls == [("Sofia Alvarez",), ()]  # never carried over to the next note
    assert voice.VoiceNotes(transcriber=_Model(voice.Transcript("uh", 3.0, 0.9))
                            )(_Audio(), {}) == ""  # fmt: skip
    assert voice.VoiceNotes(transcriber=_Model(voice.Transcript("x y", 3.0, 0.1, -2.0))
                            )(_Audio(), {}) == ""  # fmt: skip


def test_decoder_context_is_per_call():
    ctx_a = voice.decoder_context(("Sofia Alvarez",))
    ctx_b = voice.decoder_context(("Marcus Webb",))
    assert "Sofia" in ctx_a["initial_prompt"] and "Sofia" not in ctx_b["initial_prompt"]
    assert "Sofia" not in ctx_b["hotwords"]
