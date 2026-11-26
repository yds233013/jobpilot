"""iMessage channel, with fakes only: a throwaway chat.db-shaped SQLite file and a fake
osascript runner. Nothing here reads the real ~/Library/Messages/chat.db or runs
osascript (a guard fixture fails the test if either is attempted)."""

from __future__ import annotations

import sqlite3
import subprocess
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from assistant_helpers import World, propose_reply, text_response

from jobpilot.assistant.api import Button, OutMessage
from jobpilot.assistant.channels import imessage, osascript
from jobpilot.assistant.channels.imessage import (
    CHAT_DB,
    IMESSAGE_CHAT_ID,
    ChatDB,
    IMessageChannel,
    IMessagePermissionError,
    Messenger,
    decode_attributed_body,
    menu_for,
    normalize_handle,
    permission_problems,
    plain,
)
from jobpilot.errors import ConfigError

OWNER = "+14155550100"
_REAL_RUN = subprocess.run  # the autouse guard below patches subprocess.run


@pytest.fixture(autouse=True)
def never_real(monkeypatch):
    """No test may run osascript or open the real chat.db."""

    def no_osascript(*a, **k):
        raise AssertionError("a test tried to run osascript")

    monkeypatch.setattr(osascript.subprocess, "run", no_osascript)
    real_connect = sqlite3.connect

    def checked_connect(database, *a, **k):
        if "Library/Messages" in str(database):
            raise AssertionError("a test tried to open the real chat.db")
        return real_connect(database, *a, **k)

    monkeypatch.setattr(sqlite3, "connect", checked_connect)


class FakeChatDB:
    """A file with the parts of chat.db's schema the channel reads."""

    def __init__(self, path):
        self.path = path
        c = sqlite3.connect(path)
        c.executescript("""
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, style INTEGER);
            CREATE TABLE message (ROWID INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT,
                attributedBody BLOB, associated_message_type INTEGER DEFAULT 0,
                date INTEGER, is_from_me INTEGER, service TEXT, handle_id INTEGER);
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            INSERT INTO handle VALUES (1, '+14155550100', 'iMessage');
            INSERT INTO handle VALUES (2, '+14155559999', 'iMessage');
            INSERT INTO chat VALUES (1, 45);
            INSERT INTO chat VALUES (2, 43);
            INSERT INTO chat VALUES (3, 45);
        """)
        c.commit()
        c.close()

    def add(self, text=None, *, handle=1, chat=1, from_me=0, service="iMessage", body=None,
            assoc=0):  # fmt: skip
        c = sqlite3.connect(self.path)
        cur = c.execute("INSERT INTO message (text, attributedBody, associated_message_type, date,"
                        " is_from_me, service, handle_id) VALUES (?,?,?,?,?,?,?)",
                        (text, body, assoc, 783_000_000_000_000_000, from_me, service, handle))
        c.execute("INSERT INTO chat_message_join VALUES (?, ?)", (chat, cur.lastrowid))
        c.commit()
        c.close()
        return cur.lastrowid


class FakeRunner:
    def __init__(self, fail=None):
        self.posts: list[tuple[str, str]] = []
        self.files: list[tuple[str, str]] = []
        self.fail = fail  # (rc, stderr)
        self.calls = 0

    def _done(self):
        self.calls += 1
        return (self.fail[0], "", self.fail[1]) if self.fail else None

    def text(self, handle, text):
        if failed := self._done():
            return failed
        self.posts.append((text, handle))
        return 0, "", ""

    def png(self, handle, path):
        if failed := self._done():
            return failed
        self.files.append((path, handle))
        return 0, "", ""

    def probe(self):
        return self._done() or (0, "1\n", "")  # one iMessage account

    def messenger(self, handle=OWNER):
        return Messenger(handle, text_sender=self.text, png_sender=self.png, prober=self.probe)


