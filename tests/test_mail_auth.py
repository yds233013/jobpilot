"""Sender authentication from Gmail's own Authentication-Results header."""

import pytest
from conftest import b64

from jobpilot.mail.auth import is_sender_authenticated, parse_results
from jobpilot.mail.mime import parse_message

GMAIL_TRACE = [
    ("Delivered-To", "candidate@example.com"),
    ("Received", "by 2002:a05:6a10:aa0b:b0:5a1:1c3:4d2 with SMTP id e11csp123; Tue, 27 Oct 2026"),
    ("X-Received", "by 2002:a17:90b:1b4e:b0:2e2 with SMTP id nv14mr; Tue, 27 Oct 2026"),
    ("ARC-Seal", "i=1; a=rsa-sha256; t=1793116800; cv=none; d=google.com; s=arc-20240605; b=x"),
    ("ARC-Message-Signature", "i=1; a=rsa-sha256; c=relaxed/relaxed; d=google.com; b=y"),
    ("ARC-Authentication-Results", "i=1; mx.google.com; dkim=pass header.i=@acme.com"),
    ("Return-Path", "<bounce@mail.acme.com>"),
    ("Received", "from mail.acme.com (mail.acme.com. [203.0.113.5]) by mx.google.com"),
    ("Received-SPF", "pass (google.com: domain of bounce@mail.acme.com designates 203.0.113.5)"),
]


def results(*resinfo: str) -> tuple[str, str]:
    return ("Authentication-Results", "mx.google.com;\r\n       " + ";\r\n       ".join(resinfo))


PASS = results(
    "dkim=pass header.i=@acme.com header.s=s1 header.b=AbCd",
    "spf=pass (google.com: domain of bounce@mail.acme.com designates 203.0.113.5 as "
    "permitted sender) smtp.mailfrom=bounce@mail.acme.com",
    "dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=acme.com",
)


def sender_block(from_value="Jane <jane@acme.com>", extra=()):
    return [
        ("DKIM-Signature", "v=1; a=rsa-sha256; d=acme.com; s=s1; b=..."),
        ("From", from_value),
        ("To", "candidate@example.com"),
        ("Subject", "Interview"),
        ("Message-ID", "<abc@acme.com>"),
        *extra,
    ]


def message(headers):
    payload = {
        "mimeType": "text/plain",
        "filename": "",
        "headers": [{"name": n, "value": v} for n, v in headers],
        "body": {"data": b64("hi")},
    }
    return parse_message(
        {"id": "m", "threadId": "t", "payload": payload, "internalDate": "1793116800000"}
    )


def test_dmarc_and_dkim_pass():
    m = message([*GMAIL_TRACE, PASS, *sender_block()])
    assert m.sender_authenticated
    assert m.authentication_results and m.authentication_results[0].startswith("mx.google.com")
    assert m.arc_authentication_results == ["i=1; mx.google.com; dkim=pass header.i=@acme.com"]


@pytest.mark.parametrize(
    "resinfo,ok",
    [
        (["dmarc=pass header.from=acme.com"], True),
        (["dkim=pass header.d=acme.com"], True),
        (["dkim=pass header.i=@mail.acme.com"], True),  # relaxed alignment
        (["dkim=pass header.i=recruiting@acme.com"], True),
        (["dkim=pass header.d=sendgrid.net", "dmarc=fail header.from=acme.com"], False),
        (["dkim=fail header.d=acme.com", "dmarc=fail header.from=acme.com"], False),
        (["dkim=neutral (body hash did not verify) header.i=@acme.com"], False),
        # round 5: aligned SPF counts when there is no dmarc result (DMARC would pass)
        # aligned SPF only is "weak" (round 6): not authenticated for assignment
        (["spf=pass smtp.mailfrom=jane@acme.com"], False),
        (["spf=pass smtp.mailfrom=bounce@mail.acme.com"], False),
        (["spf=pass smtp.mailfrom=bounce@sendgrid.net"], False),
        (["spf=pass smtp.mailfrom=jane@acme.com", "dmarc=fail header.from=acme.com"], False),
        (["dmarc=pass header.from=evil.com"], False),
        (["dkim=pass header.d=notacme.com"], False),
        (["dkim=pass header.d=acme.com.evil.com"], False),
    ],
)
def test_results_matrix(resinfo, ok):
    assert message([*GMAIL_TRACE, results(*resinfo), *sender_block()]).sender_authenticated is ok


def test_missing_header_is_unauthenticated():
    assert not message([*GMAIL_TRACE, *sender_block()]).sender_authenticated
    assert not message(sender_block()).sender_authenticated


