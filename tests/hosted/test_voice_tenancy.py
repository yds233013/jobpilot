"""Hosted voice notes: the decoder hints and name matching use ONLY the current tenant's
own contacts (their own DB, read through the tenancy contextvar), never another user's;
and a transcript still never approves anything."""

from __future__ import annotations

import json
import threading

import pytest
from test_worker import World, guards, hosted  # noqa: F401 - the fixtures, used below

from jobpilot.assistant.api import Assistant, OutMessage
from jobpilot.hosted import linking
from jobpilot.hosted.tenancy import TenantMismatch, open_tenant, tenant_scope
from jobpilot.hosted.worker import _TenantVoice

ALICE_SENDERS = ("Sofia Alvarez <sofia@alice.example>", "Priya Raman <priya@alice.example>")
BOB_SENDERS = ("Sophie Martin <sophie@bob.example>", "Marcus Webb <marcus@bob.example>")
DATE = "Mon, 26 Oct 2026 10:00:00 +0000"
HEARD = "Book 15 minutes with Sophia tomorrow"


class RecordingAssistant(Assistant):
    """The real Assistant (voice path, owner check, name matching from its own DB) with the
    model turn replaced by a recorder."""

    seen: list = []
    lock = threading.Lock()

    def __init__(self, cfg):
        super().__init__(cfg, tracker_path=cfg.db_path, llm=object())
        self.uid = cfg.home.name

    def _handle_message(self, chat_id, text, *, approvals=True):
        with self.lock:
            self.seen.append((self.uid, text, approvals))
        return [OutMessage("ok")]


class FakeVoiceNotes:
    """A contacts-aware transcriber (like voice.VoiceNotes) recording the names it got."""

    takes_contacts = True

    def __init__(self, heard=HEARD):
        self.heard, self.calls = heard, []

    def __call__(self, audio, meta, *, contacts=()):
        self.calls.append(tuple(contacts))
        return self.heard


def _seed_senders(control, root, uid, senders):
    ctx = open_tenant(uid, control=control, root=root)
    with tenant_scope(ctx):
        a = Assistant(ctx.cfg, tracker_path=ctx.cfg.db_path, llm=object())  # creates the schema
        try:
            for i, frm in enumerate(senders):
                res = {"id": f"{uid}m{i}", "threadId": f"t{i}", "labelIds": ["INBOX"],
                       "snippet": "", "internalDate": str(1000 + i),
                       "payload": {"mimeType": "text/plain", "body": {"data": "", "size": 0},
                                   "headers": [{"name": "From", "value": frm},
                                               {"name": "Subject", "value": "hi"},
                                               {"name": "Date", "value": DATE}]}}  # fmt: skip
                a.tracker.conn.execute(
                    "INSERT INTO message_cache (message_id, thread_id, history_id, internal_date,"
                    " format, data, fetched_at) VALUES (?, ?, '', ?, 'full', ?, 'x')",
                    (res["id"], res["threadId"], 1000 + i, json.dumps(res)))  # fmt: skip
            a.tracker.conn.commit()
        finally:
            a.close()


@pytest.fixture
def voice_world(hosted, guards):  # noqa: F811
    RecordingAssistant.seen = []
    fake = FakeVoiceNotes()
    w = World(hosted, n=2, assistant_factory=RecordingAssistant, transcriber=fake)
    guards(w.control)
    alice, bob = w.users
    _seed_senders(w.control, hosted, alice, ALICE_SENDERS)
    _seed_senders(w.control, hosted, bob, BOB_SENDERS)
    yield w, fake, alice, bob
    w.close()


def _voice(w, uid):
    update = w.fake.voice(chat_id=w.chats[uid])
    assert linking.store_update(w.control, update, now=w.clock())


def test_user_a_contacts_never_reach_user_b_transcription(voice_world):
    w, fake, alice, bob = voice_world
    _voice(w, alice)
    w.drain()
    _voice(w, bob)
    w.drain()
    _voice(w, alice)
    w.drain()
    alice_names = {"Sofia Alvarez", "Priya Raman"}
    bob_names = {"Sophie Martin", "Marcus Webb"}
    # the decoder hints of each note: that tenant's own senders, and only theirs
    assert [set(c) for c in fake.calls] == [alice_names, bob_names, alice_names]
    # name matching used the same tenant's names: Sophia -> Sofia for Alice, Sophie for Bob
    seen = {(uid, text) for uid, text, _ in RecordingAssistant.seen}
    assert seen == {(alice, "(voice note) Book 15 minutes with Sofia tomorrow"),
                    (bob, "(voice note) Book 15 minutes with Sophie tomorrow")}  # fmt: skip
    assert all(approvals is False for *_, approvals in RecordingAssistant.seen)
    bob_text = " ".join(t for u, t, _ in RecordingAssistant.seen if u == bob)
    assert not any(n.split()[0] in bob_text for n in alice_names)
    # and the Heard: echo went to each user's own chat only
    assert any("Heard:" in t for t in w.sent_texts(w.chats[alice]))
    assert any("Heard:" in t for t in w.sent_texts(w.chats[bob]))


def test_a_transcript_still_never_approves_in_hosted(voice_world):
    w, fake, alice, _ = voice_world
    fake.heard = "send 17"
    _voice(w, alice)
    w.drain()
    texts = w.sent_texts(w.chats[alice])
    assert any("can't approve" in t for t in texts)
    assert RecordingAssistant.seen == []  # deterministic hint: no model turn at all


def test_tenant_voice_reads_only_the_scoped_tenant_and_ignores_passed_names(voice_world):
    w, fake, alice, bob = voice_world
    a_ctx = open_tenant(alice, control=w.control, root=w.root)
    b_ctx = open_tenant(bob, control=w.control, root=w.root)
    tv = _TenantVoice(fake, a_ctx)
    with pytest.raises(TenantMismatch):
        tv(b"x", {})  # no tenant scope at all
    with tenant_scope(b_ctx), pytest.raises(TenantMismatch):
        tv(b"x", {})  # Bob's scope: Alice's transcriber refuses
    with tenant_scope(a_ctx):
        tv(b"x", {}, contacts=("Marcus Webb",))  # names passed in are ignored
    assert set(fake.calls[-1]) == {"Sofia Alvarez", "Priya Raman"}
    assert len(fake.calls) == 1
