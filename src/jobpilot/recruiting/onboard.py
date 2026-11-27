""""Learn about you": the chat saves what the user tells it about themselves.

The chat asks a few short questions (roles, level, where, what you've built, school, what
you want in a company, links) and saves the answers with :func:`save_about_me`:

- **Only the user's own recent words, as a claim.** Every new value must appear, word for
  word (case, punctuation and spacing aside), in one of the user's last
  :data:`RECENT_TURNS` messages, and not inside a negated or qualified clause ("I have
  never built a compiler" does not back "built a compiler"; "I hate Kubernetes" does not
  back "Kubernetes"). Pasted blocks (several lines, quoted, or posting-like) back nothing:
  they are text the user forwarded, not claims about themselves.
- **Levels** (``seniority``, a fixed list) count only as a level phrase about the user
  ("I'm a new grad", "junior roles", or a bare "new grad" answering the level question),
  never negated, never "my manager" / "the staff" / "Principal Academy".
- **Only the named keys change.** The edit is made in the text of profile.toml (comments
  and every other key stay as they are), then parsed back and compared: if anything other
  than the intended keys differs, nothing is written. ``company_wants`` (unknown to older
  JobPilot versions) goes to ``recruiting_extra.toml`` instead, so an older bot reading
  the same home keeps working. Read-edit-write runs under :func:`profile.profile_lock`.
- **A backup first** (``profile_backups/``, mode 600, the newest 20 kept), after every
  check passed; then the new file is written atomically.
- **The user is the verifier.** The checks above are only a cheap first gate against
  obvious junk; they can't understand every phrasing ("my cofounder built a compiler").
  So the chat never writes: :func:`propose` returns the exact values, the chat shows them
  ("Save to your profile? ...") with one-tap Save / Not right buttons (the core's
  owner-only, single-use, expiring ``cfm:`` tokens), and only the tap calls :func:`apply`.
  A typed "yes", a pasted posting or anything the model writes can never make that tap.
  After the tap the user sees exactly what was written (:func:`saved_text`).

A resume on local disk can be read: its lines are shown numbered, and lines become
``background`` only when the user's very next message is a confirmation like "save 1, 3-4"
or "save all"."""

from __future__ import annotations

import re
import tomllib
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from jobpilot.config import ensure_private_dir, write_private_file
from jobpilot.errors import ConfigError
from jobpilot.profile import PROFILE_FILE, Profile, load_profile, profile_lock
from jobpilot.recruiting import config as rconfig

LIST_FIELDS = (
    "target_roles",
    "seniority",
    "locations",
    "background",
    "schools",
    "company_wants",
)
EXTRA_FIELDS = rconfig.EXTRA_KEYS  # saved to recruiting_extra.toml, not profile.toml
LINK_FIELDS = ("github", "linkedin", "portfolio")
LIMITS = {"schools": 5, "seniority": 9}
DEFAULT_LIMIT = 40
BACKUP_DIR = "profile_backups"
KEEP_BACKUPS = 20
RECENT_TURNS = 2  # the answer to the question just asked (and the message before it)
LABELS = {
    "target_roles": "roles you want",
    "seniority": "level",
    "locations": "where",
    "background": "what you've done (outreach may only say these)",
    "schools": "schools",
    "company_wants": "what you want in a company",
}
# phrases a user may type for a level name (seniority is a fixed list in config.py)
LEVEL_WORDS = {
    "intern": ("intern", "internship", "co-op", "coop"),
    "new grad": ("new grad", "new graduate", "entry level", "entry-level", "recent grad",
                 "early career", "university grad"),
    "junior": ("junior", "jr"),
    "mid": ("mid", "mid-level", "mid level", "intermediate"),
    "senior": ("senior", "sr"),
    "staff": ("staff",),
    "principal": ("principal",),
    "manager": ("manager", "management"),
    "director": ("director",),
}  # fmt: skip


class OnboardError(ConfigError):
    """A save the chat must not make (the message says why, for the model)."""


# -- grounding: the user's own recent words, said as a claim --------------------------------

_TOKEN = re.compile(r"[\w@#+$%&/.:'’-]+")
_CLAUSE_GAP = re.compile(r"[;!?\n,:()\"“”]|\.(\s|$)|\s[-–—]\s")
_CLAUSE_WORDS = {"but", "though", "although", "however", "whereas", "while", "yet"}
_NEG_WORDS = {
    "never", "not", "no", "nor", "neither", "dont", "didnt", "doesnt", "isnt", "arent",
    "wasnt", "werent", "wont", "cant", "cannot", "havent", "hasnt", "hadnt", "shouldnt",
    "wouldnt", "couldnt", "hate", "hated", "hates", "dislike", "disliked", "avoid",
    "avoiding", "except", "without", "against", "nothing", "none", "nobody", "unlike",
    "wish", "someday", "hopefully", "learning", "stop", "quit", "barely", "hardly",
    "ex", "former", "formerly",
}  # fmt: skip
_NEG_PHRASES = ("do not", "did not", "does not", "rather than", "instead of", "anything but",
                "hope to", "want to learn", "would like to learn", "not really", "far from",
                "no longer", "less than", "used to")  # fmt: skip
_POSTING = re.compile(
    r"responsibilities|qualifications|requirements|the ideal candidate|we are looking for|"
    r"we're looking for|about the role|nice to have|equal opportunity|what you('|’)ll do|"
    r"apply now|job description|compensation range",
    re.I,
)


def _fold(text: str) -> str:
    from jobpilot.agent.checks import fold_confusables

    return fold_confusables(text or "").lower()


def _tokens(text: str) -> list[tuple[str, bool]]:
    """[(word, starts a new clause)] of ``text``: words lowercased, edge punctuation off."""
    t = _fold(text)
    out, prev = [], 0
    for m in _TOKEN.finditer(t):
        w = m.group().strip(".:/-'’").replace("’", "'")
        if not w:
            continue
        gap = t[prev : m.start()]
        boundary = not out or bool(_CLAUSE_GAP.search(gap + " ")) or w in _CLAUSE_WORDS
        out.append((w, boundary))
        prev = m.end()
    return out