def test_sender_inserted_copy_is_ignored():
    forged = results("dkim=pass header.d=acme.com", "dmarc=pass header.from=acme.com")
    # Gmail's real verdict says fail; the attacker's copy sits lower, among their headers.
    real = results("dkim=fail header.d=acme.com", "dmarc=fail header.from=acme.com")
    m = message([*GMAIL_TRACE, real, *sender_block(extra=[forged])])
    assert not m.sender_authenticated
    # Gmail added no verdict at all: a forged one below the sender's headers still loses.
    m = message([*GMAIL_TRACE, *sender_block(extra=[forged])])
    assert not m.sender_authenticated
    # and a forged copy placed above our trace headers but after a sender header
    m = message([("From", "Jane <jane@acme.com>"), forged, *GMAIL_TRACE])
    assert not m.sender_authenticated


def test_other_authserv_id_is_ignored():
    other = ("Authentication-Results", "mx.evil.com; dmarc=pass header.from=acme.com")
    assert not message([*GMAIL_TRACE, other, *sender_block()]).sender_authenticated


def test_subdomain_from_address():
    pass_sub = results("dkim=pass header.d=acme.com", "dmarc=pass header.from=careers.acme.com")
    m = message([*GMAIL_TRACE, pass_sub, *sender_block("Jane <jane@careers.acme.com>")])
    assert m.sender_authenticated  # dmarc for the exact From domain, dkim aligned too
    dkim_only = results("dkim=pass header.d=acme.com")
    m = message([*GMAIL_TRACE, dkim_only, *sender_block("Jane <jane@careers.acme.com>")])
    assert m.sender_authenticated  # relaxed: same organizational domain
    parent = results("dmarc=pass header.from=acme.com")  # relaxed alignment (round 5)
    m = message([*GMAIL_TRACE, parent, *sender_block("Jane <jane@careers.acme.com>")])
    assert m.sender_authenticated
    other = results("dmarc=pass header.from=other.com")
    m = message([*GMAIL_TRACE, other, *sender_block("Jane <jane@careers.acme.com>")])
    assert not m.sender_authenticated


def test_spoofed_display_name_cannot_borrow_authentication():
    # DKIM passes for evil.com; the display name pretends to be Acme.
    evil = results("dkim=pass header.d=evil.com", "dmarc=pass header.from=evil.com")
    m = message([*GMAIL_TRACE, evil, *sender_block('"jobs@acme.com" <attacker@evil.com>')])
    assert m.from_email == "attacker@evil.com"
    assert m.sender_authenticated  # authenticated as evil.com, which matches nothing of ours


def test_parse_results_handles_comments_and_folding():
    out = parse_results(PASS[1])
    assert ("dmarc", "pass", {"header.from": "acme.com"}) in out
    assert out[0][0] == "dkim" and out[0][2]["header.i"] == "@acme.com"


def test_direct_function():
    hdrs = [*GMAIL_TRACE, PASS]
    assert is_sender_authenticated(hdrs, "jane@acme.com")
    assert not is_sender_authenticated(hdrs, "jane@other.com")
    assert not is_sender_authenticated(hdrs, "")


def test_end_to_end_spoof_never_assigns(tmp_path):
    from jobpilot.tracker.repo import Tracker

    t = Tracker.open(tmp_path / "t.db")
    acme = t.upsert_application("Acme", "SWE", status="applied", company_domain="acme.com")
    evil = results("dkim=pass header.d=evil.com", "dmarc=pass header.from=evil.com")
    for from_value in (
        '"Acme Recruiting <jobs@acme.com>" <attacker@evil.com>',
        "(jane@acme.com, x) <attacker@evil.com>",
        "jobs@acme.com <attacker@evil.com>",
    ):
        m = message([*GMAIL_TRACE, evil, *sender_block(from_value)])
        assert m.from_email == "attacker@evil.com"
        assert all(x.kind != "assign" for x in t.match_message(m)), from_value
    # unauthenticated mail that really is From acme.com: only a suggestion
    m = message([*GMAIL_TRACE, *sender_block()])
    assert t.match_message(m).best.kind == "suggest"
    # authenticated: assign
    m = message([*GMAIL_TRACE, PASS, *sender_block()])
    assert (t.match_message(m).best.application.id, t.match_message(m).best.kind) == (
        acme.id,
        "assign",
    )
    t.close()


# --- round 4: Google Groups / mailing-list mail (real-world shape, anonymized) -------

