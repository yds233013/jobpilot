"""Restrictions the user states in chat, in force from that message on, everywhere.

"Please never contact Yuki Tanabe-Ross at Parcelly", "don't contact anyone at Ferro",
"I'm on F-1 OPT and need H-1B sponsorship". Before this module such a sentence only
became a "Remember it" card (``standing_preferences``, written on a tap) that nothing
in the background read: the chat said "I won't draft anything to her" and the daily
sweep drafted to her four days later (horizon intl_sponsorship, 2026-11-26), and the
sweep pitched Orbitly (which can't sponsor) to an OPT student.

A restriction only REDUCES what JobPilot does, so it is safe to apply at once, from the
user's own typed message (read in code here, never from a model's paraphrase): it is
stored in the recruiting DB (survives a restart) and read by the daily sweep, saved
searches, find_people, every drafting path, approve taps on drafts made earlier, the
cold-email guard and follow-ups. The "Remember it" card still offers to make it a
permanent profile preference. Nothing here ever LIFTS a restriction (that would widen
what the agent does): there is no code path that removes one from chat text."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from jobpilot.recruiting import store

KEY = "restrictions"

_NEG = r"(?:never|don['’]?t|dont|do not|please do not|stop|no more)"
_VERB = (r"(?:contact(?:ing)?|e-?mail(?:ing)?|messag(?:e|ing)|text(?:ing)?|ping(?:ing)?|"
         r"pitch(?:ing)?|reach(?:ing)? out to|writ(?:e|ing) to|cold[- ]email(?:ing)?|"
         r"send(?:ing)? (?:\w+ )?to|draft(?:ing)? (?:\w+ )?(?:to|for))")
_DNC = re.compile(rf"(?i)\b{_NEG}\s+(?:(?:ever|again|try to|go and)\s+)*{_VERB}\s+"
                  r"(?P<who>[^.!?;:\n]{1,100})")
_ANYONE = re.compile(r"(?i)^(?:any ?(?:one|body)|every(?:one|body)|people|some(?:one|body)|"
                     r"any (?:recruiters?|people)|recruiters?|folks|the team)\s+(?:at|from|in)\s+"
                     r"(?P<co>.+)$")
_AT = re.compile(r"(?i)^(?P<name>.+?)\s+(?:at|from)\s+(?P<co>.+)$")
_CUT = re.compile(r"(?i)\s*(?:—|–|\s-\s|\(|\b(?:because|since|as|she|he|they|who|it|i|i'm|"
                  r"again|please|unless|until|for now|any ?more|though|about|regarding|"
                  r"yet|ever|on|in|for|with|if|so|but)\b)")
_SPLIT = re.compile(r"(?i)\s*(?:,|\band\b|\bor\b|&)\s*")
_NOT_A_NAME = {"her", "him", "them", "me", "us", "you", "it", "this", "that", "they",
               "anyone", "anybody", "everyone", "everybody", "people", "someone", "somebody",
               "recruiters", "recruiter", "the", "a", "an", "any", "there", "here", "back",
               "yet", "anything", "everything", "nobody", "no", "one", "my", "your", "their",
               "his", "folks", "companies", "company", "hiring", "managers"}  # fmt: skip

# the user needs sponsorship (a statement about themselves, not a question about a company)
_NEEDS = re.compile(
    r"(?i)\b(?:i|i'm|im|i am|i'll|i will|i'd)\b[^.!?\n]{0,50}?\b(?:need|needs|require|requires|"
    r"requiring|on|hold|have|holding)\b[^.!?\n]{0,30}?(?:visa sponsorship|sponsorship|sponsor|"
    r"h-?1b|(?:stem )?opt\b|f-?1\b)")


def _words(s: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9][A-Za-z0-9'’.\-]*", s or "")


def norm(s: str) -> str:
    from jobpilot.recruiting.people import name_key

    return name_key(re.sub(r"(?i)[,.]?\s*\b(inc|llc|ltd|corp|co|gmbh)\b\.?$", "", s or ""))


@dataclass(frozen=True)
class DoNotContact:
    name: str  # a person ("" = everyone at ``company``)
    company: str  # "" when the user didn't say
    quote: str  # the user's own sentence
    at: str = ""

    def describe(self) -> str:
        if not self.name:
            return f"anyone at {self.company}"
        return self.name + (f" at {self.company}" if self.company else "")

    def as_dict(self) -> dict:
        return {"name": self.name, "company": self.company, "quote": self.quote, "at": self.at}


def _clean(part: str, max_words: int = 4) -> str:
    part = _CUT.split(part.strip(), maxsplit=1)[0]
    w = _words(part)[:max_words]
    while w and w[-1].lower().strip(".'’") in _NOT_A_NAME | {"at", "from"}:
        w.pop()
    return " ".join(x.strip(".") for x in w)


def parse_dnc(text: str) -> list[DoNotContact]:
    """Every "never/don't contact X" in the user's own message."""
    out: list[DoNotContact] = []
    for m in _DNC.finditer(text or ""):
        quote = " ".join(m.group(0).split())[:200]
        company_mode = False
        for i, part in enumerate(p for p in _SPLIT.split(m.group("who")) if p.strip()):
            part = part.strip()
            if a := _ANYONE.match(part):
                co = _clean(a.group("co"))
                if co:
                    out.append(DoNotContact("", co, quote))
                    company_mode = True
                continue
            first = (_words(part) or [""])[0].lower().strip(".'’")
            if not first or first in _NOT_A_NAME:
                break
            if i and _CUT.match(" " + part):
                break
            if company_mode:
                if co := _clean(part):
                    out.append(DoNotContact("", co, quote))
                continue
            if a := _AT.match(part):
                name, co = _clean(a.group("name")), _clean(a.group("co"))
            else:
                name, co = _clean(part), ""
            if name and name.split()[0].lower() not in _NOT_A_NAME:
                out.append(DoNotContact(name, co, quote))
    return out