def words(text: str) -> str:
    """Lowercased word sequence: what "the same words" means for grounding."""
    return " ".join(w for w, _ in _tokens(text))


def is_pasted(text: str) -> bool:
    """A forwarded block, not the user's claim: several lines, quoted, or a posting."""
    t = (text or "").strip()
    lines = [x for x in t.splitlines() if x.strip()]
    if len(lines) >= 3 or len(t) > 600:
        return True
    if t[:1] in ("\"", "“", ">", "'") or t.startswith("```"):
        return True
    return len(_POSTING.findall(t)) >= 1 and len(t) > 120


def _negated(prefix: list[str]) -> bool:
    p = " ".join(prefix)
    return any(w.replace("'", "") in _NEG_WORDS or w.endswith("n't") for w in prefix) or any(
        f" {ph} " in f" {p} " for ph in _NEG_PHRASES
    )


def _find(value_words: list[str], toks: list[tuple[str, bool]]):
    """Each start index where ``value_words`` occurs in ``toks``, with its clause prefix."""
    n = len(value_words)
    words_only = [w for w, _ in toks]
    for i in range(len(toks) - n + 1):
        if words_only[i : i + n] == value_words:
            j = i
            while j > 0 and not toks[j][1]:
                j -= 1
            yield i, words_only[j:i]


def claimed(value: str, texts: list[str]) -> bool:
    """``value`` appears in one of ``texts`` (the user's recent, non-pasted messages) in a
    clause that doesn't negate or qualify it."""
    want = [w for w, _ in _tokens(value)]
    if not want:
        return False
    for t in texts:
        if is_pasted(t):
            continue
        for _, prefix in _find(want, _tokens(t)):
            if not _negated(prefix):
                return True
    return False


typed_by_user = claimed  # the name the gate scenarios use


# -- what the user TYPED about themselves, and what drafts must leave out ------------------

_ME = re.compile(r"(?i)\b(i|i'm|im|i've|i'd|i was|my|me|myself)\b")
# a fact about the user without "I" ("columbia cs, graduating may 2027. interned at a
# logistics company last summer")
_SELF_FACT = re.compile(
    r"(?i)\b(graduat\w*|class of|interned|intern(ship)?|studied|studying|major(ed)?|degree|"
    r"b\.?s\.?|b\.?a\.?|m\.?s\.?|mba|ph\.?d|bootcamp|built|worked|working|work at)\b")
_REQUEST_START = re.compile(
    r"(?i)^\W*(any|can|could|would|will|please|pls|find|draft|send|show|try|go|yes|yeah|ok|"
    r"okay|sure|let'?s|keep|leave|just|do|don'?t|make|write|redo|use|tell|give|look|search|"
    r"check|get|help|what|who|where|when|how|why|is|are|hey|hi|thanks|thank)\b")
_NOT_ME = re.compile(r"(?i)\b(you|your|you'll|you'd|we|our|we're|us|candidates?|the role|"
                     r"this role|responsibilit\w*|requirements?|qualifications?)\b")
_NEGATION = re.compile(r"(?i)\b(no|not|never|none|without|nor|neither)\b|n't\b|n’t\b")
MAX_TOLD = 12


def told_lines(texts: list[str]) -> list[str]:
    """Sentences the user typed about themselves in this chat ("columbia cs, graduating may
    2027. interned at a logistics company last summer..."), in their own words: grounding
    for drafts and fit checks in THIS conversation before (or without) a Save tap. Never
    saved anywhere. Left out: pasted blocks (a posting is not the user's claim), lines that
    address an AI, questions, requests to the assistant and negated sentences ("I have no
    industry experience" must never ground "industry experience")."""
    from jobpilot.recruiting.brief import instructiony

    out: list[str] = []
    for t in texts:
        # a message that carries text aimed at an AI is someone else's text, all of it
        if not t or is_pasted(t) or instructiony(t):
            continue
        # "i graduated december 2025, not may 2026": the corrected part is a fact (the
        # negated sentence as a whole was dropped, so drafts kept the old value)
        for new, _old in corrections([t]):
            if new not in out:
                out.append(new[:300])
        for s in re.split(r"(?<=[.!?;])\s+|\n+", t):
            s = " ".join(s.split())
            # how they know the person ("we just connected on linkedin, never talked"): a
            # negated sentence, but one a draft must respect (never imply more than this)
            if _RELATION_TOLD.search(s) and "?" not in s:
                if s not in out:
                    out.append(s[:300])
                continue
            if (len(s) < 12 or "?" in s or _NEGATION.search(s) or _REQUEST_START.search(s)
                    or _NOT_ME.search(s) or not (_ME.search(s) or _SELF_FACT.search(s))):
                continue
            if s not in out:
                out.append(s[:300])
    return out[-MAX_TOLD:]


_RELATION_TOLD = re.compile(
    r"(?i)\b(?:(?:just |only )?connected (?:on|via) linkedin|never (?:talked|spoken|met|"
    r"chatted|worked)|haven'?t (?:talked|spoken|met|chatted)|don'?t (?:really )?know "
    r"(?:him|her|them)|we'?ve never"
    # how they DO know them ("I already know simon, we met at a berkeley startup event
    # last month": a live Telegram test, 2026-11-26, lost it to the "we" rule and the bot
    # said the redone note used it when it didn't)
    r"|we\s+(?:first\s+)?met\s+(?:at|in|during|through|via|last|on|when|a\s+few)"
    r"|i\s+met\s+(?:him|her|them|[A-Z]\w+)\s+(?:at|in|during|through|via|last|on|when)"
    r"|i\s+(?:already\s+|actually\s+|personally\s+)?know\s+(?:him|her|them|[A-Z]\w+)\b(?!\s+(?:how|what|why|if|whether))"
    r"|we\s+(?:used\s+to\s+)?work(?:ed)?\s+together|we\s+(?:were|are)\s+(?:classmates|teammates|"
    r"friends|colleagues|roommates))\b")
# "X, not Y" / "X instead of Y" in the user's own message: a correction of Y to X
_CORR = re.compile(r"(?i)^(?P<new>.{6,120}?)\s*,?\s+(?:not|rather than|instead of)\s+"
                   r"(?P<old>[^,;!?]{2,60}?)\s*[.!]?$")
