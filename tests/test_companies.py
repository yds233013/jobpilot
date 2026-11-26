import pytest

from jobpilot.tracker.companies import (
    classify_sender,
    companies_match,
    company_aliases,
    is_employer_domain,
    normalize_company,
    registrable_domain,
)

NOAH_VARIANTS = [
    "Noah",
    "HeyNoah",
    "heynoah.io",
    "Noah Inc.",
    "noah, inc",
    "NOAH LLC",
    "https://www.heynoah.io/careers",
    "riley@careers.heynoah.io",
    "  noah  ",
]


@pytest.mark.parametrize(
    "name,key",
    [
        ("Noah", "noah"),
        ("HeyNoah", "noah"),
        ("Noah Inc.", "noah"),
        ("Noah, Inc", "noah"),
        ("The Noah Company", "noah"),
        ("heynoah.io", "heynoah"),
        ("careers.heynoah.io", "heynoah"),
        ("jobs.acme.co.uk", "acme"),
        ("Café Labs GmbH", "cafelabs"),
        ("AT&T", "atandt"),
        ("Getaround", "getaround"),  # not CamelCase "Get"+"Around": keep it
        ("Co", "co"),  # never strip a name down to nothing
    ],
)
def test_normalize(name, key):
    assert normalize_company(name) == key


@pytest.mark.parametrize("a", NOAH_VARIANTS)
@pytest.mark.parametrize("b", NOAH_VARIANTS)
def test_all_noah_variants_match(a, b):
    assert companies_match(a, b)


@pytest.mark.parametrize(
    "a,b",
    [
        ("Noah", "Noam"),
        ("Scale AI", "Scaleway"),
        ("Stripe", "Strip"),
        ("Hey", "Heyday"),
    ],
)
def test_non_matches(a, b):
    assert not companies_match(a, b)


@pytest.mark.parametrize(
    "a,b",
    [
        ("Getaround", "Around"),
        ("getaround.com", "Around"),
        ("Rad AI", "Radio"),
        ("noah-ai.com", "Noah"),
        ("Heyday", "Day"),
        ("heyday.com", "Day"),  # remainder too short to be a safe alias
        ("GoDaddy", "Daddy"),
    ],
)
def test_alias_false_positives_are_gone(a, b):
    assert not companies_match(a, b)


def test_whole_token_aliases_only():
    assert company_aliases("heynoah.io") == {"heynoah", "noah"}
    assert company_aliases("hey-noah.io") == {"heynoah", "noah"}
    assert company_aliases("HeyNoah") == {"noah", "heynoah"}
    assert company_aliases("Radio") == {"radio"}
    assert company_aliases("Rad AI") == {"radai"}
    assert companies_match("joinhoney.com", "Honey")
    assert companies_match("Scale AI", "scaleai.com")


def test_domains():
    assert registrable_domain("a.b.heynoah.io") == "heynoah.io"
    assert registrable_domain("mail.acme.co.uk") == "acme.co.uk"
    assert is_employer_domain("heynoah.io")


@pytest.mark.parametrize("email,expected", [
    # hosted ATS / delivery infra: always that class, whatever the local part
    ("acme@acme.wd5.myworkdayjobs.com", "ats"),
    ("jane@acme.taleo.net", "ats"),
    ("careers@career4.successfactors.com", "ats"),
    ("x@fa-abc.oraclecloud.com", "ats"),
    ("x@sjobs.brassring.com", "ats"),
    ("jobs@acme.applytojob.com", "ats"),
    ("x@acme.breezy.hr", "ats"),
    ("x@acme.recruitee.com", "ats"),
    ("x@acme.avature.net", "ats"),
    ("no-reply@us.greenhouse-mail.io", "ats"),
    ("x@hire.lever.co", "ats"),
    ("bounce@bounces.sendgrid.net", "notification"),
    ("dse@docusign.net", "notification"),
    # dual-use vendor domains: automated -> ats/notification, humans -> unknown
    ("no-reply@greenhouse.io", "ats"),
    ("notifications@smartrecruiters.com", "ats"),
    ("jobs-noreply@linkedin.com", "notification"),
    ("no-reply@zoom.us", "notification"),
    ("calendar-notification@google.com", "notification"),
    ("noreply-careers@google.com", "notification"),
    ("donotreply@docusign.com", "notification"),
    ("mailer-daemon@berkeley.edu", "notification"),
    ("talent@workday.com", "unknown"),
    ("jane@zoom.us", "unknown"),
    ("hr@docusign.com", "unknown"),
    ("pi@berkeley.edu", "unknown"),
    ("recruiter@google.com", "unknown"),
    ("sam@greenhouse.io", "unknown"),
    # free mail, employers, garbage
    ("someone@gmail.com", "freemail"),
    ("dhh@hey.com", "freemail"),
    ("riley@heynoah.io", "employer"),
    ("no-reply@heynoah.io", "employer"),  # an employer's own automated mail
    ("mailer-daemon@heynoah.io", "notification"),
    ("not-an-address", "unknown"),
    ("x@localhost", "unknown"),
])  # fmt: skip
def test_classify_sender(email, expected):
    assert classify_sender(email) == expected


def test_is_employer_domain():
    assert is_employer_domain("heynoah.io")
    for d in ("gmail.com", "acme.wd5.myworkdayjobs.com", "zoom.us", "berkeley.edu"):
        assert not is_employer_domain(d)


# Phase 2 (EM decision): trailing Labs/AI/Inc/HQ/Technologies... are suffixes when the
# remaining core has >= 4 characters. Names only; domains are never stripped.
@pytest.mark.parametrize("a,b", [
    ("Hyperbolic Labs", "Hyperbolic"), ("Vals AI", "Vals"), ("Scale AI", "Scale"),
    ("Noah Labs", "Noah"), ("Acme Technologies Inc", "Acme"), ("Cardinal HQ", "Cardinal"),
])  # fmt: skip
def test_core_suffix_matches(a, b):
    assert companies_match(a, b)


@pytest.mark.parametrize("a,b", [
    ("Rad AI", "Rad"),  # core too short
    ("noah-ai.com", "Noah"),  # domains keep their labels
    ("Scale AI", "Scaleway"),
])  # fmt: skip
def test_core_suffix_limits(a, b):
    assert not companies_match(a, b)
