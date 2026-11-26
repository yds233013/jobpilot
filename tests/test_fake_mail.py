import pytest
from conftest import FIXTURES

from jobpilot.errors import NotFoundError
from jobpilot.mail.base import MailProvider, reply_args
from jobpilot.mail.fake import FakeMailProvider


@pytest.fixture
def fake():
    return FakeMailProvider.from_fixture(FIXTURES / "mailbox.yaml")


def test_fixture_loads_and_matches_protocol(fake):
    assert isinstance(fake, MailProvider)
    m = fake.get_message("m1")
    assert m.date.tzinfo is not None
    assert m.body_text == "Hi! We'd love to schedule a 30 minute chat next week."
    assert "Thanks for considering" in m.quoted_text


def test_search_operators(fake):
    assert [m.id for m in fake.search("from:heynoah.io")] == ["m1"]
    assert [m.id for m in fake.search("subject:steps")] == ["m2", "m1"]  # newest first
    assert [m.id for m in fake.search("label:SENT")] == ["m2"]
    assert [m.id for m in fake.search('"Acme Robotics"')] == ["m3"]
    assert fake.search("subject:steps", max_results=1)[0].id == "m2"
    assert fake.search("nothing-matches-this") == []


def test_thread_and_missing(fake):
    t = fake.get_thread("t1")
    assert [m.id for m in t.messages] == ["m1", "m2"]
    assert t.latest.id == "m2"
    with pytest.raises(NotFoundError):
        fake.get_message("nope")
    with pytest.raises(NotFoundError):
        fake.get_thread("nope")


def test_records_drafts_with_threading(fake):
    original = fake.get_message("m3")
    did = fake.create_draft(body="Thanks!", **reply_args(original))
    [d] = fake.list_drafts()
    assert d.id == did
    assert d.to == ["talent@acme.example"]  # Reply-To beats the no-reply From
    assert d.subject == "Re: Your application to Acme"
    assert d.thread_id == "t3" and d.in_reply_to == "<m3@fake.example>"
    assert d.references == ["<m3@fake.example>"]


def test_list_drafts_query_and_limit(fake):
    fake.create_draft("riley@heynoah.io", "Re: steps", "a")
    fake.create_draft("talent@acme.example", "Re: Acme", "b")
    assert [d.subject for d in fake.list_drafts(query="to:heynoah.io")] == ["Re: steps"]
    assert len(fake.list_drafts(max_results=1)) == 1
    assert len(fake.list_drafts()) == 2


def test_json_fixture(tmp_path):
    p = tmp_path / "box.json"
    p.write_text(
        '{"messages": [{"id": "j1", "from_email": "A@B.io", "subject": "s",'
        ' "date": "2026-10-01T00:00:00+00:00"}]}'
    )
    assert FakeMailProvider.from_fixture(p).get_message("j1").from_email == "a@b.io"