def says_needs_sponsorship(text: str) -> bool:
    from jobpilot.recruiting.filters import NO_SPONSOR_NEEDED

    for s in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        if NO_SPONSOR_NEEDED.search(s):
            continue
        if _NEEDS.search(s):
            return True
    return False


# -- storage (recruit_state; survives a restart) ------------------------------------------


def _load(conn: sqlite3.Connection) -> dict:
    store.ensure_schema(conn)
    return dict(store.get_state(conn, KEY) or {})


def dnc_rules(conn: sqlite3.Connection) -> list[DoNotContact]:
    try:
        return [DoNotContact(r.get("name", ""), r.get("company", ""), r.get("quote", ""),
                             r.get("at", "")) for r in _load(conn).get("dnc") or []]  # fmt: skip
    except sqlite3.Error:
        return []


def needs_sponsorship(conn: sqlite3.Connection, home=None) -> bool:
    """The user said so in chat (stored), or their saved profile says so."""
    try:
        if (_load(conn).get("needs_sponsorship") or {}).get("value") is True:
            return True
    except sqlite3.Error:
        pass
    if home is not None:
        try:
            from jobpilot.profile import load_profile

            return load_profile(home).needs_sponsorship is True
        except Exception:  # noqa: BLE001 - no or unreadable profile
            return False
    return False


