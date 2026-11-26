"""The structured profile: experiences with dates, skills with evidence, projects,
education and links, imported from the user's own resume (PDF / .txt / .md) or from text
they paste from their LinkedIn "About" / "Experience" sections.

Rules (the same spirit as :mod:`onboard`):

- **Verbatim, by construction.** The parser here is code, not a model: every saved
  string (a title, an organisation, a date range, a bullet, a skill, a school, a link)
  is a piece of one line of the source text, cut at separators. Nothing is reworded or
  inferred. Dates are additionally *read* (``start`` / ``end`` as ``YYYY-MM``) by code
  from the verbatim date text, for "how many years" questions.
- **Only the user's sources.** A resume goes through :func:`onboard.resume_request_path`
  and :func:`onboard.resume_path` (the user's current message asks for it and names a
  full path under their home, not hidden, not JobPilot's own folder). Pasted text must
  be in the user's CURRENT message, word for word. Lines that read like instructions to
  an AI (:func:`brief.instructiony`) are dropped and counted.
- **The user is the verifier.** :func:`propose` writes nothing; the chat shows exactly
  what a tap will save (:func:`proposal_text`) with Save / Not right buttons (owner-only,
  single-use, expiring ``cfm:`` tokens), and only the tap calls :func:`apply`.
- **Backups.** :func:`apply` runs under :func:`profile.profile_lock`, refuses a tap whose
  proposal was based on an older file, copies the old file to ``profile_backups/``
  (mode 600, the newest 20 kept) and writes ``recruiting_profile.json`` atomically
  (mode 600). ``profile.toml`` is never touched here.

What reads it: the fit assessment (:mod:`fit`: evidence lines), outreach angles
(:mod:`angles`) and the auto-fill (school, current company, links). Outreach drafting
still grounds on ``[recruiting] background`` plus, for one draft, the one saved line the
user picked as the angle (see ``assistant._tool_draft_with_angle``)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from jobpilot.config import ensure_private_dir, write_private_file
from jobpilot.recruiting import onboard

FILE = "recruiting_profile.json"
VERSION = 1
MAX_LINES = 250
MAX_ITEMS = {"experiences": 25, "projects": 25, "skills": 80, "education": 6, "links": 10,
             "about": 12}  # fmt: skip
MIN_PASTE_CHARS = 40

_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
          r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")  # fmt: skip
_POINT = rf"(?:{_MONTH}\s+\d{{4}}|\d{{1,2}}/\d{{4}}|(?:19|20)\d{{2}})"
_END = rf"(?:{_POINT}|present|current|now|today)"
DATE_RANGE = re.compile(rf"(?i)\b{_POINT}\s*(?:-|–|—|to)\s*{_END}\b")
DATE_ONE = re.compile(rf"(?i)\b(?:expected\s+|graduat\w+\s+|class of\s+)?{_POINT}\b")
_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}

_SECTIONS = {
    "experience": r"(work |professional |industry |relevant )?experience|employment"
                  r"( history)?|work history|internships?",
    # parsed like experience, but never professional years or a current employer (a club
    # presidency summed into "8.9 years" in review, 2026-11-04)
    "activities": r"leadership( experience)?|research( experience)?|extracurriculars?"
                  r"|campus involvement|organizations|volunteer experience",
    "projects": r"(personal |selected |technical |side |academic )?projects",
    "skills": r"(technical |core )?skills( (&|and) (interests|tools|technologies))?"
              r"|technologies|tools|languages( (&|and) tools)?|top skills",
    "education": r"education|academics",
    "about": r"about( me)?|summary|profile|objective",
    "other": r"awards?|honou?rs|publications|certifications?|activities|volunteering"
             r"|interests|courses|coursework|relevant coursework|languages spoken",
}  # fmt: skip
_SEP = re.compile(r"\s+(?:\||–|—|-|@|at)\s+|\s*·\s*|,\s+")
_EDU_SEP = re.compile(r"\s+(?:\||–|—|-)\s+|\s*·\s*")  # "University of California, Berkeley"
_URL = re.compile(r"(?i)\b(?:https?://)?(?:www\.)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s,;)]*)?")
# profile URLs only (github.com/<user>, never a repo path; linkedin.com/in/<slug>): a
# "github.com/pytorch/pytorch" in a project line became the GitHub field in review
PROFILE_URL = re.compile(
    r"(?i)^(?:https?://)?(?:www\.)?(?:github\.com/[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"
    r"|(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_%-]{2,100}"
    r"|gitlab\.com/[A-Za-z0-9_.-]{1,60}|huggingface\.co/[A-Za-z0-9_.-]{1,60})/?$")
_NOT_USERS = {"about", "features", "orgs", "topics", "settings", "marketplace", "explore"}
POSTING_LIKE = re.compile(
    r"(?i)\b(we are looking for|we're looking for|you will|you'll|responsibilities"
    r"|requirements|qualifications|the ideal candidate|what you('|\u2019)ll do|apply now"
    r"|nice to have|equal opportunity|job description|about the role|seeking)\b")
# a posting's bullets are imperative ("Build", "Own", "Partner with"); a resume's are past
_IMPERATIVE = re.compile(
    r"^(build|own|partner|drive|lead|design|develop|ship|collaborate|work|manage|define"
    r"|write|help|support|create|deliver|mentor|architect|scale|champion|join|shape"
    r"|implement|maintain|establish|translate|contribute)\b", re.I)
# a place, never an organisation: "Remote", "Hybrid", "San Francisco, CA" (review)
_PLACE = re.compile(r"(?i)^(remote|hybrid|on-?site|in-?office|onsite|worldwide|anywhere)"
                    r"(\s*\(.*\))?$")
_STATE = re.compile(r"^(?:[A-Z]{2}|USA|US|UK)$")
# a single date only starts a role on a heading shaped "Title | Org" / "Title at Org"
_HEADING_SHAPE = re.compile(r"\s(?:\||·|–|—|-|@|at)\s")
_DEGREE = re.compile(r"(?i)\b(b\.?s\.?|b\.?a\.?|m\.?s\.?|m\.?a\.?|m\.?eng|b\.?eng|ph\.?d"
                     r"|mba|bachelor\w*|master\w*|doctor\w*|associate\w*|minor|major)\b")
_EMPLOYMENT = re.compile(r"(?i)^(full[- ]time|part[- ]time|internship|contract|freelance"
                         r"|self[- ]employed|seasonal|apprenticeship)$")
_DURATION = re.compile(r"(?i)^\d+\s*(yrs?|years?|mos?|months?)(\s+\d+\s*(mos?|months?))?$")


class ImportError_(onboard.OnboardError):  # noqa: N801 - not the builtin
    """An import the chat must not make (the message says why, for the model)."""


# -- reading dates --------------------------------------------------------------------------


def _point(text: str, *, end: bool = False) -> str | None:
    t = text.strip().lower().rstrip(".")
    if t in ("present", "current", "now", "today"):
        return "present"
    if m := re.match(rf"({_MONTH})\s+(\d{{4}})$", t):
        return f"{m.group(2)}-{_MONTHS[m.group(1)[:3]]:02d}"
    if m := re.match(r"(\d{1,2})/(\d{4})$", t):
        return f"{m.group(2)}-{int(m.group(1)):02d}" if 1 <= int(m.group(1)) <= 12 else None
    if re.match(r"(19|20)\d{2}$", t):
        return f"{t}-{12 if end else 1:02d}"
    return None


def read_dates(text: str) -> tuple[str | None, str | None]:
    """("YYYY-MM" | None, "YYYY-MM" | "present" | None) from a verbatim date text."""
    parts = re.split(r"\s*(?:-|–|—|\bto\b)\s*", text.strip(), maxsplit=1)
    if len(parts) == 2:
        return _point(parts[0]), _point(parts[1], end=True)
    p = re.sub(r"(?i)^(expected|graduat\w+|class of)\s+", "", parts[0])
    one = _point(p, end=True)
    return one, one


def approximate(text: str) -> bool:
    """Year-only dates ("2024 - 2025", "2023"): the months aren't known."""
    return bool(text) and not re.search(rf"(?i){_MONTH}\s+\d{{4}}|\d{{1,2}}/\d{{4}}", text)


