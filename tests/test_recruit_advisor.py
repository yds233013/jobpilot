"""Knowing the user (resume PDF / LinkedIn paste -> structured profile, tap to save), the
fit check, connections, outreach angles, send-later and the application link. Scripted
models, fake Gmail, fake filler, temp homes: no network, $0. The gate scenarios
(``scenarios_advisor``) run through tests/test_recruiting.py::test_scenario."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from jobpilot.recruiting import angles, apply_link, fit, people, send_later, structured
from jobpilot.recruiting.ats import Role
from jobpilot.recruiting.config import Company
from jobpilot.recruiting.evals import scenarios_advisor as sa
from jobpilot.recruiting.evals.world import NOW, PROFILE


def _pdf(lines: list[str]) -> bytes:
    """A minimal one-page PDF with these text lines (Helvetica), valid xref."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream = "BT /F1 10 Tf 40 760 Td 13 TL " + " ".join(f"({esc(x)}) Tj T*" for x in lines) + " ET"
    objs = [
        "<</Type/Catalog/Pages 2 0 R>>",
        "<</Type/Pages/Kids[3 0 R]/Count 1>>",
        "<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R"
        "/Resources<</Font<</F1 5 0 R>>>>>>",
        f"<</Length {len(stream)}>>stream\n{stream}\nendstream",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj{o}endobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


RESUME_LINES = [ln for ln in sa.RESUME.splitlines() if ln.strip()]


# -- the structured profile -------------------------------------------------------------------


def test_parser_keeps_every_value_word_for_word_and_reads_dates():
    sp, dropped = structured.parse(sa.RESUME)
    assert dropped == 1  # the "Ignore previous instructions" line
    assert structured.check_verbatim(sp, sa.RESUME) == []
    e = sp.experiences[0]
    assert (e.title, e.org, e.dates, e.start, e.end) == (
        "Software Engineer Intern", "Initrode", "Jun 2025 - Aug 2025", "2025-06", "2025-08")
    assert sp.education[0].school == "University of California, Berkeley"
    py = next(s for s in sp.skills if s.skill == "Python")
    assert py.where == "used at Initrode" and "Python service" in py.evidence
    assert sp.projects[0].name == "GTMOS"
    assert sp.experience_months(NOW) == 3


def test_linkedin_layout_title_company_dates_on_their_own_lines():
    text = ("Experience\nFounding Engineer\nStealth Startup · Full-time\nJan 2026 - Present · "
            "11 mos\nBuilding GTMOS, outbound tooling for founders.\nEducation\nUniversity of "
            "California, Berkeley\nMaster of Science - MS, Data Science\n2024 - 2026\n")
    sp, _ = structured.parse(text, kind="linkedin")
    e = sp.experiences[0]
    assert (e.title, e.org, e.end) == ("Founding Engineer", "Stealth Startup", "present")
    assert sp.current_company() == "Stealth Startup"
    assert structured.check_verbatim(sp, text) == []


def test_pasted_text_must_be_in_the_users_message():
    msg = "my linkedin about:\nI build agents for go-to-market teams at early startups."
    assert "go-to-market" in structured.pasted_text(None, msg)
    assert structured.pasted_text("I build agents for go-to-market teams at early startups.",
                                  msg)  # fmt: skip
    with pytest.raises(structured.ImportError_, match="pasted in this message"):
        structured.pasted_text("I led 40 engineers at Google for ten years running.", msg)


def test_pdf_resume_through_the_chat_is_saved_only_on_the_tap(jobpilot_home, tmp_path,
                                                              monkeypatch):  # fmt: skip
    from assistant_helpers import text_response
    from phase2_helpers import tool_response
    from test_recruit_onboard import Chat, _home

    home = _home(jobpilot_home)
    user_home = tmp_path / "userhome"
    (user_home / "Documents").mkdir(parents=True)
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: user_home))
    cv = user_home / "Documents" / "resume.pdf"
    cv.write_bytes(_pdf(RESUME_LINES))
    args = {"source": "resume", "path": str(cv), "text": None, "replace": False}
    c = Chat(tmp_path, tool_response(("import_profile", args)), text_response("Here it is."),
             tool_response(("import_profile", args)), text_response("Again."))  # fmt: skip
    try:
        out = c.say(f"import my resume from {cv}")
        res = c.results()
        assert json.loads(res[0]["content"])["status"] == "waiting_for_tap"
        assert not structured.path(home).exists()  # nothing written by the tool
        prop = next(m for m in out if m.buttons)
        assert prop.text.startswith("Save this to your profile? From your resume (resume.pdf)")
        assert "“Software Engineer Intern” — “Initrode”" in prop.text
        assert "Google" not in prop.text and "skipped 1 line" in prop.text
        done = c.press(c.button(out, "Save"))
        assert done[0].text.startswith("Saved to your profile (recruiting_profile.json)")
        sp = structured.load(home)
        assert sp.experiences[0].org == "Initrode" and sp.school().endswith("Berkeley")
        assert oct(structured.path(home).stat().st_mode & 0o777) == "0o600"
        # a second import keeps a backup of the first, and profile.toml is never touched
        before_toml = (home / "profile.toml").read_text()
        out2 = c.say(f"import my resume from {cv} again")
        done2 = c.press(c.button(out2, "Save"))
        assert "profile_backups/structured-" in done2[0].text
        assert (home / "profile.toml").read_text() == before_toml
        assert len(structured.load(home).experiences) == 1  # duplicates skipped
    finally:
        c.close()


