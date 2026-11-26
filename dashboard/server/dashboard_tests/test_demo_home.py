"""The dashboard over a demo home (``jobpilot demo build``): badge flag, frozen clock,
and every page has data."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from jobpilot.cli import app


@pytest.fixture
def demo_home(jobpilot_home):
    from jobpilot.demo.build import build_demo

    return build_demo(jobpilot_home)


def get(client, url):
    r = client.get(url)
    assert r.status_code == 200, (url, r.content[:300])
    return r.json()


def test_meta_flags_demo_and_pages_have_data(client, demo_home):
    meta = get(client, "/api/meta")
    assert meta["demo"] is True and meta["demo_as_of"] == demo_home.as_of.isoformat()
    assert meta["user_email"] == "casey.candidate@example.com"
    today = get(client, "/api/today")
    assert today["generated_at"] == demo_home.as_of.isoformat()  # the demo's own clock
    sections = {s["key"]: s for s in today["sections"]}
    assert sections["went_quiet"]["items"] and sections["bounced"]["items"]
    assert today["suggestions"] and today["to_confirm"]
    pipe = get(client, "/api/pipeline")
    assert {a["status"] for a in pipe["applications"]} >= {"offer", "ghosted", "withdrawn"}
    assert get(client, "/api/traces/runs")["runs"]
    assert get(client, "/api/monitor")["findings"]


def test_real_home_is_not_a_demo(client, world):
    assert get(client, "/api/meta")["demo"] is False


def test_dashboard_home_option_sets_the_home(monkeypatch, tmp_path):
    import os

    import jobpilot_dashboard.serve as serve

    seen = []
    monkeypatch.setattr(serve, "run", lambda **kw: seen.append(os.environ["JOBPILOT_HOME"]))
    target = tmp_path / "some-demo"
    target.mkdir()
    r = CliRunner().invoke(app, ["dashboard", "--home", str(target)])
    assert r.exit_code == 0, r.output
    assert seen == [str(target)]
    r = CliRunner().invoke(app, ["dashboard", "--home", str(tmp_path / "missing")])
    assert r.exit_code == 1 and "jobpilot demo build" in " ".join(r.output.split())


def test_accept_all_needs_actions_and_stops_at_the_domain(client, demo_home):
    from django.test import override_settings

    pipe = get(client, "/api/pipeline")
    mid = next(a["id"] for a in pipe["applications"] if a["company"] == "Meridian Maps")
    url = f"/api/actions/applications/{mid}/accept-all"
    assert client.post(url).status_code == 403  # read-only by default
    with override_settings(JOBPILOT_ALLOW_ACTIONS=True):
        r = client.post(url, content_type="application/json", data="{}")
        assert r.status_code == 200, r.content
        d = r.json()
        assert len(d["accepted"]) == 1 and d["needs_domain"] == "meridianmaps.com"
        assert d["remaining"] == 2 and d["ok"] is False
        r = client.post(url, content_type="application/json",
                        data='{"confirm_domain": "meridianmaps.com"}')  # fmt: skip
        d = r.json()
        assert d["ok"] and d["remaining"] == 0
        assert d["application"]["company_domain"] == "meridianmaps.com"
        assert client.post("/api/actions/applications/9999/accept-all").status_code == 404


def test_cards_timeline_and_today_show_plain_english(client, demo_home):
    pipe = get(client, "/api/pipeline")
    texts = {a["company"]: a["latest_event_text"] for a in pipe["applications"]}
    assert texts["Halcyon Health"] == "Follow-up drafted"  # agent note on a follow-up draft
    assert texts["Lumen Robotics"] == "Offer received"
    for t in texts.values():
        assert t and "_" not in t and not any(c.isdigit() for c in t.split("(")[0]), t
    lumen = next(a["id"] for a in pipe["applications"] if a["company"] == "Lumen Robotics")
    detail = get(client, f"/api/applications/{lumen}")
    assert all("_" not in e["text"] for e in detail["timeline"])
    assert all(t["title"] for t in detail["tasks"])
    events = next(
        s for s in get(client, "/api/today?hours=168")["sections"] if s["key"] == "events"
    )
    assert events["items"] and not any("status:" in i["text"] or "email:" in i["text"]
                                       for i in events["items"])  # fmt: skip
    for s in get(client, "/api/today")["suggestions"]:
        assert "transition" not in s["change"] and "_" not in s["change"]


def test_today_has_questions_and_drafts_ready_in_gmail(client, demo_home):
    from django.test import override_settings

    d = get(client, "/api/today")
    assert [s["key"] for s in d["sections"] if s["key"] == "questions"] == ["questions"]
    (q,) = d["questions"]
    assert q["target"] == "Lumen Robotics / Infrastructure Engineer"
    assert "start date" in q["question"] and len(q["options"]) == 3
    assert d["drafts"] and all(x["title"].endswith("draft") for x in d["drafts"])
    titles = {x["title"] for x in d["drafts"]}
    assert {"Follow-up draft", "Reply with times draft"} <= titles
    prefix = "https://mail.google.com/mail/?authuser=casey.candidate%40example.com#"
    assert all(x["gmail_link"].startswith(prefix + "all/") for x in d["drafts"])
    assert d["gmail_drafts_link"] == prefix + "drafts"
    url = f"/api/actions/questions/{q['id']}/answer"
    assert (
        client.post(url, content_type="application/json", data='{"answer": "x"}').status_code == 403
    )
    with override_settings(JOBPILOT_ALLOW_ACTIONS=True):
        bad = client.post(url, content_type="application/json", data="{}")
        assert bad.status_code == 400
        r = client.post(url, content_type="application/json",
                        data='{"answer": "Two weeks after I sign"}')  # fmt: skip
        assert r.status_code == 200 and r.json()["status"] == "answered"
        assert client.post(url, content_type="application/json",
                           data='{"cancel": true}').status_code == 409  # fmt: skip
    assert get(client, "/api/today")["questions"] == []


def test_evals_table_fills_the_dataset_kind(client, world):
    rows = {r["id"]: r for r in get(client, "/api/evals/runs")["runs"]}
    assert rows["triage-a-run"]["dataset_kind"] == "real"
    assert rows["drafting-x-run"]["dataset"] is None
    assert rows["drafting-x-run"]["dataset_kind"] == "synthetic"  # the default: scenarios


def test_dataset_kind():
    from jobpilot.evals.compare import dataset_kind

    assert dataset_kind("triage", None) == "synthetic"
    assert dataset_kind("triage", "synthetic") == "synthetic"
    assert dataset_kind("drafting", "scenarios") == "synthetic"
    assert dataset_kind("triage", "real") == "real"
    assert dataset_kind("sim", None) == "sim" and dataset_kind("sim", "gate") == "sim"
    assert dataset_kind("triage", "gate") == "gate"