def span(start: str | None, end: str | None, now: datetime, *, approx: bool = False
         ) -> tuple[int, int] | None:  # fmt: skip
    """(first month, last month) as month indexes, never past ``now`` and never starting
    in the future; year-only ranges conservatively: the same year = 3 months, Y1-Y2 =
    (Y2-Y1)*12 - 6 months. None: no usable span."""
    today = now.year * 12 + now.month
    try:
        y1, m1 = map(int, (start or "").split("-"))
    except ValueError:
        return None
    if end == "present":
        y2, m2 = now.year, now.month
    else:
        try:
            y2, m2 = map(int, (end or "").split("-"))
        except ValueError:
            return None
    a, b = y1 * 12 + m1, y2 * 12 + m2
    if approx:
        months = 3 if y1 == y2 else max(3, (y2 - y1) * 12 - 6)
        a = y1 * 12 + 7  # mid-year start, conservative
        b = a + months - 1
    b = min(b, today)
    if a > today or b < a:
        return None
    return a, b


def months_between(start: str | None, end: str | None, now: datetime) -> int:
    if not start or not end:
        return 0
    if end == "present":
        end = f"{now.year}-{now.month:02d}"
    try:
        y1, m1 = map(int, start.split("-"))
        y2, m2 = map(int, end.split("-"))
    except ValueError:
        return 0
    return max(0, (y2 - y1) * 12 + (m2 - m1) + 1)


