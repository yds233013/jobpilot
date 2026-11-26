"""Role-family matching: reviewable synonym lists per common family; GTM unchanged."""

from __future__ import annotations

import pytest

from jobpilot.recruiting import filters
from jobpilot.recruiting.ats import Role


def _r(title: str) -> Role:
    return Role("x:y:1", "ashby", "y", "Y", title)


CASES = {
    "design": (["Product Designer", "Senior UX Designer", "Design Engineer",
                "Brand Designer (Contract)", "UX Researcher"],
               ["Product Manager", "Software Engineer", "Interior design sales rep"]),
    "pm": (["Associate Product Manager", "Senior Product Manager, Growth", "APM",
            "Product Lead"],
           ["Project Manager", "Product Designer", "Product Marketing Manager"]),
    "swe": (["Software Engineer", "Backend Engineer", "Full Stack Developer", "SWE II",
             "Member of Technical Staff", "iOS Engineer"],
            ["Sales Engineer", "Data Analyst", "Account Executive"]),
    "ml": (["Machine Learning Engineer", "ML Engineer", "Applied Scientist", "AI Engineer",
            "Research Engineer, LLM", "MLE (New Grad)"],
           ["Software Engineer", "Sales Manager"]),
    "data": (["Data Scientist", "Analytics Engineer", "Data Engineer", "BI Analyst"],
             ["Software Engineer", "Database Sales"]),
    "devrel": (["Developer Advocate", "Developer Relations Engineer", "DevRel Lead"],
               ["Software Developer", "Relationship Manager"]),
    "solutions": (["Solutions Engineer", "Forward Deployed Engineer", "Solutions Architect",
                   "Customer Engineer", "FDE, New Grad"],
                  ["Software Engineer", "Account Executive"]),
    "bizops": (["BizOps Associate", "Strategy & Operations Manager", "Chief of Staff",
                "Business Operations Analyst"],
               ["Software Engineer", "Operations Engineer"]),
    "sales": (["Account Executive", "Founding AE", "SDR", "Business Development Representative",
               "Account Manager"],
              ["Sales Engineer", "Software Engineer"]),
}


@pytest.mark.parametrize("family", sorted(CASES))
def test_family_synonyms_match_their_titles_and_not_others(family):
    yes, no = CASES[family]
    for t in yes:
        ok, why = filters.family_check(_r(t), family)
        assert ok, f"{family} should match {t!r}: {why}"
    for t in no:
        ok, why = filters.family_check(_r(t), family)
        assert not ok, f"{family} should not match {t!r}: {why}"


def test_every_family_alias_points_to_a_known_family():
    assert set(filters.FAMILY_ALIASES.values()) <= set(filters.ROLE_FAMILIES)
    for name in ("design", "pm", "swe", "ml", "ai", "data", "devrel", "solutions", "fde",
                 "bizops", "strategy", "sales", "ae", "gtm"):
        assert filters.family_key(name) in filters.ROLE_FAMILIES, name


def test_gtm_family_behaviour_is_unchanged():
    gtm = filters.ROLE_FAMILIES["gtm engineering"]
    assert len(gtm) == 10 and gtm[0] == r"\bgtm engineer"
    for t in ("GTM Engineer", "Solutions Engineer", "Forward Deployed Engineer",
              "Software Engineer, Growth", "Sales Engineer", "RevOps Engineer"):
        assert filters.family_check(_r(t), "GTM engineering")[0], t
    for t in ("Account Executive", "Product Designer", "Software Engineer"):
        assert not filters.family_check(_r(t), "gtm")[0], t


def test_an_unknown_family_still_matches_its_words():
    assert filters.family_check(_r("Robotics Technician"), "robotics")[0]
    assert not filters.family_check(_r("Software Engineer"), "robotics")[0]


def test_linkedin_result_titles_without_the_suffix_still_parse():
    from jobpilot.recruiting import leads

    x = leads.lead_from_title("https://www.linkedin.com/jobs/view/a-1",
                              "Ripple hiring Data Engineer - New Grad in San Francisco, "
                              "California, United States")  # fmt: skip
    assert (x.company, x.title, x.location) == ("Ripple", "Data Engineer - New Grad",
                                                "San Francisco, California, United States")


def test_several_families_match_when_any_one_does():
    """The model passed "developer advocate, developer relations, devrel" and every role
    was excluded, including a real Developer Advocate (practice run, 2026-11-04)."""
    from jobpilot.recruiting.ats import Role
    from jobpilot.recruiting.filters import family_check

    role = Role("k", "ashby", "orbitly", "Orbitly", "Developer Advocate (Early Career)", "Remote")
    assert family_check(role, "developer advocate, developer relations, devrel")[0]
    assert family_check(role, "pm or devrel")[0]
    assert not family_check(role, "sales, bizops")[0]