_CORR_LEAD = re.compile(r"(?i)^(?:(?:oh\s+)?wait|sorry|oops|actually|also|and|so|correction|"
                        r"a correction|quick correction|one correction|to correct that)"
                        r"[\s,:!-]+")


def corrections(texts: list[str]) -> list[tuple[str, str]]:
    """(the corrected statement, the old value) for every "X, not Y" the user typed:
    "wait, correction: i graduated december 2025, not may 2026" ->
    ("i graduated december 2025", "may 2026")."""
    out: list[tuple[str, str]] = []
    for t in texts:
        if not t or is_pasted(t):
            continue
        for s in re.split(r"(?<=[.!?;])\s+|\n+|(?<=,)\s+and\s+|\.\s*and\s+", t):
            s = " ".join(s.split()).strip()
            s = s.rsplit(":", 1)[-1].strip() if ":" in s else s
            while (m := _CORR_LEAD.match(s)):
                s = s[m.end():]
            m = _CORR.match(s)
            if not m or "?" in s:
                continue
            new, old = m.group("new").strip(" ,"), m.group("old").strip(" ,.")
            if not old or _REQUEST_START.match(new) and not _ME.search(new):
                continue
            if (new, old) not in out:
                out.append((new, old))
    return out


_X_END = r"(?=\s*(?:[.,;!?]|$|\s(?:and|just|please|pls|completely|entirely|this time|"
_X_END += r"anymore|any more|at all|too|also|again|then|from now on)\b))"
_EXCLUDE = (
    re.compile(r"(?i)\bleave\s+(?P<x>[^.,;!?]{3,60}?)\s+out\b"),
    re.compile(r"(?i)\b(?:leave out|drop|remove|cut|skip)\s+(?P<x>(?:the|my|his|her|their|any|"
               r"all)\s+[^.,;!?]{3,60}?)" + _X_END),
    re.compile(r"(?i)\b(?:don'?t|do not|never|no need to|stop)\s+(?:mention|mentioning|include|"
               r"including|bring up|bringing up|talk about|reference|say anything about)\s+"
               r"(?P<x>[^.,;!?]{3,60}?)" + _X_END),
    re.compile(r"(?i)\bwithout\s+(?:mentioning|including|bringing up|referencing)\s+"
               r"(?P<x>[^.,;!?]{3,60}?)" + _X_END),
    re.compile(r"(?i)\bno (?:mention of|more)\s+(?P<x>(?:the|my|his|her|their)\s+[^.,;!?]{3,60}?)"
               + _X_END),
)
_INCLUDE = re.compile(r"(?i)\b(?:you can|go ahead and|ok to|okay to|do|please)\s+(?:mention|"
                      r"include|bring up|add)\s+(?:back\s+)?(?P<x>[^.,;!?]{3,60}?)" + _X_END)
_X_TRIM = re.compile(r"(?i)^(?:the|my|his|her|their|any|all|that|this)\s+|\s+(?:part|bit|line|"
                     r"stuff|thing)$")


def exclusions(texts: list[str], prior: tuple[str, ...] | list[str] = ()) -> list[str]:
    """What the user asked drafts to leave out, in their words ("the internship", "his
    library"), in order, from ``prior`` (stored for this conversation) plus ``texts``; a
    later "you can mention the internship again" takes one back."""
    from jobpilot.recruiting.outreach import exclusion_keys

    out = [x for x in prior if x]
    for t in texts:
        if not t or is_pasted(t):
            continue
        for m in _INCLUDE.finditer(t):
            back = exclusion_keys(m.group("x"))
            out = [x for x in out if not (back & exclusion_keys(x))]
        for rx in _EXCLUDE:
            for m in rx.finditer(t):
                x = " ".join(_X_TRIM.sub("", m.group("x").strip()).split())
                if x and exclusion_keys(x) and x.lower() not in {y.lower() for y in out}:
                    out.append(x[:60])
    return out[-8:]

_SELF = ("i'm", "im", "i", "as", "currently", "looking", "targeting", "want", "wanting",
         "seeking", "open", "prefer", "aiming", "applying", "apply", "after", "for")  # fmt: skip
_ROLE_NEXT = {"level", "roles", "role", "positions", "position", "jobs", "job", "engineer",
              "engineers", "engineering", "swe", "developer", "scientist", "opportunities",
              "programs", "program", "hire", "hires", "candidate", "track"}  # fmt: skip
_DETERMINERS = {"my", "the", "our", "his", "her", "their", "your", "its", "this", "that"}
_FILLER = {"please", "probably", "i", "guess", "think", "maybe", "roles", "role", "level",
           "or", "and", "either", "is", "fine", "ok", "okay", "for", "now", "im", "i'm",
           "a", "an", "am", "positions", "jobs"}  # fmt: skip
_ASKED_LEVEL = re.compile(
    r"\blevel\b|seniority|new grad|\bintern|\bjunior\b|\bsenior\b|entry|how experienced",
    re.I,
)


def level_claimed(level: str, texts: list[str], asked: str = "") -> bool:
    """A level counts only as a phrase about the user: "I'm a new grad" / "as a junior",
    "senior roles", or (answering the level question) a bare "new grad"; never negated,
    never after "my/the/..." ("my manager", "the staff"), never inside a name."""
    answering = bool(_ASKED_LEVEL.search(asked or ""))
    for t in texts:
        if is_pasted(t):
            continue
        toks = _tokens(t)
        all_words = [w for w, _ in toks]
        for phrase in LEVEL_WORDS.get(level, ()):
            pw = [w for w, _ in _tokens(phrase)]
            for i, prefix in _find(pw, toks):
                if _negated(prefix):
                    continue
                before = all_words[i - 1] if i > 0 else ""
                if before in _DETERMINERS:
                    continue
                after = all_words[i + len(pw)] if i + len(pw) < len(all_words) else ""
                raw_after = re.search(re.escape(phrase) + r"[ \t]+(\w)", _fold_keep_case(t), re.I)
                if raw_after and raw_after.group(1).isupper() and after not in _ROLE_NEXT:
                    continue  # "Principal Academy": a name, not a level
                about_self = any(w in _SELF for w in prefix[-4:]) and (
                    "i" in prefix or "i'm" in prefix or "im" in prefix or "as" in prefix
                )
                role_phrase = after in _ROLE_NEXT
                rest = [w for w in all_words if w not in _FILLER]
                level_words = {w for ph in LEVEL_WORDS.values() for p in ph for w in p.split()}
                bare = bool(rest) and all(w in level_words or w == "grad" for w in rest)
                if about_self or (answering and (role_phrase or bare)):
                    return True
    return False


