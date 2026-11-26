from datetime import UTC, datetime

import pytest
from conftest import gmail_message, part

from jobpilot.mail.mime import (
    b64url_decode,
    decode_bytes,
    decode_header_value,
    html_to_text,
    parse_addresses,
    parse_message,
    split_quoted,
)


def test_plain_text_and_headers():
    m = parse_message(gmail_message(part("text/plain", "Hello there.\nThanks!")))
    assert m.id == "msg1" and m.thread_id == "thr1"
    assert m.body_text == "Hello there.\nThanks!"
    assert m.from_name == "Riley Recruiter"
    assert m.from_email == "riley@heynoah.io"
    assert m.sender_domain == "heynoah.io"
    assert m.to == ["candidate@example.com", "other@example.com"]
    assert m.cc == ["hm@heynoah.io"]
    assert m.rfc822_message_id == "<abc123@mail.heynoah.io>"
    assert m.labels == ["INBOX"]
    assert m.date == datetime.fromtimestamp(1792857600, tz=UTC)
    assert m.date.tzinfo is not None


def test_date_falls_back_to_header_when_no_internal_date():
    m = parse_message(gmail_message(part("text/plain", "x"), internal_date=None))
    assert m.date.utcoffset() is not None
    assert m.date.astimezone(UTC) == datetime(2026, 10, 20, 16, 0, tzinfo=UTC)


def test_html_only_falls_back_to_text():
    html = (
        "<html><head><style>p{color:red}</style></head><body><p>Hi <b>Candidate</b>,</p>"
        "<p>Can you do Tuesday?<br>Best,<br>Riley</p><script>x()</script></body></html>"
    )
    m = parse_message(gmail_message(part("text/html", html)))
    assert "Hi Candidate," in m.body_text
    assert "Can you do Tuesday?" in m.body_text
    assert "Riley" in m.body_text
    assert "color" not in m.body_text and "x()" not in m.body_text
    assert "<" not in m.body_text


def test_multipart_alternative_prefers_plain():
    payload = part(
        "multipart/alternative",
        parts=[
            part("text/plain", "plain version"),
            part("text/html", "<p>html version</p>"),
        ],
    )
    assert parse_message(gmail_message(payload)).body_text == "plain version"


def test_nested_multipart_with_attachment():
    payload = part(
        "multipart/mixed",
        parts=[
            part(
                "multipart/related",
                parts=[
                    part(
                        "multipart/alternative",
                        parts=[
                            part("text/plain", "nested body"),
                            part("text/html", "<p>nested body</p>"),
                        ],
                    ),
                    part("image/png", b"\x89PNG", filename="logo.png"),
                ],
            ),
            part("text/plain", "ATTACHED TEXT FILE", filename="notes.txt"),
        ],
    )
    m = parse_message(gmail_message(payload))
    assert m.body_text == "nested body"


def test_nested_html_only_inside_mixed():
    payload = part(
        "multipart/mixed",
        parts=[
            part("multipart/alternative", parts=[part("text/html", "<div>only html</div>")]),
            part("application/pdf", b"%PDF", filename="offer.pdf"),
        ],
    )
    assert parse_message(gmail_message(payload)).body_text == "only html"


def test_non_utf8_charsets():
    latin = parse_message(gmail_message(part("text/plain", "Café résumé", charset="iso-8859-1")))
    assert latin.body_text == "Café résumé"
    sjis = parse_message(gmail_message(part("text/plain", "面接の日程", charset="shift_jis")))
    assert sjis.body_text == "面接の日程"
    cp1252 = parse_message(
        gmail_message(part("text/plain", "It’s “great”", charset="windows-1252"))
    )
    assert cp1252.body_text == "It’s “great”"


def test_latin1_label_prefers_cp1252():
    assert decode_bytes(b"\x93hi\x94 caf\xe9", "iso-8859-1") == "“hi” café"
    assert decode_bytes(b"\x81", "iso-8859-1") == "\x81"  # undefined in cp1252 -> latin-1


def test_unknown_or_wrong_charset_does_not_crash():
    assert decode_bytes("héllo".encode(), "x-made-up") == "héllo"
    # Mislabelled: cp1252 smart quotes in a "utf-8" part are still recovered
    assert decode_bytes(b"\x93hi\x94", "utf-8") == "“hi”"
    assert decode_bytes(b"\xff\xfe\xfa", "utf-8")  # garbage -> replacement, no exception


def test_base64url_without_padding_and_with_url_alphabet():
    assert b64url_decode("Pz8_") == b"???"
    assert b64url_decode("aGk") == b"hi"
    assert b64url_decode("!!not base64!!") == b""


def test_encoded_word_headers_are_decoded():
    m = parse_message(
        gmail_message(
            part("text/plain", "x"),
            headers=[{"name": "Subject", "value": "=?utf-8?B?SW50ZXJ2aWV3IOKckw==?="}],
        )
    )
    # The first Subject header wins; the encoded-word decoder is checked directly.
    assert decode_header_value("=?utf-8?B?SW50ZXJ2aWV3IOKckw==?=") == "Interview ✓"
    assert m.subject == "Interview availability"


