"""Classify a form control (a descriptor read from the page) without a browser.

``classify(desc, names)`` says what a control is: a standard field we fill (``fill``), an
open-ended question we leave empty for the co-writer (``open``), or something we leave
for the user with a reason (``leave``). ``names`` is the adapter's exact ``name``/``id``
map (Greenhouse ``first_name``, Lever ``urls[LinkedIn]``, Ashby ``_systemfield_email``);
the generic fallback is label matching.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STANDARD_KEYS = (
    "first_name", "last_name", "full_name", "email", "phone", "location", "school",
    "current_company", "linkedin", "github", "portfolio", "website", "resume",
)  # fmt: skip


@dataclass(frozen=True)
class Classification:
    action: str  # "fill" | "open" | "leave"
    key: str = ""  # canonical key for "fill"; open-question kind for "open"
    reason: str = ""  # for "leave"


def norm(text: str) -> str:
    text = (text or "").replace(" ", " ").replace("*", " ")
    text = re.sub(r"\((?:required|optional)\)", " ", text, flags=re.I)
    return " ".join(text.split()).strip().strip(":").strip().lower()


# Never filled by us, whatever the profile says: these are the user's to answer.
_SENSITIVE = re.compile(
    r"gender|\brace\b|ethnic|hispanic|latin[oax]|veteran|disabilit|sexual orientation|"
    r"pronoun|transgender|lgbt|date of birth|birth ?date|\bage\b|social security|\bssn\b|"
    r"religio|marital|criminal|conviction|salary|compensation|pay expectation"
)
_CONSENT = re.compile(r"\bagree|consent|acknowledg|certif|attest|terms|privacy|policy|"
                      r"i understand|i confirm|accurate and complete")  # fmt: skip
_AUTH = re.compile(r"authori[sz]|sponsor|visa|citizen|right to work|eligible to work|clearance")
_RELOCATE = re.compile(r"relocat|commut|willing|open to|on-?site|in-?office|hybrid")
# Strong openers are always open questions; weak ones ("What is your email?") are a
# standard field when the label names one.
_STRONG_QUESTION = re.compile(
    r"^(why|how|describe|tell|explain|share|please (describe|tell|explain|share|provide|"
    r"list|give)|in (a few|\d+) (words|sentences)|give us|walk us|anything else|briefly|"
    r"when have|have you ever)\b"
)
_WEAK_QUESTION = re.compile(r"^(what|which|is there|do you have any)\b")
_COVER = re.compile(r"cover letter|letter of (interest|motivation)")
_ADDITIONAL = re.compile(r"additional information|anything else|additional comments|"
                         r"^comments$|^message( to the hiring team)?$")  # fmt: skip

# label regexes, most specific first; matched only against short labels (a long label is
# a question even when it mentions "LinkedIn" or "location")
_LABEL_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("linkedin", re.compile(r"linked ?in")),
    ("github", re.compile(r"git ?hub")),
    ("portfolio", re.compile(r"portfolio")),
    ("resume", re.compile(r"r[eé]sum[eé]|\bcv\b|curriculum vitae")),
    ("first_name", re.compile(r"\b(first|given) ?name\b|\bforename\b")),
    ("last_name", re.compile(r"\b(last|family|sur) ?name\b|\bsurname\b")),
    ("full_name", re.compile(r"^(your |full |legal |full legal )?name$|^name \(first and last\)$")),
    ("email", re.compile(r"e-?mail")),
    ("phone", re.compile(r"phone|mobile|cell\b|telephone|contact number")),
    ("school", re.compile(r"school|university|college|alma mater|institution")),
    ("current_company", re.compile(r"current (company|employer)|^(company|employer|"
                                   r"organi[sz]ation)$")),  # fmt: skip
    ("location", re.compile(r"^((what is|what's) )?(your )?(current )?(location|city|"
                            r"city, state|home city)( \(city\))?\??$|"
                            r"^where are you (currently )?(located|based)\??$|"
                            r"^(current )?(city|location) of residence$")),  # fmt: skip
    ("website", re.compile(r"website|personal (site|url|page)|\bblog\b|^(other )?(url|link)s?$|"
                           r"^other website")),  # fmt: skip
)
_AUTOCOMPLETE = {
    "given-name": "first_name", "family-name": "last_name", "name": "full_name",
    "email": "email", "tel": "phone", "tel-national": "phone", "organization": "current_company",
    "address-level2": "location", "url": "website",
}  # fmt: skip


def _label_key(label: str) -> str:
    if len(label) > 60:
        return ""
    for key, rx in _LABEL_RULES:
        if rx.search(label):
            if key == "first_name" and "preferred" in label:
                return ""
            return key
    return ""


def classify(desc: dict, names: dict[str, str] | None = None) -> Classification:
    names = names or {}
    tag = (desc.get("tag") or "").lower()
    ctype = (desc.get("type") or "").lower()
    label = norm(desc.get("label") or "")
    if desc.get("disabled") or desc.get("readonly"):
        return Classification("leave", reason="read-only on the page")
    # exact adapter names beat everything (they are the ATS's own field names)
    for attr in ("name", "id"):
        key = names.get(desc.get(attr) or "")
        if key:
            if key.startswith("open:"):
                return Classification("open", key=key[5:])
            return Classification("fill", key=key)
    if _SENSITIVE.search(label):
        return Classification("leave", reason="voluntary / sensitive: left for you")
    if ctype in ("checkbox", "radio"):
        if _CONSENT.search(label):
            return Classification("leave", reason="consent: yours to tick")
        return Classification("leave", reason="needs your choice")
    if _AUTH.search(label):
        return Classification("leave", reason="work authorization: yours to answer")
    if ctype == "file":
        if _COVER.search(label):
            return Classification("leave", reason="cover letter file: attach it yourself")
        key = _label_key(label)
        if key == "resume" or re.search(r"resume|cv", (desc.get("name") or "") + " " +
                                        (desc.get("id") or ""), re.I):  # fmt: skip
            return Classification("fill", key="resume")
        return Classification("leave", reason="file upload: attach it yourself")
    if tag == "textarea":
        if _COVER.search(label):
            return Classification("open", key="cover_letter")
        if _ADDITIONAL.search(label):
            return Classification("open", key="additional_info")
        key = _label_key(label)
        if key in ("location",) and len(label) < 40:
            return Classification("fill", key=key)
        return Classification("open", key="question")
    if desc.get("combobox") and tag == "input" and not _label_key(label):
        # react-select style pickers (Greenhouse renders every select this way)
        return Classification("leave", reason="needs your choice (pick from the list)")
    if _RELOCATE.search(label) and "?" in label:
        return Classification("leave", reason="needs your answer")
    if _STRONG_QUESTION.search(label) or len(label) > 80 or (
        (_WEAK_QUESTION.search(label) or label.endswith("?")) and not _label_key(label)
    ):
        if tag == "select":
            return Classification("leave", reason="needs your choice")
        return Classification("open", key="question")
    key = _label_key(label)
    if not key:
        ac = (desc.get("autocomplete") or "").lower().split()
        key = _AUTOCOMPLETE.get(ac[-1], "") if ac else ""
    if not key and ctype == "email":
        key = "email"
    if not key and ctype == "tel":
        key = "phone"
    if not key:
        # placeholder / name as a last resort ("you@example.com", name="phone")
        hint = norm(" ".join(str(desc.get(k) or "") for k in ("placeholder", "name", "id")))
        hint = re.sub(r"[_\-\[\]]+", " ", hint)
        key = _label_key(hint) if hint else ""
    if key == "resume":  # a text box called "resume": paste-your-resume area
        return Classification("leave", reason="resume text box: attach the file instead")
    if not key:
        if tag == "select":
            return Classification("leave", reason="needs your choice")
        return Classification("leave", reason="unrecognized field")
    return Classification("fill", key=key)


def pick_option(options: list[dict], value: str) -> str | None:
    """The option value to select for ``value`` (exact text, then contains), or None."""
    v = norm(value)
    if not v:
        return None
    texts = [(o.get("value", ""), norm(o.get("text", ""))) for o in options]
    for val, text in texts:
        if text == v:
            return val
    for val, text in texts:
        if text and val and (v in text or text in v) and len(text) > 3:
            return val
    return None