GROUPS_AR = (
    "Authentication-Results",
    "mx.google.com;\r\n"
    "       dkim=pass header.i=@lists.example.edu header.s=google header.b=AbCd;\r\n"
    "       arc=pass (i=3 spf=pass spfdomain=example.edu dkim=pass dkdomain=example.edu "
    "dmarc=pass fromdomain=example.edu);\r\n"
    "       spf=pass (google.com: domain of grp+bncXYZ@lists.example.edu designates "
    "209.85.220.69 as permitted sender) smtp.mailfrom=grp+bncXYZ@lists.example.edu;\r\n"
    "       dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=example.edu;\r\n"
    "       dara=neutral header.i=@example.edu",
)
# Google adds more than the classic trace headers above its verdict on Groups mail.
GROUPS_TRACE = [
    ("Delivered-To", "candidate@example.com"),
    ("Received", "by 2002:a05:7300:1234 with SMTP id x; Tue, 27 Oct 2026 10:00:00 -0700"),
    ("X-Forwarded-Encrypted", "i=2; AJvYcCX..."),
    ("X-Google-Smtp-Source", "AGHT+IF..."),
    ("X-Received", "by 2002:a17:90b:1b4e with SMTP id nv14mr; Tue, 27 Oct 2026"),
    ("ARC-Seal", "i=4; a=rsa-sha256; t=1793116800; cv=pass; d=google.com; s=arc-20240605"),
    ("ARC-Message-Signature", "i=4; a=rsa-sha256; c=relaxed/relaxed; d=google.com"),
    ("ARC-Authentication-Results", "i=4; mx.google.com; dkim=pass header.i=@lists.example.edu"),
    ("Return-Path", "<grp+bncXYZ@lists.example.edu>"),
    ("Received", "from mail-sor-f69.google.com (mail-sor-f69.google.com. [209.85.220.69])"),
    ("Received-SPF", "pass (google.com: domain of grp+bncXYZ@lists.example.edu designates)"),
    ("X-Google-DKIM-Signature", "v=1; a=rsa-sha256; c=relaxed/relaxed; d=1e100.net"),
]


def groups_message(from_value, ar=GROUPS_AR, trace=GROUPS_TRACE):
    return message(
        [
            *trace[:-1],
            ar,
            trace[-1],  # one Google header even sits right below the verdict
            ("DKIM-Signature", "v=1; a=rsa-sha256; d=lists.example.edu; s=google"),
            ("From", from_value),
            ("To", "Group <grp@lists.example.edu>"),
            ("Subject", "[grp] Seminar on Friday"),
            ("List-Id", "<grp.lists.example.edu>"),
            ("List-Unsubscribe", "<mailto:grp+unsubscribe@lists.example.edu>"),
            ("Precedence", "list"),
        ]
    )


@pytest.mark.parametrize("from_value", ["Group <grp@lists.example.edu>", "Prof <prof@example.edu>"])
def test_google_groups_mail_is_authenticated(from_value):
    m = groups_message(from_value)
    assert m.sender_authenticated  # dkim=pass aligned to the From's organizational domain


def test_root_cause_was_the_position_rule():
    """The parser, nested comment, dara= and alignment were all fine; what rejected the
    real header was a Google-added header (not on the old trace allow-list) above it."""
    from jobpilot.mail.auth import _sender_authored, parse_results

    methods = [m for m, _, _ in parse_results(GROUPS_AR[1])]
    assert methods == ["dkim", "arc", "spf", "dmarc", "dara"]
    assert not any(_sender_authored(n.lower()) for n, _ in GROUPS_TRACE)
    plain = [*GMAIL_TRACE, GROUPS_AR, *sender_block("Group <grp@lists.example.edu>")]
    assert message(plain).sender_authenticated


def test_vendor_signed_by_gappssmtp_stays_unauthenticated():
    ar = results(
        "dkim=pass header.i=@vendor-io.20260707.gappssmtp.com header.s=x",
        "spf=none (google.com: no-reply@vendor.io does not designate permitted "
        "sender hosts) smtp.mailfrom=no-reply@vendor.io",
        "dmarc=fail (p=NONE sp=NONE dis=NONE) header.from=vendor.io",
    )
    m = message([*GROUPS_TRACE, ar, *sender_block("Vendor <no-reply@vendor.io>")])
    assert not m.sender_authenticated


def test_forged_copy_below_list_headers_is_still_ignored():
    forged = results("dkim=pass header.d=acme.com", "dmarc=pass header.from=acme.com")
    m = message([*GROUPS_TRACE, ("List-Id", "<x.lists.example.edu>"), forged, *sender_block()])
    assert not m.sender_authenticated


def test_authentication_results_list_keeps_every_copy_in_order():
    forged = results("dmarc=pass header.from=acme.com")
    real = results("dmarc=fail header.from=acme.com")
    m = message([*GMAIL_TRACE, real, *sender_block(extra=[forged])])
    assert m.authentication_results == [real[1], forged[1]]  # audit trail, top first
    assert not m.sender_authenticated  # trust comes only from Gmail's own (the first)


# --- round 5: RFC 8601 tokenizer, injection, fail-closed, SPF alignment ---------------

from jobpilot.mail.auth import parse_authentication_results  # noqa: E402
from jobpilot.mail.auth import verdict as level  # noqa: E402


def verdict(value, from_email):
    """Any trust at all (verified or weak); the tri-state is tested separately."""
    return level(value, from_email) != "none"