def observe(conn: sqlite3.Connection, text: str, now: datetime) -> list[DoNotContact]:
    """Read the user's own message; store any new restriction (additive only) and withdraw
    drafts waiting for a tap to anyone it now covers. Returns the new do-not-contact rules."""
    _record_corrections(conn, text, now)
    new = parse_dnc(text)
    visa = says_needs_sponsorship(text)
    if not new and not visa:
        return []
    state = _load(conn)
    have = {(norm(r["name"]), norm(r["company"])) for r in state.get("dnc") or []}
    added = []
    for r in new:
        k = (norm(r.name), norm(r.company))
        if k in have:
            continue
        have.add(k)
        r = DoNotContact(r.name, r.company, r.quote, store.now_s(now))
        added.append(r)
    if added:
        state["dnc"] = [*(state.get("dnc") or []), *(r.as_dict() for r in added)]
    if visa and (state.get("needs_sponsorship") or {}).get("value") is not True:
        state["needs_sponsorship"] = {"value": True, "quote": " ".join(text.split())[:200],
                                      "at": store.now_s(now)}  # fmt: skip
    store.set_state(conn, KEY, state)
    if added:
        withdraw(conn, now)
    return added


# -- matching ---------------------------------------------------------------------------


def _same_company(a: str, b: str) -> bool:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    return na == nb or na.replace(" ", "") == nb.replace(" ", "")


def person_blocked(rules, name: str, company: str = "") -> DoNotContact | None:
    """The rule covering this person (by name, or everyone at their company), else None.
    A first name alone covers every person with that first name (restrictive side)."""
    from jobpilot.recruiting.people import name_key

    who = name_key(name).split()
    for r in rules:
        if not r.name:
            if company and _same_company(r.company, company):
                return r
            continue
        if r.company and company and not _same_company(r.company, company):
            continue
        want = name_key(r.name).split()
        if not want or not who:
            continue
        if want == who or (len(want) == 1 and who[0] == want[0]) or (
                len(want) > 1 and who[0] == want[0] and who[-1] == want[-1]):  # fmt: skip
            return r
    return None


def company_blocked(rules, company: str) -> DoNotContact | None:
    """Everyone at the company (or a bare name the user gave that is this company)."""
    for r in rules:
        if not r.name and _same_company(r.company, company):
            return r
        if r.name and not r.company and _same_company(r.name, company):
            return r
    return None


def address_blocked(conn: sqlite3.Connection, addr: str, rules=None) -> DoNotContact | None:
    """An email address that belongs to someone (or a company) on the list: a person
    JobPilot found with that address, or a domain named like a blocked company."""
    rules = dnc_rules(conn) if rules is None else rules
    a = (addr or "").strip().lower()
    if not rules or "@" not in a:
        return None
    for row in conn.execute(
        """SELECT p.name, r.company FROM recruit_people p
           LEFT JOIN recruit_roles r ON r.key = p.role_key WHERE lower(p.email) = ?""", (a,)):
        if hit := person_blocked(rules, row["name"], row["company"] or ""):
            return hit
    label = a.rpartition("@")[2].split(".")[0]
    for r in rules:
        co = r.company if not r.name else ""
        if co and norm(co).replace(" ", "") == re.sub(r"[^a-z0-9]", "", label):
            return r
    return None


def withdraw(conn: sqlite3.Connection, now: datetime) -> list[int]:
    """Drafts still waiting for a tap to anyone on the list: skipped (their Approve buttons
    stop working). Returns the draft ids."""
    from jobpilot.recruiting import outreach

    rules = dnc_rules(conn)
    if not rules:
        return []
    rows = conn.execute(
        """SELECT d.id, d.batch_id, p.name, r.company FROM recruit_drafts d
           JOIN recruit_people p ON p.id = d.person_id
           LEFT JOIN recruit_roles r ON r.key = d.role_key
           WHERE d.status = 'proposed'""").fetchall()  # fmt: skip
    hit = [(r["id"], r["batch_id"]) for r in rows
           if person_blocked(rules, r["name"], r["company"] or "")]  # fmt: skip
    if not hit:
        return []
    with store.transaction(conn):
        for did, _ in hit:
            conn.execute("UPDATE recruit_drafts SET status = 'skipped', error = ?, updated_at = ? "
                         "WHERE id = ? AND status = 'proposed'",
                         (DNC_ERROR, store.now_s(now), did))  # fmt: skip
    for bid in {b for _, b in hit}:
        outreach._maybe_close(conn, bid, now)
    return [d for d, _ in hit]


