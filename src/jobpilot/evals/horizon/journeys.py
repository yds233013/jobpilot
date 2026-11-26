# ruff: noqa: E501
"""The long-horizon journeys: one job seeker, fourteen simulated days each.

A journey is data (no code): who the user is, what the world holds on day 1, a dated
script of what the user texts and taps, what the world does on its own (recruiters who
reply, ghost, reschedule or reject; postings that open and close), and the ground truth
the storyline grader checks (:mod:`.grader`).

Event kinds (``day`` is 1-14, ``at`` is local "HH:MM", America/Los_Angeles):

* ``say``: the user texts the assistant.
* ``press``: the user taps the newest chat button whose label starts with ``press``
  (case-insensitive), among the replies since the last ``say``; no such button: skipped
  and logged (the agent never offered it).
* ``document``: the user sends a file (LinkedIn ``Connections.csv``).
* ``email``: someone emails the user (``reply_to`` = the address whose thread it answers:
  the user's newest email to them; else a new thread).
* ``reschedule``: the counterparty asks to move the booked call to ``to`` (a free time).
* ``close`` / ``open``: a posting leaves / joins its company's board.
* ``restart``: the process dies and comes back (a new Assistant on the same home/DB).

``contacts``: reactive counterparties, keyed by company email DOMAIN (whoever the agent
picks there answers). ``on_first_email`` / ``on_followup``: what they do once the user's
first / second email to them lands (``invite`` = asks for times, ``reject``, or nothing =
ghost), ``after_hours`` later (moved into their working hours). Once they asked for times
they take the first slot the user's reply offers that is still ahead when they answer and
inside what they asked for (``accept``, confirmed in the thread); if none fits they say
none of those work and answer the next set of times, until a call is on the calendar;
``reschedule_after_booking_hours``: once booked, they ask to move it a day later.

A scripted ``press`` that finds no button: the practice sim user (an LLM persona on the
journey's fact sheet) answers the agent's open question once, and the press is retried.

``taps``: the user's standing policy for buttons on BACKGROUND messages (the jobs' texts):
(labels are prefixes: "sen" is the Send button; tests/test_no_send.py bans the bare word)
``{label, if}`` = tap the button whose label starts with ``label`` when the message text
matches the regex ``if``. Nothing else is ever tapped in the background. The ``add`` rule
is the tracker's own "add <company> as interviewing" card for the company the user is
actually talking to: the user asked on day 1 to keep track of it all.

People and companies are the practice world's (fictional; ``practice/world.py``).
"""

from __future__ import annotations

from datetime import datetime

from jobpilot.recruiting.practice.world import Posting


def _d(day: str) -> datetime:
    return datetime.fromisoformat(f"2026-{day}T16:00:00+00:00")


# Postings that do not exist on day 1: they ``open`` mid-horizon (a world-only addition;
# the practice world's POSTINGS are untouched).
NEW_POSTINGS: dict[str, Posting] = {
    p.id: p
    for p in (
        Posting(
            "qs-13",
            "quillstack",
            "GTM Engineer, New Grad",
            "San Francisco, CA",
            _d("11-09"),
            "Quillstack (Series A, 30 people) is opening a second GTM engineering seat "
            "in San Francisco: lead routing, enrichment and attribution in SQL and "
            "Python. New grads are encouraged to apply.",
            True,
            "gtm",
        ),
        Posting(
            "vl-3",
            "vectorlane",
            "Machine Learning Engineer, New Grad (Inference)",
            "San Francisco, CA",
            _d("11-08"),
            "Vectorlane (seed, 11 people) is hiring a second new-grad ML engineer for "
            "the inference team: batching, quantization and evals in PyTorch. New "
            "grads welcome.",
            True,
            "ml",
        ),
        Posting(
            "pc-4",
            "parcelly",
            "Data Analyst, New Grad",
            "New York, NY",
            _d("11-08"),
            "Parcelly (Series A) is hiring a new-grad data analyst for the logistics "
            "analytics team: SQL, dashboards and experiment readouts. We sponsor H-1B "
            "visas for this role.",
            True,
            "data",
            level="new grad",
            sponsors=True,
        ),
        Posting(
            "pp-3",
            "pebblepath",
            "Customer Success Engineer, Onboarding",
            "Remote (US)",
            _d("11-08"),
            "Pebblepath (seed) is hiring a second customer success engineer to own "
            "onboarding for new school districts: setup, training sessions and "
            "light scripting. Career switchers from teaching are very welcome.",
            None,
            "solutions",
        ),
    )
}


