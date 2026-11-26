"""Final Phase 1 fixes: robust header decoding, transient errors in the drain,
Public Suffix List domains, smtp.helo echo, sealed GuardedHttp."""

import logging
import random
from datetime import UTC, datetime

import pytest
from conftest import RecordingHttp, gmail_message, part

from jobpilot.errors import (
    AuthExpiredError,
    NetworkError,
    ProviderTimeout,
    RateLimitError,
    ServerError,
)
from jobpilot.mail.auth import verdict
from jobpilot.mail.mime import decode_header_value, parse_message
from jobpilot.send_guard import GuardedHttp
from jobpilot.sync import process_pending
from jobpilot.tracker.companies import companies_match, registrable_domain
from jobpilot.tracker.repo import Tracker

NOW = datetime(2026, 10, 28, 12, tzinfo=UTC)


# --- 1. malformed encoded words never break parsing or search ----------------------


@pytest.mark.parametrize(
    "value",
    [
        "=?UTF-8?B?SGVsbG8gd29yb?=",
        "=?UTF-8?B?a?=",
        "=?UTF-8?Q?=ZZ?=",
        "=?bogus?X?abc?=",
        "=?UTF-8?B?",
    ],
)
def test_bad_encoded_words_return_raw(value):
    assert isinstance(decode_header_value(value), str)


def test_reviewer_subjects_parse():
    for subj in ("=?UTF-8?B?SGVsbG8gd29yb?=", "=?UTF-8?B?a?="):
        raw = gmail_message(part("text/plain", "hi"))
        for h in raw["payload"]["headers"]:
            if h["name"] == "Subject":
                h["value"] = subj
        m = parse_message(raw)
        assert m.parse_error is None and m.subject == subj and m.body_text == "hi"


def _encoded_junk(rng):
    charset = rng.choice(["UTF-8", "utf-8", "iso-8859-1", "bogus", "", "x" * 40])
    enc = rng.choice(["B", "Q", "b", "q", "X", ""])
    body = "".join(rng.choice('AZaz09+/=_?!@<>,;:"()\\ \t%#') for _ in range(rng.randint(0, 30)))
    word = f"=?{charset}?{enc}?{body}?="
    return rng.choice(
        [
            word,
            word[:-2],
            f"Name {word} <a@b.com>",
            f"{word}, {word}",
            f'"{word}" <x@y.io>',
            word * 3,
            f"=?{charset}?{enc}?",
        ]
    )


def test_fuzz_5000_malformed_encoded_words_never_raise():
    rng = random.Random(20261028)
    for _ in range(5000):
        raw = gmail_message(part("text/plain", "x"))
        for h in raw["payload"]["headers"]:
            if h["name"] in ("Subject", "From", "To", "Cc"):
                h["value"] = _encoded_junk(rng)
        m = parse_message(raw)  # must not raise
        assert m.id == "msg1"
        assert all("@" in a for a in m.to + m.cc)


def test_structurally_broken_message_yields_minimal_message(caplog):
    broken = {
        "id": "bad1",
        "threadId": "t",
        "labelIds": ["INBOX"],
        "snippet": "s",
        "payload": {"headers": "not-a-list", "parts": 5},
    }
    with caplog.at_level(logging.WARNING, logger="jobpilot.mail.mime"):
        m = parse_message(broken)
    assert m.parse_error and m.id == "bad1" and m.labels == ["INBOX"] and m.snippet == "s"
    assert "could not parse message bad1" in caplog.text
    assert parse_message(None).parse_error  # even garbage in -> a Message out


def test_one_bad_message_does_not_break_search():
    from fake_gmail_service import FakeClock, FakeGmailService

    from jobpilot.mail.gmail import GmailProvider
    from jobpilot.quota import QuotaLimiter

    clock = FakeClock()
    svc = FakeGmailService(clock, n_messages=3)
    svc.msgs["m1"]["payload"]["headers"] = 42  # poison
    gmail = GmailProvider(svc, limiter=QuotaLimiter(3000, clock=clock, sleep=clock.sleep))
    found = gmail.search("x", max_results=3)
    assert len(found) == 3
    assert [m.parse_error is not None for m in found].count(True) == 1


# --- 2. transient errors stop the drain, never count ------------------------------


@pytest.fixture
def tracker(tmp_path):
    t = Tracker.open(tmp_path / "t.db")
    yield t
    t.close()