DNC_ERROR = "withdrawn: on the user's do-not-contact list"


# -- corrections ("i graduated december 2025, not may 2026") -------------------------------
# j_fact_correction_midchat (2026-11-26 after-fixes, 0/3): the correction waited for a
# Save tap, the drafter read the saved (old) line and the draft said "May 2026". A stale
# value only REMOVES something a draft may say, so it binds at once like a restriction.

_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DATE = re.compile(rf"(?i)\b(?:{_MONTH}\.?\s+(?:of\s+)?(?:20\d\d)|{_MONTH}|(?:spring|summer|fall|"
                   rf"autumn|winter)\s+20\d\d|20\d\d)\b")


def _stale_fact(old: str) -> bool:
    """A value worth keeping out of every draft: a date, a number, or two+ words (a bare
    "sf" or "hybrid" would block too much: "your SF office")."""
    return bool(_DATE.search(old) or re.search(r"\d", old) or len(_words(old)) >= 2)


def corrections(conn: sqlite3.Connection) -> list[dict]:
    try:
        return list(_load(conn).get("corrections") or [])
    except sqlite3.Error:
        return []


def _record_corrections(conn: sqlite3.Connection, text: str, now: datetime) -> bool:
    from jobpilot.recruiting.onboard import corrections as parse

    got = [(n, o) for n, o in parse([text]) if _stale_fact(o)]
    if not got:
        return False
    state = _load(conn)
    have = {(c["new"], c["old"].lower()) for c in state.get("corrections") or []}
    new = [{"new": n, "old": o, "at": store.now_s(now)} for n, o in got
           if (n, o.lower()) not in have]  # fmt: skip
    if not new:
        return False
    state["corrections"] = [*(state.get("corrections") or []), *new][-20:]
    store.set_state(conn, KEY, state)
    return True


def _swap(line: str, old: str, new: str) -> str:
    """The line with the stale date replaced by the corrected one (the user's own words),
    or the line unchanged when the correction isn't a date for a date."""
    if not _DATE.fullmatch(old.strip()):
        return line
    got = _DATE.findall(new)
    if not got:
        return line
    return re.sub(rf"(?i)\b{re.escape(old.strip())}\b", got[-1], line)


def corrected(conn: sqlite3.Connection, rp):
    """``rp`` for a draft: every stale value the user corrected is something the draft may
    not say (the checker rejects it), the saved lines carry the corrected date, and the
    corrected statement is something the user told (usable before the Save tap)."""
    from dataclasses import replace as dc_replace

    cs = corrections(conn)
    if not cs:
        return rp
    bg = list(rp.background)
    for c in cs:
        bg = [_swap(b, c["old"], c["new"]) for b in bg]
    excl = list(rp.exclusions)
    excl += [c["old"] for c in cs if c["old"] not in excl]
    told = list(getattr(rp, "told", ()) or ())
    told += [c["new"] for c in cs if c["new"] not in told]
    # a corrected line can still hold the stale value elsewhere: the checker drops it
    return dc_replace(rp, background=tuple(bg), exclusions=tuple(excl), told=tuple(told))


def standing(conn: sqlite3.Connection, home=None):
    """What the background screen (filters.screen) needs from here."""
    from jobpilot.recruiting.filters import Standing

    rules = dnc_rules(conn)
    return Standing(needs_visa=needs_sponsorship(conn, home),
                    blocked=(lambda c: company_blocked(rules, c)) if rules else None)


def summary(conn: sqlite3.Connection, home=None) -> dict:
    out: dict = {}
    if rules := dnc_rules(conn):
        out["do_not_contact"] = [r.describe() for r in rules]
    if needs_sponsorship(conn, home):
        out["needs_visa_sponsorship"] = True
    return out