# -- the data -------------------------------------------------------------------------------


@dataclass
class Experience:
    heading: str  # the source line(s) the entry starts with, verbatim
    title: str = ""
    org: str = ""
    dates: str = ""  # verbatim ("Jun 2024 – Aug 2024")
    start: str | None = None  # read by code: YYYY-MM
    end: str | None = None  # YYYY-MM | present
    lines: list[str] = field(default_factory=list)
    section: str = "work"  # work | activity (leadership, research, clubs)
    approx: bool = False  # year-only dates ("2024 - 2025"): counted conservatively

    @property
    def professional(self) -> bool:
        return self.section == "work"


@dataclass
class Project:
    name: str
    dates: str = ""
    lines: list[str] = field(default_factory=list)


@dataclass
class Skill:
    skill: str
    evidence: str  # a verbatim line showing it (a bullet that uses it, or the skills line)
    where: str  # "used at Acme" / "project: X" / "listed in skills"


@dataclass
class Education:
    line: str  # the verbatim line
    school: str = ""
    degree: str = ""
    dates: str = ""
    start: str | None = None
    end: str | None = None


@dataclass
class StructuredProfile:
    experiences: list[Experience] = field(default_factory=list)
    projects: list[Project] = field(default_factory=list)
    skills: list[Skill] = field(default_factory=list)
    education: list[Education] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    about: list[str] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)  # {"kind", "name", "imported_at"}

    def as_dict(self) -> dict:
        from dataclasses import asdict

        return {"version": VERSION, **asdict(self)}

    @classmethod
    def from_dict(cls, d: dict) -> StructuredProfile:
        d = d or {}

        def items(k, typ):
            out = []
            for x in d.get(k) or []:
                if isinstance(x, dict):
                    out.append(typ(**{f: x[f] for f in typ.__dataclass_fields__ if f in x}))
            return out

        return cls(
            experiences=items("experiences", Experience),
            projects=items("projects", Project),
            skills=items("skills", Skill),
            education=items("education", Education),
            links=[str(x) for x in d.get("links") or [] if isinstance(x, str)],
            about=[str(x) for x in d.get("about") or [] if isinstance(x, str)],
            sources=[x for x in d.get("sources") or [] if isinstance(x, dict)],
        )

    @property
    def empty(self) -> bool:
        return not (self.experiences or self.projects or self.skills or self.education
                    or self.links or self.about)  # fmt: skip

    def evidence_lines(self) -> list[tuple[str, str]]:
        """(where, verbatim line): what the fit check may quote as the user's evidence."""
        out: list[tuple[str, str]] = []
        for e in self.experiences:
            where = " — ".join(x for x in (e.title or e.heading, e.org) if x)
            where = f"experience: {where}" + (f" ({e.dates})" if e.dates else "")
            out.append((where, e.heading))
            out += [(where, ln) for ln in e.lines]
        for p in self.projects:
            out.append((f"project: {p.name}", p.name))
            out += [(f"project: {p.name}", ln) for ln in p.lines]
        for ed in self.education:
            out.append(("education", ed.line))
        seen = {ln for _, ln in out}
        for s in self.skills:
            if s.evidence not in seen:
                out.append(("skills", s.evidence))
                seen.add(s.evidence)
        out += [("about", a) for a in self.about]
        return out

    def experience_months(self, now: datetime, topic: set[str] | None = None) -> int | None:
        """Months of dated PROFESSIONAL experience (the work-experience section only;
        overlaps counted once; capped at today; year-only dates conservative). ``topic``:
        only roles whose heading or lines mention one of these stems. None: no dated
        professional entries."""
        from jobpilot.recruiting.words import stems

        spans = []
        for e in self.experiences:
            if not e.professional:
                continue
            if topic and not (stems(" ".join([e.heading, *e.lines]), groups=True) & topic):
                continue
            got = span(e.start, e.end, now, approx=e.approx)
            if got:
                spans.append(got)
        if not spans:
            return None
        months, cur = 0, None
        for a, b in sorted(spans):
            if cur is None or a > cur[1]:
                if cur:
                    months += cur[1] - cur[0] + 1
                cur = [a, b]
            else:
                cur[1] = max(cur[1], b)
        return months + (cur[1] - cur[0] + 1)

    def current_company(self) -> str:
        """The organisation of an ongoing role in the work-experience section, else ""
        (a club or lab is never a current employer; when unsure, leave it empty)."""
        cur = [e for e in self.experiences if e.professional and e.end == "present" and e.org]
        return cur[0].org if len({e.org for e in cur}) == 1 else ""

    def school(self) -> str:
        return next((e.school for e in self.education if e.school), "")

    def link(self, host: str) -> str:
        """A profile URL on ``host`` (github.com/<user>, linkedin.com/in/<slug>), else ""."""
        for u in self.links:
            if host in u.lower() and profile_url(u):
                return "https://" + re.sub(r"(?i)^https?://", "", u).rstrip("/")
        return ""


