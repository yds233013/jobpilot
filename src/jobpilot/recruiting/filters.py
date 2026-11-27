"""Role filters for requests like "GTM engineering roles at early-stage startups, posted
in the last week, new-grad friendly". Each check answers yes / no / unknown with a reason
the user sees (same style as ``roles.rank``) and quotes what it read. Unknown is never
guessed into a yes or a no: a posting that doesn't state an experience level says so, a
board with no date says so, and a company with no stage evidence is "stage unknown".

Text checks read one sentence at a time, so a negation ("new grads are not eligible"),
a statement about someone else ("we help seed-stage companies") or about the team ("20+
years of combined experience") is read in its own sentence, never as a bare keyword.

These rule-based checks are the OFFLINE fallback: with a model configured, find_roles
labels new-grad fit and stage with :mod:`classify` (a small model whose every answer is
checked against a verbatim quote). Stage evidence is first-party only either way.

The word lists below are the whole logic; review them like config."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from jobpilot.recruiting.ats import ATS_NAMES, Role
from jobpilot.recruiting.roles import norm_text, rank, seniority_of, tokens

# -- role families (patterns run on roles.norm_text(title): lowercase, "engineering" and
# "developer" already turned into "engineer", commas and parentheses dropped) ---------------

ROLE_FAMILIES: dict[str, tuple[str, ...]] = {
    "gtm engineering": (
        r"\bgtm engineer",
        r"\bgo[- ]to[- ]market engineer",
        r"\bgrowth (marketing )?engineer",
        r"\bsolutions? engineer",
        r"\bforward[- ]deployed engineer",
        r"\bsales engineer",
        r"\brev ?ops engineer",
        r"\brevenue operations engineer",
        r"\bgtm (systems|automation|ops|operations) engineer",
        # "Software Engineer, Growth", "Engineer - GTM", "Engineer – Go-To-Market"
        r"\bengineer\s*[-–—/]?\s*(gtm|go[- ]to[- ]market|growth)\b",
    ),
    # the common families, so "design" finds "Product Designer" and "pm" finds "Associate
    # Product Manager". Reviewable lists: each pattern is a title shape the family means
    # (on norm_text: "ML" is already "machine learning", "SWE"/"developer" "engineer")
    "software engineering": (
        r"\bsoftware engineer",
        r"\b(backend|back[- ]end|frontend|front[- ]end|full[- ]?stack|mobile|ios|android|"
        r"platform|infrastructure|infra|systems|web|product|founding|application) engineer",
        r"\bmember of (the )?technical staff\b",
        r"\bsite reliability engineer|\bsre\b|\bdevops engineer",
    ),
    "machine learning": (
        r"\bmachine learning\b",
        r"\bartificial intelligence (engineer|researcher|scientist)",
        r"\b(applied|research) scientist\b",
        r"\bdeep learning\b|\bllm\b|\bnlp\b|\bcomputer vision\b",
        r"\bresearch engineer\b",
    ),
    "data": (
        r"\bdata (scientist|engineer|analyst|analytics)\b",
        r"\banalytics engineer\b",
        r"\b(business intelligence|bi) (engineer|analyst|developer)\b",
        r"\bdata science\b",
    ),
    "product management": (
        r"\bproduct manager\b",
        r"\bproduct management\b",
        r"\b(associate|senior|group|principal|technical) pm\b|\bapm\b",
        r"\bproduct (owner|lead)\b",
        r"\bhead of product\b|\bvp,? (of )?product\b",
    ),
    "design": (
        r"\bdesigner\b",
        r"\b(product|ux|ui|visual|interaction|brand|graphic) design\b",
        r"\bux researcher\b|\buser researcher\b",
        r"\bdesign (lead|engineer|director)\b|\bhead of design\b",
    ),
    "developer relations": (
        r"\bdeveloper relations\b|\bengineer relations\b|\bdevrel\b",
        r"\b(developer|engineer) advocate\b|\bdeveloper evangelist\b",
        r"\bcommunity engineer\b",
    ),
    "solutions engineering": (
        r"\bsolutions? (engineer|architect|consultant)\b",
        r"\bforward[- ]deployed\b|\bfde\b",
        r"\bsales engineer\b|\bcustomer engineer\b|\bimplementation engineer\b",
        r"\btechnical account manager\b",
    ),
    "bizops and strategy": (
        r"\bbiz ?ops\b|\bbusiness operations\b",
        r"\bstrategy (and|&) operations\b|\bstrat ?ops\b",
        r"\b(chief of staff|strategy associate|strategy manager|business analyst)\b",
        r"\boperations (associate|analyst|manager)\b|\bstrategic finance\b",
    ),
    "sales": (
        r"\baccount executive\b|\bae\b",
        r"\b(sales|business) development (representative|rep)\b|\b(sdr|bdr)\b",
        r"\baccount manager\b|\bsales (representative|rep|manager|lead)\b",
        r"\bfounding (sales|account executive)\b|\bhead of sales\b",
    ),
}
# what the user (or the model) may call a family -> its key above
FAMILY_ALIASES = {
    "gtm": "gtm engineering",
    "gtm engineer": "gtm engineering",
    "gtm engineers": "gtm engineering",
    "gtm engineering": "gtm engineering",
    "go-to-market engineering": "gtm engineering",
    "go to market engineering": "gtm engineering",
    "go-to-market engineer": "gtm engineering",
}
for _key, _names in {
    "software engineering": ("swe", "software", "software engineer", "software engineers",
                             "software engineering", "sde", "backend",
                             "frontend", "full stack", "fullstack"),
    "machine learning": ("ml", "ai", "ml engineer", "ml engineering", "machine learning",
                         "machine learning engineer", "ai engineer", "ai engineering",
                         "ml/ai", "ai/ml", "mle", "applied ai"),
    "data": ("data", "data science", "data scientist", "data engineering", "data engineer",
             "analytics", "data analyst"),
    "product management": ("pm", "pms", "apm", "product", "product manager",
                           "product managers", "product management"),
    "design": ("design", "designer", "designers", "product design", "product designer",
               "ux", "ui/ux", "ux/ui"),
    "developer relations": ("devrel", "developer relations", "developer advocate",
                            "dev rel"),
    "solutions engineering": ("solutions", "solutions engineer", "solutions engineering",
                              "fde", "forward deployed", "forward-deployed",
                              "forward deployed engineer", "sales engineering"),
    "bizops and strategy": ("bizops", "biz ops", "strategy", "bizops/strategy",
                            "business operations", "strategy and operations",
                            "strategy & operations", "chief of staff"),
    "sales": ("sales", "ae", "aes", "account executive", "account executives", "sdr", "bdr"),
}.items():
    for _n in _names:
        FAMILY_ALIASES.setdefault(_n, _key)
# the words a discovery search uses for a family
FAMILY_SEARCH = {
    "gtm engineering": '"GTM engineer" OR "growth engineer" OR "forward deployed engineer"',
}


def family_key(name: str | None) -> str | None:
    n = " ".join((name or "").lower().split())
    if not n:
        return None
    return FAMILY_ALIASES.get(n, n)


def family_check(role: Role, family: str) -> tuple[bool, str]:
    """A known family matches its pattern list; any other name must appear in the title
    word for word (all its words). Several families ("developer advocate, devrel" / "pm or
    design") match when any one does: joined, they excluded a real Developer Advocate role
    in a practice run (2026-11-04)."""
    parts = [p for p in re.split(r"\s*(?:,|;|/|\bor\b|\band\b|\|)\s*", family) if p.strip()]
    if len(parts) > 1:
        reasons = []
        for part in parts:
            ok, why = family_check(role, part.strip())
            if ok:
                return ok, why
            reasons.append(why)
        return False, reasons[0]
    key = family_key(family) or ""
    label = key.replace("gtm", "GTM")
    title = norm_text(role.title)
    if key in ROLE_FAMILIES:
        for pat in ROLE_FAMILIES[key]:
            if re.search(pat, title):
                return True, f"title is {label} (“{role.title}”)"
        # a bare "GTM" (no "engineer") is every go-to-market title: a GTM search answered
        # "nothing GTM-ish is open" next to a GTM Associate (New Grad) posting (practice,
        # jack_and_jill 2026-11-06)
        if key == "gtm engineering" and "engineer" not in norm_text(family) \
                and GTM_TITLE.search(title):  # fmt: skip
            return True, f"title is a GTM role (“{role.title}”)"
        return False, f"title is not {label}"
    if norm_text(family) in ("mts", "member of technical staff"):
        if re.search(r"\bmts\b|\bmember of technical staff\b", title):
            return True, f"title is Member of Technical Staff (“{role.title}”)"
        return False, "title is not Member of Technical Staff"
    want = tokens(family)
    have = set(tokens(role.title))
    if want and all(w in have for w in want):
        return True, f"title has “{family}”"
    # "ML research engineer": a known family ("ML") plus qualifier words ("research"); a
    # practice run missed Duolingo's "AI Research Engineer, New PhD Graduate" because the
    # title doesn't say "ML" word for word (2026-11-04)
    words = norm_text(family).split()
    for n in range(len(words) - 1, 0, -1):
        head = family_key(" ".join(words[:n]))
        if head not in ROLE_FAMILIES:
            continue
        rest = [w for w in words[n:] if w not in _GENERIC_FAMILY_WORDS]
        in_family, _ = family_check(role, head)
        title_words = set(norm_text(role.title).split())
        if in_family and all(w in title_words for w in rest):
            return True, (f"title is {head.replace('gtm', 'GTM')}"
                          + (f" with “{' '.join(rest)}”" if rest else "")
                          + f" (“{role.title}”)")
        break
    return False, f"title doesn't say “{family}”"


# GTM engineering: the titles that ARE it, vs the customer-facing engineering roles next to
# it (solutions / sales / forward-deployed). A live GTM search answered with robotics FDE
# roles as "closest" (2026-11-05): a close role now says why it's close and comes after the
# real ones, and one whose posting is about a hardware domain (robots, warehouses,
# firmware...) is not GTM-ish at all.
GTM_ADJACENT = (r"\bsolutions? engineer", r"\bforward[- ]deployed engineer", r"\bsales engineer")
GTM_TITLE = re.compile(r"\bgtm\b|\bgo[- ]to[- ]market\b")  # on norm_text(title)
_DOMAIN = re.compile(
    r"(?i)\b(robot\w*|warehouses?|autonomous (vehicles?|systems|driving|mobile)|hardware|"
    r"firmware|embedded|lidar|drones?|manufacturing|semiconductors?|ros2?|plcs?|actuators?|"
    r"mechatronics|electromechanical)\b")
_GTM_SIGNS = re.compile(
    r"(?i)\b(go[- ]to[- ]market|gtm|sales|revenue|pipeline|crm|salesforce|hubspot|growth|"
    r"outbound|marketing|revops|prospect\w*|deals?|pre-?sales|post-?sales)\b")


def gtm_tier(role: Role) -> tuple[str, str]:
    """("exact" | "close" | "domain", why) for a role whose title is in the GTM family."""
    title = norm_text(role.title)
    exact = [p for p in ROLE_FAMILIES["gtm engineering"] if p not in GTM_ADJACENT]
    if any(re.search(p, title) for p in exact) or GTM_TITLE.search(title):
        return "exact", ""
    desc = role.description or ""
    # distinct words (robot / robots / robotics count once)
    domain = {m.group(0).lower()[:5]: m.group(0).lower()
              for m in _DOMAIN.finditer(f"{role.title}\n{desc}")}  # fmt: skip
    domain = set(domain.values())
    gtm = {m.group(0).lower()[:5]: m.group(0).lower() for m in _GTM_SIGNS.finditer(desc)}
    gtm = set(gtm.values())
    kind = next((k for k, p in (("forward-deployed", GTM_ADJACENT[1]),
                                ("solutions", GTM_ADJACENT[0]), ("sales", GTM_ADJACENT[2]))
                 if re.search(p, title)), "customer-facing")  # fmt: skip
    if len(domain) >= 3 and len(domain) > len(gtm):
        return "domain", (f"a {kind} engineer role about {', '.join(sorted(domain)[:3])}, "
                          "not go-to-market work")  # fmt: skip
    return "close", (f"close to GTM engineering, not a GTM title: a {kind} engineer is "
                     "customer-facing engineering next to sales"
                     + (f" (the posting mentions {', '.join(sorted(gtm)[:3])})" if gtm else ""))


def closest_note(out: dict, shown: list, f) -> None:
    """Tell the model, in the tool result, when nothing shown IS the family asked for (only
    close roles), or nothing is left at all: say so and offer to widen, never pad."""
    if family_key(f.role_family) != "gtm engineering":
        return
    if shown and all(getattr(v, "close", False) for v in shown):
        out["closest_only"] = ("None of these is a GTM engineer title; each is a close "
                               "customer-facing role and its why line says why. Say that "
                               "plainly first, then offer to widen: more boards "
                               "(discover=true) or LinkedIn job search links.")  # fmt: skip
    elif not shown:
        out["nothing_close"] = ("Nothing GTM-ish is open in what I searched (domain-specific "
                                "roles like robotics FDE jobs are left out on purpose). Say so "
                                "plainly and offer to widen (more boards with discover=true, "
                                "or LinkedIn job search links); don't pad with unrelated "
                                "roles.")  # fmt: skip


_GENERIC_FAMILY_WORDS = {"engineer", "engineers", "role", "roles", "job", "jobs", "position",
                         "positions", "opening", "openings"}  # fmt: skip


# -- posted within N days ------------------------------------------------------------------

_ATS_NAME = ATS_NAMES
# rows saved before Role.date_kind existed: what each parser stored as posted_at then
# (Greenhouse used updated_at, which is not a posting date)
_LEGACY_KIND = {"greenhouse": "updated", "lever": "created", "ashby": "published"}


def closed_check(role: Role, now: datetime) -> str:
    """A reason when the job page's own JSON-LD ``validThrough`` has passed, else ""."""
    if not role.valid_through:
        return ""
    try:
        until = datetime.fromisoformat(role.valid_through)
    except ValueError:
        return ""
    until = until if until.tzinfo else until.replace(tzinfo=UTC)
    now = now if now.tzinfo else now.replace(tzinfo=UTC)
    if until < now:
        return f"closed: the job page says valid through {until.date().isoformat()}"
    return ""


def posted_check(role: Role, days: int, now: datetime) -> tuple[bool | None, str, int | None]:
    """(within?, reason, age in days). Greenhouse boards without ``first_published`` give
    only a last-updated date: updated N days ago proves nothing about when it was posted,
    except that an update older than N days means the posting is older too."""
    board = _ATS_NAME.get(role.ats, role.ats)
    if not role.posted_at:
        return None, f"{board} gives no posting date for this role", None
    try:
        when = datetime.fromisoformat(role.posted_at)
    except ValueError:
        return None, f"{board} gave an unreadable date ({role.posted_at!r})", None
    when = when if when.tzinfo else when.replace(tzinfo=UTC)
    now = now if now.tzinfo else now.replace(tzinfo=UTC)
    day = when.date().isoformat()
    if when > now + timedelta(days=1):
        return None, f"{board} gives a date in the future ({day}); posting date unknown", None
    age = max(0, (now - when).days)
    ago = "today" if age == 0 else f"{age} day{'s' if age != 1 else ''} ago"
    kind = role.date_kind or _LEGACY_KIND.get(role.ats, "updated")
    if kind == "updated":
        if age > days:
            return False, f"last updated {ago} ({day}), so posted more than {days} days ago", age
        return (
            None,
            f"updated {ago} ({day}); {board} doesn't say when it was first posted",
            age,
        )
    verb = "created" if kind == "created" else "posted"
    if age <= days:
        return True, f"{verb} {ago} ({day})", age
    return False, f"{verb} {ago} ({day}), more than {days} days", age


# -- sentences -----------------------------------------------------------------------------

_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+|\s+[•·]\s+")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SPLIT.split(text or "") if s and s.strip()]


def _clip(s: str, n: int = 160) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


# -- new-grad friendly ---------------------------------------------------------------------

_GRAD = (
    r"\b(new[- ]grad(uate)?s?|recent (college |university )?grad(uate)?s?|early[- ]career"
    r"|entry[- ]level|university grad(uate)?s?|class of 20\d\d)\b"
)
_NO_EXPERIENCE = r"\bno (prior |professional )?experience (is )?(required|necessary|needed)\b"
# a negation in the same sentence as a new-grad term turns it into a "no"
_NEGATION = (
    r"\b(not|never|cannot|can['’]t|isn['’]t|aren['’]t|don['’]t|doesn['’]t|won['’]t"
    r"|ineligible|need not|no longer|unable to consider)\b"
    r"|\bno\s+(new|recent|entry|early|junior|university)\b"
)
_JUNIOR_NOT = r"\b(not|isn['’]t)\s+(an?\s+)?junior\b"
_YRS = r"(?:years?|yrs)\.?['’]?"
_NUM = r"(?<![\d.])(\d{1,2}(?:\.\d)?)"  # "5", "1.5" (never the "5" of "1.5")
_YEARS = (
    # "0-2 years", "0.5-2 years", "1 to 3 yrs" (a range: its low end is what's required)
    rf"{_NUM}\s*(?:-|–|—|to)\s*\d{{1,2}}(?:\.\d)?\+?\s*{_YRS}",
    # "5+ years"
    rf"{_NUM}\s*\+\s*{_YRS}",
    # "at least 3 years", "minimum of 4 years", "approx. 6 years"
    rf"\b(?:at least|minimum(?: of)?|min\.?|approx(?:imately|\.)?)\s*{_NUM}\s*{_YRS}",
    # "3 years of experience", "4 years' professional experience", "5 yrs. of exp."
    rf"{_NUM}\s*{_YRS}\s+(?:of\s+)?(?:[a-z/-]+\s+){{0,3}}(?:experience|exp\b)",
)
# a sentence about the company or team, not what the candidate needs ("our team has 20+
# years of combined experience")
_ABOUT_US = r"\b(combined|collective(ly)?|in business|founded|track record)\b"
_FIRST_PERSON = r"\b(we|we['’]re|we['’]ve|our|us)\b"
_ABOUT_YOU = (
    r"\b(you|your|candidates?|applicants?|someone|requires?|required|must|looking for"
    r"|seeking|ideal(ly)?|qualifications?|expects?|needs?|wants?|love|prefer(red)?"
    r"|would like)\b"
)
_YC_EXPERIENCE = re.compile(r"Minimum experience: ([^\n]+?)\.?(?:\n|$)")
NEW_GRAD_MAX_YEARS = 2  # "0-2 years" is new-grad friendly; "3+ years" is not


def _asks_years(sentence: str) -> list[float]:
    """The years of experience a sentence asks of the candidate (none when it's about the
    company or the team)."""
    if re.search(_ABOUT_US, sentence, re.I):
        return []
    if re.search(_FIRST_PERSON, sentence, re.I) and not re.search(_ABOUT_YOU, sentence, re.I):
        return []
    got: list[tuple[float, re.Match]] = []
    for pat in _YEARS:  # ranges first: "1-3 years of experience" asks for 1, not 3
        for m in re.finditer(pat, sentence, re.I):
            if not any(m.start() < o.end() and o.start() < m.end() for _, o in got):
                got.append((float(m.group(1)), m))
    return [n for n, _ in got]


def new_grad_check(role: Role) -> tuple[bool | None, str]:
    """yes: the title says new grad / junior, or a sentence says new grad, entry level,
    early career or asks for at most 2 years; no: a senior+ title, a sentence that negates
    a new-grad term ("new grads are not eligible"), or 3+ years asked of the candidate;
    else unknown (never guessed). A "no" wins over a "yes"."""
    level = seniority_of(role.title)
    if level in ("senior", "staff", "principal", "manager", "director"):
        return False, f"not new-grad friendly: the title says {level}"
    if level == "intern":
        return False, "not a new-grad role: it's an internship"
    if role.ats == "yc" and (m := _YC_EXPERIENCE.search(role.description)):
        said, years = m.group(1).strip(), re.match(r"(\d+)\+", m.group(1).strip())
        if years and int(years.group(1)) > NEW_GRAD_MAX_YEARS:
            return False, f"not new-grad friendly: YC lists minimum experience “{said}”"
        return True, f"new-grad friendly: YC lists minimum experience “{said}”"
    yes = asks_low = None
    for s in sentences(role.description):
        grad = re.search(_GRAD, s, re.I)
        if (grad and re.search(_NEGATION, s, re.I)) or re.search(_JUNIOR_NOT, s, re.I):
            return False, f"not new-grad friendly: the posting says “{_clip(s)}”"
        years = _asks_years(s)
        if years and max(years) > NEW_GRAD_MAX_YEARS:
            return False, f"not new-grad friendly: the posting asks for “{_clip(s)}”"
        if yes is None and (grad or re.search(_NO_EXPERIENCE, s, re.I)):
            yes = s
        if asks_low is None and years:
            asks_low = s
    if level in ("new grad", "junior"):
        return True, f"new-grad friendly: the title says {level}"
    if yes is not None:
        return True, f"new-grad friendly: the posting says “{_clip(yes)}”"
    if asks_low is not None:
        return True, f"new-grad friendly: the posting asks for “{_clip(asks_low)}”"
    return None, "new-grad fit unknown: the posting doesn't state an experience level"


# -- early stage ---------------------------------------------------------------------------

# Early = pre-seed, seed or Series A, a self-described early-stage startup, or a team of
# at most EARLY_TEAM_MAX people. Later = Series B or later, publicly traded, or a bigger team.
EARLY_TEAM_MAX = 50
_EARLY = (
    r"\b(pre-?seed|seed)[- ](stage|round|funded|funding|backed)\b",
    r"\braised\b[^.\n]{0,40}\b(pre-?seed|seed)\b",
    r"\bseries a\b",
    r"\bearly[- ]stage (start-?up|company|team)\b",
)
_LATER = (
    r"\bseries [b-h]\b",
    r"\b(publicly traded|nasdaq|nyse)\b",
)
_N = r"(?<![\d,.])(\d{1,3}(?:,\d{3})+|\d{1,6})(?![\d,.]\d)"  # "12", "1,200"
_TEAM = (
    rf"{_N}[- ](?:person|people|member)\s+(?:team|company|startup)\b",
    rf"\bteam of {_N}\b",
    rf"{_N}\s+(?:employees|people on staff)\b",
)
# a stage word about someone else: customers, investments, "seed-stage companies"
_OTHERS = (
    r"\b(customers?|clients?|helps?|helping|serves?|serving|sells?( to)?|selling"
    r"|works? with|partners? with|portfolio|invests?|investing|investors? in|founders)\b"
)
_PLURAL_AFTER = (
    r"\s*(companies|startups|firms|founders|teams|businesses|customers|clients|investors|funds"
    r"|scale-?ups|enterprises|fintechs|ones)\b"
)
_NOT_SUBJECT = {
    "like", "as", "including", "with", "for", "to", "at", "from", "versus", "vs",
    "and", "or", "than", "unlike", "about", "by", "of",
}  # fmt: skip


def _stage_hits(s: str):
    """(early?, match) for each stage statement in one sentence, skipping stage words
    that describe someone else ("Series B startups", "seed-stage companies")."""
    for early, pats in ((False, _LATER), (True, _EARLY)):
        for pat in pats:
            for m in re.finditer(pat, s, re.I):
                if not re.match(_PLURAL_AFTER, s[m.end() :], re.I):
                    yield early, m
    for pat in _TEAM:
        for m in re.finditer(pat, s, re.I):
            yield int(m.group(1).replace(",", "")) <= EARLY_TEAM_MAX, m


def _subject(s: str, before: int, company: str, own: bool) -> bool:
    """The sentence's stage claim is about this company: the company's own text speaking
    in the first person, or the company's name (case-sensitive, as a subject: not after
    "like", "for", "with"...) ahead of the claim."""
    if own and re.search(_FIRST_PERSON, s[:before], re.I):
        return True
    name = (company or "").strip()
    if len(name) < 2:
        return False
    for m in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", s[:before]):
        prev = re.findall(r"[A-Za-z]+", s[: m.start()])[-1:]
        if not prev or prev[0].lower() not in _NOT_SUBJECT:
            return True
    return own and before == 0


# Companies whose stage needs no quote: public companies and the largest late-stage private
# ones. A live Telegram test (2026-11-26) listed two OpenAI roles for "early stage startups"
# as "stage unknown", and the bot counted them as matches; the flagship practice run made
# the same mistake with a public company. Lower-case company names, as boards spell them.
WELL_KNOWN_LATER = frozenset("""
openai anthropic google alphabet deepmind meta facebook microsoft apple amazon aws nvidia
netflix salesforce oracle ibm adobe intel tesla spacex xai uber lyft airbnb doordash
instacart coinbase robinhood snowflake palantir datadog cloudflare mongodb atlassian
shopify spotify linkedin stripe databricks scale ai scaleai ramp brex plaid rippling
figma notion discord canva anysphere cursor perplexity mistral cohere character ai
""".replace("scale ai", "scale_ai").replace("character ai", "character_ai").split())


def known_later(company: str | None) -> str | None:
    """A plain reason when ``company`` is a well-known public or late-stage company."""
    name = re.sub(r"[^a-z0-9 ]", "", (company or "").lower()).strip()
    name = re.sub(r"\s+(inc|llc|ltd|corp|corporation|co|technologies|labs)$", "", name)
    if name.replace(" ", "_") in WELL_KNOWN_LATER or name.replace(" ", "") in WELL_KNOWN_LATER:
        return (f"not early-stage: {company} is a large, well-known company "
                "(JobPilot's built-in list of public and late-stage companies)")
    return None


def stage_check(role: Role, sources: list[tuple[str, str]] = ()) -> tuple[bool | None, str]:
    """``sources``: (where, text) pairs besides the posting, e.g. search results (where =
    the result URL). A sentence counts only when it is about this company (see
    :func:`_subject`) and not about its customers; the company's own posting and board
    pages may speak as "we", anything else must name the company. Later-stage evidence
    wins over early (a company that says "Series A" and "Series B" is past A)."""
    from jobpilot.recruiting.classify import first_party

    # first-party only: the posting and the company's own board pages, never a stranger's
    texts = [("the posting", role.description or "", True)]
    texts += [(where, text, True) for where, text in first_party(role, list(sources))]
    early = later = None
    for where, text, own in texts:
        for s in sentences(text):
            if re.search(_OTHERS, s, re.I):
                continue
            for is_early, m in _stage_hits(s):
                if not _subject(s, m.start(), role.company, own):
                    continue
                if is_early and early is None:
                    early = (where, _clip(s))
                elif not is_early and later is None:
                    later = (where, _clip(s))
    if later:
        return False, f"not early-stage: {later[0]} says “{later[1]}”"
    if early:
        return True, f"early-stage: {early[0]} says “{early[1]}”"
    return None, "stage unknown: nothing in the posting or the search results says"


# -- all together --------------------------------------------------------------------------


@dataclass(frozen=True)
class Filters:
    role_family: str | None = None
    posted_within_days: int | None = None
    new_grad_only: bool = False
    early_stage_only: bool = False

    @property
    def active(self) -> bool:
        return bool(
            self.role_family
            or self.posted_within_days is not None
            or self.new_grad_only
            or self.early_stage_only
        )


@dataclass
class Verdict:
    role: Role
    kept: bool
    reasons: list[str] = field(default_factory=list)
    dropped_for: str | None = None  # the first filter that ruled it out
    posted: bool | None = None
    age_days: int | None = None
    new_grad: bool | None = None
    early_stage: bool | None = None
    close: bool = False  # next to the family asked for, not in it (gtm_tier "close")

    def sort_key(self) -> tuple:
        # the family itself before roles next to it; known yes before unknown; newest first
        return (
            self.close,
            self.new_grad is not True,
            self.early_stage is not True,
            self.posted is not True,
            self.age_days if self.age_days is not None else 10_000,
            self.role.key,
        )


def prefilter(role: Role, f: Filters, now: datetime, rp=None) -> Verdict:
    """The cheap filters: role family, then the profile's exclude_keywords and locations
    (as ``roles.rank`` applies them to the sweep), then the posting date. A role dropped
    before the date check still gets it when the user asked for a window: "it was only
    dropped because it's outside SF" about a 30-day-old posting for a "this week" ask
    (j_jj_yc_empty_check_again, 2026-11-26 after-fixes)."""
    v = _prefilter(role, f, now, rp)
    days = f.posted_within_days
    if (not v.kept and days is not None and v.posted is None
            and "posted" not in (v.dropped_for or "")
            and v.dropped_for != "the listing has closed"):  # fmt: skip
        ok, why, age = posted_check(role, days, now)
        if ok is False:
            v.posted, v.age_days = ok, age
            v.reasons.append(why)
            v.dropped_for = f"{v.dropped_for}; also posted more than {days} days ago"
    return v


def _prefilter(role: Role, f: Filters, now: datetime, rp=None) -> Verdict:
    v = Verdict(role, True)
    if f.role_family:
        ok, why = family_check(role, f.role_family)
        v.reasons.append(why)
        if not ok:
            v.kept, v.dropped_for = False, "other role family"
            return v
        if family_key(f.role_family) == "gtm engineering":
            tier, why = gtm_tier(role)
            if why:
                v.reasons.append(why)
            if tier == "domain":
                v.kept, v.dropped_for = False, "domain-specific (e.g. robotics), not GTM"
                return v
            v.close = tier == "close"
    if rp is not None:
        r = rank(role, rp, now)
        if r.excluded:
            v.reasons.append(r.excluded)
            v.kept, v.dropped_for = False, "mentions a keyword you excluded"
            return v
        if r.location_ok is False:
            v.reasons.append(f"location {role.location or 'unknown'} is not in your list")
            v.kept, v.dropped_for = False, "location not in your list"
            return v
        v.reasons += [x for x in r.reasons if x.startswith("location fits")]
    if closed := closed_check(role, now):
        v.reasons.append(closed)
        v.kept, v.dropped_for = False, "the listing has closed"
        return v
    if f.posted_within_days is not None:
        v.posted, why, v.age_days = posted_check(role, f.posted_within_days, now)
        v.reasons.append(why)
        if v.posted is False:
            v.kept, v.dropped_for = False, f"posted more than {f.posted_within_days} days ago"
    return v


def rule_labels(role: Role, sources: list[tuple[str, str]] = ()):
    """The offline fallback for classify.Labels."""
    from jobpilot.recruiting.classify import Labels

    ng, ng_why = new_grad_check(role)
    st, st_why = stage_check(role, list(sources))
    return Labels(ng, ng_why, st, st_why, "rules")


def finish(v: Verdict, f: Filters, labels) -> Verdict:
    """Apply new-grad fit and stage (``classify.Labels``): a definite "no" drops the role
    when its filter is on; unknown is kept and labelled."""
    v.new_grad, v.early_stage = labels.new_grad, labels.stage
    if f.new_grad_only or v.new_grad is not None:
        v.reasons.append(labels.new_grad_why)
    if f.new_grad_only and v.new_grad is False:
        v.kept, v.dropped_for = False, "not new-grad friendly"
        return v
    if f.early_stage_only and v.early_stage is not True \
            and (big := known_later(v.role.company)) is not None:  # fmt: skip
        v.early_stage = False
        v.reasons.append(big)
        v.kept, v.dropped_for = False, "not early-stage"
        return v
    if f.early_stage_only or v.early_stage is not None:
        v.reasons.append(labels.stage_why)
    if f.early_stage_only and v.early_stage is False:
        v.kept, v.dropped_for = False, "not early-stage"
    return v


def judge(
    role: Role,
    f: Filters,
    now: datetime,
    stage_sources: list[tuple[str, str]] = (),
    rp=None,
    labels=None,
) -> Verdict:
    """Every filter; a definite "no" drops the role, unknown keeps it (labelled). Without
    ``labels`` (classify.Labels) the rule-based checks label it."""
    v = prefilter(role, f, now, rp)
    if not v.kept:
        return v
    return finish(v, f, labels or rule_labels(role, stage_sources))


# -- the background's screen (daily sweep + saved searches) ---------------------------------
#
# The live horizon (2026-11-26) found the daily sweep drafting outreach for Orbitly roles
# ("we are unable to sponsor work visas") to an OPT student, and for a person the user had
# said never to contact: find_roles read sponsorship in chat, the background never did.
# Nobody reads a caveat before the background drafts, so what chat only LABELS must DROP
# here. One function for both background paths, built on the chat's own checks.


@dataclass(frozen=True)
class Standing:
    """The user's standing restrictions (recruiting.restrictions): they need a visa, and a
    predicate naming companies on their do-not-contact list."""

    needs_visa: bool = False
    blocked: object = None  # company name -> truthy when nobody there may be contacted


def standing_drop(v: Verdict, rp, f: Filters, standing: Standing | None) -> Verdict:
    """After :func:`finish`: drop a can't-sponsor posting (the user needs a visa), a company
    on the do-not-contact list, and a posting that isn't new-grad (for a new grad)."""
    if not v.kept:
        return v
    st = standing or Standing()
    if st.blocked is not None and st.blocked(v.role.company):
        v.kept, v.dropped_for = False, "company on your do-not-contact list"
        return v
    if st.needs_visa:
        ok, said = sponsorship(v.role)
        if ok is False:
            v.reasons.append(f"can't sponsor: the posting says “{said}”")
            v.kept, v.dropped_for = False, "the posting says it can't sponsor visas"
            return v
    if rp is not None and user_is_new_grad(rp, f) and v.new_grad is False:
        v.kept, v.dropped_for = False, "not new-grad friendly"
    return v


def screen(role: Role, rp, now: datetime, *, f: Filters | None = None,
           standing: Standing | None = None, labels=None) -> Verdict:  # fmt: skip
    """Every filter the background applies before it texts or drafts: find_roles' checks
    (family, the profile's exclusions and locations, closed listing, date; new-grad fit and
    stage) plus :func:`standing_drop`. Without ``labels`` the rule-based checks label it
    (no model call)."""
    f = f or Filters()
    v = prefilter(role, f, now, rp)
    if not v.kept:
        return v
    v = finish(v, f, labels or rule_labels(role))
    return standing_drop(v, rp, f, standing)



# -- per-role caveats (code, so the chat model can't drop one) ------------------------------
#
# The final practice sweep (2026-11-04) showed a 2024 graduate roles whose posting limits
# graduation dates ("Must be graduating in December 2026 or Spring 2027"), and new grads
# roles that never say new grad, with no caveat. find_roles returns each role's caveats as
# a field, and the chat's reply check adds any the reply left out.

_GRAD_WORD = re.compile(r"(?i)\b(graduat\w*|class of|grad(?:uation)? (?:date|year|window)s?)\b")
_YEAR = re.compile(r"\b(20\d\d)\b")


def grad_window(role: Role) -> tuple[int, int, str] | None:
    """(first year, last year, the sentence) when the posting limits graduation dates:
    "graduated between Spring 2025 and Spring 2026", "graduates of 2026-2027", "class of
    2026". None when no sentence does."""
    for s in sentences(role.description):
        if not _GRAD_WORD.search(s):
            continue
        years = [int(y) for y in _YEAR.findall(s)]
        if years:
            return min(years), max(years), _clip(s, 140)
    return None


_USER_GRAD = (
    re.compile(r"(?i)\b(?:graduat\w*|class of|grad)\b[^.\n;]{0,40}?\b(20\d\d)\b"),
    re.compile(r"(?i)\b(?:B\.?\s?[AS]\.?|M\.?\s?[AS]\.?|MBA|Ph\.?\s?D\.?|BSc|MSc|BFA|MFA|"
               r"bachelor'?s?|master'?s?|degree)(?![a-z])[^\n;]{0,90}?\b(20\d\d)\b"),
)


def user_grad_years(texts) -> list[int]:
    """Graduation years in the user's own lines (saved background, schools, what they
    typed in this chat): "B.S. ... May 2026", "i graduate may 2027", "class of 2026". A
    user who gave two different years gets both."""
    out: list[int] = []
    for t in texts:
        for rx in _USER_GRAD:
            for m in rx.finditer(t or ""):
                y = int(m.group(1))
                if y not in out:
                    out.append(y)
    return out


def user_is_new_grad(rp, f: Filters) -> bool:
    mine = {s.lower() for s in (getattr(rp, "seniority", ()) or ())}
    return f.new_grad_only or bool(mine & {"new grad", "intern", "junior"})


# -- visa sponsorship: what the posting itself says -----------------------------------------
# A practice sweep (2026-11-05) told an OPT student Saltmarsh's sponsorship was "not stated"
# when its posting says "We sponsor H-1B visas", and told another that Orbitly's said
# nothing when it says "we are unable to sponsor work visas": find_roles never read it.

_VISA_TOPIC = re.compile(r"(?i)\bsponsor\w*|\bvisas?\b|\bh-?1b\b|\b(?:stem )?opt\b")
_SPONSOR_NO = re.compile(
    r"(?i)\b(?:unable to|cannot|can['’]?t|can not|not able to|do not|don['’]?t|does not|"
    r"doesn['’]?t|will not|won['’]?t|no longer)\s+(?:\w+\s+){0,3}?sponsor|"
    r"\bno\s+(?:visa\s+|h-?1b\s+)?sponsorship|"
    r"\bsponsorship\s+(?:is\s+)?(?:not\s+(?:available|offered|provided|possible)|unavailable)|"
    r"\bwithout\s+(?:the\s+need\s+for\s+)?(?:current\s+or\s+future\s+)?(?:visa\s+|employer\s+)?"
    r"sponsorship|\bnot\s+eligible\s+for\s+(?:visa\s+)?sponsorship")
_SPONSOR_YES = re.compile(
    r"(?i)\b(?:we|will|can|do|does|happy to|able to)\s+(?:\w+\s+){0,2}?sponsor\w*|"
    r"\bsponsorship\s+(?:is\s+)?(?:available|offered|provided|possible)|"
    r"\bsupport\s+(?:\w+\s+){0,2}?(?:opt|stem opt|h-?1b|visas?)\b")
# the user's own words: they need sponsorship (OPT, H-1B, "need a visa") or they don't
NEEDS_SPONSOR = re.compile(r"(?i)\bsponsor\w*|\bh-?1b\b|\b(?:stem )?opt\b|\bf-?1\b|\bvisas?\b")
NO_SPONSOR_NEEDED = re.compile(
    r"(?i)\b(?:don['’]?t|do not|won['’]?t|will not|never|no)\s+(?:\w+\s+){0,2}?(?:need|require)"
    r"\w*\s+(?:\w+\s+){0,2}?(?:sponsor|visa)|\bno (?:visa|sponsorship) (?:needed|required)|"
    r"\b(?:us|u\.s\.|american) citizen\b|\bgreen card\b|\bpermanent resident\b")


def sponsorship(role: Role) -> tuple[bool | None, str]:
    """(True / False / None, the posting's own sentence): a "can't sponsor" sentence wins
    over a "we sponsor" one; nothing said is None (never guessed)."""
    yes = None
    for s in sentences(role.description):
        if not _VISA_TOPIC.search(s):
            continue
        if _SPONSOR_NO.search(s):
            return False, _clip(s)
        if yes is None and _SPONSOR_YES.search(s):
            yes = _clip(s)
    return (True, yes) if yes else (None, "")


def needs_sponsorship(texts: list[str], saved: bool | None = None) -> bool:
    """Whether to read each posting's sponsorship for this user: their saved answer, else
    their chat (the latest message that settles it wins)."""
    for t in reversed([t or "" for t in texts]):
        if NO_SPONSOR_NEEDED.search(t):
            return False
        if NEEDS_SPONSOR.search(t):
            return True
    return saved is True


def sponsorship_line(visa: tuple[bool | None, str]) -> str:
    ok, said = visa
    if ok is True:
        return f"sponsors: the posting says “{said}”"
    if ok is False:
        return f"can't sponsor: the posting says “{said}”"
    return "not stated in the posting"


# A staffing agency's board lists its clients' openings without naming them: a competing
# agent showed "True Talent Solutions Partners" as the startup hiring (jack_and_jill
# observations, 2026-11-06). Read from the posting's own words, one sentence at a time.
_AGENCY = re.compile(
    r"(?i)\bpartnering with (?:a|an|our) (?:[\w,-]+ ){0,5}?(?:client|startup|company|"
    r"business)\b|\bon behalf of (?:a|an|our) (?:[\w-]+ ){0,3}?client\b|\bour client\b(?!s)|"
    r"\b(?:staffing|recruiting|recruitment|executive search) (?:agency|firm|partner)\b|"
    r"\bclient (?:is|isn['’]?t) (?:not )?(?:named|disclosed)\b")


def agency_check(role: Role) -> str:
    """The posting's sentence saying it is posted for someone else's opening (a staffing
    or recruiting agency's client), or "" when it doesn't say so."""
    for s in sentences(role.description):
        if _AGENCY.search(s):
            return _clip(s)
    return ""


def agency_caveat(role: Role) -> str:
    said = agency_check(role)
    who = role.company or "a recruiting firm"
    return (f"posted by {who}, a staffing/recruiting agency, for a client employer it "
            f"doesn't name (“{said}”); it's not {who}'s own job") if said else ""


def caveats(role: Role, rp, f: Filters, *, new_grad: bool | None = None,
            posted: bool | None = None, age_days: int | None = None,
            user_years: list[int] | None = None,
            visa: tuple[bool | None, str] | None = None) -> list[str]:
    """What the user must hear about THIS role before relying on it, in plain words: a
    graduation window they fall outside of (or that can't be checked), not new-grad or not
    stated (for a new grad), a posting date that is unknown or at the edge of the window
    they asked for, and (``visa`` given: the user needs sponsorship) a posting that says it
    can't sponsor or doesn't say."""
    out = []
    if agency := agency_caveat(role):
        out.append(agency)
    if visa is not None:
        if visa[0] is False:
            out.append(f"the posting says it can't sponsor visas (“{visa[1]}”)")
        elif visa[0] is None:
            out.append("visa sponsorship not stated in the posting")
    if (w := grad_window(role)) is not None:
        lo, hi, said = w
        span = f"{lo}" if lo == hi else f"{lo}-{hi}"
        years = user_years or []
        if not years:
            out.append(f"only for graduates of {span} (“{said}”): check your graduation "
                       "date fits")
        elif any(not lo <= y <= hi for y in years):
            yours = " or ".join(str(y) for y in years)
            out.append(f"only for graduates of {span}, and you said {yours} (“{said}”)")
    if user_is_new_grad(rp, f):
        if new_grad is False:
            out.append("not a new-grad role (the posting or title says a more senior level)")
        elif new_grad is None:
            out.append("new-grad fit not stated in the posting")
    if (days := f.posted_within_days) is not None:
        if posted is None and age_days is None:
            out.append(f"posted date unknown, so it may be older than {days} days")
        elif posted is None:
            out.append(f"updated {age_days} days ago; the board doesn't say when it was "
                       "first posted")
        elif age_days is not None and age_days >= days:
            out.append(f"posted {age_days} days ago, at the edge of the {days} days you "
                       "asked for")
    return out
