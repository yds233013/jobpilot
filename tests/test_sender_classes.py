from dataclasses import replace
from datetime import UTC, datetime

import pytest

from jobpilot.mail.models import Message
from jobpilot.tracker.companies import canonical_address, classify_message_sender
from jobpilot.tracker.repo import Tracker

NOW = datetime(2026, 10, 28, 12, tzinfo=UTC)
ME = ("yash@example.com", "yash.shah@gmail.com")


def cls(email, **kw):
    return classify_message_sender(email, self_addresses=ME, **kw)


@pytest.mark.parametrize(
    "email",
    [
        "yash@example.com",
        "YASH@Example.com",
        "yash+jobs@example.com",
        "yashshah@gmail.com",
        "y.a.s.h.shah@googlemail.com",
        "yash.shah+x@gmail.com",
    ],
)
def test_self_and_aliases(email):
    assert cls(email) == "self"


def test_not_self():
    assert cls("yash@other.com") == "employer"
    assert canonical_address("A.B+c@GMail.com") == "ab@gmail.com"
    assert canonical_address("a.b+c@acme.com") == "a.b@acme.com"


@pytest.mark.parametrize(
    "kw",
    [
        {"list_id": "<news.venue.example>"},
        {"list_unsubscribe": "<https://venue.example/u?x=1>"},
        {"precedence": "bulk"},
        {"precedence": "List"},
        {"precedence": "junk"},
    ],
)
def test_list_headers_beat_employer(kw):
    assert cls("events@venue.example") == "employer"  # what it used to be
    assert cls("events@venue.example", **kw) == "list"


@pytest.mark.parametrize(
    "email",
    ["grp@lists.example.edu", "x@lists.acme.io", "grp@googlegroups.com", "a@sub.lists.example.org"],
)
def test_list_domains(email):
    assert cls(email) == "list"


def test_priority_order():
    # self beats everything; ATS/notification/freemail keep their class even with list headers
    assert cls("yash@example.com", list_id="<x>") == "self"
    assert cls("no-reply@us.greenhouse-mail.io", list_unsubscribe="<u>") == "ats"
    assert cls("no-reply@zoom.us", list_unsubscribe="<u>") == "notification"
    assert cls("friend@gmail.com", precedence="bulk") == "freemail"
    assert cls("") == "unknown"


def _msg(**kw):
    base = dict(
        id="m",
        thread_id="t",
        rfc822_message_id=None,
        from_name="",
        to=[],
        cc=[],
        from_email="news@acme.com",
        subject="",
        date=NOW,
        sender_auth="verified",
    )
    return Message(**{**base, **kw})


def test_list_mail_never_assigns_or_name_matches(tmp_path):
    t = Tracker.open(tmp_path / "t.db")
    acme = t.upsert_application("Acme", "SWE", status="applied", company_domain="acme.com")
    t.upsert_application("Venue", "SWE", status="applied")
    newsletter = _msg(list_id="<news.acme.com>")
    r = t.match_message(newsletter)
    assert r.sender_class == "list"
    assert [(m.application.id, m.kind, m.confidence) for m in r] == [(acme.id, "suggest", 0.6)]
    venue = _msg(from_email="events@venue.example", list_id="<news.venue.example>")
    assert list(t.match_message(venue)) == []  # no name match for list mail
    # the same sender without list headers is a real (authenticated) person
    person = replace(newsletter, list_id=None, from_email="jane@acme.com")
    assert t.match_message(person).best.kind == "assign"
    # list headers on that same person's mail (e.g. sent via a list) downgrade it
    assert t.match_message(replace(person, list_id="<x>")).best.kind == "suggest"
    t.close()


def test_own_mail_never_matches(tmp_path):
    t = Tracker.open(tmp_path / "t.db")
    t.upsert_application("Example", "SWE", status="applied", company_domain="example.com")
    r = t.match_message(_msg(from_email="yash@example.com"), self_addresses=ME)
    assert r.sender_class == "self" and list(r) == []
    t.close()


def test_message_keeps_list_headers():
    from conftest import gmail_message, part

    from jobpilot.mail.mime import parse_message

    m = parse_message(
        gmail_message(
            part("text/plain", "x"),
            headers=[
                {"name": "List-Id", "value": "News <news.venue.example>"},
                {"name": "List-Unsubscribe", "value": "<mailto:u@venue.example>"},
                {"name": "Precedence", "value": "Bulk"},
            ],
        )
    )
    assert (m.list_id, m.list_unsubscribe, m.precedence) == (
        "News <news.venue.example>",
        "<mailto:u@venue.example>",
        "bulk",
    )


def test_list_unsubscribe_alone_is_a_weak_signal(tmp_path):
    t = Tracker.open(tmp_path / "t.db")
    acme = t.upsert_application("Acme", "SWE", status="applied", company_domain="acme.com")
    recruiter = _msg(from_email="jane@acme.com", list_unsubscribe="<https://ats.example/u>")
    r = t.match_message(recruiter)  # authenticated sender at a recorded company domain
    assert r.sender_class == "employer"
    assert (r.best.application.id, r.best.kind) == (acme.id, "assign")
    unauth = t.match_message(replace(recruiter, sender_auth="none"))
    assert unauth.sender_class == "list" and unauth.best.kind == "suggest"
    stranger = _msg(from_email="events@venue.example", list_unsubscribe="<u>")
    assert t.match_message(stranger).sender_class == "list"
    strong = replace(recruiter, list_id="<all-hands.acme.com>")  # strong signal still wins
    assert t.match_message(strong).sender_class == "list"
    t.close()


def test_weak_signal_flag_in_classifier():
    assert cls("jane@acme.com", list_unsubscribe="<u>") == "list"
    assert cls("jane@acme.com", list_unsubscribe="<u>", trusted_company_sender=True) == "employer"
    assert cls("jane@acme.com", precedence="bulk", trusted_company_sender=True) == "list"


def test_mailsuite_is_a_notification():
    from jobpilot.tracker.companies import classify_sender

    assert classify_sender("track@mailsuite.com") == "notification"
    assert classify_sender("x@t.mailsuite.com") == "notification"