def test_quoted_history_is_split_out():
    text = (
        "Tuesday at 2pm works for me.\n\n"
        "On Mon, Oct 19, 2026 at 9:14 AM Riley Recruiter <\nriley@heynoah.io> wrote:\n"
        "> Are you free next week?\n> Thanks"
    )
    m = parse_message(gmail_message(part("text/plain", text)))
    assert m.body_text == "Tuesday at 2pm works for me."
    assert "Are you free next week?" in m.quoted_text
    assert m.has_quoted


def test_inline_gt_lines_kept_and_outlook_header_cut():
    new, quoted = split_quoted("> earlier line\nMy answer\n\n-----Original Message-----\nFrom: x")
    assert new == "> earlier line\nMy answer"  # mid-message quote is an inline reply
    assert quoted.startswith("-----Original Message-----")


def test_only_trailing_gt_block_is_stripped():
    text = "Answers inline:\n> Are you free Tue?\nYes, 2pm.\n> Salary range?\nLet's discuss.\n"
    assert split_quoted(text) == (text.strip(), "")
    new, quoted = split_quoted("Thanks!\n\n> old 1\n>\n> old 2\n\n")
    assert new == "Thanks!" and quoted == "> old 1\n>\n> old 2"


def test_attribution_needs_quoted_lines_after_it():
    text = "On Monday the team wrote: a great plan.\nOn Tuesday we wrote:\nmore notes"
    assert split_quoted(text) == (text, "")
    # Three-line wrap is not treated as an attribution
    three = "Ok\nOn Mon\nOct 5\nJane wrote:\n> old"
    assert split_quoted(three)[0].startswith("Ok\nOn Mon\nOct 5\nJane wrote:")
    # single-line and two-line attributions followed by quotes are
    assert split_quoted("Ok\nOn Mon, Jane <j@x.io> wrote:\n\n> old") == (
        "Ok",
        "On Mon, Jane <j@x.io> wrote:\n\n> old",
    )
    new, quoted = split_quoted("Sure.\n\nFrom: Riley <r@x.io>\nSent: Monday\nTo: me\nSubject: hi")
    assert new == "Sure."
    assert quoted.startswith("From: Riley")


def test_no_quote_means_empty_quoted_text():
    new, quoted = split_quoted("Just a message.\nOn second thought, nothing.")
    assert new == "Just a message.\nOn second thought, nothing."
    assert quoted == ""


def test_html_gmail_quote_is_split_out():
    html = (
        '<div dir="ltr">Works for me!</div><div class="gmail_quote">'
        '<div class="gmail_attr">On Mon, Oct 19 Riley wrote:</div>'
        '<blockquote class="gmail_quote">Old text here</blockquote></div>'
    )
    text, quoted = html_to_text(html)
    assert text == "Works for me!"
    assert "Old text here" in quoted
    m = parse_message(gmail_message(part("text/html", html)))
    assert m.body_text == "Works for me!" and "Old text here" in m.quoted_text


@pytest.mark.parametrize(
    "header,expected",
    [
        ("=?UTF-8?Q?Doe=2C_Jane?= <jane@x.com>", [("Doe, Jane", "jane@x.com")]),
        ("Doe, Jane <jane@x.com>", [("Doe, Jane", "jane@x.com")]),
        ('"Doe, Jane" <JANE@x.com>', [("Doe, Jane", "jane@x.com")]),
        (
            "=?UTF-8?Q?Smith=2C_Bob?= <bob@y.com>, Doe, Jane <jane@x.com>, c@z.io",
            [("Smith, Bob", "bob@y.com"), ("Doe, Jane", "jane@x.com"), ("", "c@z.io")],
        ),
        ("a@x.com, Doe, Jane <j@x.com>", [("", "a@x.com"), ("Doe, Jane", "j@x.com")]),
        ("=?ISO-8859-1?Q?Andr=E9?= <andre@x.fr>", [("André", "andre@x.fr")]),
        ("undisclosed-recipients:;", []),
        ("smith, bob", []),
        ('"jane@x.com" <jane@x.com>', [("jane@x.com", "jane@x.com")]),
    ],
)
def test_parse_addresses_with_commas_and_encoded_names(header, expected):
    assert parse_addresses(header) == expected
    assert all("@" in a for _, a in parse_addresses(header))


