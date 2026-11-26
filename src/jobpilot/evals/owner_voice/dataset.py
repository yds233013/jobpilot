"""SFT rows and preference pairs for the owner-voice student.

The task is *(context, intent, content brief) -> the owner's email*. The brief says WHAT
to write, so that every system in the A/B writes the same content and only the voice
differs:

* :func:`keyword_brief` (offline, free): the email's content words in order, with the
  greeting, sign-off, function words and style words (hedges, fillers, pet phrases)
  removed, so the brief carries the facts but as little of the owner's phrasing as
  possible. Some style still leaks through word choice: documented in the report.
* An LLM brief (a neutral paraphrase) is better but costs money and sends the owner's
  mail to the API: only after "budget approved" and the owner's consent.

Preference pairs (``chosen`` = the owner's text, ``rejected`` = an agent draft):

* :func:`pairs_from_outcomes`: the app's own feedback data, ``monitor_draft_outcomes``
  rows where the owner sent an EDITED version of our draft (read-only DB);
* :func:`pairs_from_drafts`: any {row id: draft} map, e.g. the base model's or Claude's
  draft for the same brief (on synthetic data: the generic AI rendering).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from jobpilot.evals.finetune.data import append_private
from jobpilot.evals.owner_voice.extract import VoiceRow, clean_body

SYSTEM = ("You draft emails for one specific person, in their own writing voice: their "
          "greetings, sign-offs, sentence length, punctuation and phrasing. Write only the "
          "email body, nothing else.")  # fmt: skip
INTENT_WORDS = {"cold_outreach": "a cold email (first contact)",
                "follow_up": "a follow-up to my earlier email that got no reply",
                "reply": "a reply to their message"}  # fmt: skip
MIN_EDIT, MAX_EDIT = 0.05, 0.95  # a sent version this close/far is not an edit of our draft

_STOP = set("""a an the and or but if then so to of in on at for from by with about as is are
was were be been being am do does did done have has had i i'm i've i'd i'll me my mine we us
our you your yours you're you'd he she it its they them their this that these those there
here what which who whom whose when where why how all any some no not just very really also
too can could would should will shall may might must up down out over into than more most
much many such only own same other again once both each few further still even quite get
got let lets let's it's that's there's what's don't doesn't didn't isn't wasn't won't can't
i'll i'd you'll we'll they'll im ive id""".split())  # fmt: skip
_STYLE = set("""hey hi hello dear thanks thank cheers best regards warm kind sincerely
happy glad excited thrilled love lovely great amazing wonderful awesome hope hoping well
totally absolutely definitely certainly truly genuinely honestly basically actually
fwiw lmk btw tbh quick quickly nudge bumping worries pressure fine sure okay ok sounds
please kindly appreciate appreciated grateful pleasure""".split())  # fmt: skip
_GREETING = re.compile(r"^\s*(?:hey|hi|hello|dear|good (?:morning|afternoon))?\s*[\w.'-]*"
                       r"\s*[,—–-]?\s*$", re.I)  # fmt: skip
_SIGNOFF = re.compile(r"^\s*(?:thanks|thank you|cheers|best|regards|warm regards|best regards|"
                      r"sincerely|all the best|talk soon|thanks again|—\s*\w+)\b.*$", re.I)  # fmt: skip


def body_lines(text: str) -> list[str]:
    """The email's lines without the greeting line and the sign-off block."""
    lines = [ln for ln in text.strip().split("\n")]
    if lines and len(lines[0].split()) <= 4 and _GREETING.match(lines[0]):
        lines = lines[1:]
    for i in range(len(lines) - 1, max(-1, len(lines) - 4), -1):
        if _SIGNOFF.match(lines[i]):
            lines = lines[:i]
            break
    return [ln for ln in lines if ln.strip()]


def keyword_brief(text: str, max_words: int = 60) -> str:
    """Content words, sentence by sentence (``;`` between sentences)."""
    out, n = [], 0
    for sent in re.split(r"(?<=[.?!])\s+|\n+", "\n".join(body_lines(text))):
        words = [w.rstrip(".:") for w in re.findall(r"[\w'][\w'./:-]*", sent)]
        words = [w for w in words if w and w.lower() not in _STOP and w.lower() not in _STYLE]
        if words:
            out.append(" ".join(words[: max_words - n]))
            n += len(words)
        if n >= max_words:
            break
    return "; ".join(out)


def user_turn(row: dict) -> str:
    parts = [f"Write {INTENT_WORDS.get(row['intent'], row['intent'])}.",
             f"Subject: {row['subject']}", f"To: {row['to_name'] or 'them'}"]  # fmt: skip
    if row.get("context"):
        parts.append(f"Their message:\n<their_message>\n{row['context']}\n</their_message>")
    parts.append(f"Content to cover (keywords, not wording): {row.get('brief') or '(none)'}")
    return "\n".join(parts)


def prompt_messages(row: dict, arm: str = SYSTEM) -> list[dict]:
    return [{"role": "system", "content": arm}, {"role": "user", "content": user_turn(row)}]


