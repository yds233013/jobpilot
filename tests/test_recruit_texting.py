"""Texting like a person (2026-11-04): one full card per draft instead of a robotic
summary + "tap Review", redrafting one person replaces their old draft, the sweep's
summary in plain words, briefs that quote each line once, and calendar events linked to
the tracked application they belong to."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from jobpilot.recruiting import config as rconfig
from jobpilot.recruiting import outreach
from jobpilot.recruiting.evals.scenarios import _model
from jobpilot.recruiting.evals.world import NOW, PROFILE, make_world


def _two_people_chat(monkeypatch):
    from phase2_helpers import make_cfg

    from jobpilot.recruiting import people as rpeople
    from jobpilot.recruiting.assistant import RecruitingAssistant

    class Two:
        name = "fixed"

        def find(self, role, company, rp, *, limit):
            return [rpeople.Person("Priya Raman", "Recruiter", "recruiter", "fixed",
                                   email="priya@acme.example", email_status="verified"),
                    rpeople.Person("Dana Okafor", "ML Lead", "hiring_manager", "fixed",
                                   email="dana@acme.example", email_status="unverified")]

    w = make_world(model=_model())
    monkeypatch.setattr(rconfig, "load", lambda cfg: PROFILE)
    a = RecruitingAssistant.for_terminal(
        make_cfg(), recruit_ctx_factory=lambda _: w.ctx(providers=[Two()]))
    tctx = SimpleNamespace(now=NOW, extra_out=[])
    h = a.extra_handlers()
    h["find_roles"](tctx, {"refresh": True, "keywords": None})
    found = json.loads(h["find_roles"](tctx, {"refresh": False, "keywords": None}))
    ref = next(r["ref"] for r in found["roles"] if r["url"].endswith("/101"))
    return a, w, tctx, h, ref


def test_chat_shows_each_draft_in_full_as_its_own_message(jobpilot_home, monkeypatch):
    a, w, tctx, h, r = _two_people_chat(monkeypatch)
    try:
        h["find_people"](tctx, {"role": r})
        # find_people's only shown message: the tap-to-open LinkedIn searches
        assert [m.text.startswith("Open on LinkedIn: ") for m in tctx.extra_out] == [True]
        tctx.extra_out.clear()
        out = json.loads(h["draft_outreach"](tctx, {"role": r, "person": None, "change": None}))
        drafted = out["drafted_for"]
        assert drafted, out
        assert len(tctx.extra_out) == len(drafted)  # one message per person, no summary
        b = outreach.batch(w.conn, out["batch"])
        for msg, item in zip(tctx.extra_out, outreach.live_items(b), strict=True):
            assert item["name"] in msg.text and item["body"] in msg.text
            assert item["note"] in msg.text and f"#{item['id']}" in msg.text
            assert [x.label for x in msg.buttons] == ["Approve", "Skip"]
            assert "Found " not in msg.text and "Review" not in msg.text
    finally:
        a.close()
        w.close()


def test_redo_one_person_replaces_only_their_draft(jobpilot_home, monkeypatch):
    from jobpilot.assistant.tools import ToolError

    a, w, tctx, h, r = _two_people_chat(monkeypatch)
    try:
        h["find_people"](tctx, {"role": r})
        first = json.loads(h["draft_outreach"](tctx, {"role": r, "person": None,
                                                     "change": None}))
        names = {d["name"] for d in first["drafted_for"]}
        assert {"Priya Raman", "Dana Okafor"} <= names, first
        tctx.extra_out.clear()
        redo = json.loads(h["draft_outreach"](tctx, {"role": r, "person": "dana",
                                                    "change": "shorter please"}))
        assert [d["name"] for d in redo["drafted_for"]] == ["Dana Okafor"]
        assert redo["replaced_older_drafts"] == 1
        assert len(tctx.extra_out) == 1 and "Dana Okafor" in tctx.extra_out[0].text
        waiting = [i for b in outreach.open_batches(w.conn, NOW)
                   for i in outreach.live_items(b)]
        assert sorted(i["name"] for i in waiting) == ["Dana Okafor", "Priya Raman"]  # no dupes
        old = outreach.batch(w.conn, first["batch"])
        dana_old = next(i for i in old["items"] if i["name"] == "Dana Okafor")
        assert dana_old["status"] == "skipped" and outreach.SUPERSEDED in dana_old["error"]
        # the old card's Approve says it was replaced; nothing reaches Gmail
        res = outreach.decide(w.conn, old["id"], old["nonce"], "approve", now=NOW, mail=w.mail,
                              home=w.home, item_id=dana_old["id"])
        assert not res.ok and "replaced" in res.text and not w.mail.drafts
        with pytest.raises(ToolError, match="Priya Raman"):
            h["draft_outreach"](tctx, {"role": r, "person": "Nobody Here", "change": None})
    finally:
        a.close()
        w.close()


def test_the_users_change_request_reaches_the_writer_fenced():
    from jobpilot.recruiting.people import Person

    seen = []

    class LLM:
        def complete(self, role, **kw):
            seen.append(kw["messages"][0]["content"])
            raise outreach.LLMError("stop here")

    voice = SimpleNamespace(brief=lambda: SimpleNamespace(prompt_block=lambda: ""))
    r = SimpleNamespace(company="Acme", title="GTM Engineer", location="SF", department="",
                        description="We build things.")
    p = Person("Dana Okafor", "Head of Growth", "hiring_manager", "x")
    with pytest.raises(outreach.LLMError):
        outreach.write(LLM(), voice, r, p, PROFILE, ask="make it shorter")
    assert "<user_ask>" in seen[0] or "user_ask" in seen[0]
    assert "make it shorter" in seen[0]
    with pytest.raises(outreach.LLMError):
        outreach.write(LLM(), voice, r, p, PROFILE)
    assert "user_ask" not in seen[1]  # no ask: the recorded writer prompt is unchanged


def test_sweep_summary_reads_like_a_person():
    b = {"items": [
        {"name": "Dana Okafor", "person_title": "Head of Growth", "kind": "hiring_manager",
         "company": "Relaypoint", "role_title": "GTM Engineer", "email_to": "dev@r.example",
         "email_status": "unverified", "status": "proposed", "note": "hi"},
        {"name": "Maya Okafor", "person_title": "CEO", "kind": "team", "company": "Relaypoint",
         "role_title": "GTM Engineer", "email_to": None, "email_status": "none",
         "status": "proposed", "note": "hi"}]}
    text = outreach.summary_text(b)
    assert text.startswith("New role for you: GTM Engineer at Relaypoint.")
    assert "for 2 people" in text and "unverified guess" in text and "LinkedIn note only" in text
    assert "Found " not in text and " + " not in text
    assert len(text.splitlines()) <= 5


# -- the brief quotes each line once -------------------------------------------------------


def test_brief_quotes_a_posting_line_once():
    from jobpilot.recruiting import brief

    line = "Relaypoint is a seed-stage startup (9 people) building revenue workflows."
    w = brief.Fact(line + " As our first GTM Engineer you will build automations.", "posting")
    b = brief.Brief("R1", "GTM Engineer", "Relaypoint", "SF", "https://x.example/1",
                    what_company_does=w,
                    facts={"stage": brief.Fact(line, "posting"), "funding": None,
                           "size": brief.Fact(line, "posting")},
                    split_known=False)
    text = brief.render(b)
    assert text.count("seed-stage startup (9 people)") == 1
    assert "*What they do (also stage and size):* “Relaypoint is a seed-stage" in text
    assert "*Stage" not in text and "*Size" not in text
    assert "*Funding:* unknown" in text and "Requirements" not in text
    assert "day-to-day" not in text  # the quote already says what the hire does
    assert "word for word" not in text


# -- calendar events linked to a tracked application ----------------------------------------


def _tracker(tmp_path):
    from jobpilot.tracker.repo import Tracker

    t = Tracker.open(tmp_path / "jobpilot.db")
    now = datetime(2026, 11, 4, tzinfo=UTC).isoformat()
    t.conn.execute("INSERT INTO applications (company, company_key, company_domain, role, "
                   "status, created_at, updated_at) VALUES ('Larkspur', 'larkspur', 'larkspur.io', "
                   "'Software Engineer', 'applied', ?, ?)", (now, now))
    t.conn.execute("INSERT INTO applications (company, company_key, company_domain, role, "
                   "status, created_at, updated_at) VALUES ('Birch', 'birch', 'birch.dev', "
                   "'Data Engineer', 'applied', ?, ?)", (now, now))
    t.conn.commit()
    return t


def test_event_with_no_company_links_by_attendee_domain(tmp_path):
    from jobpilot.tracker.event_links import link_event

    t = _tracker(tmp_path)
    try:
        link = link_event(t.conn, "Owen Tsai <> Yash Shah",
                          ["owen@larkspur.io", "yash@example.edu"],
                          self_addresses=["yash@example.edu"], self_names=["Yash Shah"])
        assert link is not None and link.label() == "Larkspur (Owen Tsai)"
        assert link.via == "domain"
        # free mail, the user's own address, or nothing at all: unknown stays unknown
        assert link_event(t.conn, "Owen Tsai <> Yash Shah", ["owen@gmail.com"],
                          self_names=["Yash Shah"]) is None
        assert link_event(t.conn, "Owen Tsai <> Yash Shah", []) is None
        # two applications in the evidence: ambiguous, unknown
        assert link_event(t.conn, "Sync", ["a@larkspur.io", "b@birch.dev"]) is None
        # the title already names the company: nothing to add
        assert link_event(t.conn, "Larkspur onsite", ["owen@larkspur.io"]) is None
    finally:
        t.close()


def test_event_links_by_a_known_contact_name(tmp_path):
    from jobpilot.relationships.store import ensure
    from jobpilot.tracker.event_links import link_event

    t = _tracker(tmp_path)
    try:
        ensure(t.conn)
        app_id = t.conn.execute("SELECT id FROM applications WHERE company = 'Larkspur'"
                                ).fetchone()[0]
        t.conn.execute("INSERT INTO rel_contacts (email, name, company, application_id, "
                       "first_seen_at, updated_at) VALUES ('owen.chau@gmail.com', "
                       "'Owen Tsai', 'Larkspur', ?, '2026-11-01', '2026-11-01')", (app_id,))
        t.conn.commit()
        by_name = link_event(t.conn, "Owen Tsai <> Yash Shah", [], self_names=["Yash Shah"])
        assert by_name is not None and by_name.label() == "Larkspur (Owen Tsai)"
        assert by_name.via == "name"
        assert link_event(t.conn, "Priya Raman <> Yash Shah", []) is None
    finally:
        t.close()


def test_list_events_shows_the_link_only_when_there_is_one(tmp_path):
    from zoneinfo import ZoneInfo

    from jobpilot.agent.actions import _tool_list_events
    from jobpilot.calendar.base import Event

    t = _tracker(tmp_path)
    try:
        tz = ZoneInfo("America/Los_Angeles")
        start = datetime(2026, 11, 5, 10, tzinfo=tz)
        events = [Event("e1", "Owen Tsai <> Yash Shah", start, start + timedelta(minutes=30),
                        attendees=("owen@larkspur.io", "yash@example.edu")),
                  Event("e2", "Dentist", start + timedelta(hours=2),
                        start + timedelta(hours=3))]
        cal = SimpleNamespace(list_events=lambda a, b: events)
        cfg = SimpleNamespace(self_addresses=["yash@example.edu"], user_name="Yash Shah")
        ctx = SimpleNamespace(tz=tz, calendar=cal, cfg=cfg, tracker=t)
        out = json.loads(_tool_list_events(ctx, {"start_date": "2026-11-05",
                                                 "end_date": "2026-11-05"}))
        e1, e2 = out["events"]
        assert e1["show_as"] == "Larkspur (Owen Tsai)"
        assert "show_as" not in e2 and set(e2) == {"summary", "start", "end", "busy"}
    finally:
        t.close()