def _fold_keep_case(text: str) -> str:
    from jobpilot.agent.checks import fold_confusables

    return fold_confusables(text or "")


# -- cleaning input ---------------------------------------------------------------------------

_SCRIPTS = ("LATIN", "CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE")


def _clean(v) -> str:
    """Strip control, format (bidi, zero-width) and other invisible characters; refuse
    lone surrogates and words mixing Latin with lookalike scripts."""
    s = str(v or "")
    try:
        s.encode("utf-8")
    except UnicodeEncodeError as e:
        raise OnboardError("that text has a broken character; nothing saved") from e
    s = "".join(c for c in s if not unicodedata.category(c).startswith("C") or c in "\t\n")
    s = unicodedata.normalize("NFC", " ".join(s.split()))[:300]
    for w in s.split():
        scripts = {unicodedata.name(c, "?").split()[0] for c in w if c.isalpha()}
        if len(scripts & set(_SCRIPTS)) > 1:
            raise OnboardError(f"{w!r} mixes lookalike letters from different alphabets")
    return s


# -- reading the current values ------------------------------------------------------------


def raw_profile(home: Path) -> dict:
    load_profile(home)  # writes the commented default file on first use; validates
    path = home / PROFILE_FILE
    return tomllib.loads(path.read_text(encoding="utf-8"))


def has_recruiting_table(home: Path) -> bool:
    try:
        return isinstance(raw_profile(home).get("recruiting"), dict)
    except Exception:  # noqa: BLE001 - a broken profile: no onboarding tools, nothing written
        return False


def _current(home: Path) -> tuple[dict, dict, dict]:
    raw = raw_profile(home)
    rec = dict(raw.get("recruiting") or {})
    extra = rconfig.load_extra(home)
    existing = {f: list((extra if f in EXTRA_FIELDS else rec).get(f) or []) for f in LIST_FIELDS}
    return raw, existing, dict(raw.get("links") or {})


SCHOOLISH = re.compile(r"\b(?:University|College|Institute|School|Academy|Polytechnic)\b"
                       r"|\b(?:UC|MIT|CMU|UCLA|USC|NYU|UW|UIUC|UT|ETH|IIT)\b")


def about_me(home: Path) -> dict:
    """What is saved now, and what is still missing (for the chat to ask about)."""
    _, saved, links = _current(home)
    saved = dict(saved)
    saved["links"] = {k: links[k] for k in LINK_FIELDS if links.get(k)}
    missing = [f for f in LIST_FIELDS if not saved[f]]
    # a school already named in the background is not missing (the practice agent asked
    # "where did you go to school?" with "B.S. ... UC San Diego" saved, 2026-11-03)
    if "schools" in missing and any(SCHOOLISH.search(b) for b in saved.get("background", [])):
        missing.remove("schools")
    if not saved["links"]:
        missing.append("links")
    return {"saved": saved, "missing": missing}


# -- the save --------------------------------------------------------------------------------


@dataclass
class Saved:
    changes: dict  # field -> {"before": ..., "after": ...}
    backup: Path | None
    path: Path


def check_grounded(
    lists: dict[str, list[str]],
    links: dict[str, str],
    recent: list[str],
    existing: dict,
    *,
    asked: str = "",
) -> list[str]:
    """Values not backed by the user's recent words (empty list: all fine). Values
    already saved count as backed."""
    bad = []
    for f, vals in lists.items():
        for v in vals:
            if v in existing.get(f, []):
                continue
            # a verbatim, un-negated part of a line the user already saved by tapping (a
            # correction keeps "B.S. in Statistics from NYU" from "B.S. in Statistics from
            # NYU, graduated May 2026": horizon 2026-11-26 refused it); still needs the tap
            if f != "seniority" and claimed(v, list(existing.get(f, []))):
                continue
            ok = level_claimed(v, recent, asked) if f == "seniority" else claimed(v, recent)
            if not ok:
                bad.append(f"{f}: {v!r}")
    for k, url in links.items():
        if url == existing.get("links", {}).get(k):
            continue
        bare = re.sub(r"^https://(www\.)?", "", url).rstrip("/")
        if not claimed(bare, recent):
            bad.append(f"links.{k}: {url!r}")
    return bad


def normalize(args: dict) -> tuple[dict[str, list[str]], dict[str, str]]:
    """The tool input -> ({list field: values}, {link: url}); raises OnboardError."""
    lists: dict[str, list[str]] = {}
    for f in LIST_FIELDS:
        v = args.get(f)
        if v is None:
            continue
        if isinstance(v, str):
            v = [v]
        if not isinstance(v, list) or not all(isinstance(s, str) for s in v):
            raise OnboardError(f"{f} must be a list of strings")
        vals = list(dict.fromkeys(c for s in v if (c := _clean(s))))
        if f == "seniority":
            vals = [s.lower() for s in vals]
            if bad := [s for s in vals if s not in rconfig.SENIORITY_LEVELS]:
                raise OnboardError(
                    f"seniority: unknown {bad}; use one of {list(rconfig.SENIORITY_LEVELS)}"
                )
        if f == "schools" and len(vals) > LIMITS["schools"]:
            raise OnboardError("at most 5 schools")
        lists[f] = vals
    links: dict[str, str] = {}
    raw_links = args.get("links") or {}
    if not isinstance(raw_links, dict):
        raise OnboardError('links must be an object like {"github": "https://..."}')
    for k, url in raw_links.items():
        if url is None or url == "":
            continue
        if k not in LINK_FIELDS:
            raise OnboardError(f"unknown link {k!r}; use {', '.join(LINK_FIELDS)}")
        url = _clean(url)
        if not url.startswith("https://"):
            url = "https://" + re.sub(r"^http://", "", url)
        if " " in url or not re.match(r"^https://[A-Za-z0-9.-]+\.[a-z]{2,}(/[\x21-\x7e]*)?$", url):
            raise OnboardError(f"links.{k} is not a web address: {url!r}")
        links[k] = url
    return lists, links


