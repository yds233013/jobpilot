"""``jobpilot suggestions --accept-company``: accept one application's pending
suggestions oldest first, each through ``accept_suggestion``, stopping at a domain."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from jobpilot.agent.pipeline import accept_all_for_application, pending_for_application
from jobpilot.agent.store import Store
from jobpilot.cli import app
from jobpilot.tracker.repo import Tracker

runner = CliRunner()


@pytest.fixture
def demo_home(jobpilot_home):
    """The demo world: Meridian Maps has a name-matched invite, a domain to confirm
    and a name-matched assessment pending (no domain recorded yet)."""
    from jobpilot.demo.build import build_demo

    build_demo(jobpilot_home)
    return jobpilot_home


def _meridian(home):
    tracker = Tracker.open(home / "jobpilot.db")
    app_ = next(a for a in tracker.list_applications() if a.company == "Meridian Maps")
    return tracker, Store(tracker.conn), app_


def flat(out: str) -> str:
    return " ".join(out.split())


def test_order_is_chronological_and_stops_at_the_domain(demo_home):
    tracker, store, app_ = _meridian(demo_home)
    try:
        queue = pending_for_application(store, app_.id)
        assert [s.kind for s in queue] == ["transition", "domain", "transition"]
        res = accept_all_for_application(tracker, store, app_.id, now=app_.updated_at)
        assert res.accepted == [queue[0].id] and res.stopped_at == queue[1].id
        assert res.needs_domain == "meridianmaps.com" and res.remaining == 2
        assert tracker.get(app_.id).status == "interviewing"
        assert tracker.get(app_.id).company_domain is None  # never recorded silently
        res = accept_all_for_application(tracker, store, app_.id, now=app_.updated_at,
                                         confirm_domain="meridianmaps.com")  # fmt: skip
        assert res.stopped_at is None and res.remaining == 0
        assert set(res.accepted) | set(res.also_applied) == {queue[1].id, queue[2].id}
        assert tracker.get(app_.id).company_domain == "meridianmaps.com"
    finally:
        tracker.close()


def test_a_wrong_domain_is_not_confirmed(demo_home):
    tracker, store, app_ = _meridian(demo_home)
    try:
        res = accept_all_for_application(tracker, store, app_.id, now=app_.updated_at,
                                         confirm_domain="meridian-maps.com")  # fmt: skip
        assert res.needs_domain == "meridianmaps.com" and len(res.accepted) == 1
        assert tracker.get(app_.id).company_domain is None
    finally:
        tracker.close()


def test_cli_accept_company(demo_home):
    r = runner.invoke(app, ["suggestions", "--accept-company", "meridian maps"])
    out = flat(r.output)
    assert r.exit_code == 1, r.output  # stopped: the user must confirm the domain
    assert "Accepted 1 suggestion(s) for Meridian Maps" in out
    assert "--confirm-domain meridianmaps.com" in out
    r = runner.invoke(app, ["suggestions", "--accept-company", "Meridian Maps",
                            "--confirm-domain", "meridianmaps.com"])  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "Meridian Maps / Infrastructure Engineer is now interviewing" in flat(r.output)
    r = runner.invoke(app, ["suggestions", "--accept-company", "Meridian Maps"])
    assert r.exit_code == 0 and "No pending suggestions" in r.output


def test_cli_accept_company_errors(demo_home):
    r = runner.invoke(app, ["suggestions", "--accept-company", "Nonexistent Corp"])
    assert r.exit_code == 1 and "no application matches" in flat(r.output)
    r = runner.invoke(app, ["suggestions", "--accept-company", "Meridian Maps", "--accept", "1"])
    assert r.exit_code == 1 and "use one of" in flat(r.output)
