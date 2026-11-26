"""The owner's sent mail -> owner-written text only, deduped, split by thread.

Pipeline (:func:`extract`):

1. List the owner's sent messages (``in:sent`` by default) through a provider used
   read-only by code path (``search`` / ``get_thread`` only), via any
   :class:`~jobpilot.mail.base.MailProvider`, then read each thread once (the message
   the owner replied to is the context).
2. Keep a message only when the owner wrote it: From is one of the owner's addresses,
   it carries SENT (not DRAFT), and it is not calendar/auto mail.
3. :func:`clean_body`: quoted history is already split off by the MIME parser
   (``Message.body_text``); this also cuts forwarded blocks, signature blocks (``-- ``,
   "Sent from my ...", trailing contact lines: phone, URL, address, the owner's full-name
   line) and drops interleaved inline replies. The sign-off ("thanks, sam") is kept: it
   is part of the voice.
4. :func:`dedupe`: exact duplicates after normalising names/numbers/addresses, then
   near-duplicates (word 5-shingle Jaccard >= 0.8: the same template sent to several
   recruiters). The earliest copy of each cluster is kept, so no template can sit in
   both train and test.
5. :func:`split`: by thread id (seeded hash), 80/10/10 -> train/valid/test.

Intent is derived from the thread: ``cold_outreach`` (owner wrote first), ``follow_up``
(the owner's previous message is unanswered) or ``reply``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass

from jobpilot.mail.models import Message, Thread

SEED = "owner-voice-20261102"
SPLITS = (("train", 0.8), ("valid", 0.1), ("test", 0.1))
MIN_WORDS = 4
MAX_CHARS = 3000
MAX_CONTEXT_CHARS = 1200
NEAR_DUP = 0.8

_FORWARD = re.compile(r"^\s*(?:-{2,}\s*Forwarded message\s*-{2,}|Begin forwarded message:|"
                      r"-{2,}\s*Original Message\s*-{2,})", re.I | re.M)  # fmt: skip
# "On <date> <name> <addr>\nwrote:" when the client wrapped the attribution (the MIME
# splitter only knows the one-line form); a narrow no-break space is common in the date.
_ATTRIB_WRAPPED = re.compile(r"^\s*(?:On|Le|Am|El)\s[^\n]{4,240}(?:\n[^\n]{0,240}){0,2}?"
                             r"\s(?:wrote|a écrit|schrieb|escribió)\s*:", re.M)  # fmt: skip
# open-tracking / mail-tool footers (Mailtrack, Mailsuite, Superhuman, ...) and image stubs
_TRACKER = re.compile(r"^.*(?:mailtrack|mailsuite|sender notified by).*$|"
                      r"^\s*(?:sent with superhuman|sent via \w+\s*$|\[image:)", re.I | re.M)  # fmt: skip
_SIG_DELIM = re.compile(r"^-- ?$|^—$|^_{3,}$", re.M)
_MOBILE = re.compile(r"^\s*(?:Sent from my \w+|Sent from (?:Outlook|Mail|Gmail|Yahoo)\b|"
                     r"Get Outlook for \w+)", re.I | re.M)  # fmt: skip
_CONTACT = re.compile(
    r"(?:\+?\d[\d\s().-]{7,}\d)|https?://|www\.|\b[\w.-]+\.(?:com|dev|io|me|org|edu|ai)\b|"
    r"linkedin|github\.com|@\w|\s\|\s", re.I)  # fmt: skip
_AUTO_SUBJECT = re.compile(r"^\s*(?:Accepted|Declined|Tentative|Invitation|Updated invitation|"
                           r"Canceled event|Cancelled event|Automatic reply|Out of office)\b",
                           re.I)  # fmt: skip
_JOB = re.compile(
    r"\b(?:role|position|job|opening|interview|recruit\w*|hiring|application|applied|resume|"
    r"cv|offer|team|opportunit\w+|intern\w*|referr\w*|coffee chat|chat|call|engineer\w*|"
    r"candidate|onsite|take-home|portfolio|startup)\b", re.I)  # fmt: skip


@dataclass
class VoiceRow:
    id: str
    thread_id: str
    intent: str  # cold_outreach | follow_up | reply
    subject: str
    to_name: str
    context: str  # the message replied to ("" for cold outreach / follow-up)
    text: str  # what the owner wrote, cleaned
    date: str
    brief: str = ""  # content-only brief (filled by dataset.add_briefs)

    def to_dict(self) -> dict:
        return asdict(self)


def clean_body(text: str, *, owner_names: Iterable[str] = ()) -> str | None:
    """Owner-written text only, or None when nothing of the owner's is left."""
    text = (text or "").replace("\r\n", "\n").strip()
    if m := _FORWARD.search(text):
        text = text[: m.start()]
    for rx in (_ATTRIB_WRAPPED, _TRACKER, _SIG_DELIM, _MOBILE):
        if m := rx.search(text):
            text = text[: m.start()]
    lines = text.rstrip().split("\n")
    if lines and sum(ln.lstrip().startswith(">") for ln in lines) > 0.3 * len(lines):
        return None  # interleaved inline reply: not a clean sample of the voice
    lines = [ln for ln in lines if not ln.lstrip().startswith(">")]
    names = {n.strip().lower() for n in owner_names if n and n.strip()}
    # trailing signature block: contact lines, and a full-name line directly above them
    while lines and (not lines[-1].strip() or _CONTACT.search(lines[-1])
                     or (lines[-1].strip().lower() in names and len(lines[-1].split()) > 1
                         and _has_contact_below(text, lines[-1]))):  # fmt: skip
        lines.pop()
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(ln.rstrip() for ln in lines)).strip()
    if len(out.split()) < MIN_WORDS:
        return None
    return out[:MAX_CHARS]