class FakeAssistant:
    def __init__(self, replies=None):
        self.messages, self.buttons, self.marked = [], [], []
        self.replies = replies or (lambda kind, x: [OutMessage(f"echo {x}")])

    def handle_message(self, chat_id, text):
        self.messages.append((chat_id, text))
        return self.replies("msg", text)

    def handle_button(self, chat_id, data):
        self.buttons.append((chat_id, data))
        return self.replies("btn", data)

    def mark_delivered(self, ids):
        self.marked.append(list(ids))
        return [i for i, _ in ids]


def channel(tmp_path, assistant=None, runner=None):
    db = FakeChatDB(tmp_path / "chat.db")
    runner = runner or FakeRunner()
    ch = IMessageChannel(assistant or FakeAssistant(), ChatDB(OWNER, path=db.path),
                         runner.messenger(),
                         state_path=tmp_path / "state.json")  # fmt: skip
    return ch, db, runner


PREVIEW = OutMessage("*To:* priya@acme.com\nI'm in!",
                     (Button("Send email", "act:approve:7:Nonce1"),
                      Button("Cancel", "act:cancel:7:Nonce1")))  # fmt: skip


# -- handles, decoding, text ----------------------------------------------------------------


@pytest.mark.parametrize("raw,want", [
    ("+1 (415) 555-0100", "+14155550100"), ("415-555-0100", "+14155550100"),
    ("+44 20 7946 0958", "+442079460958"), ("Owner@iCloud.com", "owner@icloud.com"),
    ("not a handle", ""), ("", ""), ("12", ""),
])  # fmt: skip
def test_normalize_handle(raw, want):
    assert normalize_handle(raw) == want


def test_no_handle_no_chatdb(tmp_path):
    with pytest.raises(ConfigError):
        ChatDB("", path=tmp_path / "x.db")


def _typedstream(text: str) -> bytes:
    data = text.encode()
    n = len(data)
    size = bytes([n]) if n < 0x80 else b"\x81" + n.to_bytes(2, "little")
    return b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00" \
        b"\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+" + size + data \
        + b"\x86\x84\x02iI\x01"  # fmt: skip


@pytest.mark.parametrize("text", ["send 7", "hi", "é ünïcode ✓", "x" * 300])
def test_decode_attributed_body(text):
    assert decode_attributed_body(_typedstream(text)) == text


def test_decode_attributed_body_garbage():
    assert decode_attributed_body(None) is None
    assert decode_attributed_body(b"nothing here") is None
    assert decode_attributed_body(b"NSString\x01\x94\x84\x01+\x7fshort") is None


def test_plain_strips_light_markdown():
    assert plain("*To:* `a@b.com` _soon_ \\*literal\\*") == "To: a@b.com soon *literal*"


def test_menu_for_preview_and_other_buttons():
    line, keys = menu_for(PREVIEW.buttons)
    assert line == "Reply 1 to send email, 2 to edit, 3 to cancel."
    assert keys["1"].data.startswith("act:approve:") and keys["3"].data.startswith("act:cancel:")
    line, keys = menu_for((Button("Remember it", "cfm:abcdefgh12"),))
    assert line == "Reply 1 for Remember it." and keys["1"].data == "cfm:abcdefgh12"


# -- reading chat.db ------------------------------------------------------------------------


def test_reads_only_the_owner_in_one_to_one_imessage(tmp_path):
    db = FakeChatDB(tmp_path / "chat.db")
    ok = db.add("hello")
    db.add("from someone else", handle=2)
    db.add("in a group chat", chat=2)
    db.add("my own outgoing", from_me=1)
    db.add("an SMS (spoofable)", service="SMS")
    tap = db.add("Liked “hello”", assoc=2000)
    body = db.add(None, body=_typedstream("from attributedBody"))
    att = db.add("￼")
    got = ChatDB("(415) 555-0100", path=db.path).new_messages(0)
    assert [m.rowid for m in got] == [ok, tap, body, att]
    assert got[0].text == "hello" and got[1].reaction and got[2].text == "from attributedBody"
    assert got[3].text is None
    assert isinstance(got[0].at, datetime)
    assert ChatDB(OWNER, path=db.path).new_messages(body) == got[3:]


