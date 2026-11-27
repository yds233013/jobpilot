"""Outreach angles: before drafting, 2-3 ways in, each resting on two real lines.

An angle pairs one line the user saved about themselves (``[recruiting] background`` or
the structured profile, both saved only by their tap) with one line from the posting or
the person it is for (a search result's own words). Code builds them; no model writes
them, so every quote is verbatim by construction:

- **your work vs their need**: the saved line and the posting line that share the most
  keywords ("your GTMOS project vs their outbound tooling").
- **LinkedIn connection**: a person for the role who is the user's own 1st-degree LinkedIn
  connection (their imported export, connections.py), with the date it gives; it comes
  first, being the warmest way in.
- **school connection**: a person found for the role whose search result names one of
  the user's schools (an alum), plus that school.
- **their own words**: the posting's line about a launch / something new, else what the
  company says it does, plus what the user wants in a company when it overlaps.

The user picks one by its id ("A2") in their own message; drafting then goes through
the unchanged :func:`outreach.write` checks."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from jobpilot.recruiting import brief, fit
from jobpilot.recruiting.ats import Role
from jobpilot.recruiting.config import RecruitingProfile
from jobpilot.recruiting.structured import StructuredProfile

MAX_ANGLES = 3
_LAUNCH = re.compile(r"(?i)\b(launch\w*|just (shipped|released|announced)|recently|new(ly)? "
                     r"(released|launched)|announc\w+|introduc\w+|series [a-e]\b|raised)\b")


@dataclass(frozen=True)
class Angle:
    id: str  # A1..A3
    kind: str  # work | connection | school | company
    label: str  # one line for the user
    user_line: str  # the user's saved words ("" when none)
    user_where: str  # background | experience: ... | project: ... | school
    their_line: str  # the posting's / the person's words
    their_where: str  # posting | person: Name

    def as_dict(self) -> dict:
        return asdict(self)


def _short(s: str, n: int = 70) -> str:
    return brief._clip(s, n)


def _user_lines(rp: RecruitingProfile, sp: StructuredProfile) -> list[tuple[str, str]]:
    out = [("background", b) for b in rp.background]
    seen = {b for _, b in out}
    for p in sp.projects:  # projects first: the most specific things they built
        for ln in [p.name, *p.lines]:
            if ln not in seen:
                out.append((f"project: {p.name}", ln))
                seen.add(ln)
    for e in sp.experiences:
        for ln in e.lines:
            if ln not in seen:
                out.append((f"experience: {e.title or e.heading}", ln))
                seen.add(ln)
    return out


# the posting's small print is never an angle ("Beware of recruiting scams..." matched
# "recruiting agent" in a live run, 2026-11-04)
BOILERPLATE = re.compile(
    r"(?i)scam|equal (employment )?opportunit|e-?verify|accommodation|disabilit|veteran"
    r"|benefits|salary|compensation|pay (range|transparency)|401\(?k|\bpto\b|visa sponsor"
    r"|background check|privacy (policy|notice)|applicant|recruit(er|ing) (agenc|firm)"
    r"|official .{0,30}email|never ask for|without regard to|protected (class|veteran)")
MIN_SHARED = 1  # word stems a "your work vs their need" pair must share (small print is out)
# words too common in postings and resumes to make an angle on their own
_WEAK = {"experience", "team", "work", "build", "built", "ship", "product", "engineer",
         "software", "strong", "skill", "use", "year", "role", "company", "new", "data"}


def _stems(text: str) -> set[str]:
    """Keywords with a light stem ("agents" = "agent", "building" = "build")."""
    out = set()
    for w in brief._keywords(text):
        for suf in ("ing", "ed", "es", "s"):
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[: -len(suf)]
                break
        if w not in _WEAK:
            out.add(w)
    return out


def _posting_lines(role: Role) -> tuple[list[str], list[str]]:
    secs, _ = brief.posting_sections(role.description)
    work = [*secs.get("role", []), *secs.get("must", []), *secs.get("nice", [])]
    about = [*secs.get("about", []), *secs.get("intro", [])]
    if not work:
        work = [x for lines in secs.values() for x in lines]
    keep = lambda xs: [x for x in xs if not BOILERPLATE.search(x)]  # noqa: E731
    return keep(work), keep(about)


def _work_angles(role, rp, sp) -> list[tuple[int, str, str, str]]:
    work, _ = _posting_lines(role)
    pairs = []
    for where, mine in _user_lines(rp, sp):
        mk = _stems(mine)
        for theirs in work:
            shared = mk & _stems(theirs)
            if len(shared) >= MIN_SHARED or shared & fit._TOOLS:
                pairs.append((len(shared), where, mine, theirs))
    pairs.sort(key=lambda t: (-t[0], len(t[3])))  # most shared, then the most specific line
    out, used_mine, used_theirs = [], set(), set()
    for n, where, mine, theirs in pairs:
        if mine in used_mine or theirs in used_theirs:
            continue
        out.append((n, where, mine, theirs))
        used_mine.add(mine)
        used_theirs.add(theirs)
        if len(out) >= 2:
            break
    return out


def propose(role: Role, rp: RecruitingProfile, sp: StructuredProfile,
            people_rows: list[dict] = ()) -> list[Angle]:  # fmt: skip
    """Up to 3 grounded angles (fewer when the sources don't support more)."""
    from jobpilot.recruiting.people import school_in

    raw: list[tuple[str, str, str, str, str, str]] = []
    work = _work_angles(role, rp, sp)
    if work:
        _, where, mine, theirs = work[0]
        raw.append(("work", f"your “{_short(mine, 60)}” vs their “"
                    f"{_short(theirs, 60)}”", mine, where, theirs, "posting"))  # fmt: skip
    for row in people_rows:  # the user's own LinkedIn connection: warmest, so first
        if row.get("kind") == "connection" and row.get("source") == "linkedin_export":
            ev = str(row.get("evidence") or "")
            when = re.search(r"connected ([A-Z][a-z]{2} \d{1,2}, \d{4})", ev)
            title = f" ({_short(row['title'], 50)})" if row.get("title") else ""
            label = (f"you're 1st-degree LinkedIn connections with {row['name']}{title}"
                     + (f", connected {when.group(1)}" if when else ""))  # fmt: skip
            raw.insert(0, ("connection", label, "", "", brief._clip(ev, 200),
                           f"person: {row['name']}"))  # fmt: skip
            break
    for row in people_rows:
        if row.get("kind") != "alumni":
            continue
        evidence = str(row.get("evidence") or "")
        sch = school_in(evidence, rp.schools)
        if sch is None:
            continue
        school = next((s for s in rp.schools if school_in(evidence, (s,))), sch[0])
        raw.append(("school", f"{sch[0]} connection: {row['name']} is an alum"
                    + (f" ({sch[1]})" if sch[1] else ""), school, "school",
                    brief._clip(evidence, 200), f"person: {row['name']}"))  # fmt: skip
        break
    work_lines, about = _posting_lines(role)
    launch = next((s for s in [*about, *work_lines] if _LAUNCH.search(s)), None)
    said = launch or next((s for s in about if len(s.split()) >= 5), None)
    if said:
        want = next((w for w in rp.company_wants
                     if brief._keywords(w) & brief._keywords(said)), "")  # fmt: skip
        what = "their recent news" if launch else "what they say they do"
        raw.append(("company", f"{what}: “{_short(said, 80)}”", want,
                    "what you want in a company" if want else "", said, "posting"))  # fmt: skip
    if len(raw) < MAX_ANGLES and len(work) > 1:
        _, where, mine, theirs = work[1]
        raw.append(("work", f"your “{_short(mine, 60)}” vs their “"
                    f"{_short(theirs, 60)}”", mine, where, theirs, "posting"))  # fmt: skip
    return [Angle(f"A{i}", k, label, u, uw, t, tw)
            for i, (k, label, u, uw, t, tw) in enumerate(raw[:MAX_ANGLES], 1)]  # fmt: skip


def render(ref: str, role: Role, angles: list[Angle]) -> str:
    if not angles:
        return (f"I couldn't find a grounded angle for {ref} yet: nothing you've saved lines "
                "up with the posting. Send me your resume PDF here (or tell me what you've "
                "built) and ask again, or I can draft the plain version.")  # fmt: skip
    lines = [f"Angles for {ref} {role.title}, {role.company}. Pick one:"]
    for a in angles:
        lines.append(f"*{a.id}* {a.label}")
        if a.user_line and a.kind != "school":
            lines.append(f"   yours ({a.user_where}): “{_short(a.user_line, 140)}”")
        lines.append(f"   theirs ({a.their_where}): “{_short(a.their_line, 140)}”")
    lines.append("Reply with the one you want (e.g. “go with A2”) and I'll draft it. "
                 "Every quote is word for word from your saved profile or the posting.")
    return "\n".join(lines)


_PICK_ORD = {"first": 1, "second": 2, "third": 3, "1st": 1, "2nd": 2, "3rd": 3}


_PICK_NEG = re.compile(
    r"(?i)\b(not|no|don'?t|do not|never|hate|dislike|skip|instead of|rather than|except"
    r"|other than|anything but|nor|without)\b[^.,;!?]{0,25}$")
_PICK_PAT = re.compile(
    r"\ba([1-3])\b|\b(?:angle|option|number|#)\s*([1-3])\b"
    r"|\b(first|second|third|1st|2nd|3rd)\b")


_CONTRAST = re.compile(r"\b(?:but|however|though|instead|actually|rather)\b")


def _ids_in(clause: str) -> set[str]:
    ids = set()
    for m in _PICK_PAT.finditer(clause):
        if _PICK_NEG.search(clause[: m.start()]):
            continue
        ids.add(m.group(1) or m.group(2) or str(_PICK_ORD[m.group(3)]))
    return ids


def picked(text: str, angles: list[Angle]) -> Angle | None:
    """The angle the user's own message picks: "A2", "angle 2", "option 2", "the second
    one", or a bare "2". Sentences that are questions ("what does option 3 mean?") pick
    nothing, but don't cancel a pick elsewhere ("A2 please. can we send it tomorrow?").
    A negated mention ("I don't like A1", "not the first one") doesn't count, and after a
    contrast the later clause wins ("A1 is not bad but A2 is better"). None when the
    message picks none or more than one."""
    t = (text or "").lower().replace("\u2019", "'")
    ids: set[str] = set()
    for sent in re.split(r"(?<=[.!?])\s+|\n+", t):
        if sent.rstrip().endswith("?"):
            continue
        clauses = [c for c in _CONTRAST.split(sent) if c.strip()]
        found = [x for c in clauses if (x := _ids_in(c))]
        if found:
            ids |= found[-1]  # the last clause that picks anything
    if not ids and re.fullmatch(r"\s*([1-3])\s*[.!]?\s*", t):
        ids = {t.strip(" .!")}
    if len(ids) != 1:
        return None
    n = int(ids.pop())
    return angles[n - 1] if 1 <= n <= len(angles) else None


# The user asked for the draft itself ("draft a short referral ask to jamie", "draft to the
# founder", "you pick", "go ahead"): the agent picks the best grounded angle and drafts,
# saying which it used. Before (practice reliability runs, 2026-11-26) it showed A1-A3,
# asked "which one?", then "want me to go with A2?" and never drafted (9 of 30 trials).
_ASK_DRAFT = re.compile(
    r"(?i)\b(?:draft|write|compose|redo|send)\b(?!\w)|\b(?:you|u)\s+(?:pick|choose|decide)\b|"
    r"\byour (?:call|pick|choice)\b|\bup to you\b|\bwhich ?ever\b|\bgo ahead\b|\bdo it\b|"
    r"\bjust (?:pick|choose)\b|\bbest one\b|\bdealer'?s choice\b")
_HOLD = re.compile(
    r"(?i)\b(?:don'?t|do not|dont|no need to|never|stop)\s+(?:\w+\s+){0,2}?"
    r"(?:draft|write|send|compose)\w*|\bnot (?:now|yet)\b|\bhold off\b|\bwait\b")


def asked_to_draft(texts: list[str]) -> bool:
    """The user's recent messages (newest last) ask for the draft without picking: the
    newest message that says anything about drafting decides ("wait, don't draft yet"
    wins over an older "draft it"); questions about it ("can you draft it?") count."""
    for t in reversed([t or "" for t in texts][-3:]):
        low = t.lower().replace("’", "'")
        if _HOLD.search(low):
            return False
        if _ASK_DRAFT.search(low):
            return True
    return False


@dataclass
class AngleVoice:
    """The user's voice source plus one style note: the angle they picked. Polishing is
    the inner source's; the draft checks still run on the final text."""

    inner: object
    note: str
    name: str = "angle"

    def brief(self):
        from jobpilot.recruiting.voice import VoiceBrief

        b = self.inner.brief()
        return VoiceBrief((*b.notes, self.note), b.samples, b.source)

    def polish(self, text: str, *, kind: str) -> str:
        return self.inner.polish(text, kind=kind)


def writer_note(a: Angle) -> str:
    """Guidance for the writer (style only: the draft's facts are still checked against
    the posting, the person and the user's saved lines)."""
    note = f"Lead with this angle the user picked: {a.label}."
    if a.user_line and a.kind != "school":
        note += f" Their line to build on: “{a.user_line}”."
    if a.kind == "school":
        note += " Mention the shared school plainly, once."
    if a.kind == "connection":
        name = a.their_where.removeprefix("person: ")
        note += (f" Only in {name}'s messages: mention plainly, once, that you're connected on "
                 "LinkedIn. Never say you've met, talked, worked together or are catching up; "
                 "the export shows only the connection and its date.")
    return note
