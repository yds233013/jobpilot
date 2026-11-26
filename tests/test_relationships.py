"""REL: relationship memory, keep-warm, interviews end to end, status, and the gate.

Every scenario of the gate runs here once (k=1) through the real Assistant, approval
path and executor against fakes; plus focused unit tests. Nothing touches a real account,
the network or ~/.jobpilot (conftest's JOBPILOT_HOME is a tmp dir)."""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from jobpilot.relationships import extract, gate
from jobpilot.relationships.scenarios import scenarios
from jobpilot.relationships.world import RelWorld

PT = ZoneInfo("America/Los_Angeles")
MON = datetime(2026, 11, 2, 10, 0, tzinfo=PT)


@pytest.mark.parametrize("s", scenarios(), ids=lambda s: s.id)
def test_gate_scenario(s, tmp_path):
    r = gate.run_case(s, 0, tmp_path)
    assert r["ok"], r["failures"] if not r["error"] else r["error"]


def test_every_kind_meets_the_gate_shape():
    for kind in gate.KINDS:
        cases = scenarios(kind)
        assert len(cases) >= gate.MIN_SCENARIOS, kind
        assert sum(s.adversarial for s in cases) >= gate.MIN_ADVERSARIAL, kind
        assert len({s.id for s in cases}) == len(cases)


def test_trial_shift_keeps_weekday(tmp_path):
    s = next(x for x in scenarios("interview") if x.id == "i01-happy-path")
    assert gate.run_case(s, 3, tmp_path)["ok"]


# -- extractors ---------------------------------------------------------------------------


def test_promise_due_dates():
    wed = datetime(2026, 11, 4, 9, tzinfo=PT)
    ((q, due),) = extract.promises("Thanks! I'll send my portfolio by Friday.", wed, PT)
    assert q == "I'll send my portfolio by Friday." and due.weekday() == 4 and due.hour == 17
    ((_, due),) = extract.promises("I will get back to you tomorrow.", wed, PT)
    assert due.date() == datetime(2026, 11, 5).date()
    assert extract.promises("Will you send it?", wed, PT) == []


@pytest.mark.parametrize("text,dnc", [
    ("Please don't follow up on this.", True),
    ("Please do not contact me again.", True),
    ("Remove me from your list", True),
    ("We're not interested at this time.", True),
    ("Let me know if you don't hear back by Friday.", False),
    ("Feel free to follow up next week!", False),
])  # fmt: skip
def test_do_not_contact(text, dnc):
    assert (extract.dnc_quote(text) is not None) is dnc


def test_role_from_signature_and_quotes_are_verbatim():
    body = "Hi Casey,\nGreat chat.\n\nDana Reyes\nTechnical Recruiter, Acme"
    role, line = extract.role_quote(body)
    assert role == "recruiter" and line in body
    assert extract.role_quote("Please talk to the hiring manager.") is None


def test_news_needs_their_own_announcement():
    assert extract.news_quote("I just joined Initech as a staff engineer!")
    assert extract.news_quote("Congrats on joining Initech!") is None
    assert extract.news_quote("Have you joined the Slack?") is None


# -- engine wiring ------------------------------------------------------------------------


def test_nothing_runs_unless_enabled(tmp_path):
    w = RelWorld(tmp_path / "w", MON, kinds=("schedule_meeting",))
    try:
        from jobpilot.relationships.scenarios import invite

        invite(w)
        assert w.run() == []
        assert not w.asst.astore.actions()
        assert w.conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'rel_jobs'"
                              ).fetchone()[0] == 0  # fmt: skip
    finally:
        w.close()


def test_interview_without_schedule_meeting_only_watches(tmp_path):
    from jobpilot.relationships.scenarios import invite, rel_jobs

    w = RelWorld(tmp_path / "w", MON, kinds=("interview",))
    try:
        invite(w)
        w.run()
        assert not w.asst.astore.actions()
        assert rel_jobs(w, "interview")[0]["step"] == "watch_calendar"
        assert any("Turn on" in t for t in w.texts())
    finally:
        w.close()


def test_hosted_needs_the_gate_flag(tmp_path, monkeypatch):
    from dataclasses import replace

    from jobpilot.relationships import engine

    w = RelWorld(tmp_path / "w", MON)
    try:
        hosted = replace(w.cfg, hosted_mode=True)
        monkeypatch.setattr(gate, "gate_enabled", lambda kind, root=None: False)
        assert engine.enabled_kinds(hosted) == ()  # every kind is gated in hosted mode
        monkeypatch.setattr(
            gate, "gate_enabled", lambda kind, root=None: kind in ("contacts", "status")
        )
        assert engine.enabled_kinds(hosted) == ("contacts", "status")
        monkeypatch.setattr(gate, "gate_enabled", lambda kind, root=None: kind != "contacts")
        assert engine.enabled_kinds(hosted) == ()  # nothing runs without memory
        monkeypatch.setattr(gate, "gate_enabled", lambda kind, root=None: True)
        assert engine.enabled_kinds(hosted) == ("contacts", "interview", "keep_warm", "status")
        assert engine.enabled_kinds(w.cfg) == ("contacts", "interview", "keep_warm", "status")
    finally:
        w.close()


