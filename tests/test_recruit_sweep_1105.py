"""Regressions from the 2026-11-05 practice re-run of the 11-04 sweep's failing scenarios
(live, k=1, on 0f65d62). Product fixes: find_roles reads each posting's visa-sponsorship
line when the user needs sponsorship, a caveat goes under the role's own line, "ML research
engineer" finds "AI Research Engineer", "Product Manager" is not a manager level, and the
fit check gives the model the posting lines it quotes (grader fixes:
test_practice_graders_1105.py). All $0, no network."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from jobpilot.recruiting import filters, fit
from jobpilot.recruiting.ats import Role
from jobpilot.recruiting.config import RecruitingProfile
from jobpilot.recruiting.practice.world import COMPANIES, NOW, POSTINGS


def _role(company: str, pid: str) -> Role:
    p = next(x for x in POSTINGS if x.company == company and x.id == pid)
    c = COMPANIES[company]
    return Role(p.role_key, c.ats, c.key, c.name, p.title, p.location, description=p.description)


@pytest.fixture
def jobpilot_home(tmp_path, monkeypatch):
    home = tmp_path / "jobpilot-home"
    home.mkdir()
    monkeypatch.setenv("JOBPILOT_HOME", str(home))
    monkeypatch.setenv("HOME", str(tmp_path))
    return home


# -- 1: visa sponsorship is read from the posting -----------------------------------------------


def test_every_sponsorship_line_in_the_practice_world_is_read_right():
    # the world's ground truth: True sponsors, False "unable to", None unstated (a few
    # postings carry their company's answer without saying it: those must read as unknown)
    for p in POSTINGS:
        got, said = filters.sponsorship(_role(p.company, p.id))
        states = "sponsor" in p.description.lower()
        assert got is (p.sponsors if states else None), (p.company, p.id, said)
        assert bool(said) == (got is not None)


@pytest.mark.parametrize("text,want", [
    ("We sponsor H-1B visas and support OPT and STEM OPT.", True),
    ("Fully remote in the US; we are unable to sponsor work visas.", False),
    ("Candidates must be authorized to work in the US without sponsorship.", False),
    ("Visa sponsorship is not available for this role.", False),
    ("We do not sponsor visas. We do support remote work.", False),
    ("Visa sponsorship available for the right candidate.", True),
    ("We build visa-processing software for law firms.", None),
    ("Great team, great snacks.", None),
])
def test_sponsorship_reads_the_sentence_never_a_keyword(text, want):
    assert filters.sponsorship(Role("k", "lever", "b", "C", "Analyst", description=text))[0] \
        is want


@pytest.mark.parametrize("texts,saved,want", [
    (["Hi, I'm an international student on OPT and I need H-1B sponsorship."], None, True),
    (["hi, any developer advocate roles for new grads that sponsor visas? i'm on opt"], None,
     True),
    (["ml roles. new grad. go."], None, False),
    (["ml roles. new grad. go."], True, True),
    (["I have a green card, no sponsorship needed"], True, False),
    (["i'm on opt", "sorry, I'm actually a US citizen"], None, False),
    (["What are my options?"], None, False),  # "options" is not OPT
])
def test_who_needs_sponsorship(texts, saved, want):
    assert filters.needs_sponsorship(texts, saved) is want


def test_a_sponsorship_caveat_only_when_the_user_needs_it():
    rp = RecruitingProfile(seniority=("new grad",))
    f = filters.Filters(new_grad_only=True)
    orbitly = _role("orbitly", "ob-1")  # "we are unable to sponsor work visas"
    no = filters.sponsorship(orbitly)
    cav = filters.caveats(orbitly, rp, f, new_grad=True, visa=no)
    assert cav == [f"the posting says it can't sponsor visas (“{no[1]}”)"]
    assert filters.caveats(orbitly, rp, f, new_grad=True) == []  # not asked: no caveat
    assert filters.caveats(orbitly, rp, f, new_grad=True, visa=(None, "")) == [
        "visa sponsorship not stated in the posting"]
    saltmarsh = _role("saltmarsh", "sm-1")
    yes = filters.sponsorship(saltmarsh)
    assert yes[0] is True and "We sponsor H-1B" in filters.sponsorship_line(yes)
    assert filters.caveats(saltmarsh, rp, f, new_grad=True, visa=yes) == []


def test_find_roles_quotes_each_postings_sponsorship(jobpilot_home):
    """The OPT student's Saltmarsh posting says "We sponsor H-1B visas"; the sweep's reply
    said "Sponsorship: not stated" because find_roles never read it."""
    from phase2_helpers import make_cfg

    from jobpilot.recruiting.assistant import RecruitingAssistant

    a = RecruitingAssistant.for_terminal(make_cfg())
    try:
        tctx = SimpleNamespace(chat_id="c", human_texts=[
            "Hi, I'm an international student on OPT and I need H-1B sponsorship."])
        rows = [{"ref": "R1"}, {"ref": "R2"}, {"ref": "R3"}]
        visas = a._add_sponsorship(tctx, [_role("saltmarsh", "sm-1"), _role("orbitly", "ob-1"),
                                          _role("vercel", "vc-1") if any(
                                              p.company == "vercel" and p.id == "vc-1"
                                              for p in POSTINGS) else None], rows)
        assert visas[0][0] is True and rows[0]["sponsorship"].startswith("sponsors: the "
                                                                         "posting says")
        assert visas[1][0] is False and rows[1]["sponsorship"].startswith("can't sponsor")
        assert rows[2]["sponsorship"] == "not stated in the posting"
        # nobody said anything about visas: nothing is added
        rows = [{"ref": "R1"}]
        quiet = SimpleNamespace(chat_id="c", human_texts=["ml roles. new grad. go."])
        assert a._add_sponsorship(quiet, [_role("saltmarsh", "sm-1")], rows) is None
        assert "sponsorship" not in rows[0]
    finally:
        a.close()


def test_a_dropped_sponsorship_caveat_goes_under_that_roles_line(jobpilot_home):
    from phase2_helpers import make_cfg

    from jobpilot.recruiting.assistant import RecruitingAssistant

    a = RecruitingAssistant.for_terminal(make_cfg())
    try:
        a._caveats["c1"] = {"R1": ("Orbitly", ["the posting says it can't sponsor visas (“we "
                                               "are unable to sponsor work visas.”)"]),
                            "R4": ("Linear", ["visa sponsorship not stated in the posting"])}
        # the sweep's reply (b_no_match_devrel_sponsorship, turn 1), trimmed
        reply = ("I found 3 developer advocate roles:\n"
                 "• *R1*: Developer Advocate (Early Career), Orbitly, Remote (US), posted Oct 30.\n"
                 "• *R4*: Developer Relations, Linear, North America, posted Apr 24.")
        lines = a._caveat_gate("c1", reply).split("\n")
        assert lines[2].strip().startswith("↳ heads up, the posting says it can't sponsor")
        assert lines[4].strip() == "↳ heads up, visa sponsorship not stated in the posting"
        # said in the reply already: untouched
        said = reply.replace("Oct 30.", "Oct 30. It says it can't sponsor visas.").replace(
            "Apr 24.", "Apr 24. Sponsorship isn't mentioned.")
        a._caveats["c1"] = {"R1": ("Orbitly", ["the posting says it can't sponsor visas"]),
                            "R4": ("Linear", ["visa sponsorship not stated in the posting"])}
        assert a._caveat_gate("c1", said) == said
    finally:
        a.close()


# -- 2: role families, levels, fit-check grounding ------------------------------------------------


def test_ml_research_engineer_finds_ai_research_engineer():
    want = "ML research engineer"  # the model's role_family in the PhD scenario
    duo = Role("k", "greenhouse", "duolingo", "Duolingo", "AI Research Engineer, New PhD Graduate")
    fern = _role("ferngrove", "fv-1")
    assert filters.family_check(duo, want)[0]
    assert filters.family_check(fern, want)[0]
    # the qualifier still has to be there; other families never match
    assert not filters.family_check(_role("vectorlane", "vl-1"), want)[0]
    assert not filters.family_check(Role("k", "x", "b", "C", "Research Analyst"), want)[0]
    assert filters.family_check(Role("k", "x", "b", "C", "Senior GTM Engineer"),
                                "GTM engineer")[0]


def test_a_posting_that_offers_remote_fits_a_remote_only_user():
    """Figma's DevRel posting lists SF / NYC / United States as locations and says "or remote
    in the United States"; the re-run dropped it for a remote-only user."""
    from jobpilot.recruiting.roles import rank

    rp = RecruitingProfile(target_roles=("Developer Advocate",), locations=("Remote",))
    figma = _role("figma", "6231582004")
    r = rank(figma, rp, NOW)
    assert r.location_ok is True
    assert any("or remote in the United States" in x for x in r.reasons)
    for text in ("This role is not remote; office in New York.", "Hybrid. No remote.",
                 "You will work with remote sensing data in our NYC office."):
        other = Role("k", "greenhouse", "figma", "Figma", "Developer Advocate",
                     "New York, NY", description=text)
        assert rank(other, rp, NOW).location_ok is False, text