INJECTIONS = [
    '"a)b; dmarc=pass header.from=acme.com x"@evil.com',
    '"a; dmarc=pass header.from=acme.com"@evil.com',
    '"a\\"; dmarc=pass header.from=acme.com; x=\\""@evil.com',
    '"(; dmarc=pass header.from=acme.com)"@evil.com',
    '"\\\\"@evil.com; dmarc=pass header.from=acme.com',  # escaped backslash then a real ;
    '"x\\\\\\"; dmarc=pass header.from=acme.com"@evil.com',
]


@pytest.mark.parametrize("mailfrom", INJECTIONS)
def test_envelope_injection_cannot_forge_a_pass(mailfrom):
    value = (
        "mx.google.com; dkim=fail header.d=acme.com; spf=pass (google.com: domain of "
        f"{mailfrom} designates 1.2.3.4) smtp.mailfrom={mailfrom}; "
        "dmarc=fail (p=NONE) header.from=acme.com"
    )
    assert not verdict(value, "jane@acme.com")
    m = message([*GMAIL_TRACE, ("Authentication-Results", value), *sender_block()])
    assert not m.sender_authenticated


@pytest.mark.parametrize(
    "comment",
    [
        "(dmarc=pass header.from=acme.com)",
        "(a; dmarc=pass header.from=acme.com; b)",
        "(nested (x; dmarc=pass header.from=acme.com) still)",
        "(esc \\) ; dmarc=pass header.from=acme.com)",
        '(quote " ; dmarc=pass header.from=acme.com)',
    ],
)
def test_comments_never_create_results(comment):
    value = f"mx.google.com; spf=softfail {comment} smtp.mailfrom=x@evil.com"
    methods = [r.method for r in parse_authentication_results(value)[1]]
    assert methods == ["spf"]
    assert not verdict(value, "jane@acme.com")


def test_tokenizer_fuzz_never_crashes_or_passes():
    import random

    rng = random.Random(1234)
    alphabet = ' ;"()\\=@.abcdpassfilmrcx'
    for _ in range(3000):
        junk = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
        value = f"mx.google.com; dmarc=fail header.from=acme.com; spf=pass smtp.mailfrom={junk}"
        assert verdict(value, "jane@acme.com") is False  # dmarc=fail always wins
        parse_authentication_results(junk)  # must not raise


def test_unbalanced_quotes_or_comments_are_untrusted():
    assert parse_authentication_results('mx.google.com; dmarc=pass header.from="acme.com') is None
    assert not verdict("mx.google.com; dmarc=pass (unclosed header.from=acme.com", "a@acme.com")


@pytest.mark.parametrize(
    "value",
    [
        "mx.google.com; dmarc=pass header.from=acme.com; dmarc=pass header.from=acme.com",
        "mx.google.com; dmarc=pass header.from=acme.com; dmarc=fail header.from=acme.com",
        "mx.google.com; spf=pass smtp.mailfrom=a@acme.com; spf=fail smtp.mailfrom=a@acme.com",
        "mx.google.com; dkim=pass header.d=acme.com; dmarc=fail header.from=acme.com",
    ],
)
def test_duplicate_or_contradicting_results_are_refused(value):
    assert not verdict(value, "jane@acme.com")


def test_multiple_dkim_signatures_are_normal():
    value = (
        "mx.google.com; dkim=pass header.i=@sendgrid.info header.s=s1; "
        "dkim=pass header.i=@acme.com header.s=s2; spf=pass smtp.mailfrom=b@sendgrid.net"
    )
    assert verdict(value, "jane@acme.com")


def test_smtp_properties_do_not_satisfy_dmarc_or_dkim():
    value = "mx.google.com; dkim=pass smtp.mailfrom=acme.com; dmarc=pass smtp.mailfrom=acme.com"
    assert not verdict(value, "jane@acme.com")


# fail closed: Gmail's own trace must be above its verdict
LIVE_EXTERNAL_ORDER = [
    ("Delivered-To", "candidate@example.com"),
    ("Received", "by 2002:a05:6a10:aa0b:b0:5a1:1c3:4d2 with SMTP id e11csp123; Tue, 27 Oct 2026"),
    ("X-Received", "by 2002:a17:90b:1b4e:b0:2e2 with SMTP id nv14mr; Tue, 27 Oct 2026"),
    ("ARC-Seal", "i=1; a=rsa-sha256; t=1793116800; cv=none; d=google.com; s=arc-20240605; b=x"),
    ("ARC-Message-Signature", "i=1; a=rsa-sha256; c=relaxed/relaxed; d=google.com; b=y"),
    ("ARC-Authentication-Results", "i=1; mx.google.com; dkim=pass header.i=@acme.com"),
    ("Return-Path", "<bounce@mail.acme.com>"),
    (
        "Received",
        "from mail.acme.com (mail.acme.com. [203.0.113.5]) by mx.google.com with "
        "ESMTPS id a1si123; Tue, 27 Oct 2026 10:00:00 -0700",
    ),
    ("Received-SPF", "pass (google.com: domain of bounce@mail.acme.com designates 203.0.113.5)"),
]
SENDER_OWN = [
    ("ARC-Seal", "i=1; a=rsa-sha256; d=acme.com; s=arc"),
    ("DKIM-Signature", "v=1; a=rsa-sha256; d=acme.com; s=s1; b=..."),
    ("Received", "from internal.acme.com by mail.acme.com"),
    ("From", "Jane <jane@acme.com>"),
    ("To", "candidate@example.com"),
    ("Subject", "Interview"),
]