def profile_url(u: str) -> bool:
    if not PROFILE_URL.match(u or ""):
        return False
    path = re.sub(r"(?i)^(?:https?://)?(?:www\.)?[^/]+/", "", u).strip("/").lower()
    return path not in _NOT_USERS


# -- the parser ----------------------------------------------------------------------------


def _section_of(line: str) -> str | None:
    s = line.strip().rstrip(":").strip().lower()
    if not s or len(s.split()) > 5 or len(s) > 40:
        return None
    for kind, pat in _SECTIONS.items():
        if re.fullmatch(pat, s):
            return kind
    return None


_BULLET = re.compile(r"^[\s\-•*●▪◦‣–>]+")


def source_lines(text: str) -> tuple[list[tuple[str, bool]], int]:
    """([(clean line, was a bullet)], instruction-like lines dropped)."""
    from jobpilot.recruiting.brief import instructiony

    out, dropped = [], 0
    for raw in (text or "").splitlines():
        bullet = bool(_BULLET.match(raw)) and bool(raw.strip())
        try:
            s = onboard._clean(_BULLET.sub("", raw))
        except onboard.OnboardError:
            dropped += 1
            continue
        if len(s) < 2:
            continue
        if instructiony(s):
            dropped += 1
            continue
        out.append((s, bullet))
        if len(out) >= MAX_LINES:
            break
    return out, dropped


def _split_heading(text: str) -> tuple[str, str]:
    """(title, org) as verbatim pieces of ``text``: "Title | Org", "Title at Org",
    "Org — Title" can't be told apart from "Title — Org", so the first piece is the title
    (the common resume order) and the second the organisation."""
    parts = [p.strip(" ,|·") for p in _SEP.split(text) if p and p.strip(" ,|·")]
    parts = [p for p in parts if not _EMPLOYMENT.match(p) and not _DURATION.match(p)]
    # "Remote" / "Hybrid" / "San Francisco, CA" are where, not who
    keep = []
    for i, p in enumerate(parts):
        nxt = parts[i + 1] if i + 1 < len(parts) else ""
        if _PLACE.match(p) or _STATE.match(p) or (i > 0 and _STATE.match(nxt)):
            continue
        keep.append(p)
    if not keep:
        return "", ""
    return keep[0], (keep[1] if len(keep) > 1 else "")


def is_place(text: str) -> bool:
    t = " ".join((text or "").split())
    if _PLACE.match(t):
        return True
    parts = [p.strip() for p in t.split(",")]
    return len(parts) == 2 and bool(_STATE.match(parts[1])) and len(parts[0].split()) <= 3


def _strip_dates(line: str) -> tuple[str, str]:
    """(line without its date text, the date text) - both verbatim pieces."""
    m = DATE_RANGE.search(line) or DATE_ONE.search(line)
    if not m:
        return line, ""
    rest = (line[: m.start()] + " " + line[m.end():]).strip(" ,|·–—-()")
    rest = re.sub(r"\s*[·|]\s*\d+\s*(yrs?|mos?|years?|months?)\b.*$", "", rest).strip(" ,|·")
    if _DURATION.match(rest):  # LinkedIn: "Jan 2026 - Present · 11 mos"
        rest = ""
    return " ".join(rest.split()), m.group(0)