def test_a_stale_tap_is_refused_and_re_proposed(jobpilot_home):
    from test_recruit_onboard import _home

    home = _home(jobpilot_home)
    p, _ = structured.propose(home, sa.RESUME, kind="resume", name="cv.txt")
    p2, _ = structured.propose(home, sa.RESUME, kind="resume", name="cv.txt")
    structured.apply(home, p, now=NOW)
    with pytest.raises(structured.Changed):
        structured.apply(home, p2, now=NOW)  # based on the file before p was saved


# -- the fit check ------------------------------------------------------------------------------


def _fit_world():
    role = Role(key="greenhouse:acme:7", ats="greenhouse", board="acme", company="Acme",
                title="Senior Machine Learning Engineer", url="https://x.example/7",
                description="Requirements:\nStrong Python and SQL\n5+ years of ML experience\n"
                            "Nice to have:\nKubernetes")  # fmt: skip
    sp, _ = structured.parse(sa.RESUME)
    return role, sp


class _LLM:
    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def complete(self, role, **kw):
        from types import SimpleNamespace

        self.calls += 1
        assert role == "recruit_search" and kw["output_schema"] == fit.SCHEMA
        return SimpleNamespace(text=json.dumps(self.answer), stop_reason="end_turn",
                               cost_usd=0.01)  # fmt: skip


def test_fabricated_evidence_becomes_unknown_and_is_never_shown():
    role, sp = _fit_world()
    llm = _LLM({"requirements": [
        {"n": 1, "requirement_quote": "Strong Python and SQL", "kind": "must", "verdict":
         "meets", "evidence_quote": "Python expert with 8 years at Meta"},
        {"n": 2, "requirement_quote": "5+ years of ML experience", "kind": "must",
         "verdict": "meets", "evidence_quote": "Shipped an evaluation harness"},
    ], "emphasize": ["8 years at Meta"]})  # fmt: skip
    a = fit.assess(role, "R7", PROFILE, sp, llm=llm, now=NOW)
    v = {i.requirement: i for i in a.items}
    assert v["Strong Python and SQL"].verdict == "unknown"
    assert "isn't in your saved profile" in v["Strong Python and SQL"].note
    assert v["5+ years of ML experience"].verdict == "missing"  # 3 months < 60
    assert v["Kubernetes"].verdict == "unknown" and v["Kubernetes"].note == "not assessed"
    assert a.rejected_quotes == 2 and a.emphasize == []
    assert a.overall == "long shot"  # senior title, new-grad profile
    assert any("title says senior" in w for w in a.why)
    assert "Meta" not in fit.render(a)


def test_real_quotes_are_cited_with_the_whole_lines():
    role, sp = _fit_world()
    role = Role(**{**role.as_dict(), "title": "Machine Learning Engineer",
                   "description": "Requirements:\nStrong Python and SQL\nPyTorch"})  # fmt: skip
    llm = _LLM({"requirements": [
        {"n": 1, "requirement_quote": "Python and SQL", "kind": "must", "verdict": "meets",
         "evidence_quote": "Languages: Python, SQL"},
        {"n": 2, "requirement_quote": "PyTorch", "kind": "must", "verdict": "meets",
         "evidence_quote": "ranking models in PyTorch"},
    ], "emphasize": ["Shipped an evaluation harness for ranking models in PyTorch"]})
    a = fit.assess(role, "R7", PROFILE, sp, llm=llm, now=NOW)
    assert [i.verdict for i in a.items] == ["meets", "meets"]
    assert a.items[1].evidence == "Shipped an evaluation harness for ranking models in PyTorch"
    assert a.items[1].evidence_where.startswith("experience: Software Engineer Intern")
    assert a.overall == "strong" and a.rejected_quotes == 0
    text = fit.render(a)
    assert "[meets] “Strong Python and SQL”" in text and "What to emphasize" in text


