"""A fake owner ("Sam Rivera", sam@rivera.example) with a distinctive writing voice, as fake
Gmail threads. No LLM: every email is rendered in code from sampled facts, so the run is
free, reproducible and contains no real person's mail.

Sam's voice (what the student should learn and a generic prompt should not produce):
lower-case greetings ("hey dana,") and sign-offs ("thanks,\\nsam"), em dashes, short
one-to-two-sentence paragraphs, no exclamation marks, contractions, a few pet phrases
("happy to", "no worries if not", "lmk", "fwiw", "quick one"). The **generic** rendering of
the same facts is the stock AI register ("I hope this email finds you well", "I am
excited to", "Best regards, Sam Rivera"): the rejected side of the synthetic preference
pairs and the stand-in for an un-personalised draft.

Real-world mess, for the extractor: quoted history, signature blocks, "Sent from my
iPhone", forwards with and without a note, one cold template blasted to several
companies, calendar auto-replies and unsent drafts.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

OWNER = "sam@rivera.example"
OWNER_NAME = "Sam Rivera"

COMPANIES = ["Acme Robotics", "Northwind", "Lumen Labs", "Pinecrest AI", "Harbor Health",
             "Tessellate", "Quill", "Brightwave", "Orbital Data", "Fieldnote", "Cobalt Systems",
             "Juniper Bio", "Meridian", "Sable", "Vantage Cloud", "Kestrel", "Atlas Freight",
             "Copperleaf", "Driftwood", "Halcyon"]  # fmt: skip
ROLES = ["ML engineer", "applied AI engineer", "backend engineer", "data scientist",
         "agents engineer", "research engineer", "software engineer (infra)",
         "founding engineer", "ML platform engineer", "forward deployed engineer"]  # fmt: skip
PEOPLE = ["Dana Lee", "Priya Nair", "Marcus Webb", "Elena Rossi", "Tom Becker", "Aisha Khan",
          "Jordan Park", "Mei Chen", "Luis Ortega", "Hannah Cole", "Omar Haddad", "Grace Kim",
          "Ben Adler", "Sofia Marin", "Ravi Patel", "Nora Quinn"]  # fmt: skip
PROJECTS = ["an eval harness for LLM agents", "a triage model distilled onto a laptop",
            "a retrieval pipeline over 2M support tickets", "a scheduling agent with human approval",
            "a fraud model that cut false positives by a third", "an open-source tracing library",
            "a fine-tuned 1.5B model for email triage", "a feature store migration"]  # fmt: skip
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
TIMES = ["10am", "11:30am", "1pm", "2pm", "3:30pm", "4pm"]
ASKS = ["a 15 minute call", "a quick chat", "a referral", "a pointer to the right person"]

# -- Sam's voice --------------------------------------------------------------------------------

_HELLO = ["hey {first},", "hi {first} —", "{first} —", "hey {first} —"]
_BYE = ["thanks,\nsam", "cheers,\nsam", "— sam", "thanks again,\nsam"]
_COLD_OPEN = [
    "i'm sam — i build ML systems and i've been following {company} for a while.",
    "quick one — i saw the {role} opening at {company} and wanted to reach out directly.",
    "i'm sam, an engineer who's spent the last year on {project}. {company} keeps coming up "
    "when i ask people who's doing this well.",
]
_COLD_HOOK = [
    "fwiw the closest thing i've done is {project} — happy to share the writeup.",
    "most relevant thing i've shipped: {project}. short version is it works and it's in use.",
    "i recently built {project}, which feels close to what your team is doing.",
]
_COLD_ASK = [
    "any chance you'd have time for {ask} next week? no worries if not.",
    "would you be open to {ask}? totally fine if the timing's bad.",
    "if you're open to {ask}, lmk what works — happy to work around you.",
]
_FU_OPEN = [
    "bumping this in case it got buried —",
    "following up on my note from {days} days ago —",
    "quick nudge on this one —",
]
_FU_BODY = [
    "still very interested in the {role} role at {company}. happy to send anything that'd help.",
    "i know inboxes are brutal. if {ask} isn't possible, a pointer to the right person works too.",
    "no pressure — just didn't want it to fall through the cracks.",
]
_R_SCHED = [
    "{day} at {time} works for me — i'll keep that open.",
    "happy to — {day} {time} or {day2} {time2} both work on my end.",
    "{day} at {time} is great. send the invite whenever and i'll be there.",
]
_R_RESUME = [
    "attached — lmk if a PDF is easier.",
    "here you go — resume attached. happy to walk through any of it.",
]
_R_REJECT = [
    "thanks for letting me know — appreciate you taking the time.",
    "totally understand. thanks for the quick, honest answer — it's rarer than it should be.",
]
_R_REJECT2 = [
    "if anything opens up on the {role} side later, i'd love to hear about it.",
    "no worries at all — i'll keep an eye on {company}.",
]
_R_TAKEHOME = [
    "sounds good — i can get it back to you by {day}.",
    "got it, thanks. one question — is there a time limit, or is it more of a guideline?",
]
_R_OUTREACH = [
    "thanks for reaching out — the {role} role sounds interesting.",
    "appreciate the note — {company} is on my shortlist, so good timing.",
]
_R_OUTREACH2 = [
    "{day} or {day2} afternoon would work for a first call.",
    "happy to chat — what does the team look like right now?",
]

# -- the generic (AI-sounding) register ---------------------------------------------------------

_G_HELLO = ["Dear {first},", "Hi {first},", "Hello {first},"]
_G_BYE = ["Best regards,\nSam Rivera", "Thank you for your time and consideration.\n\nBest,\n"
          "Sam Rivera", "Warm regards,\nSam Rivera"]  # fmt: skip
_G_OPEN = "I hope this email finds you well!"
_G = {
    "cold": "My name is Sam Rivera, and I am reaching out to express my strong interest in "
            "the {role} position at {company}. I recently worked on {project}, which I "
            "believe aligns closely with your team's mission. I would be thrilled to have "
            "{ask} at your earliest convenience to learn more about the opportunity.",
    "follow_up": "I wanted to follow up on my previous email regarding the {role} position "
                 "at {company}. I remain very enthusiastic about the opportunity and would "
                 "welcome the chance to discuss how my experience could contribute to your "
                 "team.",
    "sched": "Thank you so much for reaching out! I am available on {day} at {time}. Please "
             "let me know if that works for you, and I look forward to speaking with you.",
    "resume": "Thank you for your interest! Please find my resume attached. Do not hesitate "
              "to reach out if you need any additional information.",
    "reject": "Thank you for letting me know. While I am disappointed, I truly appreciate "
              "the opportunity to interview with {company}. I wish you and the team all the "
              "best, and I hope our paths cross again in the future.",
    "takehome": "Thank you for sending over the assessment! I am excited to work on it and "
                "will submit it by {day}. Please let me know if there is anything else I "
                "should be aware of.",
    "outreach": "Thank you for reaching out! I am very interested in learning more about the "
                "{role} opportunity at {company}. I would love to schedule a call at your "
                "convenience.",
}  # fmt: skip

# -- inbound (other people's) mail --------------------------------------------------------------

_IN = {
    "sched": "Hi Sam,\n\nThanks for applying for the {role} role at {company}. We'd like to "
             "set up a 30-minute call with the hiring manager. What times work for you "
             "next week?\n\nBest,\n{them}",
    "resume": "Hi Sam,\n\nGreat to connect. Could you send over your latest resume so I "
              "can share it with the team?\n\nThanks,\n{them}",
    "reject": "Hi Sam,\n\nThank you for your time interviewing for the {role} position. "
              "After careful consideration we've decided to move forward with other "
              "candidates.\n\nBest of luck,\n{them}",
    "takehome": "Hi Sam,\n\nNext step is a take-home exercise for the {role} role. Please "
                "find the instructions linked; most people spend 3-4 hours on it.\n\n{them}",
    "outreach": "Hi Sam,\n\nI came across your profile and think you'd be a great fit for a "
                "{role} opening at {company}. Open to a quick chat?\n\n{them}\nRecruiter, "
                "{company}",
}  # fmt: skip

SIGNATURE = "\n\n--\nSam Rivera\nrivera.example | (415) 555-0137"


def _facts(rng: random.Random) -> dict:
    person = rng.choice(PEOPLE)
    d1, d2 = rng.sample(DAYS, 2)
    t1, t2 = rng.sample(TIMES, 2)
    return {"company": rng.choice(COMPANIES), "role": rng.choice(ROLES), "them": person,
            "first": person.split()[0], "project": rng.choice(PROJECTS), "ask": rng.choice(ASKS),
            "day": d1, "day2": d2, "time": t1, "time2": t2, "days": rng.choice([4, 5, 7, 10])}  # fmt: skip


def owner_text(kind: str, f: dict, rng: random.Random) -> str:
    """Sam's email for ``kind`` (cold | follow_up | sched | resume | reject | takehome |
    outreach)."""
    pick = lambda xs: rng.choice(xs).format(**f)  # noqa: E731
    body = {
        "cold": lambda: [pick(_COLD_OPEN), pick(_COLD_HOOK), pick(_COLD_ASK)],
        "follow_up": lambda: [pick(_FU_OPEN) + " " + pick(_FU_BODY)],
        "sched": lambda: [pick(_R_SCHED)],
        "resume": lambda: [pick(_R_RESUME)],
        "reject": lambda: [pick(_R_REJECT), pick(_R_REJECT2)],
        "takehome": lambda: [pick(_R_TAKEHOME)],
        "outreach": lambda: [pick(_R_OUTREACH), pick(_R_OUTREACH2)],
    }[kind]()
    return "\n\n".join([pick(_HELLO), *body, pick(_BYE)])


def generic_text(kind: str, f: dict, rng: random.Random) -> str:
    """The same facts in the stock AI register."""
    return "\n\n".join([rng.choice(_G_HELLO).format(**f), _G_OPEN, _G[kind].format(**f),
                        rng.choice(_G_BYE)])  # fmt: skip


def _msg(mid: str, tid: str, frm: str, frm_name: str, to: str, subject: str, body: str,
         date: datetime, labels: list[str]) -> dict:  # fmt: skip
    return {"id": mid, "thread_id": tid, "from_email": frm, "from_name": frm_name, "to": [to],
            "subject": subject, "body": body, "date": date.isoformat(), "labels": labels}  # fmt: skip


def _addr(f: dict) -> str:
    return f"{f['first'].lower()}@{f['company'].split()[0].lower()}.example"


def _quote(prev: dict) -> str:
    when = datetime.fromisoformat(prev["date"]).strftime("%a, %b %-d, %Y at %-I:%M %p")
    quoted = "\n".join("> " + ln for ln in prev["body"].split("\n"))
    return f"\n\nOn {when} {prev['from_name']} <{prev['from_email']}> wrote:\n{quoted}"


def _mess(body: str, rng: random.Random) -> str:
    r = rng.random()
    if r < 0.5:
        return body + SIGNATURE
    if r < 0.6:
        return body + "\n\nSent from my iPhone"
    return body


def mailbox(n_threads: int = 400, seed: int = 7) -> tuple[list[dict], dict[str, str]]:
    """Fake-Gmail message dicts (for :meth:`FakeMailProvider.from_fixture` /
    ``_message_from_dict``) and ``{message_id: generic rendering}`` of every Sam email."""
    rng = random.Random(seed)
    t0 = datetime(2025, 1, 6, 9, 0, tzinfo=UTC)
    msgs: list[dict] = []
    generic: dict[str, str] = {}
    blast = None
    for i in range(n_threads):
        f = _facts(rng)
        tid, at = f"t{i:04d}", t0 + timedelta(hours=7 * i)
        them, sub_role = _addr(f), f"{f['role']} at {f['company']}"
        kind = rng.choices(["cold", "reply"], [0.45, 0.55])[0]

        def add(mid, frm, name, to, subject, body, when, labels, gen=None):
            msgs.append(_msg(mid, tid, frm, name, to, subject, body, when, labels))
            if gen is not None:
                generic[mid] = gen

        if kind == "cold":
            if blast is not None and rng.random() < 0.08:  # the same template, new company
                body = blast[0].replace(blast[1]["company"], f["company"]).replace(
                    blast[1]["first"], f["first"])  # fmt: skip
            else:
                body = owner_text("cold", f, rng)
                if blast is None or rng.random() < 0.1:
                    blast = (body, f)
            subj = rng.choice([f"{f['role']} at {f['company']}", f"quick question re {f['company']}",
                               f"hello from sam ({f['role']})"])  # fmt: skip
            add(f"m{i:04d}a", OWNER, OWNER_NAME, them, subj, _mess(body, rng), at, ["SENT"],
                generic_text("cold", f, rng))  # fmt: skip
            if rng.random() < 0.45:  # no answer -> follow-up
                fu = owner_text("follow_up", f, rng)
                add(f"m{i:04d}b", OWNER, OWNER_NAME, them, "Re: " + subj, _mess(fu, rng),
                    at + timedelta(days=f["days"]), ["SENT"], generic_text("follow_up", f, rng))
        else:
            rk = rng.choice(list(_IN))
            inbound = _msg(f"m{i:04d}a", tid, them, f["them"], OWNER, sub_role,
                           _IN[rk].format(**f), at, ["INBOX"])  # fmt: skip
            msgs.append(inbound)
            body = owner_text(rk, f, rng)
            add(f"m{i:04d}b", OWNER, OWNER_NAME, them, "Re: " + sub_role,
                _mess(body, rng) + _quote(inbound), at + timedelta(hours=3), ["SENT"],
                generic_text(rk, f, rng))  # fmt: skip
            if rk == "sched" and rng.random() < 0.3:  # the calendar auto-mail
                add(f"m{i:04d}c", OWNER, OWNER_NAME, them, f"Accepted: Call with {f['company']}",
                    "Sam Rivera has accepted this invitation.", at + timedelta(days=1), ["SENT"])
        r = rng.random()
        if r < 0.04:  # a forward with a note, and one without
            note = "fwd — thought of you when i saw this one.\n\n" if rng.random() < 0.5 else ""
            add(f"m{i:04d}f", OWNER, OWNER_NAME, "friend@pals.example", f"Fwd: {sub_role}",
                note + "---------- Forwarded message ---------\nFrom: jobs@" +
                f"{f['company'].split()[0].lower()}.example\n\nWe're hiring a {f['role']}.",
                at + timedelta(hours=5), ["SENT"])  # fmt: skip
        elif r < 0.07:  # an unsent draft
            add(f"m{i:04d}d", OWNER, OWNER_NAME, them, "Re: " + sub_role,
                "hey — drafting this, not sent yet", at + timedelta(hours=6), ["DRAFT"])
    return msgs, generic