def _verbatim(piece: str, line: str) -> str:
    """``piece`` if it occurs in ``line`` (whitespace aside), else ""."""
    return piece if piece and " ".join(piece.split()) in " ".join(line.split()) else ""


def parse(text: str, *, kind: str = "resume") -> tuple[StructuredProfile, int]:
    """(the structured profile in ``text``, instruction-like lines dropped). ``kind``:
    resume | linkedin (LinkedIn puts Title / Company · Full-time / dates on own lines)."""
    lines, dropped = source_lines(text)
    sp = StructuredProfile()
    sec = "about" if kind == "linkedin" else None
    header = True  # contact lines before the first section: the only source of profile links
    pending: list[str] = []  # short non-bullet lines waiting for a date line (LinkedIn)
    cur_exp: Experience | None = None
    cur_proj: Project | None = None
    for s, bullet in lines:
        if (h := _section_of(s)) is not None and not bullet:
            sec, pending, cur_exp, cur_proj = h, [], None, None
            header = header and h == "about" and kind == "linkedin"
            continue
        if header:
            for u in _URL.findall(s):
                u = u.rstrip(".")
                if profile_url(u) and u not in sp.links:
                    sp.links.append(u)
        if sec in ("experience", "activities"):
            rest, dates = _strip_dates(s)
            # a role starts at a date RANGE, or a single date on a "Title | Org" shaped
            # line; "Promoted to Senior Engineer in 2023" stays inside its role (review)
            starts = DATE_RANGE.search(s) or (len(s.split()) <= 12 and _HEADING_SHAPE.search(rest))
            if dates and not bullet and starts:
                if rest:
                    title, org = _split_heading(rest)
                    if pending and not org:
                        org = _split_heading(pending[-1])[0]
                    heading = s
                elif pending:  # LinkedIn: Title / Company · Full-time / dates
                    title = pending[-2] if len(pending) >= 2 else pending[-1]
                    org = _split_heading(pending[-1])[0] if len(pending) >= 2 else ""
                    heading = title
                else:
                    title, org, heading = "", "", s
                if cur_exp is not None and cur_exp.lines == [] and not cur_exp.dates:
                    sp.experiences.pop()
                start, end = read_dates(dates)
                cur_exp = Experience(heading, title, org, dates, start, end,
                                     section="work" if sec == "experience" else "activity",
                                     approx=approximate(dates))  # fmt: skip
                sp.experiences.append(cur_exp)
                pending = []
                continue
            if cur_exp is not None and dates and not bullet:
                cur_exp.lines.append(s)  # "Promoted to Senior Engineer in 2023"
                continue
            if not bullet and len(s.split()) <= 9 and not s.endswith("."):
                if is_place(s):
                    continue  # "San Francisco, CA" / "Remote" under a heading
                if cur_exp is not None and not cur_exp.lines and not cur_exp.org:
                    cur_exp.org = _split_heading(s)[0]  # "Acme Corp, San Francisco"
                    continue
                pending.append(s)
                continue
            if cur_exp is not None:
                cur_exp.lines.append(s)
            else:
                pending.append(s)
        elif sec == "projects":
            if not bullet and (cur_proj is None or len(s.split()) <= 12):
                rest, dates = _strip_dates(s)
                name = re.split(r"\s+(?:\||–|—|-)\s+|:\s+", rest or s, maxsplit=1)[0].strip()
                cur_proj = Project(name, dates)
                sp.projects.append(cur_proj)
                tail = (rest or s)[len(name):].strip(" :|–—-")
                if tail and len(tail.split()) >= 4:
                    cur_proj.lines.append(tail)
            else:
                cur_proj.lines.append(s)
        elif sec == "skills":
            body = s.split(":", 1)[1] if ":" in s and len(s.split(":", 1)[0].split()) <= 4 else s
            for item in re.split(r"\s*[,;|•·]\s*", body):
                item = item.strip(" .")
                if 1 <= len(item) <= 40 and len(item.split()) <= 4 and not any(
                        x.skill.lower() == item.lower() for x in sp.skills):  # fmt: skip
                    sp.skills.append(Skill(item, s, "listed in skills"))
        elif sec == "education":
            rest, dates = _strip_dates(s)
            pieces = [p.strip(" ,|·") for p in _EDU_SEP.split(rest) if p.strip(" ,|·")]
            school = next((p for p in pieces if onboard.SCHOOLISH.search(p)), "")
            degree = next((p for p in pieces if _DEGREE.search(p) and p != school), "")
            if school or not sp.education:
                start, end = read_dates(dates) if dates else (None, None)
                sp.education.append(Education(s, school, degree, dates, start, end))
            else:
                ed = sp.education[-1]
                ed.degree = ed.degree or degree
                if dates and not ed.dates:
                    ed.dates, (ed.start, ed.end) = dates, read_dates(dates)
        elif sec == "about" or (sec is None and len(s.split()) >= 8):
            if len(s.split()) >= 4 and "@" not in s and not _URL.fullmatch(s):
                sp.about.append(s)
    sp.experiences = [e for e in sp.experiences if e.dates or e.lines]
    _skill_evidence(sp)
    for k, limit in MAX_ITEMS.items():
        setattr(sp, k, getattr(sp, k)[:limit])
    return sp, dropped