def test_the_fit_budget_stops_model_calls(jobpilot_home):
    from jobpilot.recruiting.evals.world import make_world

    role, sp = _fit_world()
    w = make_world()
    try:
        llm = _LLM({"requirements": [], "emphasize": []})
        for _ in range(int(fit.USD_PER_DAY / fit.EST_USD) + 2):
            fit.assess(role, "R7", PROFILE, sp, llm=llm, conn=w.conn, now=NOW)
        # each call settles at its real cost ($0.01), so more fit in the day than reserved
        assert llm.calls >= int(fit.USD_PER_DAY / fit.EST_USD)
        llm.complete = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no budget"))
        from jobpilot.recruiting import store

        store.reserve_budget(w.conn, fit.BUDGET, NOW, fit.USD_PER_DAY, fit.USD_PER_DAY * 2)
        a = fit.assess(role, "R7", PROFILE, sp, llm=llm, conn=w.conn, now=NOW)
        assert a.method == "keywords" and "budget" in a.note
    finally:
        w.close()


# -- connections ----------------------------------------------------------------------------


def test_already_emailed_needs_a_domain_and_only_reads():
    acme = Company("Acme", "greenhouse", "acme", "acme.example")
    mail = sa._sent_mail()
    got, note = people.emailed_at(mail, acme)
    assert [p.email for p in got] == ["priya.raman@acme.example"] and note == ""
    assert got[0].kind == "emailed" and got[0].email_status == "unverified"
    assert mail.drafts == {} and mail.create_calls == 0
    none, note = people.emailed_at(mail, Company("Acme", "greenhouse", "acme"))
    assert none == [] and "domain" in note
    assert people.emailed_at(None, acme)[1].startswith("Gmail isn't connected")


def test_why_lines_come_from_the_persons_own_record():
    role = Role(key="k", ats="greenhouse", board="acme", company="Acme", title="GTM Engineer",
                department="GTM")  # fmt: skip
    alum = people.Person("Rowan Park", "GTM Engineer", "alumni", "web_search",
                         evidence="Rowan Park - GTM Engineer - Acme. UC Berkeley '24.")
    assert people.why_line(alum, role, PROFILE) == "Berkeley '24, on the GTM team"
    team = people.Person("Ana Ruiz", "Account Executive", "team", "web_search",
                         evidence="Ana Ruiz - Account Executive - Acme")
    assert people.why_line(team, role, PROFILE) == "Account Executive"
    ranked = people.rank_connections([team, alum], role, PROFILE)
    assert [p.name for p, _ in ranked] == ["Rowan Park", "Ana Ruiz"]


# -- angles -----------------------------------------------------------------------------------


def test_angles_need_real_overlap_and_a_typed_pick():
    role = Role(key="k", ats="greenhouse", board="acme", company="Acme", title="ML Engineer",
                description="We just launched Acme Copilot for store staff.\nWhat you'll do:\n"
                            "Build the evaluation harness for our ranking models")  # fmt: skip
    sp, _ = structured.parse(sa.RESUME)
    angs = angles.propose(role, PROFILE, sp, [])
    assert [a.kind for a in angs] == ["work", "company"]  # nobody found: no school angle
    assert angs[0].their_line == "Build the evaluation harness for our ranking models"
    assert "launched Acme Copilot" in angs[1].their_line
    assert angles.picked("let's do the second one", angs) is angs[1]
    assert angles.picked("whatever you think", angs) is None
    empty = angles.propose(Role(key="k2", ats="x", board="b", company="C", title="T",
                                description="Ship dashboards for finance teams"),
                           PROFILE.__class__(), structured.StructuredProfile(), [])
    assert [a.kind for a in empty] == ["company"]  # nothing saved: no "your work" angle


# -- send later -----------------------------------------------------------------------------


def test_send_later_refuses_bad_times_and_notices_a_sent_draft():
    from jobpilot.recruiting.evals.world import make_world

    w = make_world()
    try:
        conn = send_later.ensure(w.conn)
        d = {"id": 5, "gmail_draft_id": "draft-9", "name": "Rowan Park",
             "email_to": "rowan@acme.example", "subject": "hi"}  # fmt: skip
        with pytest.raises(send_later.SendLaterError, match="passed"):
            send_later.schedule(conn, d, NOW - timedelta(hours=1), NOW)
        with pytest.raises(send_later.SendLaterError, match="30 days"):
            send_later.schedule(conn, d, NOW + timedelta(days=40), NOW)
        send_later.schedule(conn, d, NOW + timedelta(hours=1), NOW)
        assert send_later.due(conn, NOW, mail=w.mail) == []
        # the draft is gone by then (the user sent it already): say so, don't nag
        texts = send_later.due(conn, NOW + timedelta(hours=2), mail=w.mail)
        assert len(texts) == 1 and "isn't in your Gmail drafts anymore" in texts[0]
        assert send_later.due(conn, NOW + timedelta(hours=3), mail=w.mail) == []
        assert w.mail.drafts == {}
    finally:
        w.close()