@pytest.mark.parametrize(
    "header,expected",
    [
        ("support@acme.com <attacker@evil.com>", [("support@acme.com", "attacker@evil.com")]),
        ('"support@acme.com" <attacker@evil.com>', [("support@acme.com", "attacker@evil.com")]),
        (
            "Acme support@acme.com <attacker@evil.com>",
            [("Acme support@acme.com", "attacker@evil.com")],
        ),
        (
            "=?UTF-8?Q?support=40acme=2Ecom?= <attacker@evil.com>",
            [("support@acme.com", "attacker@evil.com")],
        ),
        (
            "a@x.com support@acme.com <attacker@evil.com>",
            [("a@x.com support@acme.com", "attacker@evil.com")],
        ),
        # a real separator keeps the earlier address as its own recipient
        (
            "a@x.com, support@acme.com <attacker@evil.com>",
            [("", "a@x.com"), ("support@acme.com", "attacker@evil.com")],
        ),
        ("a@x.com; Doe, Jane <j@x.com>", [("", "a@x.com"), ("Doe, Jane", "j@x.com")]),
    ],
)
def test_display_name_cannot_spoof_the_address(header, expected):
    assert parse_addresses(header) == expected


@pytest.mark.parametrize(
    "header,expected",
    [
        (
            '"Acme Recruiting <jobs@acme.com>" <attacker@evil.com>',
            [("Acme Recruiting <jobs@acme.com>", "attacker@evil.com")],
        ),
        ("(jane@acme.com, x) <attacker@evil.com>", [("", "attacker@evil.com")]),
        (
            '"Acme, Recruiting" (jobs@acme.com) <attacker@evil.com>',
            [("Acme, Recruiting", "attacker@evil.com")],
        ),
        ("(nested (jane@acme.com) comment) <attacker@evil.com>", [("", "attacker@evil.com")]),
        (
            '"a \\" <jobs@acme.com>" <attacker@evil.com>',
            [('a " <jobs@acme.com>', "attacker@evil.com")],
        ),
        # also when the stdlib flags defects and the fallback runs:
        (
            'Doe, "Acme <jobs@acme.com>" <attacker@evil.com>',
            [('Doe, "Acme <jobs@acme.com>"', "attacker@evil.com")],
        ),
        ("Doe, (jane@acme.com) <attacker@evil.com>", [("Doe,", "attacker@evil.com")]),
    ],
)
def test_angle_address_inside_quotes_or_comments_is_ignored(header, expected):
    got = parse_addresses(header)
    assert [a for _, a in got] == [a for _, a in expected]
    assert got[0][1] == "attacker@evil.com"


def test_fallback_masks_quotes_and_comments():
    from jobpilot.mail.mime import _fallback_addresses

    assert [a for _, a in _fallback_addresses('"x <jobs@acme.com>" <attacker@evil.com>')] == [
        "attacker@evil.com"
    ]
    assert [a for _, a in _fallback_addresses("(jobs@acme.com) <attacker@evil.com>")] == [
        "attacker@evil.com"
    ]


def test_spoofed_from_header_uses_the_angle_address():
    raw = gmail_message(part("text/plain", "x"))
    for h in raw["payload"]["headers"]:
        if h["name"] == "From":
            h["value"] = "support@acme.com <attacker@evil.com>"
    m = parse_message(raw)
    assert (m.from_name, m.from_email, m.sender_domain) == (
        "support@acme.com",
        "attacker@evil.com",
        "evil.com",
    )


@pytest.mark.parametrize(
    "header,expected",
    [
        ("<<jane@x.com>>", [("", "jane@x.com")]),
        ("<jane@x.com>", [("", "jane@x.com")]),
        ("Jane <<jane@x.com>>", [("Jane", "jane@x.com")]),
    ],
)
def test_doubled_angle_brackets(header, expected):
    assert parse_addresses(header) == expected


def test_all_reply_to_addresses_kept():
    raw = gmail_message(
        part("text/plain", "x"),
        headers=[{"name": "Reply-To", "value": "Riley <riley@acme.example>, hm@acme.example"}],
    )
    m = parse_message(raw)
    assert m.reply_to == ["riley@acme.example", "hm@acme.example"]


def test_message_with_comma_display_names():
    raw = gmail_message(part("text/plain", "x"))
    hdrs = raw["payload"]["headers"]
    for h in hdrs:
        if h["name"] == "From":
            h["value"] = "=?UTF-8?Q?Doe=2C_Jane?= <jane@x.com>"
        if h["name"] == "To":
            h["value"] = "=?UTF-8?Q?Smith=2C_Bob?= <bob@y.com>, Doe, Jane <JANE2@x.com>"
    m = parse_message(raw)
    assert (m.from_name, m.from_email) == ("Doe, Jane", "jane@x.com")
    assert m.to == ["bob@y.com", "jane2@x.com"]


def test_threading_headers_parsed():
    m = parse_message(
        gmail_message(
            part("text/plain", "x"),
            headers=[
                {"name": "In-Reply-To", "value": "<p1@x>"},
                {"name": "References", "value": "<p0@x>\r\n <p1@x>"},
                {"name": "Reply-To", "value": "Talent <Talent@Acme.example>"},
            ],
        )
    )
    assert m.in_reply_to == "<p1@x>"
    assert m.references == ["<p0@x>", "<p1@x>"]
    assert m.reply_to == ["talent@acme.example"]


def test_empty_payload():
    m = parse_message({"id": "x", "payload": {"mimeType": "text/plain", "headers": []}})
    assert m.body_text == "" and m.thread_id == "x" and m.from_email == ""