def _skill_evidence(sp: StructuredProfile) -> None:
    """A skill's evidence is the first experience / project line that uses it, when one
    does (stronger than "listed in skills"); else the skills line itself."""
    for i, sk in enumerate(sp.skills):
        pat = re.compile(rf"(?i)(?<![\w+#]){re.escape(sk.skill)}(?![\w+#])")
        found = None
        for e in sp.experiences:
            if (ln := next((x for x in [e.heading, *e.lines] if pat.search(x)), None)):
                found = (ln, f"used at {e.org or e.title or e.heading}")
                break
        if found is None:
            for p in sp.projects:
                if (ln := next((x for x in p.lines if pat.search(x)), None)):
                    found = (ln, f"project: {p.name}")
                    break
        if found:
            sp.skills[i] = Skill(sk.skill, found[0], found[1])


def check_verbatim(sp: StructuredProfile, text: str) -> list[str]:
    """Every saved string is in the source (whitespace aside): the parser's guarantee,
    checked again before anything is proposed. Returns the strings that are not."""
    src = " ".join(" ".join(onboard._clean(ln) for ln in (text or "").splitlines()).split())
    src_l = src.lower()
    bad = []

    def ok(s):
        return not s or " ".join(s.split()).lower() in src_l

    for e in sp.experiences:
        for s in (e.title, e.org, e.dates, *e.lines):
            if not ok(s):
                bad.append(s)
        if not all(ok(p) for p in e.heading.split(" · ")):
            bad.append(e.heading)
    for p in sp.projects:
        bad += [s for s in (p.name, p.dates, *p.lines) if not ok(s)]
    for sk in sp.skills:
        bad += [s for s in (sk.skill, sk.evidence) if not ok(s)]
    for ed in sp.education:
        bad += [s for s in (ed.line, ed.school, ed.degree, ed.dates) if not ok(s)]
    bad += [s for s in (*sp.links, *sp.about) if not ok(s)]
    return bad


# -- reading the user's sources --------------------------------------------------------------


def pasted_text(text: str | None, current_text: str) -> str:
    """The pasted text to import: it must be in the user's CURRENT message word for word
    (whitespace aside); the model can't supply text the user didn't send."""
    cur = current_text or ""
    t = (text or "").strip() or cur
    norm = " ".join(t.split())
    if norm not in " ".join(cur.split()):
        raise ImportError_("import only text the user pasted in this message, unchanged")
    if len(norm) < MIN_PASTE_CHARS:
        raise ImportError_("that's too short to import; ask them to paste their LinkedIn "
                           "About / Experience text")  # fmt: skip
    return t


def resume_source(path_text: str, current_text: str, home: Path) -> tuple[str, str, int]:
    """(file name, text, invisible PDF text pieces skipped) of the resume the user's
    current message names (the read_resume path rules; PDFs size- and time-limited)."""
    p = onboard.resume_path(onboard.resume_request_path(path_text, current_text), home=home)
    if p.suffix.lower() == ".pdf":
        text, hidden = onboard.pdf_text(p)
        return p.name, text, hidden
    return p.name, onboard.resume_text(p), 0


# -- the saved file, proposals and the tap ---------------------------------------------------


def path(home: Path) -> Path:
    return Path(home) / FILE


