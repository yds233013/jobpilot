"""Live test 2026-11-06: the bot listed LinkedIn 'leads' from 2020-21 (dead postings)."""

from datetime import UTC, datetime

from jobpilot.recruiting import leads
from jobpilot.recruiting.discover import Hit

NOW = datetime(2026, 11, 6, 10, tzinfo=UTC)


def _hit(job_id, company="Deepgram"):
    return Hit(f"https://www.linkedin.com/jobs/view/solutions-engineer-at-{company.lower()}-{job_id}",
               f"Solutions Engineer at {company} | LinkedIn")


def test_years_old_linkedin_postings_are_not_leads():
    seen_live = [2243926728, 2737315506, 3075676350, 3119926272, 2618309747, 3814212022]
    assert leads.leads_from_hits([_hit(i) for i in seen_live], NOW) == []


def test_recent_linkedin_postings_stay():
    got = leads.leads_from_hits([_hit(4_400_000_001), _hit(2243926728, "Google")], NOW)
    assert [x.company for x in got] == ["Deepgram"]


def test_without_a_numeric_id_or_without_now_nothing_is_dropped():
    assert leads.leads_from_hits([_hit(2243926728)]) != []
    h = Hit("https://www.linkedin.com/jobs/view/gtm-at-zed/", "GTM Engineer - Zed - LinkedIn")
    assert leads.leads_from_hits([h], NOW) != []


def test_the_floor_only_rises_and_stays_below_real_ids():
    assert leads.stale_id_floor(datetime(2025, 8, 1)) == 4_000_000_000
    assert leads.stale_id_floor(datetime(2026, 11, 6)) < 4_500_000_000
    assert leads.stale_id_floor(datetime(2027, 11, 6)) > leads.stale_id_floor(datetime(2026, 11, 6))