def test_chatdb_is_opened_read_only(tmp_path):
    db = FakeChatDB(tmp_path / "chat.db")
    seen = []
    real = sqlite3.connect

    def spy(database, *a, **k):
        seen.append((database, k.get("uri")))
        return real(database, *a, **k)

    reader = ChatDB(OWNER, path=db.path, connect=spy)
    reader.latest_rowid()
    assert seen and all(d.endswith("?mode=ro") and uri for d, uri in seen)
    conn = real(f"file:{db.path}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("INSERT INTO handle VALUES (9, 'x', 'y')")
    conn.close()


def test_missing_full_disk_access_gives_instructions(tmp_path):
    def denied(*a, **k):
        raise sqlite3.OperationalError("unable to open database file")

    reader = ChatDB(OWNER, path=tmp_path / "chat.db", connect=denied)
    with pytest.raises(IMessagePermissionError) as e:
        reader.latest_rowid()
    assert "Full Disk Access" in str(e.value) and "System Settings" in str(e.value)


def test_missing_automation_and_not_signed_in(tmp_path):
    db = FakeChatDB(tmp_path / "chat.db")
    m = FakeRunner(fail=(1, "execution error: Not authorized to send "
                            "Apple events to Messages. (-1743)")).messenger()
    with pytest.raises(IMessagePermissionError, match="Automation"):
        m.post("hi")
    problems = permission_problems(ChatDB(OWNER, path=db.path), m)
    assert len(problems) == 1 and "Automation" in problems[0]
    none = Messenger(OWNER, text_sender=None, png_sender=None, prober=lambda: (0, "0\n", ""))
    assert "sign in" in permission_problems(ChatDB(OWNER, path=db.path), none)[0]
    good = FakeRunner().messenger()
    assert permission_problems(ChatDB(OWNER, path=db.path), good) == []


def test_post_passes_text_as_an_argument_not_script(tmp_path):
    r = FakeRunner()
    evil = 'hi" & (do shell script "rm -rf ~") & "'
    r.messenger().post(evil)
    assert r.posts == [(evil, OWNER)]
    assert all("rm -rf" not in line for line in osascript.TEXT_SCRIPT)


# -- the channel ----------------------------------------------------------------------------


def test_first_poll_starts_after_history(tmp_path):
    ch, db, runner = channel(tmp_path)
    db.add("old message, before JobPilot started")
    assert ch.poll_once() == 0 and ch.assistant.messages == []
    db.add("what's new?")
    ch.poll_once()
    assert ch.assistant.messages == [(IMESSAGE_CHAT_ID, "what's new?")]
    assert runner.posts == [("echo what's new?", OWNER)]
    # the cursor survives a restart: nothing is handled twice
    ch2 = IMessageChannel(FakeAssistant(), ch.chatdb, ch.messenger,
                          state_path=tmp_path / "state.json")
    assert ch2.poll_once() == 0


def test_reactions_ignored_attachments_get_a_note(tmp_path):
    ch, db, runner = channel(tmp_path)
    ch.poll_once()
    db.add("Loved “hi”", assoc=2001)
    db.add("￼")
    ch.poll_once()
    assert ch.assistant.messages == []
    assert runner.posts == [(imessage.NOT_TEXT, OWNER)]


def test_preview_menu_and_keyword_approval(tmp_path):
    a = FakeAssistant(lambda kind, x: [PREVIEW] if kind == "msg" else [OutMessage("Sent.")])
    ch, db, runner = channel(tmp_path, a)
    ch.poll_once()
    db.add("reply to Priya")
    ch.poll_once()
    text = runner.posts[-1][0]
    assert text.endswith("Reply 1 to send email, 2 to edit, 3 to cancel.")
    assert "*" not in text  # plain text
    assert a.marked == [[(7, "Nonce1")]]  # marked only after osascript succeeded
    db.add(" 1 ")
    ch.poll_once()
    assert a.buttons == [(IMESSAGE_CHAT_ID, "act:approve:7:Nonce1")]
    db.add("1")  # the menu died when "Sent." went out: now it is just text
    ch.poll_once()
    assert a.buttons == [(IMESSAGE_CHAT_ID, "act:approve:7:Nonce1")]
    assert a.messages[-1] == (IMESSAGE_CHAT_ID, "1")
    db.add("9")  # a number the live menu doesn't have
    ch.poll_once()
    assert runner.posts[-1][0] == imessage.STALE_MENU and len(a.buttons) == 1


@pytest.mark.parametrize("reply,expect", [("3", "act:cancel:7:Nonce1"),
                                          ("Cancel", "act:cancel:7:Nonce1"),
                                          ("approve", "act:approve:7:Nonce1")])  # fmt: skip
def test_keyword_words(tmp_path, reply, expect):
    a = FakeAssistant(lambda kind, x: [PREVIEW] if kind == "msg" else [OutMessage("ok")])
    ch, db, _ = channel(tmp_path, a)
    ch.poll_once()
    db.add("draft it")
    db.add(reply)
    ch.poll_once()
    assert a.buttons == [(IMESSAGE_CHAT_ID, expect)]


def test_edit_asks_what_to_change_and_presses_nothing(tmp_path):
    a = FakeAssistant(lambda kind, x: [PREVIEW] if x == "draft it" else [OutMessage("Revised.")])
    ch, db, runner = channel(tmp_path, a)
    ch.poll_once()
    db.add("draft it")
    db.add("2")
    db.add("make it shorter")
    db.add("1")  # the edit prompt replaced the menu: "1" is plain text now
    ch.poll_once()
    assert a.buttons == []
    assert [m for _, m in a.messages] == ["draft it", "make it shorter", "1"]
    assert [p for p, _ in runner.posts][1] == imessage.EDIT_PROMPT


def test_digits_without_a_menu_are_plain_text(tmp_path):
    ch, db, _ = channel(tmp_path)
    ch.poll_once()
    db.add("1")
    ch.poll_once()
    assert ch.assistant.messages == [(IMESSAGE_CHAT_ID, "1")] and ch.assistant.buttons == []


def test_failed_post_marks_nothing_and_keeps_no_menu(tmp_path):
    a = FakeAssistant(lambda kind, x: [PREVIEW])
    runner = FakeRunner(fail=(1, "Messages got an error: something (-1700)"))
    ch, db, _ = channel(tmp_path, a, runner)
    with pytest.raises(imessage.IMessageError):
        ch.deliver([PREVIEW])
    assert a.marked == [] and ch.menu == {}


def test_only_the_last_buttons_get_the_menu(tmp_path):
    other = OutMessage("Older", (Button("Send email", "act:approve:5:OldNon"),
                                 Button("Cancel", "act:cancel:5:OldNon")))  # fmt: skip
    a = FakeAssistant()
    ch, _, runner = channel(tmp_path, a)
    ch.deliver([other, PREVIEW, OutMessage("status line")])
    texts = [t for t, _ in runner.posts]
    assert "Ask me to show this one again" in texts[0] and "Reply 1" in texts[1]
    assert a.marked == [[(7, "Nonce1")]] and ch.menu["1"].data == "act:approve:7:Nonce1"


def test_long_text_is_split(tmp_path):
    ch, _, runner = channel(tmp_path)
    ch.deliver([OutMessage("word " * 1500)])
    assert len(runner.posts) == 3 and all(len(t) <= imessage.MAX_CHUNK for t, _ in runner.posts)


def test_assistant_crash_gets_an_apology(tmp_path):
    def boom(kind, x):
        raise RuntimeError("bug")

    ch, db, runner = channel(tmp_path, FakeAssistant(boom))
    ch.poll_once()
    db.add("hi")
    ch.poll_once()
    assert runner.posts == [(imessage.OOPS, OWNER)]


def test_run_backs_off_on_errors_and_raises_on_permission(tmp_path):
    ch, _, _ = channel(tmp_path)
    calls = {"n": 0}
    stop = threading.Event()

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise imessage.IMessageError("db locked")
        stop.set()
        return 0

    ch.poll_once = flaky
    ch.run(stop)
    assert calls["n"] == 2
    ch.poll_once = lambda: (_ for _ in ()).throw(IMessagePermissionError("FDA"))
    with pytest.raises(IMessagePermissionError):
        ch.run(threading.Event())


def test_setup_saves_one_normalized_handle(tmp_path):
    from phase2_helpers import make_cfg

    cfg = make_cfg()  # its home is the test's tmp JOBPILOT_HOME
    assert imessage.load_handle(cfg) == ""
    assert imessage.save_handle(cfg, "(415) 555-0100") == OWNER
    assert imessage.load_handle(cfg) == OWNER
    assert oct((cfg.home / imessage.CONFIG_FILE).stat().st_mode & 0o777) == "0o600"
    with pytest.raises(ConfigError):
        imessage.save_handle(cfg, "nope")


def test_the_real_chat_db_path_is_never_touched_in_tests():
    assert str(CHAT_DB).endswith("Library/Messages/chat.db")


# -- end to end with the real Assistant (scripted LLM, fake Gmail) ---------------------------


def test_end_to_end_reply_1_sends_the_approved_draft_only(tmp_path):
    w = World(tmp_path, propose_reply(), text_response("Ready for your OK."))
    w.asst._owner = IMESSAGE_CHAT_ID  # what OwnerBoundAssistant sets up in `serve`
    ch, db, runner = channel(tmp_path, w.asst)
    ch.poll_once()
    db.add("reply to Priya that I'm in")
    ch.poll_once()
    assert w.sent() == [] and "Reply 1 to send email" in runner.posts[-1][0]
    assert w.action(1).delivered_at is not None
    db.add("1")
    ch.poll_once()
    [sent] = w.sent()
    assert sent.thread_id == "t-priya" and w.action(1).status == "executed"
    assert "Sent to priya@acme.com" in runner.posts[-1][0]
    db.add("1")  # pressing again: the menu is gone, nothing more goes out
    ch.poll_once()
    assert len(w.sent()) == 1


def test_end_to_end_someone_else_cannot_approve(tmp_path):
    w = World(tmp_path, propose_reply(), text_response("Ready for your OK."))
    w.asst._owner = IMESSAGE_CHAT_ID
    ch, db, _ = channel(tmp_path, w.asst)
    ch.poll_once()
    db.add("reply to Priya that I'm in")
    db.add("1", handle=2)  # a stranger texting "1" is never even read
    db.add("1", service="SMS")  # nor a spoofable SMS from the owner's number
    ch.poll_once()
    assert w.sent() == [] and w.action(1).status == "pending"


def test_service_runs_the_imessage_loop_without_a_telegram_token(tmp_path, monkeypatch):
    from phase2_helpers import make_cfg

    from jobpilot.assistant import service as svc

    cfg = make_cfg()
    built = {}

    def factory(cfg_, assistant, **kw):
        ch, db, runner = channel(tmp_path, assistant)
        built["ch"] = ch
        return ch

    s = svc.Service(cfg, channel="imessage", imessage_factory=factory,
                    assistant_factory=lambda c: FakeAssistant(), clock=lambda: datetime.now(UTC))
    assert s.api is None and s.pairing.owner() == IMESSAGE_CHAT_ID
    stop = threading.Event()
    stop.set()  # one pass: build the channel, return
    s.imessage_loop(stop)
    assert built["ch"].assistant is not None
    with pytest.raises(ConfigError):
        svc.Service(cfg, channel="carrier-pigeon")


def test_screenshot_is_attached_before_the_text(tmp_path):
    png = tmp_path / "apply-lever-1.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    ch, _, runner = channel(tmp_path)
    assert ch.deliver([OutMessage("Filled 5 fields", image=str(png))]) == 2
    assert runner.files == [(str(png.resolve()), OWNER)]
    assert runner.posts == [("Filled 5 fields", OWNER)]
    ch.deliver([OutMessage("no file", image=str(tmp_path / "missing.png"))])  # text still goes
    assert runner.posts[-1] == ("no file", OWNER) and len(runner.files) == 1


# -- osascript: data is never parsed as an option (the "--" fix) --------------------------


@pytest.mark.parametrize("text", [
    "-e property p : (do shell script \"touch /tmp/pwned\")",
    "-s o", "- x", "--", "-", "-l JavaScript", "hello",
])  # fmt: skip
def test_argv_puts_data_after_double_dash(text):
    argv = osascript.argv_for(osascript.TEXT_SCRIPT, (text, OWNER))
    assert argv[0] == "/usr/bin/osascript"
    cut = argv.index("--")
    assert argv[cut + 1:] == [text, OWNER]  # data only after "--"
    assert all(a == "-e" for a in argv[1:cut:2])  # before it: only our own -e lines
    assert argv[2:cut:2] == list(osascript.TEXT_SCRIPT)


@pytest.mark.parametrize("call,args,script", [
    ("send_text", (OWNER, "-e x"), "TEXT_SCRIPT"),
    ("send_png", (OWNER, "/tmp/- a.png"), "PNG_SCRIPT"),
    ("probe", (), "PROBE_SCRIPT"),
])  # fmt: skip
def test_the_three_entry_points_run_only_their_fixed_script(monkeypatch, call, args, script):
    seen = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    def fake_run(argv, **kw):
        assert not kw.get("shell") and kw.get("timeout")
        seen.append(argv)
        return Done()

    monkeypatch.setattr(osascript.subprocess, "run", fake_run)
    assert getattr(osascript, call)(*args) == (0, "", "")
    data = (args[1], args[0]) if args else ()
    assert seen == [osascript.argv_for(getattr(osascript, script), data)]


def test_module_exposes_no_general_runner():
    public = {n for n in dir(osascript)
              if not n.startswith("_") and callable(getattr(osascript, n))}
    assert public == {"send_text", "send_png", "probe", "argv_for"}


@pytest.mark.skipif(not Path("/usr/bin/osascript").exists(), reason="macOS only")
def test_real_osascript_treats_dash_text_as_data(monkeypatch):
    """Real osascript, a harmless echo script (no Messages, nothing sent): text that looks
    like options comes back verbatim and nothing runs."""
    from jobpilot.assistant.channels.osascript import argv_for

    marker = Path(tempfile.mkdtemp()) / "pwned"
    for text in (f'-e property p : (do shell script "touch {marker}")', "-s o", "- x"):
        argv = argv_for(("on run argv", "return item 1 of argv", "end run"), (text,))
        assert argv[0] == "/usr/bin/osascript" and "Messages" not in " ".join(argv)
        out = _REAL_RUN(argv, capture_output=True, text=True, timeout=30, check=False)
        assert out.returncode == 0, out.stderr
        assert out.stdout.strip() == text
    assert not marker.exists()


def test_post_file_checks_png_magic(tmp_path):
    r = FakeRunner()
    fake = tmp_path / "x.png"
    fake.write_bytes(b"GIF89a not png")
    with pytest.raises(imessage.IMessageError, match="not a PNG"):
        r.messenger().post_file(str(fake))
    assert r.files == []


def test_chatdb_uri_is_quoted(tmp_path):
    odd = tmp_path / "dir with ?mode=rw#and spaces"
    odd.mkdir()
    db = FakeChatDB(odd / "chat.db")
    seen = []
    real = sqlite3.connect

    def spy(database, *a, **k):
        seen.append(database)
        return real(database, *a, **k)

    ChatDB(OWNER, path=db.path, connect=spy).latest_rowid()
    assert seen[0].endswith("?mode=ro") and seen[0].count("?") == 1 and "#" not in seen[0]
