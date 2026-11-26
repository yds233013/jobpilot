"""Per-ATS knowledge: how to recognise the site, where its application form lives, and
the ATS's own field names. Everything else falls back to generic label matching
(:mod:`jobpilot.apply.fields`), which is also what runs when an adapter fails."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit


@dataclass(frozen=True)
class Adapter:
    name: str
    hosts: tuple[str, ...] = ()
    markers: tuple[str, ...] = ()  # CSS selectors that identify the ATS's form in the DOM
    names: dict[str, str] = field(default_factory=dict)  # name/id -> key ("open:<kind>")
    ready: str = "input, textarea, select"  # wait for this before reading the form

    def matches_host(self, url: str) -> bool:
        host = (urlsplit(url).hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in self.hosts)

    def application_url(self, url: str) -> str:
        return url


class Lever(Adapter):
    _JOB = re.compile(r"^/[^/]+/[0-9a-f-]{20,}/?$", re.I)

    def application_url(self, url: str) -> str:
        p = urlsplit(url)
        if self.matches_host(url) and self._JOB.match(p.path):
            return urlunsplit((p.scheme, p.netloc, p.path.rstrip("/") + "/apply", p.query, ""))
        return url


class Ashby(Adapter):
    _JOB = re.compile(r"^/[^/]+/[0-9a-f-]{20,}/?$", re.I)

    def application_url(self, url: str) -> str:
        p = urlsplit(url)
        if self.matches_host(url) and self._JOB.match(p.path):
            return urlunsplit((p.scheme, p.netloc, p.path.rstrip("/") + "/application",
                               p.query, ""))  # fmt: skip
        return url


GREENHOUSE = Adapter(
    name="greenhouse",
    hosts=("greenhouse.io",),
    markers=("#application_form", "form#application-form[action*='greenhouse']",
             "#grnhse_app", "[name^='job_application[']", "#greenhouse-application"),  # fmt: skip
    names={
        "first_name": "first_name", "last_name": "last_name", "email": "email",
        "phone": "phone", "resume": "resume",
        "job_application[first_name]": "first_name", "job_application[last_name]": "last_name",
        "job_application[email]": "email", "job_application[phone]": "phone",
        "job_application[location]": "location", "candidate-location": "location",
        "auto_complete_input": "location",
        "education_school_name_0": "school", "school--0": "school",
        "cover_letter_text": "open:cover_letter",
    },
    ready="#application_form, #application-form, form input#first_name, form",
)  # fmt: skip

LEVER = Lever(
    name="lever",
    hosts=("lever.co",),
    markers=("form[action$='/apply'] input[name='urls[LinkedIn]']", ".application-page",
             "[data-qa='btn-submit']", "input[name='urls[LinkedIn]']"),  # fmt: skip
    names={
        "name": "full_name", "email": "email", "phone": "phone", "org": "current_company",
        "location": "location", "resume": "resume",
        "urls[LinkedIn]": "linkedin", "urls[GitHub]": "github", "urls[Github]": "github",
        "urls[Portfolio]": "portfolio", "urls[Other]": "website",
        "comments": "open:additional_info",
    },
    ready="form#application-form, form",
)  # fmt: skip

ASHBY = Ashby(
    name="ashby",
    hosts=("ashbyhq.com",),
    markers=("[id^='_systemfield_']", ".ashby-application-form-container",
             "[class*='ashby-application-form']"),  # fmt: skip
    names={
        "_systemfield_name": "full_name", "_systemfield_email": "email",
        "_systemfield_phone": "phone", "_systemfield_resume": "resume",
        "_systemfield_location": "location", "_systemfield_linkedin": "linkedin",
    },
    ready="[id^='_systemfield_'], form input",
)  # fmt: skip

GENERIC = Adapter(name="generic")

ADAPTERS = (GREENHOUSE, LEVER, ASHBY)
BY_NAME = {a.name: a for a in (*ADAPTERS, GENERIC)}
# an ATS form embedded in a company's careers page
EMBED_SRC = re.compile(r"greenhouse\.io/embed/job_app|jobs\.(eu\.)?lever\.co/|"
                       r"jobs\.ashbyhq\.com/", re.I)  # fmt: skip


def by_host(url: str) -> Adapter | None:
    return next((a for a in ADAPTERS if a.matches_host(url)), None)