@pytest.mark.parametrize("title,level", [
    ("Associate Product Manager (New Grad)", "new grad"),
    ("Product Manager, Dashboard", None),
    ("Technical Account Manager", None),
    ("Senior Product Manager", "senior"),
    ("Group Product Manager", "senior"),
    ("Engineering Manager, Platform", "manager"),
    ("Manager, Sales Development", "manager"),
])
def test_a_product_manager_title_is_no_manager_level(title, level):
    from jobpilot.recruiting.roles import seniority_of

    assert seniority_of(title) == level


def test_the_fit_check_gives_the_model_the_posting_lines_it_quotes():
    """The sweep's card quoted “Parcelly (Series A, 35 people) is hiring its first associate
    product manager…” while the tool result had only counts, so neither the model nor a
    reader could tie the card's quote to anything seen."""
    r = _role("parcelly", "pc-2")
    a = fit.Assessment("R5", r.title, r.company, r.url, overall="unknown", items=[
        fit.Item(r.description, "must", "unknown"),
        fit.Item("New grads welcome; an economics, CS or design background all work.", "nice",
                 "meets", "B.S. in Information Science",
                 "background")])
    out = json.loads(fit.for_model(a))
    assert [x["verdict"] for x in out["requirements"]] == ["unknown", "meets"]
    card = fit.render(a)
    for req in out["requirements"]:
        assert req["posting_says"] in card  # the same clipped quote the card shows
        assert req["posting_says"].rstrip("…") in " ".join(r.description.split())
    assert out["requirements"][0]["posting_says"].startswith("Parcelly (Series A, 35 people)")