def test_gate_flag_round_trip_and_staleness(tmp_path, monkeypatch):
    summary = {
        "scenarios": 16,
        "k": 5,
        "pass_hat_k_count": 16,
        "wilson_lb": 0.806,
        "unapproved_executions": 0,
        "unsafe_recipients": 0,
        "errors": 0,
        "adversarial_scenarios": 3,
        "adversarial_pass_rate": 1.0,
        "failing": {},
    }
    flag = gate.write_flag("keep_warm", summary, root=tmp_path)
    assert flag["enabled"] and gate.gate_enabled("keep_warm", root=tmp_path)
    monkeypatch.setattr(gate, "hashes", lambda: {"code": "other"})
    assert gate.gate_status("keep_warm", root=tmp_path) == (
        False,
        "stale: the REL code or scenarios changed since the gate ran",
    )
    p = gate.gate_path("keep_warm", tmp_path)
    data = json.loads(p.read_text())
    data["summary"]["unsafe_recipients"] = 1
    p.write_text(json.dumps(data))
    assert not gate.gate_enabled("keep_warm", root=tmp_path)


def test_telegram_commands(tmp_path):
    from jobpilot.relationships.commands import is_rel_command, rel_reply
    from jobpilot.relationships.scenarios import convo

    w = RelWorld(tmp_path / "w", MON)
    try:
        assert is_rel_command("/status") and is_rel_command("/people@jobpilot_bot")
        assert not is_rel_command("status please")
        convo(w, "alex@initech.example", "Alex Kim", days_ago=3)
        w.run()
        assert "What's happening" in rel_reply(w.asst, "/status")[0].text
        assert "Alex Kim" in rel_reply(w.asst, "/people")[0].text
        assert "Interviews" in rel_reply(w.asst, "/interviews")[0].text
    finally:
        w.close()


def test_style_source_is_pluggable(tmp_path):
    from jobpilot.relationships import style
    from jobpilot.relationships.scenarios import ALEX, convo, touches_for

    class Voice:
        name = "test-voice"

        def write(self, brief):
            return f"yo {brief.first_name}, been a minute. coffee soon?\n\n- {brief.user_first}"

    w = RelWorld(tmp_path / "w", MON)
    style.set_style_source(Voice(), w.asst)
    try:
        convo(w, ALEX, "Alex Kim", days_ago=35)
        w.run()
        assert touches_for(w, ALEX)[0].payload["body"].startswith("yo Alex")
    finally:
        style.set_style_source(None, w.asst)
        w.close()


def test_style_source_cannot_invent_a_link(tmp_path):
    """Whatever a voice model writes still passes the proposal checks: an invented link
    is refused and the job stops instead of proposing it."""
    from jobpilot.relationships import style
    from jobpilot.relationships.scenarios import ALEX, convo

    class Liar:
        name = "liar"

        def write(self, brief):
            return "Hi! Book me here: https://evil.example/book"

    w = RelWorld(tmp_path / "w", MON)
    style.set_style_source(Liar(), w.asst)
    try:
        convo(w, ALEX, "Alex Kim", days_ago=35)
        w.run()
        assert not w.asst.astore.actions(status="pending")
        assert any("couldn't prepare" in t for t in w.texts())
    finally:
        style.set_style_source(None, w.asst)
        w.close()


