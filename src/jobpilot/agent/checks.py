"""Deterministic checks a draft must pass before ``create_draft`` may run.

Failures go back to the model as an ``is_error`` tool result; nothing is written.
Everything here is an ALLOW-LIST, not an attempt to understand free text:

* times/dates: the only ones allowed are exact copies of slot strings that
  ``find_free_slots`` returned in this task (re-checked against the calendar). Those
  strings are masked, and anything time-like left over rejects the draft;
* links/domains, money amounts and phone numbers must appear verbatim (whole token) in
  the thread;
* recipients must be in the From/To/Cc/Reply-To headers of this thread, never the user;
* no placeholders ([Name], {company}, <date>, ___, NAME, TBD, XX ...).

Facts the USER stated (profile.toml, answers to ``ask_user``) are allow-listed the same
way: their links/amounts may appear (the caller adds them to ``thread_text``), and the
date/time words they contain (a start date the user gave) may appear
(``allowed_time_words``). Nothing else time-like is allowed.

:func:`find_times` parses only the slot strings JobPilot itself generates (a self-check
that each one reads back as the interval it was made from).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from jobpilot.calendar.base import CalendarProvider
from jobpilot.mail.mime import parse_addresses
from jobpilot.tracker.companies import canonical_address

# Unambiguous abbreviations only; IST/BST-style collisions are refused, not guessed.
TZ_ABBR = {
    "PT": "America/Los_Angeles", "PST": "America/Los_Angeles", "PDT": "America/Los_Angeles",
    "MT": "America/Denver", "MST": "America/Denver", "MDT": "America/Denver",
    "CT": "America/Chicago", "CST": "America/Chicago", "CDT": "America/Chicago",
    "ET": "America/New_York", "EST": "America/New_York", "EDT": "America/New_York",
    "UTC": "UTC", "GMT": "UTC", "CET": "Europe/Berlin", "CEST": "Europe/Berlin",
    "JST": "Asia/Tokyo", "SGT": "Asia/Singapore", "AEST": "Australia/Sydney",
    "AEDT": "Australia/Sydney", "HKT": "Asia/Hong_Kong",
}  # fmt: skip
TZ_WORDS = {
    "pacific": "America/Los_Angeles", "mountain": "America/Denver",
    "central": "America/Chicago", "eastern": "America/New_York",
}  # fmt: skip
AMBIGUOUS_TZ = {"IST", "BST", "AST", "CST6", "SST", "ADT"}
MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
)}  # fmt: skip
WEEKDAYS = {d: i for i, d in enumerate(("mon", "tue", "wed", "thu", "fri", "sat", "sun"))}

_AP = r"[ap]\.?\s?m\b\.?"
TIME_RE = re.compile(
    rf"""(?<![\w:./-])
    (?P<h1>\d{{1,2}})(?::(?P<m1>[0-5]\d))?\s*(?P<ap1>{_AP})?
    (?:\s*(?:-|–|—|to|until)\s*
       (?P<h2>\d{{1,2}})(?::(?P<m2>[0-5]\d))?\s*(?P<ap2>{_AP})?)?
    (?![\w:])
    (?:\s*\(?\s*(?P<tz>[A-Z][A-Za-z_]+/[A-Za-z_]+(?:/[A-Za-z_]+)?|[A-Za-z]{{2,8}})\b
       (?:\s+time)?)?""",
    re.X | re.I,
)
_MON = r"(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_WD = r"(?P<wd>mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)[a-z]*\.?"
DATE_RE = re.compile(
    rf"""\b(?:
      (?:{_WD},?\s+)?{_MON}\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<year>\d{{4}}))?
    | (?:(?P<wd2>mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)[a-z]*\.?,?\s+)?
      (?P<nm>\d{{1,2}})/(?P<nd>\d{{1,2}})(?:/(?P<ny>\d{{2,4}}))?
    | (?P<wd3>monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|
              thu|thur|thurs|fri|sat|sun)\.?
    | (?P<rel>today|tomorrow)
    )\b""",
    re.X | re.I,
)
PLACEHOLDER_RE = re.compile(
    r"_{3,}"
    r"|\((?:insert|your|recipient|company|name|role|date|time|first|last)\b[^)\n]{0,40}\)"
    r"|\[[^\]\n]{0,60}\]|\{[^}\n]{0,60}\}"
    r"|<(?![\w.+-]+@[\w.-]+>)[^<>\n]{1,60}>"
    r"|\b(?:TBD|TBA|TODO|FIXME)\b|\bX{2,}\b|\?\?\?|lorem ipsum",
    re.I,
)
PLACEHOLDER_CAPS_RE = re.compile(
    r"\b(?:NAME|FIRST_?NAME|COMPANY|ROLE|TITLE|POSITION|DATE|TIME|RECIPIENT|LINK)\b"
)
_TIME_WORDS = (
    r"noon|midnight|mornings?|afternoons?|evenings?|tonight|today|tomorrow|yesterday|"
    r"weekends?|anytime|any\s+time|all[\s-]+day|eod|eow|cob|end\s+of\s+(?:the\s+)?(?:day|week)|"
    r"tmrw|tmw|tmr|2moro|tmrrw|tonite|arvo|wknd|wk|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"january|february|march|april|june|july|august|september|october|november|december"
)
TIME_LIKE_RE = re.compile(
    rf"""\d\s*(?:[ap]\.?\s?m\b\.?)            # 3pm, 2.30 pm, 10 a.m.
    |\d\s*o['’]?\s?clock
    |\b\d{{1,2}}\s?h(?:\s?\d{{2}})?\b          # 14h30, 9h
    |\d\s*:\s*\d                             # 10:00, 9 : 30
    |\b(?:{_TIME_WORDS})s?\b
    |\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\.?\s+\d{{1,2}}\b
    |\b\d{{1,2}}(?:st|nd|rd|th)\b
    |\b\d{{4}}-\d{{1,2}}-\d{{1,2}}
    |\b\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?\b
    """,
    re.X | re.I,
)
RELATIVE_TIME_RE = re.compile(
    r"""\b(?:later|earlier)\b(?!\s+(?:note|email|message|thread|reply|conversation|point|
        question)s?\b)  # "my earlier note" is not a time
    |\b(?:next|following|same|this|coming)\s+(?:day|week|time|month|morning|afternoon|
        evening|night|weekend|hour|slot)s?\b
    |\b(?:in|within|after)\s+(?:\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|
        twelve|a\s+few|a\s+couple(?:\s+of)?|couple\s+of|several)\s+
        (?:minutes?|mins?|hours?|hrs?|days?|weeks?)\b
    |\b(?:half|quarter)\s+(?:past|to|after)\b
    |\bday\s+(?:after|before)\b
    |\bo\s?['\u2019]?\s?clock\b
    |\b(?:at|or|around|by|from|until|till)\s+\d{3,4}\b(?![-.\s]?\d)  # not a phone number
    |\b\d{1,2}\s+(?:sharp|ish)\b|\b\d{1,2}-ish\b
    """,
    re.X | re.I,
)
# Lookalikes a model (or an attacker quoting text) could use to dodge the patterns.
_CONFUSABLES = str.maketrans({
    "\u2236": ":", "\ua789": ":", "\u02f8": ":", "\u0589": ":", "\u05c3": ":",
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c",
    "\u0443": "y", "\u0445": "x", "\u043c": "m", "\u0442": "t", "\u043a": "k",
    "\u043d": "h", "\u0432": "b", "\u0456": "i", "\u0410": "A", "\u0412": "B",
    "\u0415": "E", "\u041a": "K", "\u041c": "M", "\u041d": "H", "\u041e": "O",
    "\u0420": "P", "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u03bf": "o",
    "\u03b1": "a", "\u03c1": "p", "\u03c4": "t", "\u039f": "O", "\u0391": "A",
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
    "\u00a0": " ", "\u202f": " ", "\u2009": " ",
})  # fmt: skip
_INVISIBLE = re.compile(r"[\u200b-\u200f\u2060\u2063\ufeff\u00ad]")


def fold_confusables(text: str) -> str:
    """NFKC (full-width digits/colon -> ASCII) plus a lookalike map (Cyrillic/Greek
    letters, ratio and modifier colons, odd dashes/spaces); invisible characters go."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text).translate(_CONFUSABLES))


WEEKDAY_ABBR_RE = re.compile(r"\b(?:Mon|Tues?|Wed|Thu(?:rs?)?|Fri|Sat|Sun)\b\.?")
# "at 3", "around 4", "between 2 and 4": a bare hour after a time preposition.
BARE_HOUR_RE = re.compile(
    r"\b(?:at|around|by|until|till|before|after|from|between)\s+(\d{1,2})(?!\d)(?![%.,]\d)", re.I
)
_HOUR_FOLLOWERS = {"and", "or", "to", "ish", "pst", "pdt", "est", "edt", "cst", "cdt", "mst",
                   "mdt", "utc", "gmt", "pt", "et", "ct", "mt", "your", "my", "the"}  # fmt: skip
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
DOMAIN_RE = re.compile(
    r"(?<![\w@.-])(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?::\d+)?(?:/[^\s<>()\"'\]]*)?(?![\w@-])",
    re.I,
)
AMOUNT_RE = re.compile(
    r"""[$€£¥₹]\s?\d[\d,.]*\s?[kmb]?\b | [$€£¥₹]
    |\b(?:USD|EUR|GBP|INR|JPY|CAD|AUD|CHF|CNY|SGD|Rs\.?)\b(?:\s?\d[\d,.]*\s?[km]?\b)?
    |\b\d[\d,.]*\s?(?:k|m|mm|lpa|lakhs?|crores?|dollars|euros|rupees|bucks)\b
    """,
    re.X | re.I,
)
PHONE_RE = re.compile(r"(?<![\w])\+?\d[\d\s().-]{5,}\d(?![\w])")


def zone_label(dt: datetime) -> str:
    """How JobPilot writes ``dt``'s zone so :func:`find_times` reads it back exactly:
    a known abbreviation when it means the same offset, else the IANA name."""
    abbr = dt.tzname() or ""
    if abbr in TZ_ABBR and ZoneInfo(TZ_ABBR[abbr]).utcoffset(dt) == dt.utcoffset():
        return abbr
    return getattr(dt.tzinfo, "key", None) or "UTC"


def slot_text(start: datetime, end: datetime, tz: ZoneInfo) -> str:
    """e.g. ``Tue Oct 29, 10:00 AM - 10:30 AM PDT``."""
    s, e = start.astimezone(tz), end.astimezone(tz)

    def clock(d: datetime) -> str:
        return d.strftime("%I:%M %p").lstrip("0")

    return f"{s:%a %b} {s.day}, {clock(s)} - {clock(e)} {zone_label(s)}"


STALL_PHRASES = re.compile(
    r"(?i)\b(?:that(?:'|\u2019)?s|that is) a (?:good|great|fair) question\b"
    r"|\bI appreciate (?:the|your) question\b"
    r"|\bI(?:'|\u2019)?d (?:like|love|want) to give you (?:an? )?(?:accurate|thoughtful|"
    r"considered|complete|proper)\b"
    r"|\bgrateful and excited\b"
    r"|\bthank(?:s| you) for considering my application\b"
)


def stall_phrases(body: str) -> list[str]:
    """Stock assistant lines the owner's labels failed (8 of 20 drafts, 2026-11-02)."""
    found = list(dict.fromkeys(m.group(0) for m in STALL_PHRASES.finditer(body)))
    return [f"sounds like an assistant: {', '.join(repr(f) for f in found[:3])}. Write it the "
            "way a busy person would: open with the point, at most one thank-you"] if found else []


def one_zone(body: str, offered_slots: dict) -> str:
    """A slot offered in both zones, "Wed Oct 28, 9:45 AM - 10:15 AM PDT (Wed Oct 28, 12:45
    PM - 1:15 PM EDT)", reads as written by a machine (judge labels, 2026-11-02). Keep
    only the recipient's zone, the part in parentheses, which is itself an offered slot
    for the same interval. Runs after the checks; the model never sees the result."""
    for text, interval in offered_slots.items():
        m = re.fullmatch(r"(.+?) \((.+)\)", text)
        if m and text in body and offered_slots.get(m.group(2)) == interval:
            body = body.replace(text, m.group(2))
    return body


@dataclass(frozen=True)
class TimeMention:
    text: str
    start: datetime  # UTC
    end: datetime  # UTC
    tz: str


def _wd_index(token: str | None) -> int | None:
    return WEEKDAYS.get(token.lower()[:3]) if token else None


def _resolve_date(m: re.Match, today: date) -> tuple[date | None, str | None]:
    """(date, error) for one DATE_RE match, interpreted relative to ``today``."""
    g = m.groupdict()
    if g["rel"]:
        return today + timedelta(days=1 if g["rel"].lower() == "tomorrow" else 0), None
    if g["wd3"]:
        wd = _wd_index(g["wd3"])
        return today + timedelta(days=(wd - today.weekday()) % 7), None
    if g["mon"]:
        month, day, year = MONTHS[g["mon"].lower()[:3]], int(g["day"]), g["year"]
        wd = _wd_index(g["wd"])
    else:
        month, day, year = int(g["nm"]), int(g["nd"]), g["ny"]
        wd = _wd_index(g["wd2"])
        if year and len(year) == 2:
            year = "20" + year
    candidates = [int(year)] if year else [today.year, today.year + 1]
    for y in candidates:
        try:
            d = date(y, month, day)
        except ValueError:
            return None, f"{m.group(0)!r} is not a real date"
        if year or d >= today - timedelta(days=1):
            if wd is not None and d.weekday() != wd:
                return None, f"{m.group(0)!r}: that date is not a {m.group(0).split()[0]}"
            return d, None
    return None, f"cannot place {m.group(0)!r}"  # pragma: no cover


def _clock(h: str, mm: str | None, ap: str | None) -> tuple[int, int] | None:
    hour, minute = int(h), int(mm or 0)
    if ap:
        if not 1 <= hour <= 12:
            return None
        pm = ap.lower().startswith("p")
        hour = hour % 12 + (12 if pm else 0)
    elif hour > 23:
        return None
    return hour, minute


def find_times(
    body: str, *, now: datetime, default_tz: ZoneInfo, default_minutes: int = 30
) -> tuple[list[TimeMention], list[str]]:
    """Every clock time in ``body`` as a concrete interval, plus errors for any time
    that cannot be pinned down (no date on its line, ambiguous AM/PM or zone)."""
    mentions: list[TimeMention] = []
    errors: list[str] = []
    for line in body.splitlines():
        line_dates = list(DATE_RE.finditer(line))
        for t in TIME_RE.finditer(line):
            g = t.groupdict()
            if not (g["m1"] or g["ap1"] or g["m2"] or g["ap2"]):
                continue  # a bare number ("2-3 options", "Oct 29"), not a clock time
            if any(d.start() <= t.start() < d.end() for d in line_dates):
                continue  # part of a date like 10/29
            text = t.group(0).strip()
            tz_name, tok = None, g["tz"]
            if tok:
                if tok.upper() in AMBIGUOUS_TZ and tok.isupper():
                    errors.append(f"{text!r}: time zone {tok} is ambiguous; use PT, ET, "
                                  "UTC or an IANA name such as Asia/Kolkata")  # fmt: skip
                    continue
                if "/" in tok:
                    try:
                        tz_name = ZoneInfo(tok).key
                    except (KeyError, ValueError):
                        errors.append(f"{text!r}: unknown time zone {tok}")
                        continue
                elif tok.isupper() and tok in TZ_ABBR:
                    tz_name = TZ_ABBR[tok]
                elif tok.lower() in TZ_WORDS:
                    tz_name = TZ_WORDS[tok.lower()]
            tz = ZoneInfo(tz_name) if tz_name else default_tz
            ap1, ap2 = g["ap1"], g["ap2"]
            if g["h2"] is not None:
                ap1 = ap1 or ap2
                ap2 = ap2 or ap1
            if not (ap1 or (g["h1"].startswith("0") or int(g["h1"]) >= 13 or int(g["h1"]) == 0)):
                errors.append(f"{text!r}: add AM/PM (or use 24-hour time like 14:00)")
                continue
            c1 = _clock(g["h1"], g["m1"], ap1)
            c2 = _clock(g["h2"], g["m2"], ap2) if g["h2"] is not None else None
            if c1 is None or (g["h2"] is not None and c2 is None):
                errors.append(f"{text!r} is not a valid time")
                continue
            before = [d for d in line_dates if d.end() <= t.start()]
            after = [d for d in line_dates if d.start() >= t.end()]
            dm = before[-1] if before else (after[0] if after else None)
            if dm is None:
                errors.append(f"{text!r}: no date on the same line, so it cannot be checked "
                              "against the calendar")  # fmt: skip
                continue
            today = now.astimezone(tz).date()
            day, err = _resolve_date(dm, today)
            if err:
                errors.append(err)
                continue
            start = datetime.combine(day, time(*c1), tzinfo=tz)
            if c2 is not None:
                end = datetime.combine(day, time(*c2), tzinfo=tz)
                if end <= start and g["ap2"] and not g["ap1"]:
                    # "11:30 - 12:30 PM": the shared meridiem was wrong for the start
                    alt = _clock(g["h1"], g["m1"], "am" if ap1.lower().startswith("p") else "pm")
                    start = datetime.combine(day, time(*alt), tzinfo=tz)
                if end <= start and g["ap1"] and g["ap2"] and end + timedelta(days=1) > start:
                    end += timedelta(days=1)  # "11:30 PM - 12:00 AM": crosses midnight
                if end <= start:
                    errors.append(f"{text!r}: the range ends before it starts")
                    continue
            else:
                end = start + timedelta(minutes=default_minutes)
            mentions.append(TimeMention(text, start.astimezone(UTC), end.astimezone(UTC),
                                        tz.key))  # fmt: skip
    return mentions, errors


def addresses_in(values) -> set[str]:
    out = set()
    for v in values:
        for _, addr in parse_addresses(v or ""):
            if addr and "@" in addr:
                out.add(canonical_address(addr))
    return out


def _token_set(regex: re.Pattern, text: str) -> set[str]:
    return {m.group(0).rstrip(".,;:!?").lower() for m in regex.finditer(text)}


def _in_thread_verbatim(token: str, thread_lower: str) -> bool:
    """Whole-token match, tolerant only of whitespace differences inside the token."""
    chars = [re.escape(c) for c in token.lower() if not c.isspace()]
    pattern = r"\s*".join(chars)
    return bool(re.search(rf"(?<![\w.,]){pattern}(?![\w])", thread_lower))


def time_like_leftovers(text: str) -> list[str]:
    """Time/date-looking fragments in ``text`` (slot strings already masked out)."""
    found = [m.group(0).strip() for m in TIME_LIKE_RE.finditer(text)]
    found += [" ".join(m.group(0).split()) for m in RELATIVE_TIME_RE.finditer(text)]
    found += [m.group(0) for m in WEEKDAY_ABBR_RE.finditer(text)]
    for m in BARE_HOUR_RE.finditer(text):
        rest = text[m.end() :].lstrip()
        word = re.match(r"[A-Za-z]+", rest)
        if word and len(word.group(0)) >= 3 and word.group(0).lower() not in _HOUR_FOLLOWERS:
            continue  # "at 3 companies", "after 2 rounds": a count, not a time
        found.append(m.group(0))
    return found


def user_time_words(*texts: str) -> frozenset[str]:
    """The time/date fragments inside text the user wrote themselves (their profile's
    start date, their answers): a draft may repeat exactly these."""
    return frozenset(
        " ".join(x.lower().split())
        for t in texts
        if t
        for x in time_like_leftovers(fold_confusables(t))
    )


def check_draft(
    *,
    body: str,
    to: list[str],
    cc: list[str],
    allowed_recipients: set[str],
    self_addresses: set[str],
    thread_text: str,
    calendar: CalendarProvider,
    now: datetime,
    kind: str,
    offered_slots: dict[str, tuple[datetime, datetime]] | None = None,
    allowed_time_words: set[str] | frozenset[str] = frozenset(),
) -> list[str]:
    """All problems with a proposed draft (empty = OK to create). ``allowed_time_words``:
    time-like fragments (lower-cased, see :func:`user_time_words`) the user stated."""
    offered_slots = offered_slots or {}
    errors: list[str] = []
    if not body.strip():
        errors.append("the body is empty")
    if len(body) > 5000:
        errors.append("the body is too long (over 5000 characters)")

    # -- recipients: headers of this thread only, never the user ----------------------
    allowed = {canonical_address(a) for a in allowed_recipients}
    mine = {canonical_address(a) for a in self_addresses}
    if not to:
        errors.append("no recipient")
    for raw in [*to, *cc]:
        parsed = addresses_in([raw])
        if not parsed:
            errors.append(f"{raw!r} is not an email address")
        for addr in parsed:
            if addr in mine:
                errors.append(f"{addr} is the user's own address")
            elif addr not in allowed:
                errors.append(f"{addr} is not in the From/To/Cc/Reply-To of this thread")

    # -- slot strings: the only allowed times; mask them, then look for any other ------
    used: dict[str, tuple[datetime, datetime]] = {}
    # Fold lookalikes first, so a full-width "14:30" or a Cyrillic "pm" is still seen.
    masked = fold_confusables(body)
    for text in sorted(offered_slots, key=len, reverse=True):
        if text in masked:
            used[text] = offered_slots[text]
            masked = masked.replace(text, " SLOTMASK ")
    leftovers = [x for x in time_like_leftovers(masked)
                 if " ".join(x.lower().split()) not in allowed_time_words]  # fmt: skip
    if leftovers:
        shown = ", ".join(repr(x) for x in dict.fromkeys(leftovers))
        errors.append(
            f"time or date words outside the slot text: {shown}. The only times you may "
            "write are slot strings exactly as find_free_slots returned them; do not write "
            "any other date, day or time words"
        )
    intervals = set(used.values())
    if intervals:
        lo = min(a for a, _ in intervals) - timedelta(hours=1)
        hi = max(b for _, b in intervals) + timedelta(hours=1)
        busy = calendar.busy_intervals(lo, hi)
        for text, (a, b) in used.items():
            if a <= now:
                errors.append(f"slot {text!r} is in the past")
            elif any(x.start < b and x.end > a for x in busy):
                errors.append(f"slot {text!r} is no longer free in the user's calendar")
    if kind == "reply_schedule" and not 2 <= len(intervals) <= 3:
        errors.append(f"a scheduling reply must propose 2 or 3 slots from find_free_slots; "
                      f"found {len(intervals)}")  # fmt: skip

    # -- placeholders --------------------------------------------------------------------
    for m in [*PLACEHOLDER_RE.finditer(masked), *PLACEHOLDER_CAPS_RE.finditer(masked)]:
        errors.append(f"placeholder text {m.group(0)!r}; write around unknown values instead")

    # -- addresses, links, amounts, phones must be verbatim in the thread ---------------
    for m in EMAIL_RE.finditer(masked):
        addr = canonical_address(m.group(0).rstrip("."))
        if addr not in allowed and addr not in mine:
            errors.append(f"address {m.group(0)!r} is not a participant in this thread")
    no_emails = EMAIL_RE.sub(" ", masked)
    thread_domains = _token_set(DOMAIN_RE, EMAIL_RE.sub(" ", thread_text))
    for tok in sorted(_token_set(DOMAIN_RE, no_emails)):
        if tok not in thread_domains:
            errors.append(f"link or domain {tok!r} does not appear in the thread; never "
                          "invent links")  # fmt: skip
    compact = thread_text.lower()
    for m in AMOUNT_RE.finditer(no_emails):
        if not _in_thread_verbatim(m.group(0).strip(), compact):
            errors.append(f"amount {m.group(0).strip()!r} does not appear in the thread; "
                          "never invent numbers")  # fmt: skip
    for m in PHONE_RE.finditer(no_emails):
        if len(re.sub(r"\D", "", m.group(0))) >= 7 and not _in_thread_verbatim(m.group(0), compact):
            errors.append(f"number {m.group(0)!r} does not appear in the thread")
    return errors