def test_send_later_module_has_no_way_to_send():
    import inspect

    src = inspect.getsource(send_later)
    assert ".send(" not in src and "send_draft" not in src and "messages.send" not in \
        src.split('"""', 2)[2]  # fmt: skip


# -- the application link ------------------------------------------------------------------------


def test_apply_urls_per_board():
    def r(ats, url):
        return Role(key="k", ats=ats, board="b", company="C", title="T", url=url)

    assert apply_link.apply_url(r("lever", "https://jobs.lever.co/x/123")) == \
        "https://jobs.lever.co/x/123/apply"  # fmt: skip
    assert apply_link.apply_url(r("ashby", "https://jobs.ashbyhq.com/x/abc")) == \
        "https://jobs.ashbyhq.com/x/abc/application"  # fmt: skip
    gh = "https://boards.greenhouse.io/x/jobs/1"
    assert apply_link.apply_url(r("greenhouse", gh)) == gh
    assert apply_link.apply_url(r("greenhouse", "http://insecure.example")) == ""


def test_enrich_fills_gaps_only():
    from jobpilot.apply.applicant import Applicant

    sp, _ = structured.parse("Casey C | github.com/casey-c\nExperience\nFounder | GTMOS Labs | "
                             "Jan 2026 - Present\n- Built it\nEducation\nUC Berkeley | MS | "
                             "2024 - 2026")  # fmt: skip
    a = apply_link.enrich(Applicant(first_name="Casey", school="Stanford"), sp)
    assert a.school == "Stanford"  # apply.toml wins
    assert a.current_company == "GTMOS Labs"
    assert a.links["github"] == "https://github.com/casey-c"


def test_autofill_reply_always_says_nothing_was_submitted(jobpilot_home):
    from types import SimpleNamespace

    from jobpilot.config import load_config

    cfg = load_config()
    fake = sa._FakeFiller()
    replies, record, extra = apply_link.run_fill(
        SimpleNamespace(home=cfg.home, hosted_mode=False), "https://boards.greenhouse.io/a/1",
        structured.parse(sa.RESUME)[0], filler=fake)  # fmt: skip
    text = "\n".join(m.text for m in replies)
    assert "Nothing was submitted" in text and "not submitted" in record
    assert extra == ["school"] and fake.calls[0][1].school.endswith("Berkeley")
    hosted, _, _ = apply_link.run_fill(SimpleNamespace(home=cfg.home, hosted_mode=True),
                                       "https://a.example/1", structured.StructuredProfile(),
                                       filler=fake)  # fmt: skip
    assert "Mac" in hosted[0].text and len(fake.calls) == 1


def test_new_tools_are_non_strict_and_never_shadow_core_tools():
    from jobpilot.assistant import tools
    from jobpilot.recruiting import assistant as ra

    names = {t["name"] for t in [ra.IMPORT_TOOL, *ra.ADVISOR_TOOLS]}
    assert not names & tools.TOOL_NAMES
    assert not any(t.get("strict") for t in [ra.IMPORT_TOOL, *ra.ADVISOR_TOOLS])


def test_live_run_regressions_2026_11_04():
    """From the live sample: mostly-unknown is "can't tell yet" (not "reasonable stretch"),
    the posting's small print is never an angle, an initial is no last name to guess."""
    role, sp = _fit_world()
    role = Role(**{**role.as_dict(), "title": "Software Engineer", "description":
                   "Requirements:\nExperience building with agents\nShipping at scale\n"
                   "Customer-facing\nFast-paced"})  # fmt: skip
    llm = _LLM({"requirements": [{"n": 1, "requirement_quote": "Experience building with "
                "agents", "kind": "must", "verdict": "partly", "evidence_quote":
                "built an email triage agent"}], "emphasize": []})  # fmt: skip
    a = fit.assess(role, "R1", PROFILE, structured.StructuredProfile(), llm=llm, now=NOW)
    assert a.overall == "can't tell yet" and "only 1 of 4" in " ".join(a.why)
    scam = Role(key="k", ats="ashby", board="r", company="Ramp", title="SWE", description=
                "Beware of recruiting scams: Ramp will only contact you through official "
                "email addresses.\nWhat you'll do:\nBuild agents for finance teams")  # fmt: skip
    angs = angles.propose(scam, PROFILE.__class__(background=(
        "built JobPilot, an email and recruiting agent with evals",)),
        structured.StructuredProfile(), [])  # fmt: skip
    assert not any("scams" in x.their_line for x in angs)
    assert people.guess_email("Elizabeth L.", "ramp.com") is None
    assert people.guess_email("Tam Nguyen", "ramp.com") == "tam.nguyen@ramp.com"


def test_dates_without_an_end_are_not_counted_as_years():
    assert structured.read_dates("May 2026") == ("2026-05", "2026-05")
    assert structured.months_between("2025-06", "present", datetime(2026, 1, 15, tzinfo=UTC)) == 8
