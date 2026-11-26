"""Auto-fill without a browser: field classification, option picking, the applicant file."""

from __future__ import annotations

import pytest

from jobpilot.apply.adapters import ASHBY, GREENHOUSE, LEVER, by_host
from jobpilot.apply.applicant import TEMPLATE, Applicant, load_applicant
from jobpilot.apply.fields import classify, pick_option
from jobpilot.apply.report import FieldResult, FillReport, OpenQuestion
from jobpilot.errors import ConfigError


def d(label="", tag="input", type="text", **kw):  # noqa: A002
    return {"label": label, "tag": tag, "type": type, **kw}


@pytest.mark.parametrize("label,key", [
    ("First Name *", "first_name"), ("Given name", "first_name"), ("Last Name", "last_name"),
    ("Surname", "last_name"), ("Full name", "full_name"), ("Name", "full_name"),
    ("E-mail address", "email"), ("Email", "email"), ("Mobile number", "phone"),
    ("Phone", "phone"), ("Location (City)", "location"), ("City", "location"),
    ("Where are you located?", "location"), ("What is your current location?", "location"),
    ("School", "school"), ("University", "school"), ("Where did you go to school?", "school"),
    ("LinkedIn Profile", "linkedin"), ("LinkedIn URL", "linkedin"), ("GitHub", "github"),
    ("Portfolio URL", "portfolio"), ("Website", "website"), ("Personal website", "website"),
    ("Other website", "website"), ("Current company", "current_company"),
    ("What is your current company?", "current_company"), ("What is your LinkedIn?", "linkedin"),
])  # fmt: skip
def test_standard_labels(label, key):
    assert classify(d(label)) == classify(d(label)) and classify(d(label)).action == "fill"
    assert classify(d(label)).key == key


@pytest.mark.parametrize("label,tag", [
    ("Why do you want to work at Example Co?", "textarea"),
    ("Why do you want to work at Example Co?", "input"),
    ("How did you hear about this job?", "input"),
    ("Tell us about a project you shipped", "input"),
    ("Describe your GitHub contributions", "input"),  # mentions GitHub, still a question
    ("Anything else we should know?", "textarea"),
    ("Some short label", "textarea"),  # any free-text area is the co-writer's
    ("What excites you about building software for robots?", "input"),
    ("It is important to us to create an accessible interview experience. Please let us know "
     "if there are any adjustments we can make for you.", "input"),
])  # fmt: skip
def test_open_questions_are_left_for_the_cowriter(label, tag):
    c = classify(d(label, tag=tag, type=tag if tag == "textarea" else "text"))
    assert c.action == "open", (label, c)


def test_cover_letter_and_additional_info_kinds():
    assert classify(d("Cover letter", tag="textarea", type="textarea")).key == "cover_letter"
    assert classify(d("Additional information", tag="textarea", type="textarea")).key == \
        "additional_info"  # fmt: skip


@pytest.mark.parametrize("desc,reason", [
    (d("Gender", tag="select", type="select"), "sensitive"),
    (d("Are you Hispanic/Latino?", tag="select", type="select"), "sensitive"),
    (d("Veteran Status", tag="select", type="select"), "sensitive"),
    (d("Disability Status"), "sensitive"),
    (d("Desired salary"), "sensitive"),
    (d("Date of birth"), "sensitive"),
    (d("I agree to the privacy policy", type="checkbox"), "consent"),
    (d("Yes", type="radio", question="Are you authorized?"), "choice"),
    (d("Are you legally authorized to work in the United States?", tag="select", type="select"),
     "authorization"),
    (d("Will you now or in the future require sponsorship?"), "authorization"),
    (d("Cover Letter", type="file"), "cover letter"),
    (d("Transcript", type="file"), "file upload"),
    (d("Preferred First Name"), "unrecognized"),
    (d("Referral code"), "unrecognized"),
    (d("Email", disabled=True), "read-only"),
    (d("Country", tag="select", type="select"), "choice"),
    (d("Have you previously worked at Example?", combobox=True), "pick from the list"),
])  # fmt: skip
def test_left_for_the_user_with_a_reason(desc, reason):
    c = classify(desc)
    assert c.action == "leave" and reason in c.reason, (desc, c)


def test_adapter_names_beat_labels():
    assert classify(d("Attach", type="file", id="resume"), GREENHOUSE.names).key == "resume"
    assert classify(d("whatever", name="urls[GitHub]"), LEVER.names).key == "github"
    assert classify(d("Additional", tag="textarea", name="comments"), LEVER.names).action == "open"
    assert classify(d("Name", id="_systemfield_name"), ASHBY.names).key == "full_name"


def test_resume_file_by_id_when_the_label_is_just_attach():
    assert classify(d("Attach", type="file", id="resume")).key == "resume"
    assert classify(d("Paste your resume", tag="input")).action == "leave"


