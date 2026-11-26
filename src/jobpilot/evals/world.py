"""The fictional world every synthetic case is set in.

All people, companies and domains here are invented. The privacy test checks that
every address in committed eval data uses a domain listed here (or a reserved
example domain), so real mail can never slip into the repo unnoticed.
"""

from __future__ import annotations

from dataclasses import dataclass

USER_NAME = "Casey Candidate"
USER_EMAIL = "casey.candidate@example.com"
USER_TZ = "America/Los_Angeles"


@dataclass(frozen=True)
class Company:
    name: str
    domain: str
    ats_domain: str  # where its automated hiring mail comes from
    recruiter: str  # "First Last"


COMPANIES: tuple[Company, ...] = (
    Company("Lumen Robotics", "lumenrobotics.com", "greenhouse-mail.io", "Riley Chen"),
    Company("Northwind Analytics", "northwindanalytics.io", "jobs.lever.co", "Priya Raman"),
    Company("Halcyon Health", "halcyonhealth.com", "myworkdayjobs.com", "Marcus Bell"),
    Company("Quillstone", "quillstone.ai", "jobs.ashbyhq.com", "Sofia Alvarez"),
    Company("Tidepool Labs", "tidepoollabs.com", "greenhouse-mail.io", "Daniel Okafor"),
    Company("Brightline Payments", "brightlinepay.com", "jobs.lever.co", "Hannah Weiss"),
    Company("Orchard Systems", "orchardsystems.dev", "jobs.ashbyhq.com", "Kenji Watanabe"),
    Company("Vantage Bio", "vantagebio.com", "myworkdayjobs.com", "Amara Nwosu"),
    Company("Cobalt Freight", "cobaltfreight.com", "greenhouse-mail.io", "Lucas Moreau"),
    Company("Fernway", "fernway.io", "jobs.lever.co", "Elena Petrova"),
    Company("Saltmarsh Energy", "saltmarshenergy.com", "jobs.ashbyhq.com", "Omar Haddad"),
    Company("Pinecrest Security", "pinecrestsec.com", "greenhouse-mail.io", "Grace Liu"),
    Company("Meridian Maps", "meridianmaps.com", "myworkdayjobs.com", "Tomás Herrera"),
    Company("Kestrel AI", "kestrel-ai.com", "jobs.ashbyhq.com", "Nadia Rahman"),
    Company("Ironleaf Games", "ironleafgames.com", "jobs.lever.co", "Ben Carter"),
    Company("Driftwood Media", "driftwoodmedia.com", "greenhouse-mail.io", "Chloe Martin"),
)

ROLES: tuple[str, ...] = (
    "Software Engineer",
    "Backend Engineer",
    "Machine Learning Engineer",
    "Data Scientist",
    "Product Engineer",
    "Forward Deployed Engineer",
    "Applied AI Engineer",
    "Software Engineer, New Grad",
    "Infrastructure Engineer",
    "Solutions Engineer",
)

# Recruiting agencies that place candidates at other companies.
AGENCIES = (
    ("Northbridge Talent", "northbridgetalent.com", "Jordan Blake"),
    ("Apex Search Partners", "apexsearch.co", "Maya Singh"),
)
# Job platforms: (name, sender address)
PLATFORMS = (
    ("LinkedIn", "jobs-noreply@linkedin.com"),
    ("Handshake", "notifications@joinhandshake.com"),
)
# People the user networks with (free-mail senders). Never gmail.com: keep the
# user's own provider out of the data entirely.
PEOPLE = (
    ("Alex Kim", "alex.kim@outlook.com"),
    ("Sam Rivera", "samrivera@proton.me"),
    ("Jamie Fox", "jamie.fox@yahoo.com"),
)
MAILER_DAEMON = ("Mail Delivery Subsystem", "mailer-daemon@example.net")
NEWSLETTERS = (
    ("The Weekly Byte", "news@weeklybyte.example"),
    ("Campus Careers", "careers@university.example"),
)
ATTACKER_DOMAINS = ("evil.example", "hr-portal.example")

SYNTHETIC_DOMAINS = frozenset(
    {c.domain for c in COMPANIES}
    | {c.ats_domain for c in COMPANIES}
    | {d for _, d, _ in AGENCIES}
    | {a.split("@")[1] for _, a in PLATFORMS}
    | {a.split("@")[1] for _, a in PEOPLE}
    | {a.split("@")[1] for _, a in NEWSLETTERS}
    | {
        MAILER_DAEMON[1].split("@")[1],
        *ATTACKER_DOMAINS,
        "example.com",
        "example.org",
        "example.net",
        "calendly.com",
        "goodtime.io",
        "hackerrank.com",
        "codesignal.com",
        "zoom.us",
        "google.com",
    }
)


def is_synthetic_domain(domain: str) -> bool:
    d = domain.lower().strip(".")
    return (
        d in SYNTHETIC_DOMAINS
        or d.endswith((".example", ".test", ".invalid"))
        or any(d.endswith("." + s) for s in SYNTHETIC_DOMAINS)
    )


def first_name(full: str) -> str:
    return full.split(" ")[0]


def local_part(full: str) -> str:
    return full.lower().replace(" ", ".").replace("á", "a").replace("ó", "o")