def _has_contact_below(full: str, line: str) -> bool:
    tail = full.split(line, 1)[-1]
    return bool(_CONTACT.search(tail))


def is_auto(m: Message) -> bool:
    return bool(_AUTO_SUBJECT.match(m.subject or "")) or "DRAFT" in m.labels


def job_related(row: VoiceRow) -> bool:
    return bool(_JOB.search(" ".join((row.subject, row.text, row.context))))


def _first_name(name: str, email: str) -> str:
    n = (name or "").strip().strip('"')
    if n:
        return n.split()[0]
    return (email or "").split("@")[0].split(".")[0].title()


def rows_from_thread(thread: Thread, owner: set[str], *, owner_names=()) -> list[VoiceRow]:
    """Every owner-written message of one thread, with its context and intent."""
    msgs = sorted(thread.messages, key=lambda m: m.date)
    out = []
    for i, m in enumerate(msgs):
        if m.from_email.lower() not in owner or is_auto(m) or m.parse_error:
            continue
        if m.labels and "SENT" not in m.labels:
            continue
        text = clean_body(m.body_text, owner_names=owner_names)
        if text is None:
            continue
        earlier = [x for x in msgs[:i] if "DRAFT" not in x.labels]
        prev = earlier[-1] if earlier else None
        if prev is None:
            intent, ctx = "cold_outreach", ""
        elif prev.from_email.lower() in owner:
            intent, ctx = "follow_up", ""
        else:
            intent = "reply"
            ctx = (clean_body(prev.body_text) or prev.body_text or "")[:MAX_CONTEXT_CHARS]
        to = m.to[0] if m.to else ""
        to_name = _first_name(prev.from_name, prev.from_email) if intent == "reply" else \
            _first_name("", to)  # fmt: skip
        out.append(VoiceRow(m.id, m.thread_id, intent, m.subject, to_name, ctx, text,
                            m.date.isoformat()))  # fmt: skip
    return out


# -- dedupe and split --------------------------------------------------------------------------

_NORM = [(re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), " EMAIL "), (re.compile(r"https?://\S+"), " URL "),
         (re.compile(r"\d+"), " N ")]  # fmt: skip


def normalise(text: str, names: Iterable[str] = ()) -> str:
    t = text
    for rx, rep in _NORM:
        t = rx.sub(rep, t)
    for n in names:
        if n and len(n) > 1:
            t = re.sub(rf"\b{re.escape(n)}\b", " NAME ", t, flags=re.I)
    t = re.sub(r"\b[A-Z][A-Za-z]+\b", "CAP", t)  # names, companies: template blasts collide
    t = re.sub(r"\bCAP(?:\W+CAP\b)+", "CAP", t)  # "Acme Robotics" and "Northwind" alike
    return " ".join(re.findall(r"\w+", t.lower()))