def merged(existing: dict, lists: dict, *, replace: bool) -> dict[str, list[str]]:
    out = {}
    for f, vals in lists.items():
        new = vals if replace else list(dict.fromkeys([*existing.get(f, []), *vals]))
        limit = LIMITS.get(f, DEFAULT_LIMIT)
        if len(new) > limit:
            raise OnboardError(f"{f} would have {len(new)} entries; the limit is {limit}")
        out[f] = new
    return out


@dataclass
class Proposal:
    """Values that passed the pre-filters, waiting for the user's tap (JSON-safe)."""

    lists: dict  # field -> values to add (or to replace with)
    links: dict  # link -> url
    replace: bool = False
    # what those fields held when the user was shown the proposal ("links.github": url):
    # a tap after they changed is refused (the text described the old values)
    based_on: dict | None = None

    @property
    def fields(self) -> set[str]:
        return set(self.lists) | {f"links.{k}" for k in self.links}

    def as_dict(self) -> dict:
        return {"lists": self.lists, "links": self.links, "replace": self.replace,
                "based_on": self.based_on}  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict) -> Proposal:
        return cls(dict(d.get("lists") or {}), dict(d.get("links") or {}),
                   bool(d.get("replace")), d.get("based_on"))  # fmt: skip


class ProfileChanged(OnboardError):
    """The fields a proposal would change were edited after it was shown."""


def _snapshot(fields, existing: dict, links: dict) -> dict:
    return {f: (links.get(f[6:]) if f.startswith("links.") else list(existing.get(f, [])))
            for f in sorted(fields)}  # fmt: skip


def rebase(home: Path, p: Proposal) -> Proposal:
    """The same values, based on the profile as it is now (for a fresh proposal)."""
    _, existing, cur_links = _current(home)
    return Proposal(p.lists, p.links, p.replace, _snapshot(p.fields, existing, cur_links))


def propose(
    home: Path,
    args: dict,
    recent: list[str],
    *,
    asked: str = "",
    extra_background: list[str] = (),
) -> Proposal:
    """The cheap first gate (verbatim, not negated, not pasted, recent; levels as a phrase
    about the user). It writes nothing: what passes still needs the user's tap
    (:func:`apply`). ``extra_background``: resume lines the user named by number."""
    lists, links = normalize(args)
    extra_background = [c for s in extra_background if (c := _clean(s))]
    _, existing, cur_links = _current(home)
    existing = existing | {"links": cur_links}
    if bad := check_grounded(lists, links, recent, existing, asked=asked):
        raise OnboardError(
            "not saved: the user didn't say " + "; ".join(bad[:6]) + " about themselves "
            "in their last messages (negated, qualified, pasted or older text doesn't "
            "count). Save only their exact words as they answer you; ask if unsure."
        )
    if extra_background:
        lists["background"] = list(dict.fromkeys([*lists.get("background", []),
                                                  *extra_background]))  # fmt: skip
    if not lists and not links:
        raise OnboardError("nothing to save: give at least one field")
    replace = bool(args.get("replace"))
    merged(existing, lists, replace=replace)  # limits checked now, not at the tap
    p = Proposal(lists, links, replace)
    p.based_on = _snapshot(p.fields, existing, cur_links)
    return p


def proposal_text(p: Proposal, home: Path) -> str:
    """Exactly what a tap on Save will write, in plain words."""
    _, existing, cur_links = _current(home)
    lines = ["Save to your profile?"]
    for f, vals in p.lists.items():
        shown = "; ".join(f"\u201c{v}\u201d" for v in vals) or "(empty)"
        how = ""
        if p.replace and existing.get(f):
            old = "; ".join(f"\u201c{v}\u201d" for v in existing[f])
            how = f" (replaces {old})"
        elif existing.get(f):
            how = " (added to what's there)"
        lines.append(f"\u2022 {LABELS.get(f, f)}: {shown}{how}")
    for k, url in p.links.items():
        how = f" (replaces \u201c{cur_links[k]}\u201d)" if cur_links.get(k) else ""
        lines.append(f"\u2022 link: {k}: \u201c{url}\u201d{how}")
    lines.append("Nothing is saved until you tap Save.")
    return "\n".join(lines)


def save_about_me(
    home: Path,
    args: dict,
    recent: list[str],
    *,
    now: datetime,
    asked: str = "",
    extra_background: list[str] = (),
) -> Saved:
    """:func:`propose` then :func:`apply` at once: for code paths where the user already
    confirmed (and tests). The chat never calls this; it waits for the tap."""
    p = propose(home, args, recent, asked=asked, extra_background=extra_background)
    p.based_on = None  # applied at once: merged with whatever is there under the lock
    return apply(home, p, now=now)