@pytest.mark.parametrize(
    "exc",
    [
        AuthExpiredError("401"),
        NetworkError("reset"),
        RateLimitError("429", status=429),
        ServerError("503", status=503),
        ProviderTimeout("timeout"),
    ],
)
def test_transient_errors_stop_drain_without_counting(tracker, exc):
    tracker.commit_sync("gmail.history_id", "1", ["a", "b", "c"])
    seen = []

    def work(claim):
        seen.append(claim.message_id)
        if claim.message_id == "b":
            raise exc

    for _ in range(7):  # far more than MAX_ATTEMPTS: still never dead
        seen.clear()
        report = process_pending(tracker, work)
        assert report.stopped_by is exc and report.dead == [] and report.failed == []
        assert seen == ["b"] or seen == ["a", "b"]
    assert tracker.pending_message_ids() == ["b", "c"]  # b and everything after it stay
    row = tracker.conn.execute(
        "SELECT attempts FROM pending_messages WHERE message_id = 'b'"
    ).fetchone()
    assert row[0] == 0


def test_retry_all(tracker):
    tracker.commit_sync("gmail.history_id", "1", ["a", "b"])
    tracker.record_failure("a", "x", dead=True)
    tracker.record_failure("b", "x", dead=True)
    assert tracker.retry_all_dead() == 2 and tracker.pending_message_ids() == ["a", "b"]


def test_cli_retry_all():
    from typer.testing import CliRunner

    from jobpilot import cli
    from jobpilot.config import load_config

    t = Tracker.open(load_config().db_path)
    t.commit_sync("gmail.history_id", "1", ["a"])
    t.record_failure("a", "x", dead=True)
    t.close()
    out = CliRunner().invoke(cli.app, ["tracker", "pending", "--retry-all"])
    assert out.exit_code == 0 and "Requeued 1 dead letter" in out.output


# --- 3. Public Suffix List ---------------------------------------------------------


@pytest.mark.parametrize(
    "domain,expected",
    [
        ("www.foo.me.uk", "foo.me.uk"),
        ("mail.a.b.or.jp", "b.or.jp"),
        ("myapp.vercel.app", "myapp.vercel.app"),
        ("preview.myapp.vercel.app", "myapp.vercel.app"),
        ("user.github.io", "user.github.io"),
        ("careers.heynoah.io", "heynoah.io"),
        ("mail.acme.co.uk", "acme.co.uk"),
        ("jobs.acme.example", "acme.example"),  # unknown suffix: last two labels
        ("LISTS.Example.EDU.", "example.edu"),
    ],
)
def test_registrable_domain_uses_public_suffix_list(domain, expected):
    assert registrable_domain(domain) == expected


def test_private_suffix_tenants_are_not_aligned():
    assert not companies_match("alice.github.io", "bob.github.io")
    assert (
        verdict("mx.google.com; dkim=pass header.d=attacker.vercel.app", "jobs@victim.vercel.app")
        == "none"
    )


# --- 4. smtp.helo echo, sealed GuardedHttp -----------------------------------------


def test_helo_must_be_echoed_in_spf_comment():
    ok = (
        "mx.google.com; dkim=pass header.d=acme.com; spf=pass (google.com: domain of "
        "mail.acme.com designates 1.2.3.4 as permitted sender) smtp.helo=mail.acme.com"
    )
    assert verdict(ok, "jane@acme.com") == "verified"
    bad = ok.replace("smtp.helo=mail.acme.com", "smtp.helo=other.example.com")
    assert verdict(bad, "jane@acme.com") == "none"


def test_guarded_http_does_not_expose_the_transport():
    inner = RecordingHttp()
    g = GuardedHttp(inner)
    for name in ("_inner", "request_unchecked", "__dict__", "credentials"):
        with pytest.raises(AttributeError):
            getattr(g, name)
    with pytest.raises(AttributeError):
        g._get("request")  # the closure enforces the allow-list too
    with pytest.raises(AttributeError):
        g.foo = 1
    assert g.timeout == 30
    g.timeout = 5
    assert inner.timeout == 5  # delegated attributes can still be adjusted


BOUNCE_AR = (
    "mx.google.com;\r\n"
    "       dkim=pass header.i=@googlemail.com header.s=20251104 header.b=XXXX;\r\n"
    "       spf=none (google.com: postmaster@mail-sor-f65.google.com does not designate "
    "permitted sender hosts) smtp.helo=mail-sor-f65.google.com"
)


def test_gmail_bounce_with_null_sender_is_verified():
    assert verdict(BOUNCE_AR, "mailer-daemon@googlemail.com") == "verified"


@pytest.mark.parametrize(
    "helo_comment",
    [
        "postmaster@other.google.com",  # local@ a different host
        "postmaster@mail-sor-f65.google.com.evil.com",
        "a)b@mail-sor-f65.google.com",
        "mail-sor-f65.google.com.evil.com",
    ],
)
def test_helo_echo_stays_strict(helo_comment):
    value = BOUNCE_AR.replace("postmaster@mail-sor-f65.google.com", helo_comment)
    assert verdict(value, "mailer-daemon@googlemail.com") == "none"