def test_live_external_order_is_authenticated():
    m = message([*LIVE_EXTERNAL_ORDER, PASS, *SENDER_OWN])
    assert m.sender_authenticated


@pytest.mark.parametrize(
    "trace",
    [
        [("Received", "from x by mx.google.com with ESMTPS id z")],
        [("Received", "by mail-ej1-f43.google.com with SMTP id y")],
        [("ARC-Authentication-Results", "i=1; mx.google.com; spf=pass")],
        [("ARC-Seal", "i=1; a=rsa-sha256; t=1; cv=none; d=google.com; s=arc-20240605; b=x")],
    ],
)
def test_any_one_google_trace_is_enough(trace):
    assert message([("Delivered-To", "me@x"), *trace, PASS, *SENDER_OWN]).sender_authenticated


@pytest.mark.parametrize(
    "above",
    [
        [],
        [("Delivered-To", "candidate@example.com")],
        [("Received", "by 2002:a05:6a10:aa0b with SMTP id e11csp123")],  # no google.com host
        [("Received", "from x by mx.evil.com")],
        [("Received", "from x.google.com.evil.com by mx.google.com.evil.com")],
        [("ARC-Authentication-Results", "i=1; mx.evil.com; dkim=pass")],
        [("ARC-Seal", "i=1; d=evil.com")],
    ],
)
def test_no_google_trace_fails_closed(above):
    assert not message([*above, PASS, *SENDER_OWN]).sender_authenticated


# SPF alignment (live Microsoft 365 case, anonymized)
MS365 = results(
    "dkim=pass header.i=@KNIGHTCORP.onmicrosoft.com header.s=selector1-KNIGHTCORP header.b=Zz",
    "arc=pass (i=1 spf=pass spfdomain=x.com dkim=pass dkdomain=knightcorp.onmicrosoft.com "
    "dmarc=pass fromdomain=x.com)",
    "spf=pass (google.com: domain of a@x.com designates 40.107.1.1 as permitted sender) "
    "smtp.mailfrom=a@x.com",
)


def test_microsoft_365_sender_without_dmarc_is_authenticated_via_aligned_spf():
    m = message([*LIVE_EXTERNAL_ORDER, MS365, *sender_block("A <a@x.com>")])
    assert m.sender_auth == "weak" and not m.sender_authenticated  # round 6: SPF-only


def test_spf_domain_comes_from_the_property_never_the_comment():
    value = (
        "mx.google.com; spf=pass (google.com: domain of a@x.com designates 1.2.3.4) "
        "smtp.mailfrom=bounce@evil.com"
    )
    assert not verdict(value, "a@x.com")
    value = "mx.google.com; spf=pass (google.com: domain of a@x.com designates 1.2.3.4)"
    assert not verdict(value, "a@x.com")


def test_arc_comment_contents_are_never_trusted():
    value = (
        "mx.google.com; arc=pass (i=1 spf=pass spfdomain=x.com dkim=pass dkdomain=x.com "
        "dmarc=pass fromdomain=x.com); spf=softfail smtp.mailfrom=a@x.com"
    )
    assert not verdict(value, "a@x.com")


def test_spf_alignment_needs_no_dmarc_result():
    value = "mx.google.com; spf=pass smtp.mailfrom=a@x.com; dmarc=fail (p=NONE) header.from=x.com"
    assert not verdict(value, "a@x.com")
    value = "mx.google.com; spf=pass smtp.mailfrom=a@x.com; dmarc=none header.from=x.com"
    assert level(value, "a@x.com") == "weak"  # round 6: dmarc=none + aligned SPF = weak


# --- round 6: fail-closed lexical/structural rules and the tri-state ---------------