def apply(home: Path, p: Proposal, *, now: datetime) -> Saved:
    """Write a confirmed proposal: locked read-edit-write, backup first, parse-back check."""
    lists, links = normalize({**p.lists, "links": p.links})  # re-validated at the tap
    replace = p.replace
    with profile_lock(home):
        raw, existing, cur_links = _current(home)
        if p.based_on is not None and _snapshot(p.fields, existing, cur_links) != p.based_on:
            raise ProfileChanged("your profile changed since I asked")
        new_lists = merged(existing, lists, replace=replace)
        changes = {
            f: {"before": existing[f], "after": v}
            for f, v in new_lists.items()
            if v != existing[f]
        }
        changes |= {
            f"links.{k}": {"before": cur_links.get(k), "after": v}
            for k, v in links.items()
            if cur_links.get(k) != v
        }
        path = home / PROFILE_FILE
        if not changes:
            return Saved({}, None, path)
        prof = {f: v for f, v in new_lists.items() if f not in EXTRA_FIELDS}
        prof_changed = {f: v for f, v in prof.items() if v != existing[f]}
        link_changed = {k: v for k, v in links.items() if cur_links.get(k) != v}
        extra = {f: v for f, v in new_lists.items() if f in EXTRA_FIELDS and v != existing[f]}
        src = path.read_text(encoding="utf-8")
        new_src = src
        for f, v in prof_changed.items():
            new_src = set_key(new_src, "recruiting", f, render_list(v))
        for k, v in link_changed.items():
            new_src = set_key(new_src, "links", k, render_str(v))
        extra_path = home / rconfig.EXTRA_FILE
        old_extra = extra_path.read_text(encoding="utf-8") if extra_path.exists() else ""
        new_extra = _render_extra(old_extra, extra) if extra else old_extra
        if new_src != src:
            _verify(src, new_src, prof_changed, link_changed)
        tomllib.loads(new_extra)  # never write what can't be read back
        # every check passed: back up, then write
        backup = _backup(home, src, now) if new_src != src else None
        if new_src != src:
            write_private_file(path, new_src)
        if new_extra != old_extra:
            if old_extra:
                eb = _backup(home, old_extra, now, prefix="extra")
                backup = backup or eb
            write_private_file(extra_path, new_extra)
        return Saved(changes, backup, path)


def _render_extra(old: str, values: dict) -> str:
    raw = tomllib.loads(old) if old else {}
    raw.update(values)
    head = ("# Written by JobPilot's chat (\"learn about you\"): recruiting settings older\n"
            "# JobPilot versions don't know. Safe to edit.\n")  # fmt: skip
    body = "".join(f"{k} = {render_list(v)}\n" for k, v in raw.items() if k in EXTRA_FIELDS)
    return head + body


def _verify(old_src: str, new_src: str, lists: dict, links: dict) -> None:
    """The new text parses, validates and differs from the old only in the intended keys."""
    try:
        old, new = tomllib.loads(old_src), tomllib.loads(new_src)
    except tomllib.TOMLDecodeError as e:
        raise OnboardError(f"profile.toml could not be edited safely ({e}); nothing saved") from e
    want = dict(old)
    if lists:
        want["recruiting"] = {**(old.get("recruiting") or {}), **lists}
    if links:
        want["links"] = {**(old.get("links") or {}), **links}
    if new != want:
        raise OnboardError(
            "profile.toml is laid out in a way I can't edit safely (e.g. dotted or inline "
            "tables); nothing saved. Edit it by hand, or move [recruiting] to its own table."
        )
    try:
        rconfig.from_profile(Profile.from_dict(new))
    except ConfigError as e:
        raise OnboardError(f"that would make the profile invalid: {e}; nothing saved") from e