def sft_example(row: dict) -> dict:
    return {"messages": [*prompt_messages(row), {"role": "assistant", "content": row["text"]}]}


def add_briefs(rows: list[VoiceRow]) -> list[dict]:
    out = []
    for r in rows:
        d = r.to_dict()
        d["brief"] = d.get("brief") or keyword_brief(r.text)
        out.append(d)
    return out


def write_jsonl(path: Path, rows: list[dict]) -> None:
    if path.exists():
        path.unlink()
    for r in rows:
        append_private(path, json.dumps(r, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    return [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]


def write_splits(out_dir: Path, parts: dict[str, list[VoiceRow]]) -> dict[str, int]:
    """``rows-<split>.jsonl`` (full rows, with briefs) and the mlx-lm chat files
    ``sft/{train,valid,test}.jsonl``."""
    sft = out_dir / "sft"
    sft.mkdir(mode=0o700, parents=True, exist_ok=True)
    counts = {}
    for name, rows in parts.items():
        full = add_briefs(rows)
        write_jsonl(out_dir / f"rows-{name}.jsonl", full)
        write_jsonl(sft / f"{name}.jsonl", [sft_example(r) for r in full])
        counts[name] = len(full)
    return counts


# -- preference pairs ---------------------------------------------------------------------------


def pair(row: dict, chosen: str, rejected: str, source: str) -> dict:
    return {"id": row.get("id"), "thread_id": row.get("thread_id"),
            "prompt": prompt_messages(row), "chosen": chosen, "rejected": rejected,
            "source": source}  # fmt: skip


def pairs_from_drafts(rows: list[dict], drafts: dict[str, str], source: str) -> list[dict]:
    """(draft for the same brief, the owner's real email) for every row with a draft."""
    return [pair(r, r["text"], drafts[r["id"]], source) for r in rows
            if drafts.get(r["id"]) and drafts[r["id"]].strip() != r["text"].strip()]  # fmt: skip


def pairs_from_outcomes(db_path: Path, owner_names=()) -> tuple[list[dict], dict]:
    """(our draft, the edited version the owner sent) from the app's draft-outcome monitor.
    Read-only; the DB is never written. Returns the pairs and the counts."""
    from jobpilot.evals.labeling import open_readonly
    from jobpilot.monitor.textdiff import edit_distance

    conn = open_readonly(Path(db_path))
    try:
        have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "monitor_draft_outcomes" not in have:
            return [], {"outcomes_table": False}
        rows = conn.execute("""SELECT thread_id, sent_message_id, draft_body, sent_body
                               FROM monitor_draft_outcomes WHERE outcome = 'sent'
                               AND draft_body IS NOT NULL AND sent_body IS NOT NULL""").fetchall()
        ctx = _contexts(conn, [r["thread_id"] for r in rows if r["thread_id"]]) \
            if "message_cache" in have else {}  # fmt: skip
    finally:
        conn.close()
    out, unchanged, rewritten = [], 0, 0
    for r in rows:
        sent = clean_body(r["sent_body"], owner_names=owner_names)
        draft = (r["draft_body"] or "").strip()
        if not sent or not draft:
            continue
        d = edit_distance(draft, sent)
        if d < MIN_EDIT:
            unchanged += 1
            continue
        if d > MAX_EDIT:
            rewritten += 1
            continue
        subject, context, to_name = ctx.get(r["thread_id"], ("", "", ""))
        row = {"id": r["sent_message_id"], "thread_id": r["thread_id"], "intent": "reply",
               "subject": subject, "to_name": to_name, "context": context,
               "brief": keyword_brief(sent)}  # fmt: skip
        out.append(pair(row, sent, draft, "draft_edit"))
    return out, {"outcomes_table": True, "sent": len(rows), "sent_unchanged": unchanged,
                 "rewritten_entirely": rewritten, "pairs": len(out)}  # fmt: skip


def _contexts(conn, thread_ids: list[str]) -> dict[str, tuple[str, str, str]]:
    from jobpilot.mail.mime import parse_message

    out = {}
    for tid in set(thread_ids):
        msgs = []
        for r in conn.execute("SELECT data FROM message_cache WHERE thread_id = ? AND "
                              "format = 'full'", (tid,)):  # fmt: skip
            try:
                msgs.append(parse_message(json.loads(r[0])))
            except (ValueError, KeyError, TypeError):
                continue
        inbound = [m for m in msgs if "SENT" not in m.labels]
        if inbound:
            m = max(inbound, key=lambda m: m.date)
            out[tid] = (m.subject, (m.body_text or "")[:1200], (m.from_name or "").split(" ")[0])
    return out


def write_pairs(out_dir: Path, pairs: list[dict], *, split_of) -> dict[str, int]:
    """``prefs/{train,valid,test}.jsonl``, split by thread like the SFT rows."""
    d = out_dir / "prefs"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    by: dict[str, list[dict]] = {"train": [], "valid": [], "test": []}
    for p in pairs:
        by[split_of(p["thread_id"] or p["id"])].append(p)
    for name, ps in by.items():
        write_jsonl(d / f"{name}.jsonl", ps)
    return {k: len(v) for k, v in by.items()}