def test_autocomplete_and_type_fallbacks():
    assert classify(d("", autocomplete="given-name")).key == "first_name"
    assert classify(d("", type="email")).key == "email"
    assert classify(d("", type="tel")).key == "phone"
    assert classify(d("", placeholder="you@example.com", name="contact_email")).key == "email"


def test_pick_option():
    opts = [{"value": "", "text": "Select a School"}, {"value": "101", "text": "Another College"},
            {"value": "102", "text": "Example State University"},
            {"value": "103", "text": "Example State University - Online"}]  # fmt: skip
    assert pick_option(opts, "Example State University") == "102"
    assert pick_option(opts, "Nowhere Tech") is None
    assert pick_option(opts, "") is None


def test_adapter_urls():
    job = "https://jobs.lever.co/acme/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"
    assert LEVER.application_url(job) == job + "/apply"
    already = "https://jobs.lever.co/acme/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b/apply"
    assert LEVER.application_url(already) == already
    ashby = "https://jobs.ashbyhq.com/acme/9a8b7c6d-5e4f-4a3b-8c1d-0e9f8a7b6c5d"
    assert ASHBY.application_url(ashby) == ashby + "/application"
    assert by_host("https://job-boards.greenhouse.io/acme/jobs/1") is GREENHOUSE
    assert by_host("https://boards.eu.greenhouse.io/acme/jobs/1") is GREENHOUSE
    assert by_host("https://evilgreenhouse.io.example.com/x") is None
    assert by_host("https://example.com/careers") is None


def test_applicant_values_and_dummy():
    a = Applicant.dummy()
    assert a.value_for("full_name") == "Test User"
    assert a.value_for("email") == "test@example.com"
    assert a.value_for("website") == "https://example.com"
    no_site = Applicant(links={"portfolio": "https://p.example"})
    assert no_site.value_for("website") == "https://p.example"  # portfolio as the fallback
    assert Applicant().value_for("phone") == ""


def test_load_applicant_reads_only_and_falls_back(tmp_path):
    (tmp_path / "config.toml").write_text('user_name = "Casey Q Candidate"\n'
                                          'user_email = "casey@example.com"\n')  # fmt: skip
    (tmp_path / "profile.toml").write_text('[links]\ngithub = "https://github.com/casey"\n')
    before = sorted(p.name for p in tmp_path.iterdir())
    a = load_applicant(tmp_path)
    assert (a.first_name, a.last_name, a.email) == ("Casey", "Q Candidate", "casey@example.com")
    assert a.links == {"github": "https://github.com/casey"}
    assert sorted(p.name for p in tmp_path.iterdir()) == before  # nothing written
    (tmp_path / "apply.toml").write_text(TEMPLATE.replace('first_name = ""', 'first_name = "Kay"')
                                         .replace('phone = ""', 'phone = "+1 415 555 0100"'))
    a = load_applicant(tmp_path)
    assert (a.first_name, a.phone) == ("Kay", "+1 415 555 0100")


def test_applicant_file_is_validated(tmp_path):
    (tmp_path / "apply.toml").write_text('nickname = "x"\n')
    with pytest.raises(ConfigError, match="Unknown keys"):
        load_applicant(tmp_path)
    (tmp_path / "apply.toml").write_text('[links]\nlinkedin = "http://insecure.example"\n')
    with pytest.raises(ConfigError, match="https"):
        load_applicant(tmp_path)


def test_report_summary_and_dict():
    r = FillReport(url="https://jobs.lever.co/x/y/apply", ats="lever", adapter="lever",
                   filled=[FieldResult("email", "Email", "#e", value="test@example.com")],
                   unfilled=[FieldResult("", "Gender", "#g", reason="voluntary", required=False)],
                   open_questions=[OpenQuestion("Why us?", "#q", required=True)],
                   screenshot_path="/tmp/x.png")  # fmt: skip
    text = r.summary()
    assert "Why us? (required)" in text and "Finish (and submit) yourself at" in text
    assert r.as_dict()["open_questions"][0]["label"] == "Why us?"
    assert r.as_dict()["submitted"] is False


def test_permission_warning(tmp_path):
    from jobpilot.apply.applicant import permission_warning

    assert permission_warning(tmp_path) == ""  # no file
    f = tmp_path / "apply.toml"
    f.write_text('first_name = "Kay"\n')
    f.chmod(0o644)
    assert "chmod 600" in permission_warning(tmp_path)
    f.chmod(0o600)
    assert permission_warning(tmp_path) == ""


def test_prune_screenshots_keeps_the_newest(tmp_path):
    import os

    from jobpilot.apply.filler import prune_screenshots

    for i in range(5):
        p = tmp_path / f"apply-x-{i}.png"
        p.write_bytes(b"x")
        os.utime(p, (1000 + i, 1000 + i))
    (tmp_path / "other.png").write_bytes(b"keep me")
    assert prune_screenshots(tmp_path, keep=2) == 3
    assert sorted(p.name for p in tmp_path.iterdir()) == ["apply-x-3.png", "apply-x-4.png",
                                                          "other.png"]  # fmt: skip