# The reviewer's attack shape (reconstructed: the brief described it but did not paste
# the string): a ')' inside a quoted envelope local part closes Gmail's SPF comment
# early, and what follows looks like a dkim result.
REVIEWER = (
    "mx.google.com; dkim=fail header.d=acme.com; spf=pass (google.com: domain of "
    '"a) dkim=pass header.d=acme.com (x"@evil.com designates 203.0.113.9 as permitted '
    'sender) smtp.mailfrom="a) dkim=pass header.d=acme.com (x"@evil.com; '
    "dmarc=fail (p=NONE sp=NONE dis=NONE) header.from=acme.com"
)
DMARC_INJECTION = (
    "mx.google.com; spf=pass (google.com: domain of a)dmarc=pass header.from=acme.com(@evil.com "
    "designates 203.0.113.9 as permitted sender) smtp.mailfrom=a@evil.com"
)
BESTGUESS_INJECTION = (
    'mx.google.com; spf=pass (google.com: best guess record for domain of "x) '
    'dmarc=bestguesspass header.from=acme.com (y"@evil.com designates 203.0.113.9 as '
    'permitted sender) smtp.mailfrom="x) dmarc=bestguesspass (y"@evil.com'
)


@pytest.mark.parametrize("value", [REVIEWER, DMARC_INJECTION, BESTGUESS_INJECTION])
def test_reviewer_injections_are_untrusted(value):
    assert level(value, "jane@acme.com") == "none"
    m = message([*LIVE_EXTERNAL_ORDER, ("Authentication-Results", value), *SENDER_OWN])
    assert m.sender_auth == "none" and not m.sender_authenticated


@pytest.mark.parametrize(
    "bad",
    [
        'smtp.mailfrom="quoted"@evil.com',  # any quote
        "smtp.mailfrom=a(b)@evil.com",
        "smtp.mailfrom=",
        "smtp.mailfrom=a\\b@evil.com",
    ],
)
def test_rule_a_mailfrom_must_be_a_plain_address(bad):
    value = f"mx.google.com; dkim=pass header.d=acme.com; spf=pass {bad}"
    assert level(value, "jane@acme.com") == "none"


@pytest.mark.parametrize(
    "comment",
    [
        "(google.com: domain of a;b@evil.com designates 1.2.3.4)",
        "(google.com: domain of a=b@evil.com designates 1.2.3.4)",
        "(google.com: domain of a@evil.com designates (1.2.3.4))",  # nested
        "(google.com: domain of a@evil.com designates 1.2.3.4",  # unbalanced
        "(google.com: domain of a)@evil.com designates 1.2.3.4)",
    ],
)
def test_rule_a_spf_comment_must_be_plain(comment):
    value = (
        f"mx.google.com; dkim=pass header.d=acme.com; spf=pass {comment} smtp.mailfrom=a@acme.com"
    )
    assert level(value, "jane@acme.com") == "none"


@pytest.mark.parametrize(
    "method,ok",
    [
        ("bimi=pass header.d=acme.com", True),
        ("iprev=pass policy.iprev=1.2.3.4", True),
        ("auth=pass smtp.auth=x", True),
        ("x-custom=pass", True),
        ("dara=neutral", True),
        ("vbr=pass", False),
        ("sender-id=pass", False),
        ("domainkeys=pass", False),
        ("x", False),
        ("dmarcpass=pass", False),
    ],
)
def test_rule_b_method_allow_list(method, ok):
    value = (
        f"mx.google.com; dkim=pass header.d=acme.com; spf=pass smtp.mailfrom=a@acme.com; {method}"
    )
    assert (level(value, "jane@acme.com") == "verified") is ok


@pytest.mark.parametrize(
    "order,ok",
    [
        (
            [
                "dkim=pass header.d=acme.com",
                "arc=pass",
                "spf=pass smtp.mailfrom=a@acme.com",
                "dmarc=pass header.from=acme.com",
                "dara=neutral",
            ],
            True,
        ),
        (
            [
                "dkim=pass header.d=acme.com",
                "dkim=pass header.d=esp.com",
                "spf=pass smtp.mailfrom=a@acme.com",
            ],
            True,
        ),
        (["spf=pass smtp.mailfrom=a@acme.com", "dkim=pass header.d=acme.com"], False),
        (["dmarc=pass header.from=acme.com", "spf=pass smtp.mailfrom=a@acme.com"], False),
        (["dkim=pass header.d=acme.com", "dara=neutral", "dmarc=pass header.from=acme.com"], False),
        (["arc=pass", "dkim=pass header.d=acme.com"], False),
        (["dkim=pass header.d=acme.com", "arc=pass", "arc=pass"], False),
    ],
)
def test_rule_c_gmail_order(order, ok):
    value = "mx.google.com; " + "; ".join(order)
    assert (level(value, "jane@acme.com") == "verified") is ok


@pytest.mark.parametrize(
    "resinfo,expected",
    [
        (["dmarc=pass header.from=acme.com"], "verified"),
        (["dkim=pass header.d=mail.acme.com"], "verified"),
        (["spf=pass smtp.mailfrom=a@acme.com"], "weak"),
        (["spf=pass smtp.mailfrom=a@acme.com", "dmarc=none header.from=acme.com"], "weak"),
        (["spf=pass smtp.mailfrom=a@acme.com", "dmarc=bestguesspass header.from=acme.com"], "weak"),
        (["dmarc=bestguesspass header.from=acme.com"], "none"),  # a guess is not a pass
        (["spf=pass smtp.mailfrom=a@acme.com", "dmarc=fail header.from=acme.com"], "none"),
        (["spf=pass smtp.mailfrom=a@other.com"], "none"),
        (["dkim=pass header.d=other.com"], "none"),
    ],
)
def test_tri_state(resinfo, expected):
    m = message([*LIVE_EXTERNAL_ORDER, results(*resinfo), *SENDER_OWN])
    assert m.sender_auth == expected
    assert m.sender_authenticated is (expected == "verified")