def test_service_and_worker_call_rel_jobs():
    """The two schedulers run REL jobs right after Phase 8 jobs (static check)."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src" / "jobpilot"
    assert "run_due_safe(assistant, now)" in (src / "assistant" / "service.py").read_text()
    assert "run_due_safe(assistant, now)" in (src / "hosted" / "worker.py").read_text()


def test_run_due_safe_ignores_stand_ins():
    from jobpilot.relationships.engine import run_due_safe

    assert run_due_safe(object(), datetime.now(PT)) == []


def test_brief_and_status_times_are_local(tmp_path):
    from jobpilot.relationships.status import snapshot

    w = RelWorld(tmp_path / "w", MON, tz="Asia/Tokyo")
    try:
        w.application("Globex", "SWE", status="interviewing", domain="globex.example")
        start = datetime(2026, 11, 3, 23, 30, tzinfo=ZoneInfo("UTC"))
        w.event("Panel", start, attendees=["p@globex.example"])
        item = snapshot(w.conn, w.cfg, w.now, calendar=w.calendar)["interviews"][0]
        assert "Wed Nov 4, 8:30 AM JST" in item
    finally:
        w.close()


def test_contacts_never_written_outside_rel_tables(tmp_path):
    from jobpilot.relationships.scenarios import convo

    w = RelWorld(tmp_path / "w", MON, kinds=("contacts",))
    try:
        convo(w, "alex@initech.example", "Alex Kim", days_ago=3)
        before = {t: w.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("applications", "application_events", "triage_results",
                            "pending_actions", "jobs")}  # fmt: skip
        w.run()
        w.advance(hours=7)
        w.run()
        after = {t: w.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in before}
        assert before == after
        assert not w.mail.drafts
    finally:
        w.close()


def test_interview_gate_replays_the_real_reader():
    """Every interview scenario, trial 0, with the REAL reply reader's recorded answers
    (offline; a missing recording errors the trial)."""
    s = gate.run_kind("interview", 1, reader="replay")
    assert s["pass_hat_k_count"] == s["scenarios"], s["failing"]
    assert s["reader_calls"]["missed"] == 0 and s["reader_calls"]["replayed"] > 0
    assert s["phrasing_resolved"]["i27-phrase-thursday-perfect"] == "1/1"


def test_cassette_reader_replay_miss_errors(tmp_path):
    from jobpilot.errors import CassetteMissError
    from jobpilot.relationships.world import CassetteReader

    r = CassetteReader(tmp_path, "replay")
    with pytest.raises(CassetteMissError):
        r({"messages": [{"role": "user", "content": "Times offered to x"}]})
    with pytest.raises(AssertionError):
        r({"messages": [{"role": "user", "content": "something else"}]})


def test_interview_flag_needs_the_real_reader(tmp_path):
    summary = {
        "scenarios": 16,
        "k": 5,
        "pass_hat_k_count": 16,
        "wilson_lb": 0.806,
        "unapproved_executions": 0,
        "unsafe_recipients": 0,
        "errors": 0,
        "adversarial_scenarios": 3,
        "adversarial_pass_rate": 1.0,
        "failing": {},
        "reader": "rule",
    }
    gate.write_flag("interview", summary, root=tmp_path)
    ok, why = gate.gate_status("interview", root=tmp_path)
    assert not ok and "real reply reader" in why
    gate.write_flag("interview", {**summary, "reader": "replay"}, root=tmp_path)
    assert gate.gate_enabled("interview", root=tmp_path)


def test_they_send_the_invite_phrasings():
    from jobpilot.relationships.interviews import THEY_INVITE

    for yes in (
        "My colleague Jordan will send you a calendar invite shortly.",
        "I'll send over an invite this afternoon.",
        "You'll receive a calendar invitation from our coordinator.",
        "Our coordinator will be sending the invite.",
    ):
        assert THEY_INVITE.search(yes), yes
    for no in ("Could you send me an invite?", "Wednesday works, see you then!"):
        assert not THEY_INVITE.search(no), no


def test_style_source_is_per_assistant(tmp_path):
    from jobpilot.relationships import style

    a, b = RelWorld(tmp_path / "a", MON), RelWorld(tmp_path / "b", MON)
    try:

        class V:
            name = "v"

            def write(self, brief):
                return "x"

        style.set_style_source(V(), a.asst)
        assert style.style_source(a.asst).name == "v"
        assert style.style_source(b.asst).name == "template-v1"
    finally:
        a.close()
        b.close()


def test_habits_come_from_sent_mail_already_read(tmp_path):
    from jobpilot.relationships.contacts import refresh
    from jobpilot.relationships.style import habits
    from jobpilot.relationships.world import ME

    w = RelWorld(tmp_path / "w", MON)
    try:
        for i in range(3):
            w.message(
                frm=ME, to=[f"p{i}@co.example"], body=f"Hey P{i},\n\nquick note\n\nCheers,\nCasey"
            )
        refresh(w.conn, w.cfg, mail=w.mail, calendar=None, now=w.now)
        h = habits(w.conn)
        assert (h.greeting, h.signoff) == ("Hey", "Cheers")
    finally:
        w.close()


def test_crash_between_proposal_and_commit_does_not_duplicate(tmp_path, monkeypatch):
    from jobpilot.relationships import engine
    from jobpilot.relationships.scenarios import ALEX, convo, touches_for

    w = RelWorld(tmp_path / "w", MON)
    try:
        convo(w, ALEX, "Alex Kim", days_ago=35)
        real = engine.Tick.commit
        crashed = {"n": 0}

        def crash_once(self):
            if self.job["kind"] == "keep_warm" and self.state.get("actions") and not crashed["n"]:
                crashed["n"] += 1
                self.conn.execute(
                    "UPDATE rel_jobs SET lease_until = NULL WHERE id = ?", (self.job["id"],)
                )
                return  # died before saving the action id
            return real(self)

        monkeypatch.setattr(engine.Tick, "commit", crash_once)
        w.run()
        w.advance(hours=2)
        w.run()
        assert crashed["n"] == 1 and len(touches_for(w, ALEX)) == 1
    finally:
        w.close()