def load(home: Path) -> StructuredProfile:
    try:
        raw = json.loads(path(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return StructuredProfile()
    return StructuredProfile.from_dict(raw if isinstance(raw, dict) else {})


def _sha_file(home: Path) -> str:
    try:
        return hashlib.sha256(path(home).read_bytes()).hexdigest()
    except OSError:
        return ""


@dataclass
class Proposal:
    data: dict  # StructuredProfile.as_dict() of what was found
    source: dict  # {"kind": "resume" | "linkedin", "name": ...}
    replace: bool = False
    based_on: str = ""  # sha of the saved file when shown ("" = no file)
    warnings: list = field(default_factory=list)  # shown above the Save button

    def as_dict(self) -> dict:
        return {"data": self.data, "source": self.source, "replace": self.replace,
                "based_on": self.based_on, "warnings": self.warnings}  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict) -> Proposal:
        return cls(dict(d.get("data") or {}), dict(d.get("source") or {}),
                   bool(d.get("replace")), str(d.get("based_on") or ""),
                   [str(w) for w in d.get("warnings") or []])  # fmt: skip


def warnings_for(text: str, *, hidden: int = 0) -> list[str]:
    """What the user should look at before tapping Save."""
    out = []
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    n = sum(1 for ln in lines if POSTING_LIKE.search(ln))
    bullets = [_BULLET.sub("", ln) for ln in lines if _BULLET.match(ln)]
    if sum(1 for b in bullets if _IMPERATIVE.match(b.strip())) >= 2:
        n += 2
    if n >= 2 or (n and n * 4 >= len(lines)):
        out.append(f"{n} line(s) read like a job posting (\u201cyou will\u201d, "
                   "\u201crequirements\u201d...), not your own background. Is this your "
                   "profile? If not, tap Not right.")  # fmt: skip
    if hidden:
        out.append(f"The PDF has {hidden} piece(s) of invisible text (white, hidden, tiny or "
                   "off the page); I left them out. A resume shouldn't need any.")  # fmt: skip
    return out


def propose(home: Path, text: str, *, kind: str, name: str, replace: bool = False,
            hidden: int = 0) -> tuple[Proposal, int]:  # fmt: skip
    """Parse the user's source; writes nothing. Raises ImportError_ when nothing usable."""
    sp, dropped = parse(text, kind=kind)
    if sp.empty:
        raise ImportError_("I couldn't find experiences, projects, skills or education in "
                           "that text")  # fmt: skip
    if bad := check_verbatim(sp, text):
        raise ImportError_(f"not imported: {len(bad)} value(s) weren't word for word in the "
                           "source")  # fmt: skip
    return Proposal(sp.as_dict(), {"kind": kind, "name": name[:120]}, replace,
                    _sha_file(home), warnings_for(text, hidden=hidden)), dropped  # fmt: skip


def merged(old: StructuredProfile, new: StructuredProfile, *, replace: bool) -> StructuredProfile:
    if replace:
        return new
    out = StructuredProfile.from_dict(old.as_dict())
    have_e = {(e.title.lower(), e.org.lower(), e.dates.lower()) for e in out.experiences}
    out.experiences += [e for e in new.experiences
                        if (e.title.lower(), e.org.lower(), e.dates.lower()) not in have_e]
    have_p = {p.name.lower() for p in out.projects}
    out.projects += [p for p in new.projects if p.name.lower() not in have_p]
    have_s = {s.skill.lower() for s in out.skills}
    out.skills += [s for s in new.skills if s.skill.lower() not in have_s]
    have_ed = {e.line.lower() for e in out.education}
    out.education += [e for e in new.education if e.line.lower() not in have_ed]
    out.links += [u for u in new.links if u not in out.links]
    out.about += [a for a in new.about if a not in out.about]
    for k, limit in MAX_ITEMS.items():
        setattr(out, k, getattr(out, k)[:limit])
    return out


class Changed(ImportError_):
    """The saved structured profile changed after the proposal was shown."""


def apply(home: Path, p: Proposal, *, now: datetime) -> tuple[StructuredProfile, Path | None]:
    """Write a tapped proposal: locked, based-on check, backup first, atomic write."""
    from jobpilot.profile import profile_lock

    new = StructuredProfile.from_dict(p.data)
    with profile_lock(home):
        if _sha_file(home) != p.based_on:
            raise Changed("your saved profile changed since I asked")
        old = load(home)
        out = merged(old, new, replace=p.replace)
        out.sources = [*out.sources, {**p.source, "imported_at": now.isoformat()}][-10:]
        backup = None
        target = path(home)
        if target.exists():
            backup = _backup(home, target.read_text(encoding="utf-8"), now)
        write_private_file(target, json.dumps(out.as_dict(), ensure_ascii=False, indent=1) + "\n")
    return out, backup


def _backup(home: Path, src: str, now: datetime) -> Path:
    d = ensure_private_dir(Path(home) / onboard.BACKUP_DIR, dedicated=True)
    stamp = now.strftime("%Y%m%dT%H%M%S")
    dest, n = d / f"structured-{stamp}.json", 1
    while dest.exists():
        n += 1
        dest = d / f"structured-{stamp}-{n}.json"
    write_private_file(dest, src)
    olds = sorted(d.glob("structured-*.json"), key=lambda q: (q.stat().st_mtime_ns, q.name))
    for old in olds[: -onboard.KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return dest


def _q(s: str) -> str:
    return f"“{s}”"


def render(sp: StructuredProfile, *, full: bool = True) -> list[str]:
    lines = []
    if sp.experiences:
        lines.append(f"Experience ({len(sp.experiences)}):")
        for e in sp.experiences:
            who = " — ".join(_q(x) for x in (e.title, e.org) if x) or _q(e.heading)
            tag = "" if e.professional else " [activity: not counted as work years]"
            lines.append(f"• {who}" + (f" ({_q(e.dates)})" if e.dates else "") + tag)
            if full:
                lines += [f"   - {_q(x)}" for x in e.lines]
    if sp.projects:
        lines.append(f"Projects ({len(sp.projects)}):")
        for p in sp.projects:
            lines.append(f"• {_q(p.name)}" + (f" ({_q(p.dates)})" if p.dates else ""))
            if full:
                lines += [f"   - {_q(x)}" for x in p.lines]
    if sp.skills:
        lines.append(f"Skills ({len(sp.skills)}): " + "; ".join(
            f"{_q(s.skill)} ({s.where})" for s in sp.skills))  # fmt: skip
    if sp.education:
        lines.append("Education: " + "; ".join(_q(e.line) for e in sp.education))
    if sp.links:
        lines.append("Links: " + "; ".join(_q(u) for u in sp.links))
    if sp.about:
        lines.append("About: " + " ".join(_q(a) for a in sp.about))
    return lines


def proposal_text(p: Proposal, home: Path, dropped: int = 0) -> str:
    """Exactly what a tap on Save writes (code-rendered, every value quoted)."""
    new = StructuredProfile.from_dict(p.data)
    where = "your resume" if p.source.get("kind") == "resume" else "your pasted LinkedIn text"
    name = f" ({p.source.get('name')})" if p.source.get("name") else ""
    head = [f"Save this to your profile? From {where}{name}, word for word:"]
    head += [f"\u26a0 {w}" for w in p.warnings]
    tail = []
    if path(home).exists():
        tail.append("It replaces your saved structured profile." if p.replace
                    else "It's added to what's saved (duplicates skipped).")  # fmt: skip
    if dropped:
        tail.append(f"I skipped {dropped} line(s) that read like instructions to an AI.")
    tail.append("Nothing is saved until you tap Save.")
    return "\n".join([*head, *render(new), *tail])


def saved_text(sp: StructuredProfile, backup: Path | None, home: Path) -> str:
    n = (len(sp.experiences), len(sp.projects), len(sp.skills), len(sp.education))
    lines = [f"Saved to your profile ({FILE}): {n[0]} experiences, {n[1]} projects, "
             f"{n[2]} skills, {n[3]} education entries."]  # fmt: skip
    if backup is not None:
        try:
            lines.append(f"The old file is kept as {backup.relative_to(home)}.")
        except ValueError:
            lines.append(f"The old file is kept as {backup}.")
    lines.append("Anything wrong? Tell me and I'll fix it.")
    return "\n".join(lines)


def summary(sp: StructuredProfile, now: datetime) -> dict:
    """For the chat model: what is saved (short)."""
    months = sp.experience_months(now)
    return {
        "experiences": [{"title": e.title, "org": e.org, "dates": e.dates}
                        for e in sp.experiences],  # fmt: skip
        "projects": [p.name for p in sp.projects],
        "skills": [s.skill for s in sp.skills][:40],
        "education": [e.line for e in sp.education],
        "links": sp.links,
        "dated_experience_months": months,
    }