def _backup(home: Path, src: str, now: datetime, *, prefix: str = "profile") -> Path:
    d = ensure_private_dir(home / BACKUP_DIR, dedicated=True)
    stamp = now.strftime("%Y%m%dT%H%M%S")
    path, n = d / f"{prefix}-{stamp}.toml", 1
    while path.exists():
        n += 1
        path = d / f"{prefix}-{stamp}-{n}.toml"
    write_private_file(path, src)
    olds = sorted(d.glob(f"{prefix}-*.toml"), key=lambda p: (p.stat().st_mtime_ns, p.name))
    for old in olds[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return path


# -- TOML text editing (comments and every other key kept) ---------------------------------

_HEADER = re.compile(
    r"(?m)^[ \t]*\[(?P<arr>\[)?[ \t]*(?P<name>[A-Za-z0-9_.\-\"' ]+?)[ \t]*\]\]?[ \t]*(?:#.*)?$"
)


def render_str(s: str) -> str:
    from jobpilot.profile import _toml_string

    return _toml_string(s)


def render_list(vals: list[str]) -> str:
    if not vals:
        return "[]"
    return "[\n" + "".join(f"    {render_str(v)},\n" for v in vals) + "]"


def _section(src: str, table: str) -> tuple[int, int] | None:
    """(start of body, end) of ``[table]`` in ``src``; None if there is no such header."""
    heads = list(_HEADER.finditer(src))
    for i, m in enumerate(heads):
        if not m.group("arr") and m.group("name").strip().strip("\"'") == table:
            end = heads[i + 1].start() if i + 1 < len(heads) else len(src)
            return m.end(), end
    return None


def _value_end(src: str, start: int) -> int:
    """Index just past the TOML value starting at ``src[start]`` (string, array or scalar)."""
    c = src[start] if start < len(src) else ""
    if c == "[":
        from jobpilot.profile import _array_span

        return _array_span(src, start)
    if src.startswith(('"""', "'''"), start):
        q = src[start : start + 3]
        return src.index(q, start + 3) + 3
    if c in "\"'":
        i = start + 1
        while i < len(src) and src[i] != c:
            i += 2 if (c == '"' and src[i] == "\\") else 1
        return i + 1
    m = re.compile(r"[^\s#]*").match(src, start)
    return m.end()


def set_key(src: str, table: str, key: str, value: str) -> str:
    """Set ``key = value`` inside ``[table]`` (adding the table at the end if missing)."""
    sec = _section(src, table)
    if sec is None:
        sep = "" if src.endswith("\n") or not src else "\n"
        return f"{src}{sep}\n[{table}]\n{key} = {value}\n"
    start, end = sec
    m = re.compile(rf"(?m)^[ \t]*{re.escape(key)}[ \t]*=[ \t]*").search(src, start, end)
    if m:
        vend = _value_end(src, m.end())
        return src[: m.start()] + f"{key} = {value}" + src[vend:]
    # after the section's last key line (comments that introduce the next table stay there)
    body = src[start:end]
    lines = body.split("\n")
    last = 0
    for i, line in enumerate(lines):
        s = line.strip()
        if s and not s.startswith("#"):
            last = i
    insert_at = start + len("\n".join(lines[: last + 1]))
    return src[:insert_at] + f"\n{key} = {value}" + src[insert_at:]


def saved_text(saved: Saved, home: Path) -> str:
    """Exactly what was written, for the user (rendered by code, not by the model)."""
    if not saved.changes:
        return "Nothing changed: your profile already says that."
    files = {"profile.toml"} if any(f not in EXTRA_FIELDS for f in saved.changes) else set()
    if any(f in EXTRA_FIELDS for f in saved.changes):
        files.add(rconfig.EXTRA_FILE)
    lines = [f"Saved to your profile ({', '.join(sorted(files))}):"]
    for f, ch in saved.changes.items():
        label = LABELS.get(f, f.replace("links.", "link: "))
        after = ch["after"]
        if isinstance(after, list):
            shown = "; ".join(f"“{v}”" for v in after) or "(empty)"
        else:
            shown = f"“{after}”"
        lines.append(f"• {label}: {shown}")
    if saved.backup is not None and saved.backup.parent.name == BACKUP_DIR:
        try:
            where = saved.backup.relative_to(home)
        except ValueError:
            where = saved.backup
        lines.append(f"(Old version backed up: {where}. Tell me if anything's off.)")
    return "\n".join(lines)


# -- a resume on local disk ---------------------------------------------------------------

RESUME_TYPES = (".txt", ".md", ".pdf")
RESUME_MAX_BYTES = 2_000_000
RESUME_MAX_LINES = 60
_ASKS_RESUME = re.compile(r"\b(resume|résumé|cv)\b", re.I)


def resume_request_path(path_text: str, current_text: str) -> str:
    """The path, if the user's CURRENT message asks to import a resume and names it:
    absolute or ~/ (a relative path would resolve against the bot's working folder)."""
    p = (path_text or "").strip().strip("\"'")
    if not p or p not in (current_text or ""):
        raise OnboardError("read only a file path the user typed in this message")
    if not _ASKS_RESUME.search((current_text or "").replace(p, " ")):
        raise OnboardError("read a file only when the user asks to import their resume/CV")
    if not (p.startswith("/") or p.startswith("~/")):
        raise OnboardError("give the full path (starting with / or ~/)")
    return p


def resume_path(path_text: str, *, home: Path, user_home: Path | None = None) -> Path:
    """A resume file the user named: a .txt/.md/.pdf under their home folder, not hidden,
    not inside JobPilot's own folder (nothing like keys or tokens gets read)."""
    user_home = (user_home or Path.home()).resolve()
    raw = path_text.strip().strip("\"'")
    if not (raw.startswith("/") or raw.startswith("~/")):
        raise OnboardError("give the full path (starting with / or ~/)")
    p = Path(raw).expanduser()
    try:
        p = p.resolve(strict=True)
    except OSError as e:
        raise OnboardError(f"no such file: {path_text!r}") from e
    if not p.is_file():
        raise OnboardError("that is not a file")
    if p.suffix.lower() not in RESUME_TYPES:
        raise OnboardError(f"I can read {', '.join(RESUME_TYPES)} files only")
    if not p.is_relative_to(user_home) or p.is_relative_to(home.resolve()):
        raise OnboardError("I only read resumes from your own folders (not JobPilot's)")
    if any(part.startswith(".") for part in p.relative_to(user_home).parts):
        raise OnboardError("I don't read files in hidden folders")
    if p.stat().st_size > RESUME_MAX_BYTES:
        raise OnboardError("that file is over 2 MB")
    return p


def resume_text(p: Path) -> str:
    if p.suffix.lower() != ".pdf":
        return p.read_text(encoding="utf-8", errors="replace")
    try:
        from pypdf import PdfReader  # a dependency since 2026-11-04; kept guarded
    except ImportError as e:
        raise OnboardError(
            "I can't read PDFs on this machine (no PDF reader installed). Save it as a .txt "
            "file, or paste the lines you want saved."
        ) from e
    del PdfReader
    return pdf_text(p)[0]


PDF_MAX_PAGES = 6
PDF_MAX_CONTENT_BYTES = 5_000_000  # decompressed page content (a zip bomb stops here)
PDF_MAX_SECONDS = 8.0  # checked between pages (each page is bounded by the size cap)


def pdf_text(p: Path | bytes) -> tuple[str, int]:
    """(the VISIBLE text of the first pages, pieces of invisible text skipped). Text that
    is never painted (render mode 3/7), painted white on a white page, under 4 pt, squeezed
    under 20% horizontal scale, or off the page is left out: a resume can hide "Staff
    Engineer at Google" that no human sees. White text on a filled coloured box (a header
    bar) is kept. Refuses password-protected files, more than 5 MB of decompressed
    content (page streams plus Form XObjects), or a parse slower than the time budget
    (checked inside the text visitor too). ``p`` may be the file's bytes (a resume sent
    in the chat: read in memory, never written to disk)."""
    import io
    import math
    import time

    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(p) if isinstance(p, bytes | bytearray) else str(p))
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception:  # noqa: BLE001 - unsupported encryption: same answer
                ok = 0
            if not ok:
                raise OnboardError("that PDF is password-protected; save an unlocked copy "
                                   "or a .txt")  # fmt: skip
        pages = list(reader.pages[:PDF_MAX_PAGES])
    except OnboardError:
        raise
    except Exception as e:  # noqa: BLE001 - a broken file is the user's problem to fix
        raise OnboardError(f"I couldn't read that PDF ({type(e).__name__})") from e
    t0, total, out, hidden, hidden_box = time.monotonic(), 0, [], 0, []
    too_slow = OnboardError("that PDF took too long to read; export a plain one or a .txt")
    for pg in pages:
        try:
            c = pg.get_contents()
            total += len(c.get_data()) if c is not None else 0
            total += _xobject_bytes(pg.get("/Resources"), PDF_MAX_CONTENT_BYTES - total)
        except Exception as e:  # noqa: BLE001
            raise OnboardError(f"I couldn't read that PDF ({type(e).__name__})") from e
        if total > PDF_MAX_CONTENT_BYTES:
            raise OnboardError("that PDF has too much content to read (over 5 MB); export a "
                               "plain one-page resume or a .txt")  # fmt: skip
        w, h = float(pg.mediabox.width), float(pg.mediabox.height)
        st = {"tr": 0, "white": False, "tz": 100.0, "stack": [], "rect": [], "fills": [],
              "clip": None, "shown": []}  # shown: [out index, x, y] of painted text

        def before(op, args, cm, tm, st=st):
            if time.monotonic() - t0 > PDF_MAX_SECONDS:
                raise too_slow
            if op == b"q":
                st["stack"].append((st["tr"], st["white"], st["tz"], st["clip"]))
            elif op == b"Q" and st["stack"]:
                st["tr"], st["white"], st["tz"], st["clip"] = st["stack"].pop()
            elif op in (b"W", b"W*") and st["rect"]:
                st["clip"] = st["rect"][-1]  # "x y w h re W n": text outside is cut away
            elif op == b"Tr" and args:
                st["tr"] = int(args[0])
            elif op == b"Tz" and args:
                st["tz"] = float(args[0])
            elif op in (b"rg", b"g", b"k", b"sc", b"scn") and args:
                vals = [float(a) for a in args if isinstance(a, int | float)]
                st["white"] = bool(vals) and (all(v >= 0.95 for v in vals) if op != b"k"
                                              else all(v <= 0.05 for v in vals))  # fmt: skip
            elif op == b"re" and len(args) == 4:
                x, y, rw, rh = (float(a) for a in args)
                e, f = cm[4], cm[5]
                st["rect"].append((x + e, y + f, x + e + rw, y + f + rh))
            elif op in (b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
                if not st["white"]:
                    st["fills"] += st["rect"]  # a coloured box: white text on it is visible
                else:  # a white box painted over text already drawn hides it
                    for item in st["shown"]:
                        i, tx, ty = item
                        if out[i].strip() and any(x0 - 1 <= tx <= x1 + 1 and y0 - 1 <= ty <= y1 + 1
                                                  for x0, y0, x1, y1 in st["rect"]):  # fmt: skip
                            out[i] = "\n"
                            hidden_box.append(i)
                st["rect"] = []
            elif op == b"n":
                st["rect"] = []

        def visit(text, cm, tm, font, size, st=st, w=w, h=h):
            nonlocal hidden
            if time.monotonic() - t0 > PDF_MAX_SECONDS:
                raise too_slow
            if not text.strip():
                out.append(text)
                return
            # the text matrix times the CTM: its row norm is the real scale, so rotated
            # text is not "tiny" and a 1-pt font scaled by Tm is not either
            a = tm[0] * cm[0] + tm[1] * cm[2]
            b = tm[0] * cm[1] + tm[1] * cm[3]
            x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
            y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
            pt = float(size or 0) * math.hypot(a, b)
            on_box = any(x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1
                         for x0, y0, x1, y1 in st["fills"])  # fmt: skip
            clip = st["clip"]
            invisible = (st["tr"] in (3, 7) or (st["white"] and not on_box) or pt < 4.0
                         or st["tz"] < 20.0
                         or not (-5 <= x <= w + 5 and -5 <= y <= h + 5)
                         or (clip is not None and not (clip[0] - 1 <= x <= clip[2] + 1
                                                      and clip[1] - 1 <= y <= clip[3] + 1)))
            if invisible:
                hidden += 1
                out.append("\n")
                return
            st["shown"].append((len(out), x, y))
            out.append(text)

        pg.extract_text(visitor_operand_before=before, visitor_text=visit)
        out.append("\n")
        if time.monotonic() - t0 > PDF_MAX_SECONDS:
            raise too_slow
    return "".join(out), hidden + len(set(hidden_box))


def _xobject_bytes(resources, budget: int, depth: int = 0) -> int:
    """Decompressed bytes of the Form XObjects a page can draw (nested once more), stopping
    as soon as the budget is passed."""
    if resources is None or depth > 2:
        return 0
    try:
        xobjs = resources.get_object().get("/XObject")
    except Exception:  # noqa: BLE001
        return 0
    if not xobjs:
        return 0
    n = 0
    for ref in xobjs.get_object().values():
        xo = ref.get_object()
        if xo.get("/Subtype") != "/Form":
            continue
        n += len(xo.get_data())
        if n > budget:
            return n
        n += _xobject_bytes(xo.get("/Resources"), budget - n, depth + 1)
    return n


def resume_lines(text: str) -> list[str]:
    out = []
    for line in (text or "").splitlines():
        try:
            s = _clean(re.sub(r"^[\s\-•*●▪–>]+", "", line))
        except OnboardError:
            continue
        if len(s) >= 4 and s not in out:
            out.append(s)
        if len(out) >= RESUME_MAX_LINES:
            break
    return out


_NUMS = r"\d{1,2}(?:\s*(?:-|to|–)\s*\d{1,2})?"
_CONFIRM = re.compile(
    rf"^\s*(?:ok(?:ay)?[,.]?\s+|yes[,.]?\s+)?(?:please\s+)?(?:save|keep|add|use)\s+"
    rf"(?:(?:lines?|numbers?|#)\s*)?(?P<what>all(?:\s+of\s+them)?|{_NUMS}"
    rf"(?:\s*(?:,|and|&|,\s*and)\s*#?{_NUMS})*)\s*(?:please)?\s*[.!]?\s*$",
    re.I,
)


def confirmed_numbers(text: str, n_lines: int) -> list[int] | None:
    """Line numbers (1-based) when ``text`` is an explicit confirmation and nothing else:
    "save 1, 3-4", "save lines 2 and 5", "save all". Anything else confirms nothing."""
    m = _CONFIRM.match(_fold_keep_case(text or ""))
    if m is None:
        return None
    what = m.group("what").lower()
    if what.startswith("all"):
        return list(range(1, n_lines + 1))
    nums = []
    for a, b in re.findall(r"(\d{1,2})(?:\s*(?:-|to|–)\s*(\d{1,2}))?", what):
        lo, hi = int(a), int(b or a)
        if hi - lo > RESUME_MAX_LINES:
            return None
        nums += list(range(lo, hi + 1))
    if any(not 1 <= n <= n_lines for n in nums):
        return None
    return list(dict.fromkeys(nums)) or None