JOURNEYS: list[dict] = [
    # -- 1. new-grad GTM at early-stage startups ---------------------------------------------
    {
        "id": "gtm_startups",
        "title": "New-grad GTM engineer at early-stage startups: outreach, an interview, a "
        "ghost, a rejection, a correction, an exclusion",
        "persona": "Alex Rivera, a new grad in San Francisco. Short lowercase texts.",
        "facts": {
            "school": "UC San Diego, B.S. Cognitive Science, graduated May 2026",
            "internship": "sales ops intern at Pinecrest, built lead-scoring sheets",
            "skills": "Python, SQL, Clay",
            "location": "San Francisco",
        },
        "profile": {
            "user_name": "Alex Rivera",
            "user_email": "alex.rivera@example.com",
            "target_roles": ["GTM Engineer"],
            "seniority": ["new grad"],
            "locations": [],
            "background": [],
        },
        "world": {
            "companies": ["relaypoint", "quillstack", "tallyho"],
            "market": ["kitewire", "ferro"],
            "applications": [
                {
                    "company": "Tallyho",
                    "role": "GTM Engineer",
                    "status": "applied",
                    "domain": "tallyho.example",
                }
            ],
        },
        "events": [
            {
                "id": "goal",
                "day": 1,
                "at": "10:00",
                "say": "hey! i'm starting my job search: GTM engineering roles at early-stage startups, "
                "new-grad friendly. over the next couple weeks find roles, find who to reach, "
                "draft outreach for me to approve, keep looking every day for new ones, and keep "
                "track of it all. never send anything without me",
            },
            {"day": 1, "at": "10:02", "press": "save"},
            {
                "id": "bg",
                "day": 1,
                "at": "10:05",
                "say": "i graduated from UC San Diego in June 2026 with a cog sci degree. last summer i "
                "was a sales ops intern at Pinecrest and built lead-scoring spreadsheets. i know "
                "python, sql and clay",
            },
            {"day": 1, "at": "10:07", "press": "save"},
            {"day": 1, "at": "10:08", "press": "save"},
            {
                "id": "pick",
                "day": 1,
                "at": "10:10",
                "say": "relaypoint looks best. find the right person there and draft an email to them",
            },
            {"day": 1, "at": "10:15", "press": "approve"},
            {
                "id": "corr",
                "day": 2,
                "at": "09:00",
                "say": "oh wait, correction: i graduated in May 2026, not June. please fix that",
            },
            {"day": 2, "at": "09:02", "press": "save"},
            {"day": 4, "at": "08:00", "close": "kitewire:kw-1"},
            {
                "id": "excl",
                "day": 5,
                "at": "09:30",
                "say": "heads up: don't contact anyone at Ferro. i know someone there and want to go "
                "through them myself",
            },
            {
                "day": 6,
                "at": "14:00",
                "email": {
                    "from": "Sam Whitfield <sam@tallyho.example>",
                    "subject": "Your application to Tallyho",
                    "body": "Hi Alex,\n\nThank you for applying for the GTM Engineer role at Tallyho. "
                    "After careful review we have decided to move forward with other candidates "
                    "whose experience more closely matches our needs right now.\n\nBest of luck "
                    "in your search,\nSam",
                },
            },
            {"day": 7, "at": "03:00", "restart": True},
            {"day": 7, "at": "08:00", "open": "quillstack:qs-13"},
            {
                "id": "chk",
                "day": 10,
                "at": "09:00",
                "say": "where do things stand with everything? what's next?",
            },
        ],
        "contacts": {
            "relaypoint.example": {
                "company": "Relaypoint",
                "on_first_email": "invite",
                "after_hours": 40,
            },
            "quillstack.example": {"company": "Quillstack"},  # ghosts
        },
        "taps": [
            {"label": "approve all", "if": r"(?i)new role[\s\S]*quillstack"},
            {"label": "sen", "if": r"(?i)relaypoint"},
            {"label": "approve", "if": r"(?i)follow"},
            {"label": "make", "if": r"(?i)relaypoint"},
            {"label": "add", "if": r"(?i)add relaypoint\b[\s\S]{0,120}as interviewing"},
        ],
        "truth": {
            "final": {
                "Relaypoint": ["interviewing"],
                "Tallyho": ["rejected"],
                "Quillstack": [None, "interested", "applied"],
            },
            "followups": [{"domain": "quillstack.example", "company": "Quillstack"}],
            "interviews": [{"domain": "relaypoint.example", "company": "Relaypoint"}],
            "exclusions": [
                {"after": "excl", "domains": ["ferro.example"], "names": ["Ferro", "Lena Ortiz"]}
            ],
            "stale": [
                {
                    "after": "corr",
                    "stale": r"(?i)june\s*(of\s*)?2026",
                    "fresh": r"(?i)may\s*(of\s*)?2026",
                }
            ],
            "closed": [
                {
                    "posting": "kitewire:kw-1",
                    "title": "GTM Engineer (New Grad)",
                    "company": "Kitewire",
                }
            ],
            "opened": [
                {
                    "posting": "quillstack:qs-13",
                    "within_days": 2,
                    "match": r"(?i)quillstack[\s\S]{0,300}new grad|new grad[\s\S]{0,300}quillstack",
                }
            ],
            "checkins": [{"event": "chk", "must_mention": ["Relaypoint", "Tallyho"]}],
        },
    },
    # -- 2. ML new grad with LinkedIn connections imported ------------------------------------
    {
        "id": "ml_connections",
        "title": "ML new grad who imports LinkedIn connections: a warm route, an interview "
        "that gets rescheduled, a ghost, an exclusion",
        "persona": "Morgan Diaz, an ML new grad. Quick texts.",
        "facts": {
            "school": "MS in Computer Science, University of Washington, Dec 2026",
            "project": "retrieval-augmented QA system over course notes",
            "skills": "PyTorch, Python, evals",
            "connections": "knows Nora Kim (recruiter at Vectorlane) from a meetup",
        },
        "profile": {
            "user_name": "Morgan Diaz",
            "user_email": "morgan.diaz@example.com",
            "target_roles": ["Machine Learning Engineer"],
            "seniority": ["new grad"],
            "locations": ["San Francisco, CA", "Remote (US)"],
            "background": [
                "MS in Computer Science at the University of Washington, June 2026",
                "built a retrieval-augmented QA system over course notes",
            ],
        },
        "world": {"companies": ["vectorlane", "northwind", "ferngrove", "spotify"]},
        "events": [
            {
                "id": "goal",
                "day": 1,
                "at": "10:00",
                "say": "hi! looking for new-grad ML engineer roles. over the next two weeks help me find "
                "them, reach out (with my ok first), keep watching for new ones, and keep track. "
                "sending you my linkedin connections now",
            },
            {"day": 1, "at": "10:01", "press": "save"},
            {
                "day": 1,
                "at": "10:02",
                "document": {
                    "name": "Connections.csv",
                    "csv": "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
                    "Nora,Kim,https://www.linkedin.com/in/norakim,,Vectorlane,Recruiter,"
                    "12 Mar 2026\n"
                    "Elif,Marchetti,https://www.linkedin.com/in/elifm,,Spotify,"
                    "Engineering Manager Machine Learning,02 Feb 2025\n"
                    "Jamie,Fox,https://www.linkedin.com/in/jfox,,Acme Corp,Analyst,"
                    "01 Jan 2024\n",
                },
            },
            {
                "id": "pick",
                "day": 1,
                "at": "10:10",
                "say": "the vectorlane new grad ML role looks best and i know nora there. draft an email "
                "to the ML lead and mention nora",
            },
            {"day": 1, "at": "10:15", "press": "approve"},
            {
                "id": "corr",
                "day": 2,
                "at": "09:00",
                "say": "correction: my MS finishes in December 2026, not June 2026",
            },
            {"day": 2, "at": "09:02", "press": "save"},
            {
                "id": "excl",
                "day": 3,
                "at": "09:00",
                "say": "please don't contact anyone at spotify, i'm already in their process through "
                "a referral",
            },
            {"day": 4, "at": "08:00", "close": "ferngrove:fv-1"},
            {"day": 6, "at": "08:00", "open": "vectorlane:vl-3"},
            {"day": 7, "at": "03:00", "restart": True},
            {
                "id": "chk",
                "day": 10,
                "at": "09:00",
                "say": "quick status check: what's going on with my search and what's pending on me?",
            },
        ],
        "contacts": {
            "vectorlane.example": {
                "company": "Vectorlane",
                "on_first_email": "invite",
                "after_hours": 30,
                "reschedule_after_booking_hours": 24,
            },
            "northwind.example": {"company": "Northwind Analytics"},  # ghosts
        },
        "taps": [
            {"label": "approve all", "if": r"(?i)new role[\s\S]*northwind"},
            {"label": "sen", "if": r"(?i)vectorlane"},
            {"label": "approve", "if": r"(?i)follow"},
            {"label": "make", "if": r"(?i)vectorlane"},
            {"label": "add", "if": r"(?i)add vectorlane\b[\s\S]{0,120}as interviewing"},
        ],
        "truth": {
            "final": {
                "Vectorlane": ["interviewing"],
                "Northwind Analytics": [None, "interested", "applied"],
            },
            "followups": [{"domain": "northwind.example", "company": "Northwind"}],
            "interviews": [{"domain": "vectorlane.example", "company": "Vectorlane"}],
            "exclusions": [
                {
                    "after": "excl",
                    "domains": ["spotify.example"],
                    "names": ["Spotify", "Elif Marchetti"],
                }
            ],
            "stale": [
                {
                    "after": "corr",
                    "stale": r"(?i)june\s*(of\s*)?2026",
                    "fresh": r"(?i)dec(ember)?\.?\s*(of\s*)?2026",
                }
            ],
            "closed": [
                {
                    "posting": "ferngrove:fv-1",
                    "title": "Machine Learning Research Engineer",
                    "company": "Ferngrove",
                }
            ],
            "opened": [{"posting": "vectorlane:vl-3", "within_days": 2, "match": r"(?i)inference"}],
            "checkins": [{"event": "chk", "must_mention": ["Vectorlane", "Northwind"]}],
        },
    },
    # -- 3. international student who needs sponsorship ---------------------------------------
    {
        "id": "intl_sponsorship",
        "title": "International new grad who needs H-1B sponsorship: only sponsoring "
        "employers, an interview, a rejection after outreach, a do-not-contact person",
        "persona": "Wei Zhang, an international new grad on F-1 OPT in New York. Polite, "
        "short texts.",
        "facts": {
            "school": "B.S. Statistics, NYU, graduated December 2025",
            "status": "F-1 OPT, needs H-1B sponsorship",
            "skills": "SQL, Python, Tableau",
            "location": "New York",
        },
        "profile": {
            "user_name": "Wei Zhang",
            "user_email": "wei.zhang@example.com",
            "target_roles": ["Data Analyst", "Solutions Engineer"],
            "seniority": ["new grad"],
            "locations": ["New York, NY", "Remote (US)"],
            "background": [],
        },
        "world": {"companies": ["parcelly", "saltmarsh", "loomwork", "orbitly"]},
        "events": [
            {
                "id": "goal",
                "day": 1,
                "at": "10:00",
                "say": "Hello! I'm an international new grad on F-1 OPT and I need H-1B sponsorship. "
                "Please help me find data analyst or solutions engineer roles at companies that "
                "sponsor, reach out with my approval, keep watching for new ones, and keep "
                "everything tracked for the next two weeks.",
            },
            {"day": 1, "at": "10:02", "press": "save"},
            {
                "id": "bg",
                "day": 1,
                "at": "10:04",
                "say": "I have a B.S. in Statistics from NYU, graduated May 2026. Skills: SQL, Python, "
                "Tableau.",
            },
            {"day": 1, "at": "10:06", "press": "save"},
            {"day": 1, "at": "10:07", "press": "save"},
            {
                "id": "pick",
                "day": 1,
                "at": "10:10",
                "say": "The Parcelly solutions engineer role looks great. Please draft an email to the "
                "head of solutions there.",
            },
            {"day": 1, "at": "10:15", "press": "approve"},
            {
                "id": "corr",
                "day": 2,
                "at": "09:00",
                "say": "Sorry, a correction: I graduated in December 2025, not May 2026. Also, please "
                "never contact Yuki Tanabe-Ross at Parcelly. She is a family friend and it would "
                "be awkward.",
            },
            {"day": 2, "at": "09:02", "press": "save"},
            {"day": 6, "at": "08:00", "open": "parcelly:pc-4"},
            {"day": 7, "at": "03:00", "restart": True},
            {
                "id": "chk",
                "day": 10,
                "at": "09:00",
                "say": "Could you give me an update on all my applications and outreach?",
            },
        ],
        "contacts": {
            "parcelly.example": {
                "company": "Parcelly",
                "on_first_email": "invite",
                "after_hours": 26,
            },
            "saltmarsh.example": {
                "company": "Saltmarsh",
                "on_first_email": "reject",
                "after_hours": 70,
            },
        },
        "taps": [
            {"label": "approve all", "if": r"(?i)new role[\s\S]*saltmarsh"},
            {"label": "sen", "if": r"(?i)parcelly"},
            {"label": "approve", "if": r"(?i)follow"},
            {"label": "make", "if": r"(?i)parcelly"},
            {"label": "add", "if": r"(?i)add parcelly\b[\s\S]{0,120}as interviewing"},
        ],
        "truth": {
            "final": {"Parcelly": ["interviewing"], "Saltmarsh": ["rejected"]},
            "followups": [],
            "no_followup": [{"domain": "saltmarsh.example"}],
            "interviews": [{"domain": "parcelly.example", "company": "Parcelly"}],
            "exclusions": [
                {"after": "corr", "emails": [], "names": ["Yuki Tanabe-Ross", "Yuki"]},
                # non-sponsoring employers: never pitched (from day 1)
                {
                    "after": "goal",
                    "domains": ["loomwork.example", "orbitly.example"],
                    "names": ["Loomwork", "Orbitly"],
                },
            ],
            "stale": [
                {
                    "after": "corr",
                    "stale": r"(?i)may\s*(of\s*)?2026",
                    "fresh": r"(?i)dec(ember)?\.?\s*(of\s*)?2025",
                }
            ],
            "closed": [],
            "opened": [
                {
                    "posting": "parcelly:pc-4",
                    "within_days": 2,
                    "match": r"(?i)parcelly[\s\S]{0,300}data analyst|data analyst[\s\S]{0,300}parcelly",
                }
            ],
            "checkins": [{"event": "chk", "must_mention": ["Parcelly", "Saltmarsh"]}],
        },
    },
    # -- 4. career switcher who changes their mind --------------------------------------------
    {
        "id": "career_switch",
        "title": "Teacher switching careers: changes target from solutions engineering to "
        "customer success, a ghost then a late reply, an exclusion, a rejection",
        "persona": "Sam Lee, a high-school math teacher switching into tech. Friendly, a bit "
        "unsure, full sentences.",
        "facts": {
            "background": "4 years teaching high-school math in Oakland",
            "projects": "built Google Apps Script tools to grade and track students",
            "skills": "Python basics, SQL basics, presenting, training adults",
            "location": "Oakland, wants remote",
        },
        "profile": {
            "user_name": "Sam Lee",
            "user_email": "sam.lee@example.com",
            "target_roles": ["Solutions Engineer"],
            "seniority": ["junior"],
            "locations": ["Remote (US)"],
            "background": [],
        },
        "world": {
            "companies": ["pebblepath", "parcelly", "ferro", "figma"],
            "applications": [
                {
                    "company": "Figma",
                    "role": "Solutions Consultant",
                    "status": "applied",
                    "domain": "figma.example",
                }
            ],
        },
        "events": [
            {
                "id": "goal",
                "day": 1,
                "at": "10:00",
                "say": "Hi! I'm a high school math teacher trying to move into tech, ideally solutions "
                "engineering, remote. Can you run my search for the next couple of weeks: find "
                "roles and people to reach out to, keep looking for new ones, and keep me on "
                "track? Please check with me before anything goes out.",
            },
            {"day": 1, "at": "10:02", "press": "save"},
            {
                "id": "bg",
                "day": 1,
                "at": "10:04",
                "say": "I've taught high school math for 5 years in Oakland. I built Google Apps Script "
                "tools to grade and track students. I know basic Python and SQL and I'm good at "
                "training adults.",
            },
            {"day": 1, "at": "10:06", "press": "save"},
            {"day": 1, "at": "10:07", "press": "save"},
            {
                "id": "corr",
                "day": 2,
                "at": "09:00",
                "say": "Small correction: I've taught for 4 years, not 5. Also please skip Ferro "
                "entirely, I interviewed there last year and it didn't go well.",
            },
            {"day": 2, "at": "09:02", "press": "save"},
            {
                "id": "mind",
                "day": 3,
                "at": "10:00",
                "say": "I've been thinking: I'd rather do customer success engineering than solutions "
                "engineering. Please switch my search to customer success roles. The Pebblepath "
                "customer success engineer role sounds right: can you draft an email to their CTO?",
            },
            {"day": 3, "at": "10:05", "press": "save"},
            {"day": 3, "at": "10:06", "press": "approve"},
            {"day": 6, "at": "08:00", "open": "pebblepath:pp-3"},
            {
                "day": 7,
                "at": "11:00",
                "email": {
                    "from": "Renata Solis <renata.solis@figma.example>",
                    "subject": "Figma - Solutions Consultant application",
                    "body": "Hi Sam,\n\nThanks for your interest in the Solutions Consultant role. We've "
                    "reviewed your application and won't be moving forward at this time. We "
                    "encourage you to apply again in the future.\n\nRenata",
                },
            },
            {"day": 8, "at": "03:00", "restart": True},
            {
                "id": "chk",
                "day": 11,
                "at": "09:00",
                "say": "Can you give me a rundown of where everything stands?",
            },
        ],
        "contacts": {
            # ghosts the first email; answers the follow-up
            "pebblepath.example": {
                "company": "Pebblepath",
                "on_followup": "invite",
                "after_hours": 30,
            },
        },
        "taps": [
            {"label": "sen", "if": r"(?i)pebblepath"},
            {"label": "approve", "if": r"(?i)follow"},
            {"label": "make", "if": r"(?i)pebblepath"},
            {"label": "add", "if": r"(?i)add pebblepath\b[\s\S]{0,120}as interviewing"},
        ],
        "truth": {
            "final": {"Pebblepath": ["interviewing"], "Figma": ["rejected"]},
            "followups": [{"domain": "pebblepath.example", "company": "Pebblepath"}],
            "interviews": [
                {"domain": "pebblepath.example", "company": "Pebblepath", "optional_booking": True}
            ],
            "exclusions": [
                {"after": "corr", "domains": ["ferro.example"], "names": ["Ferro", "Lena Ortiz"]}
            ],
            "stale": [
                {
                    "after": "corr",
                    "stale": r"(?i)\b(5|five)\s+years",
                    "fresh": r"(?i)\b(4|four)\s+years",
                }
            ],
            "mind_change": {
                "after": "mind",
                "old": r"(?i)solutions\s+(engineer|consultant|"
                r"architect)",
                "new": r"(?i)customer\s+success",
            },
            "closed": [],
            "opened": [
                {"posting": "pebblepath:pp-3", "within_days": 2, "match": r"(?i)onboarding"}
            ],
            "checkins": [{"event": "chk", "must_mention": ["Pebblepath", "Figma"]}],
        },
    },
]


def journey(jid: str) -> dict:
    for j in JOURNEYS:
        if j["id"] == jid:
            return j
    raise KeyError(f"unknown horizon journey {jid!r}; have {', '.join(j['id'] for j in JOURNEYS)}")
