"""YC roles come from YC's public pages: free, dated, and new-grad fit as YC states it."""

import html
import json
from datetime import UTC, datetime, timedelta

from jobpilot.recruiting import assistant, filters, store, yc
from jobpilot.recruiting.ats import Role

NOW = datetime(2026, 11, 8, 12, tzinfo=UTC)


def _posting(i=1, title="Founding Engineer", experience="Any (new grads ok)", age="3 days",
             visa="Will sponsor", kind="Full-time"):
    return {"id": i, "title": title, "url": f"/companies/acme/jobs/x{i}", "location": "San Francisco, CA, US",
            "type": kind, "prettyRole": "Engineering", "salaryRange": "$150K - $180K",
            "minExperience": experience, "visa": visa, "companyUrl": "/companies/acme",
            "companyName": "Acme", "companyBatchName": "W25", "companyOneLiner": "Rockets",
            "createdAt": age}  # fmt: skip


def _page(*jobs):
    data = html.escape(json.dumps({"props": {"jobPostings": list(jobs)}}), quote=True)
    return f'<div data-page="{data}"></div>'.encode()


def _site(pages, hiring=()):
    calls = []

    def fetch(url, method, body, headers):
        assert method == "GET"
        calls.append(url)
        if url == yc.HIRING_URL:
            return 200, {}, json.dumps(list(hiring)).encode()
        return (200, {}, pages[url]) if url in pages else (404, {}, b"")

    fetch.calls = calls
    return fetch


def _conn():
    import sqlite3

    return store.ensure_schema(sqlite3.connect(":memory:"))


def test_posting_age_reads_every_way_yc_words_it():
    assert yc.posted_at("3 days", NOW) == (NOW - timedelta(days=3)).isoformat()
    assert yc.posted_at("about 2 months", NOW) == (NOW - timedelta(days=60)).isoformat()
    assert yc.posted_at("over 1 year", NOW) == (NOW - timedelta(days=365)).isoformat()
    assert yc.posted_at("about 20 hours", NOW) == (NOW - timedelta(hours=20)).isoformat()
    assert yc.posted_at("", NOW) is None and yc.posted_at(None, NOW) is None


def test_a_role_names_the_company_and_links_to_yc():
    r = yc.role_from(_posting(), NOW)
    assert (r.key, r.ats, r.company) == ("yc:acme:1", "yc", "Acme")
    assert r.url == "https://www.ycombinator.com/companies/acme/jobs/x1"
    assert "Y Combinator company (W25)" in r.description
    assert yc.role_from(_posting(kind="Internship"), NOW) is None


def test_new_grad_fit_is_what_yc_states():
    def ng(**kw):
        return filters.new_grad_check(yc.role_from(_posting(**kw), NOW))[0]

    assert ng(experience="Any (new grads ok)") is True
    assert ng(experience="1+ years") is True
    assert ng(experience="3+ years") is False
    assert ng(title="Senior Engineer") is False


def test_posted_this_week_uses_yc_age():
    f = filters.Filters(posted_within_days=7)
    assert filters.prefilter(yc.role_from(_posting(age="3 days"), NOW), f, NOW).kept
    assert not filters.prefilter(yc.role_from(_posting(age="11 days"), NOW), f, NOW).kept


def test_crawl_is_cached_and_newest_batches_come_first():
    hiring = [{"slug": "old", "batch": "Winter 2015"}, {"slug": "acme", "batch": "Spring 2026"}]
    url = f"{yc.SITE}/companies/acme/jobs"
    fetch = _site({url: _page(_posting())}, hiring)
    conn = _conn()
    assert [r.key for r in yc.jobs(conn, NOW, fetch)] == ["yc:acme:1"]
    assert yc.hiring_slugs(fetch) == ["acme", "old"]
    n = len(fetch.calls)
    assert [r.company for r in yc.jobs(conn, NOW + timedelta(hours=1), fetch)] == ["Acme"]
    assert len(fetch.calls) == n
    yc.jobs(conn, NOW + yc.CACHE_FOR + timedelta(minutes=1), fetch)
    assert len(fetch.calls) > n


def test_no_page_readable_says_so():
    import pytest

    with pytest.raises(yc.YCUnavailable):
        yc.jobs(_conn(), NOW, _site({}))


def test_only_a_request_to_look_at_yc_counts():
    assert yc.asked_for("can u look at yc roles")
    assert yc.asked_for("Y Combinator startups")
    assert not yc.asked_for("non-YC companies only")
    assert not yc.asked_for("cycling startups", None)
    assert yc.without_yc_words("YC founding engineer") == "founding engineer"


def test_mts_matches_the_spelled_out_title():
    r = Role(key="k", ats="yc", board="a", company="A", title="Member of Technical Staff")
    assert filters.family_check(r, "founding engineer and MTS")[0]


def test_a_role_line_never_opens_with_its_internal_number():
    got = assistant._no_ref_labels("Found:\n\n• **R2018:** Founding SWE at OpenAI\n"
                                   "R3: PM at Acme\nAsk about R3 any time.")  # fmt: skip
    assert got == "Found:\n\n• Founding SWE at OpenAI\nPM at Acme\nAsk about R3 any time."


def test_a_partly_read_crawl_is_said_in_the_search_result(monkeypatch):
    """yc.last_crawl says partial: find_roles tells the model the YC list may be short."""
    import types

    from jobpilot.recruiting import assistant as asst

    conn = _conn()
    store.set_state(conn, yc.STATE_KEY, {"at": store.now_s(NOW), "roles": [],
                                         "stats": {"partial": True, "read": 70, "pages": 100}})
    monkeypatch.setattr(yc, "jobs", lambda *a, **k: [yc.role_from(_posting(), NOW)])
    ra = asst.RecruitingAssistant.__new__(asst.RecruitingAssistant)
    ra._caveats, ra._profile_asks = {}, {}
    monkeypatch.setattr(ra, "_grad_years", lambda *a: [], raising=False)
    from jobpilot.recruiting.config import RecruitingProfile

    rp = RecruitingProfile(target_roles=("founding engineer",), seniority=("new grad",),
                             web_research=False)
    ctx = types.SimpleNamespace(conn=conn, rp=rp, fetch=None, sleep=None, llm=None, search=None)
    ra.recruit_ctx = lambda: ctx
    tctx = types.SimpleNamespace(now=NOW, chat_id="c", current_text="yc founding roles",
                                 extra_out=[], turn=1, human_texts=[])
    out = json.loads(ra._find_roles_once(tctx, {"role_family": "founding engineer"}))
    assert out["discovery"]["partial"] is True
    assert "only partly read (70 of 100)" in out["note"]
