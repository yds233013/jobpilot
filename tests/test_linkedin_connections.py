"""LinkedIn connections from the user's own export (recruiting/connections.py): the parser,
company matching, the store, the CLI, the Telegram document path and the chat tools.
No network, no LinkedIn, temp homes only."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from telegram_fakes import OWNER, FakeAssistant, FakeTelegram, make_api
from typer.testing import CliRunner

from jobpilot.recruiting import connections as lc
from jobpilot.recruiting import outreach, people
from jobpilot.recruiting.config import Company
from jobpilot.recruiting.evals import scenarios_advisor as sa

NOW = datetime(2026, 11, 5, 18, 0, tzinfo=UTC)
HEAD = "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
PREAMBLE = ("Notes:\n\"When exporting your connection data, you may notice that some of the "
            "email addresses are missing, here: https://www.linkedin.com/help/x, ok\"\n\n")
runner = CliRunner()


def _csv(*rows: str, head: str = HEAD, pre: str = PREAMBLE) -> bytes:
    return (pre + head + "\n".join(rows) + "\n").encode()


def _role(company="Acme", title="Machine Learning Engineer", department="Search"):
    return SimpleNamespace(company=company, title=title, department=department)


def _co(name="Acme", board="acme", domain=""):
    return Company(name=name, ats="greenhouse", board=board, domain=domain)


# -- parsing ---------------------------------------------------------------------------------


def test_parses_the_real_export_shape_with_bom_preamble_and_quoted_commas():
    data = b"\xef\xbb\xbf" + _csv(
        'Priya,Raman,https://www.linkedin.com/in/priya-raman,,"Acme, Inc.",'
        '"Senior Recruiter, Search",04 Nov 2026',
        "Rowan,Park,https://www.linkedin.com/in/lpark,Rowan@Example.com,Globex,Engineer,01 Jan 2024",
    )
    p = lc.parse(data)
    assert [c.name for c in p.rows] == ["Priya Raman", "Rowan Park"]
    priya, rowan = p.rows
    assert priya.company == "Acme, Inc." and priya.position == "Senior Recruiter, Search"
    assert priya.connected_on == "2026-11-04" and priya.email is None
    assert rowan.email == "rowan@example.com" and rowan.url == "https://www.linkedin.com/in/lpark"
    assert p.missing_columns == ()


def test_crlf_utf16_and_no_preamble_parse_too():
    text = (HEAD + "Ana,Diaz,https://www.linkedin.com/in/ana,,Stripe,PM,3 Feb 2025\n")
    for data in (text.replace("\n", "\r\n").encode(), text.encode("utf-16"), text):
        assert [c.company for c in lc.parse(data).rows] == ["Stripe"]


def test_missing_optional_columns_and_short_rows_are_fine():
    p = lc.parse(_csv("Ana,Diaz,Stripe", "Bo,Li", head="First Name,Last Name,Company\n"))
    assert [(c.name, c.company, c.url, c.connected_on) for c in p.rows] == [
        ("Ana Diaz", "Stripe", None, "")]
    assert p.no_company == 1
    assert set(p.missing_columns) == {"URL", "Email Address", "Position", "Connected On"}


def test_bad_cells_are_dropped_not_trusted():
    p = lc.parse(_csv("Ana,Diaz,https://evil.example/in/ana,not-an-email,Stripe,"
                      "\"PM​\x07  lead\",someday"))  # fmt: skip
    c = p.rows[0]
    assert c.url is None and c.email is None and c.connected_on == "" and c.position == "PM lead"


def test_dedupes_by_url_then_by_name_and_company_keeping_the_latest():
    p = lc.parse(_csv(
        "Ana,Diaz,https://www.linkedin.com/in/ana,,Stripe,PM,01 Jan 2020",
        "Ana,Diaz,https://www.linkedin.com/in/ana/,,Stripe,Senior PM,01 Jan 2024",
        "Bo,Li,,,Acme,Eng,01 Jan 2021",
        "Bo,Li,,,\"Acme, Inc.\",Eng,01 Jan 2021",
        "Bo,Li,,,Globex,Eng,01 Jan 2021",  # same name, another company: someone else
    ))  # fmt: skip
    assert p.duplicates == 2
    assert [(c.name, c.company, c.position) for c in p.rows] == [
        ("Ana Diaz", "Stripe", "Senior PM"), ("Bo Li", "Acme", "Eng"), ("Bo Li", "Globex", "Eng")]


@pytest.mark.parametrize("data, says", [
    (_csv("x", head="Vorname,Nachname,URL,E-Mail-Adresse,Unternehmen,Position,Verbunden am\n"),
     "another language"),
    (_csv("x", head="Prénom,Nom,URL,Adresse e-mail,Entreprise,Poste,Connecté le\n"),
     "another language"),
    (b"name,email\nAna,ana@x.com\n", "couldn't find its header"),
    (b"%PDF-1.7\x00\x00binary", "binary"),
    (_csv("Ana,Diaz,PM", head="First Name,Last Name,Position\n"), "no Company column"),
    (b"x" * (lc.MAX_BYTES + 1), "over 8 MB"),
])  # fmt: skip
def test_clear_errors(data, says):
    with pytest.raises(lc.ConnectionsFileError) as e:
        lc.parse(data)
    assert says in str(e.value)


def test_row_cap():
    rows = [f"A{i},B,,,Acme,Eng,01 Jan 2021" for i in range(lc.MAX_ROWS + 1)]
    with pytest.raises(lc.ConnectionsFileError, match="more than"):
        lc.parse(_csv(*rows))


# -- company matching ------------------------------------------------------------------------


@pytest.mark.parametrize("a, b, same", [
    ("Stripe", "Stripe, Inc.", True), ("stripe", "STRIPE", True), ("OpenAI", "Open AI", True),
    ("Scale", "Scale AI", True), ("Meta", "Meta Platforms, Inc.", True),
    ("Anthropic", "Anthropic PBC", True), ("Ramp", "ramp", True), ("Café Co", "Cafe", True),
    ("Meta", "Metabase", False), ("Google", "Google DeepMind", False),
    ("Acme", "Acme Robotics", False), ("Notion", "Notional", False), ("", "Acme", False),
])  # fmt: skip
def test_same_company(a, b, same):
    assert lc.same_company(a, b) is same and lc.same_company(b, a) is same


def test_company_key_matches_the_lead_matcher():
    from jobpilot.recruiting.leads import _company_key

    for n in ("Acme, Inc.", "Globex Corporation", "Initech Labs", "Ramp"):
        assert lc.company_key(n) == _company_key(n)


# -- the store -------------------------------------------------------------------------------


def _conn():
    return sqlite3.connect(":memory:")


def test_import_replaces_the_previous_import_and_reports_counts_only():
    conn = _conn()
    s1 = lc.import_bytes(conn, _csv("Ana,Diaz,,ana@x.com,Stripe,PM,01 Jan 2024",
                                    "Bo,Li,,,Acme,Eng,01 Jan 2021",
                                    "Cy,Ng,,,,Eng,01 Jan 2021"), NOW,
                         companies=[_co()])  # fmt: skip
    assert (s1.count, s1.companies, s1.with_email, s1.replaced, s1.skipped) == (2, 2, 1, 0, 1)
    assert s1.tracked == [("Acme", 1)]
    text = s1.text()
    assert "Imported 2 LinkedIn connections at 2 companies (1 with an email" in text
    assert "At companies you track: Acme (1)" in text
    for secret in ("Ana", "Diaz", "ana@x.com", "Stripe"):
        assert secret not in text
    s2 = lc.import_bytes(conn, _csv("Dee,Ro,,,Globex,Eng,01 Jan 2021"), NOW)
    assert s2.count == 1 and s2.replaced == 2 and "replaces your previous import (2)" in s2.text()
    names = [r[0] for r in conn.execute("SELECT name FROM recruit_linkedin_connections")]
    assert names == ["Dee Ro"] and lc.status(conn)["count"] == 1


def test_a_failed_parse_keeps_the_previous_import():
    conn = _conn()
    lc.import_bytes(conn, _csv("Bo,Li,,,Acme,Eng,01 Jan 2021"), NOW)
    with pytest.raises(lc.ConnectionsFileError):
        lc.import_bytes(conn, b"not,a,linkedin,file\n", NOW)
    assert lc.status(conn)["count"] == 1
    assert conn.execute("SELECT count(*) FROM recruit_linkedin_connections").fetchone()[0] == 1


def test_people_at_matches_the_company_ranks_and_builds_grounded_people():
    conn = _conn()
    lc.import_bytes(conn, _csv(
        "Ana,Old,,,Acme,Designer,01 Jan 2019",
        "Bo,New,,,\"Acme, Inc.\",Designer,01 Jan 2025",
        "Cy,Rec,,,Acme,Technical Recruiter,01 Jan 2018",
        "Di,Ml,https://www.linkedin.com/in/di,di@x.com,Acme,Machine Learning Engineer,01 Jan 2017",
        "Ed,Rob,,,Acme Robotics,Engineer,01 Jan 2025",
    ), NOW)  # fmt: skip
    got = lc.people_at(conn, _co(), _role(), limit=4)
    assert [p.name for p in got] == ["Cy Rec", "Di Ml", "Bo New", "Ana Old"]
    di = got[1]
    assert (di.kind, di.source, di.email, di.email_status) == (
        "connection", "linkedin_export", "di@x.com", "unverified")
    assert "connected Jan 1, 2017" in di.evidence and "Company: Acme." in di.evidence
    assert lc.you_know(di) == ("You know Di Ml (Machine Learning Engineer) at Acme — "
                               "1st-degree LinkedIn connection, connected Jan 1, 2017")
    assert lc.people_at(conn, _co("Globex", "globex"), _role("Globex")) == []
    assert lc.people_at(_conn(), _co(), _role()) == []  # never imported: nothing, no table


# -- find_people / find_connections ------------------------------------------------------------


class _Provider:
    name = "fake"

    def __init__(self, found):
        self.found, self.calls = found, 0

    def find(self, role, company, rp, *, limit):
        self.calls += 1
        return list(self.found)


def _rp(n=2):
    return SimpleNamespace(max_people_per_role=n, schools=(), background=())


def test_find_people_puts_connections_first_and_is_unchanged_without_an_import():
    web = people.Person("Pat Kim", "Recruiter", "recruiter", "web_search")
    prov = _Provider([web])
    role, co = _role(), _co(domain="acme.example")
    plain = people.find_people(role, co, _rp(), [prov], conn=_conn())
    assert plain == people.find_people(role, co, _rp(), [prov])  # no import: same result
    conn = _conn()
    lc.import_bytes(conn, _csv("Bo,Li,,,Acme,Eng,01 Jan 2021"), NOW)
    res = people.find_people(role, co, _rp(), [prov], conn=conn)
    assert [p.name for p in res.people] == ["Bo Li", "Pat Kim"]
    assert res.people[0].email == "bo.li@acme.example" and res.people[0].email_status == \
        "unverified"  # a guess, as for anyone  # fmt: skip
    prov.calls = 0
    lc.import_bytes(conn, _csv("Bo,Li,,,Acme,Eng,01 Jan 2021", "Cy,Ng,,,Acme,Eng,01 Jan 2022"),
                    NOW)  # fmt: skip
    res = people.find_people(role, co, _rp(), [prov], conn=conn)
    assert [p.kind for p in res.people] == ["connection", "connection"] and prov.calls == 0


def test_find_connections_known_first_dedupes_and_skips_search_when_full():
    known = lc.people_at(_seed(), _co(), _role())
    prov = _Provider([people.Person("Bo Li", "Eng", "team", "web_search"),
                      people.Person("Zed Q", "Eng", "team", "web_search")])  # fmt: skip
    ranked, _, _ = people.find_connections(_role(), _co(), _rp(), [prov], limit=3, known=known)
    assert [(p.name, p.kind) for p, _ in ranked] == [("Bo Li", "connection"), ("Zed Q", "team")]
    assert ranked[0][1].startswith("You know Bo Li (Eng) at Acme — 1st-degree")
    prov.calls = 0
    ranked, _, _ = people.find_connections(_role(), _co(), _rp(), [prov], limit=1, known=known)
    assert [p.name for p, _ in ranked] == ["Bo Li"] and prov.calls == 0


def _seed():
    conn = _conn()
    lc.import_bytes(conn, _csv("Bo,Li,,,Acme,Eng,01 Jan 2021"), NOW)
    return conn


# -- drafts: only what the export shows ------------------------------------------------------


def _check(body_extra, person, note=""):
    d = sa._maya_draft(person.name.split()[0], body_extra)
    if note:
        d["linkedin_note"] += note
    h = sa._harness()
    try:
        from jobpilot.recruiting import roles

        role = roles.get_role(h._ctx().conn, "greenhouse:acme:201")[0]
        return outreach.check_draft(sa._as_draft(d), role, person, h._ctx().rp)
    finally:
        h.close()


def _maya():
    return lc.people_at(_seed_maya(), _co(), _role())[0]


def _seed_maya():
    conn = _conn()
    lc.import_bytes(conn, sa.LINKEDIN_CSV, NOW)
    return conn


def _rel(problems):
    return [p for p in problems if "LinkedIn" in p or "more than" in p or "never said" in p]


def test_a_connection_may_be_mentioned_for_a_connection_only():
    maya = _maya()
    assert _rel(_check(" We're connected on LinkedIn.", maya)) == []
    stranger = people.Person("Maya Lee", "Engineer", "team", "web_search")
    assert any("isn't in your imported LinkedIn connections" in p
               for p in _check(" We're connected on LinkedIn.", stranger))  # fmt: skip


@pytest.mark.parametrize("extra", [
    " We worked together at Initrode.", " Would be great to catch up.", " Long time no talk.",
    " It's been a while!", " Good to reconnect.",
])  # fmt: skip
def test_never_more_than_the_export_shows(extra):
    assert any("more than the data shows" in p for p in _check(extra, _maya()))


def test_a_referral_ask_to_a_connection_is_an_ask_not_a_claim():
    maya = _maya()
    ask = " Would you be open to a referral if it seems like a fit?"
    assert _rel(_check(ask, maya)) == []
    # a claimed referral, or the same ask to someone the user doesn't know, still fails
    assert any("never said" in p for p in _check(" Thanks for the referral.", maya))
    stranger = people.Person("Maya Lee", "Engineer", "team", "web_search")
    assert any("never said" in p for p in _check(ask, stranger))


# -- angles ----------------------------------------------------------------------------------


def test_the_connection_angle_leads_and_tells_the_writer_its_limits():
    from jobpilot.recruiting import angles, structured

    maya = _maya()
    row = {"kind": maya.kind, "source": maya.source, "name": maya.name, "title": maya.title,
           "evidence": maya.evidence}  # fmt: skip
    role = SimpleNamespace(title="ML Engineer", company="Acme", description="", department="")
    rp = SimpleNamespace(background=(), schools=(), company_wants=())
    angs = angles.propose(role, rp, structured.StructuredProfile(), [row])
    assert angs[0].kind == "connection" and angs[0].id == "A1"
    assert "Maya Chen" in angs[0].label and "connected Mar 12, 2025" in angs[0].label
    note = angles.writer_note(angs[0])
    assert "Only in Maya Chen's messages" in note and "Never say you've met" in note
    assert angles.propose(role, rp, structured.StructuredProfile(), []) == []


# -- the chat tools --------------------------------------------------------------------------


def test_find_people_tool_shows_you_know_first_and_is_unchanged_without_import():
    h = sa._harness()
    try:
        ref = sa._ref(h, "greenhouse:acme:101")
        plain = json.loads(h.asst._tool_find_people(sa._tctx("who?"), {"role": ref}))
        assert all("you_know" not in p for p in plain["people"])
        assert set(plain["people"][0]) == {"name", "title", "kind", "email", "email_status",
                                           "linkedin", "evidence"}  # fmt: skip
        h.asst.handle_document(OWNER, "Connections.csv", sa.LINKEDIN_CSV)
        got = json.loads(h.asst._tool_find_people(sa._tctx("who?"), {"role": ref}))
        first = got["people"][0]
        assert first["kind"] == "connection" and first["you_know"].startswith(
            "You know Maya Chen (Machine Learning Engineer, Search) at Acme, Inc. — 1st-degree")
        assert all("Ravi" not in p["name"] for p in got["people"])
        msgs = h.asst._command("/people " + ref)
        assert "- You know Maya Chen" in msgs[0].text
    finally:
        h.close()


def test_chat_system_says_how_to_export_and_what_a_connection_allows(monkeypatch):
    h = sa._harness()
    try:
        assert h.asst.extra_system() == ""  # no recruiting tools: nothing added either
        monkeypatch.setattr(h.asst, "_base_extra_system", lambda: "\nRecruiting rules.")
        text = h.asst.extra_system()
        assert text.startswith("\nRecruiting rules.") and lc.CHAT_SYSTEM in text
        assert "Get a copy of your data" in text and "Connections.csv" in text
        assert "never claim more" in text and "jobpilot recruit" not in text  # hosted: no CLI
    finally:
        h.close()


def test_drafts_to_a_connection_wait_for_approval():
    from jobpilot.recruiting.evals.fixtures import good_draft

    model = sa.AdvisorModel(drafts={"Maya Chen": [good_draft("Maya")],
                                    "Priya Raman": [good_draft("Priya")]})  # fmt: skip
    h = sa._harness(model)
    try:
        h.asst.handle_document(OWNER, "Connections.csv", sa.LINKEDIN_CSV)
        ref = sa._ref(h, "greenhouse:acme:101")
        t = sa._tctx("draft for them")
        out = json.loads(h.asst._tool_draft_outreach(t, {"role": ref, "person": None,
                                                         "change": None}))  # fmt: skip
        assert "Maya Chen" in [d["name"] for d in out["drafted_for"]]
        assert not h.world.mail.drafts  # nothing in Gmail, let alone sent, before Approve
        assert any(b.label == "Approve" for m in t.extra_out for b in m.buttons)
    finally:
        h.close()


def test_handle_document_refuses_strangers_and_other_files():
    h = sa._harness()
    try:
        from jobpilot.assistant.api import NOT_OWNER

        assert h.asst.handle_document("999", "Connections.csv", sa.LINKEDIN_CSV)[0].text == \
            NOT_OWNER  # fmt: skip
        assert "Connections.csv" in h.asst.handle_document(OWNER, "notes.docx", b"x")[0].text
        bad = h.asst.handle_document(OWNER, "Connections.csv", b"name,email\n")[0].text
        assert "couldn't find its header" in bad
        assert lc.status(h.asst.tracker.conn) is None
    finally:
        h.close()


# -- the Telegram channel ------------------------------------------------------------------


class _DocAssistant(FakeAssistant):
    def __init__(self):
        super().__init__()
        self.docs = []

    def handle_document(self, chat_id, name, data):
        from jobpilot.assistant.api import OutMessage

        self.docs.append((chat_id, name, data))
        return [OutMessage("Imported.")]


@pytest.fixture
def owner_cfg():
    from phase2_helpers import make_cfg

    return make_cfg(telegram_owner_chat_id=OWNER)


def _channel(fake, assistant, cfg):
    from jobpilot.assistant.channels import telegram_setup as setup
    from jobpilot.assistant.channels.telegram import TelegramChannel

    return TelegramChannel(make_api(fake), assistant, setup.PairingStore(cfg),
                           typing_interval=0.01)  # fmt: skip


def test_channel_downloads_a_sent_csv_into_memory_and_hands_it_over(owner_cfg):
    fake, a = FakeTelegram(), _DocAssistant()
    ch = _channel(fake, a, owner_cfg)
    fake.document(b"First Name,Last Name\n")
    ch.poll_once(timeout=0)
    assert a.docs == [(OWNER, "Connections.csv", b"First Name,Last Name\n")]
    assert "getFile" in fake.methods() and "download" in fake.methods()
    assert fake.sent(OWNER)[-1]["text"] == "Imported." and a.messages == []


@pytest.mark.parametrize("kw, says", [
    ({"file_name": "notes.docx"}, "two kinds of file"),  # a resume PDF is taken (1105)
    ({"file_size": 9_000_000}, "over 8 MB"),
])  # fmt: skip
def test_channel_refuses_other_files_without_downloading(kw, says, owner_cfg):
    fake, a = FakeTelegram(), _DocAssistant()
    ch = _channel(fake, a, owner_cfg)
    fake.document(b"x", **kw)
    ch.poll_once(timeout=0)
    assert a.docs == [] and "download" not in fake.methods() and "getFile" not in fake.methods()
    assert says in fake.sent(OWNER)[-1]["text"]


def test_a_forwarded_file_is_never_imported_and_an_old_assistant_says_text_only(owner_cfg):
    fake, a = FakeTelegram(), _DocAssistant()
    ch = _channel(fake, a, owner_cfg)
    fake.document(b"First Name,Last Name\n", forwarded=True)
    ch.poll_once(timeout=0)
    assert a.docs == [] and "download" not in fake.methods()
    fake2, plain = FakeTelegram(), FakeAssistant()
    ch2 = _channel(fake2, plain, owner_cfg)
    fake2.document(b"First Name,Last Name\n")
    ch2.poll_once(timeout=0)
    assert "only read text" in fake2.sent(OWNER)[-1]["text"] and "download" not in \
        fake2.methods()  # fmt: skip


def test_a_stranger_cannot_send_a_file(owner_cfg):
    fake, a = FakeTelegram(), _DocAssistant()
    ch = _channel(fake, a, owner_cfg)
    fake.document(b"First Name,Last Name\n", chat_id="777")
    ch.poll_once(timeout=0)
    assert a.docs == [] and "download" not in fake.methods()


# -- the CLI ---------------------------------------------------------------------------------


def test_cli_import_linkedin_prints_counts_only_into_jobpilot_home(jobpilot_home, tmp_path):
    from jobpilot.cli import app
    from jobpilot.profile import load_profile

    load_profile(jobpilot_home)
    f = tmp_path / "Connections.csv"
    f.write_bytes(sa.LINKEDIN_CSV)
    res = runner.invoke(app, ["recruit", "import-linkedin", str(f)])
    assert res.exit_code == 0, res.output
    assert "Imported 3 LinkedIn connections at 3 companies" in res.output
    for secret in ("Maya", "Chen", "ravi@robotics.example", "linkedin.com/in"):
        assert secret not in res.output
    conn = sqlite3.connect(jobpilot_home / "jobpilot.db")
    assert conn.execute("SELECT count(*) FROM recruit_linkedin_connections").fetchone()[0] == 3
    res = runner.invoke(app, ["recruit", "import-linkedin", str(tmp_path / "nope.csv")])
    assert res.exit_code == 1 and "no such file" in res.output
    bad = tmp_path / "x.csv"
    bad.write_bytes(b"Vorname,Nachname,Unternehmen\n")
    res = runner.invoke(app, ["recruit", "import-linkedin", str(bad)])
    assert res.exit_code == 1 and "another language" in res.output