def test_google_trace_is_necessary_but_never_sufficient():
    # trace present, but the verdict only has SPF: weak, never verified
    m = message([*LIVE_EXTERNAL_ORDER, results("spf=pass smtp.mailfrom=a@acme.com"), *SENDER_OWN])
    assert m.sender_auth == "weak"
    # trace present, no verdict at all: none
    assert message([*LIVE_EXTERNAL_ORDER, *SENDER_OWN]).sender_auth == "none"
    # forged trace + forged verdict *inside the sender's block*: none
    forged = [("From", "Jane <jane@acme.com>"), *LIVE_EXTERNAL_ORDER, PASS]
    assert message(forged).sender_auth == "none"
    # no trace: none, even with a perfect verdict
    assert message([PASS, *SENDER_OWN]).sender_auth == "none"


def test_only_verified_can_assign(tmp_path):
    from jobpilot.tracker.repo import Tracker

    t = Tracker.open(tmp_path / "t.db")
    t.upsert_application("Acme", "SWE", status="applied", company_domain="acme.com")
    for resinfo, kind, conf in (
        (["dkim=pass header.d=acme.com"], "assign", 1.0),
        (["spf=pass smtp.mailfrom=jane@acme.com"], "suggest", 0.8),
        ([], "suggest", 0.7),
    ):
        hdrs = [*LIVE_EXTERNAL_ORDER, *([results(*resinfo)] if resinfo else []), *SENDER_OWN]
        best = t.match_message(message(hdrs)).best
        assert (best.kind, best.confidence) == (kind, conf), resinfo
    t.close()


def test_parse_results_drops_junk_entries():
    out = parse_results("mx.google.com; dkim=pass header.d=a.com; x; zz=1; spf=none")
    assert [m for m, _, _ in out] == ["dkim", "spf"]


# --- round 7: real Gmail shapes from the live scan (domains anonymized) -------------

REAL_SHAPES = {
    # header.b quoted because it contains '/' (turing.com-like)
    "quoted_header_b": (
        "dev@example-turing.com",
        "mx.google.com;\r\n"
        '       dkim=pass header.i=@example-turing.com header.s=google header.b="rBJ8G7l/";\r\n'
        "       spf=pass (google.com: domain of dev@example-turing.com designates "
        "209.85.220.41 as permitted sender) smtp.mailfrom=dev@example-turing.com;\r\n"
        "       dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=example-turing.com",
    ),
    # SendGrid: mailfrom quoted because of '=', unquoted inside the spf comment
    "sendgrid_quoted_mailfrom": (
        "jobs@example-hire.com",
        "mx.google.com;\r\n"
        "       dkim=pass header.i=@em.example-hire.com header.s=s1 header.b=AbCdEf12;\r\n"
        '       dkim=pass header.i=@sendgrid.info header.s=smtpapi header.b="x+Y/z0==";\r\n'
        "       spf=pass (google.com: domain of "
        "bounces+105946439-a576-user=example.edu@em.example-hire.com designates "
        "168.245.1.2 as permitted sender) "
        'smtp.mailfrom="bounces+105946439-a576-user=example.edu@em.example-hire.com";\r\n'
        "       dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=example-hire.com",
    ),
    # Proofpoint/Bloomberg-style msprvs1 bounce address
    "msprvs1": (
        "news@example-bb.com",
        "mx.google.com;\r\n"
        '       dkim=pass header.i=@example-bb.com header.s=s2 header.b="Qw+e/rT=";\r\n'
        "       spf=pass (google.com: domain of "
        "msprvs1=20761zaBrMRpy=bounces-266693-14@bounce.example-bb.com designates "
        "148.163.1.1 as permitted sender) "
        'smtp.mailfrom="msprvs1=20761zaBrMRpy=bounces-266693-14@bounce.example-bb.com";\r\n'
        "       dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=example-bb.com",
    ),
    # two DKIM signatures incl. amazonses, no arc
    "two_dkims_amazonses": (
        "hello@example-uni.com",
        "mx.google.com;\r\n"
        '       dkim=pass header.i=@example-uni.com header.s=a1 header.b="Kq/9+aB=";\r\n'
        '       dkim=pass header.i=@amazonses.com header.s=b2 header.b="Zz+0/yX=";\r\n'
        "       spf=pass (google.com: domain of 0100018c-abcd-ef01@amazonses.com designates "
        "54.240.1.1 as permitted sender) smtp.mailfrom=0100018c-abcd-ef01@amazonses.com;\r\n"
        "       dmarc=pass (p=QUARANTINE sp=QUARANTINE dis=NONE) header.from=example-uni.com",
    ),
    # dkim; arc=pass (i=1); spf; dmarc; dara=neutral
    "arc_and_dara": (
        "team@example-vals.ai",
        "mx.google.com;\r\n"
        '       dkim=pass header.i=@example-vals.ai header.s=google header.b="AbC/dEf+";\r\n'
        "       arc=pass (i=1);\r\n"
        "       spf=pass (google.com: domain of team@example-vals.ai designates "
        "209.85.220.65 as permitted sender) smtp.mailfrom=team@example-vals.ai;\r\n"
        "       dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=example-vals.ai;\r\n"
        "       dara=neutral header.i=@example-vals.ai",
    ),
}