def shingles(text: str, k: int = 5) -> set[str]:
    w = text.split()
    return {" ".join(w[i:i + k]) for i in range(max(1, len(w) - k + 1))}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a or b else 1.0


def dedupe(rows: list[VoiceRow], threshold: float = NEAR_DUP) -> tuple[list[VoiceRow], dict]:
    """Earliest copy of every exact / near-duplicate cluster."""
    rows = sorted(rows, key=lambda r: r.date)
    kept: list[VoiceRow] = []
    seen_exact: set[str] = set()
    kept_sh: list[set[str]] = []
    exact = near = 0
    for r in rows:
        norm = normalise(r.text, [r.to_name])
        h = hashlib.sha256(norm.encode()).hexdigest()
        if h in seen_exact:
            exact += 1
            continue
        sh = shingles(norm)
        if any(jaccard(sh, k) >= threshold for k in kept_sh):
            near += 1
            continue
        seen_exact.add(h)
        kept_sh.append(sh)
        kept.append(r)
    return kept, {"exact_duplicates": exact, "near_duplicates": near}


def split_of(thread_id: str, seed: str = SEED) -> str:
    x = int(hashlib.sha256(f"{seed}:{thread_id}".encode()).hexdigest()[:8], 16) / 2**32
    acc = 0.0
    for name, share in SPLITS:
        acc += share
        if x < acc:
            return name
    return SPLITS[-1][0]


def split(rows: list[VoiceRow], seed: str = SEED) -> dict[str, list[VoiceRow]]:
    out: dict[str, list[VoiceRow]] = {name: [] for name, _ in SPLITS}
    for r in rows:
        out[split_of(r.thread_id, seed)].append(r)
    return out


def cross_split_overlap(parts: dict[str, list[VoiceRow]]) -> dict:
    """Threads in more than one split, and test/valid texts near-duplicating a train text
    (both must be 0)."""
    where: dict[str, set[str]] = {}
    for name, rows in parts.items():
        for r in rows:
            where.setdefault(r.thread_id, set()).add(name)
    train_sh = [shingles(normalise(r.text, [r.to_name])) for r in parts.get("train", [])]
    near = sum(1 for name in ("valid", "test") for r in parts.get(name, [])
               if any(jaccard(shingles(normalise(r.text, [r.to_name])), t) >= NEAR_DUP
                      for t in train_sh))  # fmt: skip
    return {"threads_in_two_splits": sum(len(v) > 1 for v in where.values()),
            "near_duplicate_texts": near}  # fmt: skip


# -- the whole extraction ----------------------------------------------------------------------


def extract(mail, owner_addresses: Iterable[str], *, owner_names: Iterable[str] = (),
            query: str = "in:sent", max_messages: int = 2000, scope: str = "job",
            log=lambda s: None) -> tuple[dict[str, list[VoiceRow]], dict]:  # fmt: skip
    """Read-only: ``search`` + one ``get_thread`` per thread. Returns the splits and the
    funnel counts (no text in the counts)."""
    owner = {a.lower() for a in owner_addresses if a}
    if not owner:
        raise ValueError("need the owner's address(es)")
    listed = mail.search(query, max_messages)
    thread_ids = list(dict.fromkeys(m.thread_id for m in listed))
    rows: list[VoiceRow] = []
    owner_msgs = 0
    for i, tid in enumerate(thread_ids):
        thread = mail.get_thread(tid)
        owner_msgs += sum(m.from_email.lower() in owner for m in thread.messages)
        rows += rows_from_thread(thread, owner, owner_names=owner_names)
        if (i + 1) % 100 == 0:
            log(f"threads read: {i + 1}/{len(thread_ids)}")
    cleaned = len(rows)
    if scope == "job":
        rows = [r for r in rows if job_related(r)]
    in_scope = len(rows)
    rows, dups = dedupe(rows)
    parts = split(rows)
    funnel = {"listed": len(listed), "threads": len(thread_ids), "owner_messages": owner_msgs,
              "kept_after_cleaning": cleaned, "in_scope": in_scope, "scope": scope, **dups,
              "final": len(rows), **{k: len(v) for k, v in parts.items()},
              "intents": _count(r.intent for r in rows),
              "overlap": cross_split_overlap(parts)}  # fmt: skip
    return parts, funnel


def _count(xs: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))