@pytest.mark.parametrize("name", list(REAL_SHAPES))
def test_real_gmail_shapes_are_verified(name):
    from_email, value = REAL_SHAPES[name]
    assert level(value, from_email) == "verified", name
    m = message(
        [
            *LIVE_EXTERNAL_ORDER,
            ("Authentication-Results", value),
            *sender_block(f"Sender <{from_email}>"),
        ]
    )
    assert m.sender_auth == "verified"


def test_real_microsoft_shape_without_dmarc_is_weak():
    value = (
        "mx.google.com;\r\n"
        "       dkim=pass header.i=@KNIGHTCORP.onmicrosoft.com header.s=selector1-KNIGHTCORP "
        'header.b="Zz/Yy+Xx";\r\n'
        "       arc=pass (i=1 spf=pass spfdomain=example-x.com dkim=pass "
        "dkdomain=knightcorp.onmicrosoft.com dmarc=pass fromdomain=example-x.com);\r\n"
        "       spf=pass (google.com: domain of a@example-x.com designates 40.107.1.1 as "
        "permitted sender) smtp.mailfrom=a@example-x.com"
    )
    assert level(value, "a@example-x.com") == "weak"  # SPF-only: suggest, not assign


@pytest.mark.parametrize(
    "value",
    [
        # a quote that is not the whole value
        'mx.google.com; dkim=pass header.d=acme.com; spf=pass smtp.mailfrom="a"@acme.com',
        'mx.google.com; dkim=pass header.d=acme.com; spf=pass smtp.mailfrom=a"b"@acme.com',
        # quoted value with a forbidden character
        'mx.google.com; dkim=pass header.d=acme.com header.b="a b"',
        'mx.google.com; dkim=pass header.d=acme.com header.b="a;b"',
        'mx.google.com; dkim=pass header.d=acme.com header.b="a@b"',  # '@' not in b= charset
        'mx.google.com; dkim=pass header.d=acme.com; spf=pass smtp.mailfrom="a(b@acme.com"',
        # quotes on a property that is never quoted, or on a method value
        'mx.google.com; dkim=pass header.d=acme.com policy.x="y"',
        'mx.google.com; dkim="pass" header.d=acme.com',
        # quote inside a comment, unbalanced quote
        'mx.google.com; dkim=pass header.d=acme.com; dmarc=pass (p="NONE") header.from=acme.com',
        'mx.google.com; dkim=pass header.d=acme.com header.b="abc',
        # comment glued to a value
        "mx.google.com; dkim=pass header.d=acme.com; spf=pass smtp.mailfrom=a(b)@acme.com",
        # mailfrom not echoed in Gmail's spf comment
        "mx.google.com; dkim=pass header.d=acme.com; spf=pass (google.com: domain of "
        "x@other.com designates 1.2.3.4 as permitted sender) smtp.mailfrom=a@acme.com",
    ],
)
def test_quotes_only_as_whole_plain_values(value):
    assert level(value, "jane@acme.com") == "none"


@pytest.mark.parametrize(
    "addr",
    [
        "bounces+1-a=b@em.acme.com",
        "msprvs1=x=y@bounce.acme.com",
        "a.b+c@acme.com",
        "o'brien@acme.com",
        "x!#$%&*/?^_`{|}~-@acme.com",
    ],
)
def test_plain_address_charset_quoted_or_not(addr):
    for mailfrom in (addr, f'"{addr}"'):
        value = (
            f"mx.google.com; dkim=pass header.d=acme.com; spf=pass (google.com: "
            f"domain of {addr} designates 1.2.3.4 as permitted sender) "
            f"smtp.mailfrom={mailfrom}"
        )
        assert level(value, "jane@acme.com") == "verified", mailfrom


def test_round6_injections_still_fail_closed():
    for value in (REVIEWER, DMARC_INJECTION, BESTGUESS_INJECTION):
        assert level(value, "jane@acme.com") == "none"
