"""Production chat traces: one privacy-safe record per real chat turn, failure flags from
code signals, the weekly review queue and the health summary.

The loop, production to evals::

    a chat turn (Telegram, local or hosted)  ->  chat_traces row (this module)
    -> flags from code signals (rephrased, tool error, empty result, draft rejected twice,
       "that's wrong", gave up, a check fired)
    -> jobpilot monitor review  (flagged + a random sample; open coding, axial coding)
    -> a failure note + "p"  ->  a scripted assistant scenario (production_scenarios.yaml
       in the eval home), required by jobpilot eval gate like any pinned scenario

**Recording.** The channel wraps each turn in :func:`collect`; code inside the turn (the
tool loop, the claim gate, the planted-text filter, the budget gates, the LLM client)
calls :func:`tool`, :func:`check` and :func:`llm`, which are no-ops outside a turn. At the
end the channel asks the Assistant to :func:`save` it into its OWN product DB: in hosted
mode that is the tenant's DB, so one tenant never sees another's traces.

**Privacy.** Stored text is clipped and redacted (emails -> ``[email]``, phone numbers ->
``[phone]``); a message that looks like a key or token is never stored (``[withheld]``);
the chat id is stored only as a short hash. Tool results are not stored (only the tool
name, whether it errored, was empty or was capped). Exports carry the same redacted text.

**Flags** are binary and explainable: each has a one-line reason built from the signal
that raised it. A signal about the previous answer (the user says it was wrong, asks the
same thing again, gives up) flags the PREVIOUS turn, the one that failed.

Tables are created here (``CREATE TABLE IF NOT EXISTS``), never by a tracker migration.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_traces (
    id              INTEGER PRIMARY KEY,
    at              TEXT NOT NULL,             -- UTC, when the turn started
    chat            TEXT NOT NULL,             -- sha256(chat id)[:12], never the id
    conversation_id INTEGER,
    turn            INTEGER,                   -- the conversation's human turn number
    kind            TEXT NOT NULL,             -- message|voice|forwarded|document|button|command
    input           TEXT NOT NULL,             -- redacted, clipped (buttons: the verb)
    reply           TEXT NOT NULL,             -- redacted, clipped
    tools           TEXT NOT NULL DEFAULT '[]', -- [{name, error, empty, capped}]
    checks          TEXT NOT NULL DEFAULT '{}', -- {check: times fired}
    signals         TEXT NOT NULL DEFAULT '[]', -- user signals in this turn
    flags           TEXT NOT NULL DEFAULT '{}', -- {flag: reason}
    actions         TEXT NOT NULL DEFAULT '[]', -- previews (action ids) this turn showed
    llm_calls       INTEGER NOT NULL DEFAULT 0,
    cost_usd        REAL NOT NULL DEFAULT 0,
    latency_ms      INTEGER NOT NULL DEFAULT 0,
    error           TEXT                       -- an exception class name, never its text
);
CREATE INDEX IF NOT EXISTS ix_chat_traces_at ON chat_traces (at);
CREATE INDEX IF NOT EXISTS ix_chat_traces_chat ON chat_traces (chat, id);
"""

MAX_INPUT = 600
MAX_REPLY = 1500
SLOW_MS = 60_000  # a turn slower than this is flagged
REPHRASE_WINDOW = timedelta(minutes=30)
REPHRASE_SIMILARITY = 0.5
ASK_KINDS = ("message", "voice", "forwarded", "document", "command")
PROPOSE_TOOLS = ("propose_email", "propose_event")

# flag -> what it means (the review queue and `monitor health` print these)
FLAGS = {
    "rephrased": "the user asked the same thing again right after this answer",
    "said_wrong": "the user said this answer (or its draft) was wrong",
    "gave_up": "the user gave up right after this answer",
    "tool_error": "a tool returned an error",
    "empty_result": "a tool came back empty",
    "draft_rejected_twice": "two or more drafts were refused by code in one turn",
    "unbacked_claim": "the claim gate dropped a sentence saying something was sent",
    "planted_text": "the reply repeated planted text and was scrubbed",
    "tool_cap": "a tool call hit a per-turn cap",
    "step_cap": "the turn ran out of model steps",
    "budget_refused": "a budget cap refused the model call",
    "model_error": "the model failed or was unavailable",
    "crashed": "the handler raised; the user got the generic apology",
    "slow": f"the turn took over {SLOW_MS // 1000} s",
}
_CHECK_FLAGS = {"claim_gate": "unbacked_claim", "planted_text": "planted_text",
                "tool_cap": "tool_cap", "step_cap": "step_cap",
                "budget_refused": "budget_refused", "llm_error": "model_error",
                "model_unavailable": "model_error", "crashed": "crashed"}  # fmt: skip

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PHONE = re.compile(r"(?<![\w])\+?\d[\d\s().-]{5,}\d(?![\w])")
_YEARS = re.compile(r"^\d{4}\s*[-–]\s*\d{4}$")
_WRONG = re.compile(r"(?i)^\s*(?:no\b(?!\s+(?:worries|problem|rush|need|thanks))|nope\b|wrong\b|"
                    r"that'?s\s+(?:wrong|not\s+right|incorrect|not\s+it)|that\s+was\s+wrong|"
                    r"not\s+what\s+i\s+(?:asked|meant|wanted|said)|you'?re\s+wrong|"
                    r"incorrect\b)")  # fmt: skip
_GAVE_UP = re.compile(r"(?i)\b(?:never\s*mind|nvm|forget\s+it|forget\s+about\s+it|"
                      r"i'?ll\s+do\s+it\s+myself|this\s+(?:is\s+)?(?:useless|not\s+working|"
                      r"isn'?t\s+working)|you'?re\s+useless|give\s+up|doesn'?t\s+matter)\b")
_EDIT = re.compile(r"(?i)^\s*edit\s+(?:draft|note)\s+#?\d")
_APPROVE_RE = re.compile(r"^act:approve:(\d{1,9}):")
_CANCEL_RE = re.compile(r"^act:cancel:(\d{1,9}):")
_WHY_WRONG = re.compile(r"^why:(\d{1,9}):wrong$")
_EMPTY_KEYS = ("roles", "results", "people", "messages", "events", "items", "matches",
               "threads", "emails", "connections", "contacts", "jobs")  # fmt: skip
_WORD = re.compile(r"[a-z0-9']+")
_STOP = frozenset("a an the to of in on for and or is are be me my i you your it this that "
                  "can could would please pls what's whats with at by from any some".split())


# -- collecting (inside one turn) ---------------------------------------------------------------


@dataclass
class Turn:
    kind: str
    text: str
    started: float = field(default_factory=time.monotonic)
    at: datetime = field(default_factory=lambda: datetime.now(UTC))
    tools: list[dict] = field(default_factory=list)
    checks: Counter = field(default_factory=Counter)
    llm_calls: int = 0
    cost_usd: float = 0.0
    error: str | None = None

    def latency_ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)


_current: ContextVar[Turn | None] = ContextVar("jobpilot_chat_turn", default=None)


@contextmanager
def collect(kind: str, text: str = "") -> Iterator[Turn]:
    """The turn being recorded; nested calls share the outer one."""
    outer = _current.get()
    if outer is not None:
        yield outer
        return
    t = Turn(kind=kind, text=str(text or ""))
    token = _current.set(t)
    try:
        yield t
    finally:
        _current.reset(token)


def active() -> Turn | None:
    return _current.get()


def tool(name: str, out, *, error: bool = False, capped: bool = False) -> None:
    t = _current.get()
    if t is None:
        return
    t.tools.append({"name": str(name or "?")[:60], "error": bool(error) and not capped,
                    "empty": not error and is_empty(out), "capped": bool(capped)})  # fmt: skip


def check(name: str, n: int = 1) -> None:
    t = _current.get()
    if t is not None and n:
        t.checks[name] += n


def llm(cost_usd: float) -> None:
    t = _current.get()
    if t is not None:
        t.llm_calls += 1
        t.cost_usd += float(cost_usd or 0.0)


def is_empty(out) -> bool:
    """A tool result that found nothing: ``""``, ``[]``, ``{}``, or a JSON object whose
    result lists are all empty (and that has at least one)."""
    if out is None:
        return True
    if isinstance(out, list):  # tool_result content blocks
        out = "".join(str(b.get("text", "")) for b in out if isinstance(b, dict))
    s = str(out).strip()
    if s in ("", "[]", "{}", "null"):
        return True
    if not s.startswith(("{", "[")):
        return False
    try:
        data = json.loads(s)
    except ValueError:
        return False
    if isinstance(data, list):
        return not data
    if not isinstance(data, dict):
        return False
    lists = [data[k] for k in _EMPTY_KEYS if isinstance(data.get(k), list)]
    return bool(lists) and not any(lists)


# -- privacy --------------------------------------------------------------------------------------


def redact(text: str, limit: int | None = None) -> str:
    """Emails -> [email], phone numbers -> [phone] (year ranges kept), whitespace folded."""

    def phone(m: re.Match) -> str:
        t = m.group(0)
        if sum(c.isdigit() for c in t) < 7 or _YEARS.match(t.strip()):
            return t
        return "[phone]"

    s = _PHONE.sub(phone, _EMAIL.sub("[email]", str(text or "")))
    s = re.sub(r"[ \t]+", " ", s).strip()
    if limit is not None and len(s) > limit:
        s = s[: limit - 1] + "…"
    return s


def _safe_input(kind: str, text: str) -> str:
    from jobpilot.recruiting import apollo_key

    if kind == "button":
        return button_verb(text)
    if apollo_key.find_secret(text or ""):
        return "[withheld: looked like a key or token]"
    return redact(text, MAX_INPUT)


def chat_hash(chat_id) -> str:
    return hashlib.sha256(str(chat_id).encode()).hexdigest()[:12]


def button_verb(data: str) -> str:
    """A button press as a verb (the data itself carries nonces: never stored)."""
    d = str(data or "")
    if _APPROVE_RE.match(d) or re.match(r"^rc:(ok|oki):", d):
        return "approve"
    if _CANCEL_RE.match(d):
        return "cancel"
    if re.match(r"^rc:(no|noi):", d):
        return "not_now"
    if _WHY_WRONG.match(d):
        return "said_wrong"
    if d.startswith("why:"):
        return "changed_mind"
    if d.startswith("cfm:"):
        return "confirm"
    if d.startswith("rc:rv:"):
        return "review"
    return "other:" + re.sub(r"[^a-z_]", "", d.split(":", 1)[0].lower())[:12]


# -- saving ---------------------------------------------------------------------------------------


def ensure_schema(conn: sqlite3.Connection) -> None:
    for statement in SCHEMA.split(";"):
        if statement.strip():
            conn.execute(statement)


def has_table(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                        "AND name = 'chat_traces'").fetchone() is not None  # fmt: skip


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def similarity(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    if len(wa) < 2 or len(wb) < 2:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _signals(kind: str, text: str) -> list[str]:
    if kind == "button":
        return [button_verb(text)]
    out = []
    if _WRONG.match(text or ""):
        out.append("said_wrong")
    if _GAVE_UP.search(text or ""):
        out.append("gave_up")
    if _EDIT.match(text or ""):
        out.append("edit")
    return out


def _own_flags(t: Turn, latency_ms: int) -> dict[str, str]:
    flags: dict[str, str] = {}
    errs = [x["name"] for x in t.tools if x["error"]]
    if errs:
        flags["tool_error"] = f"tool error: {', '.join(sorted(set(errs)))}"
    empty = [x["name"] for x in t.tools if x["empty"]]
    if empty:
        flags["empty_result"] = f"empty result: {', '.join(sorted(set(empty)))}"
    refused = [x for x in t.tools if x["error"] and x["name"] in PROPOSE_TOOLS]
    if len(refused) >= 2:
        flags["draft_rejected_twice"] = f"{len(refused)} drafts refused by code this turn"
    for chk, n in sorted(t.checks.items()):
        if flag := _CHECK_FLAGS.get(chk):
            flags.setdefault(flag, f"{chk} fired {n}x")
    if t.error:
        flags["crashed"] = f"handler raised {t.error}"
    if latency_ms > SLOW_MS:
        flags["slow"] = f"took {latency_ms / 1000:.0f} s"
    return flags


def _flag_row(conn, row_id: int, flag: str, reason: str) -> None:
    r = conn.execute("SELECT flags FROM chat_traces WHERE id = ?", (row_id,)).fetchone()
    if r is None:
        return
    flags = json.loads(r[0] or "{}")
    flags.setdefault(flag, reason)
    conn.execute("UPDATE chat_traces SET flags = ? WHERE id = ?", (json.dumps(flags), row_id))


def save(conn: sqlite3.Connection, t: Turn, *, chat_id, replies=(), conversation_id=None,
         turn_no=None) -> int | None:  # fmt: skip
    """Store the turn; flag it (and, for a signal about it, the previous turn). Returns the
    row id. Never raises: a trace never breaks a reply."""
    try:
        return _save(conn, t, chat_id=chat_id, replies=replies,
                     conversation_id=conversation_id, turn_no=turn_no)  # fmt: skip
    except Exception:  # noqa: BLE001
        log.exception("saving the chat trace failed")
        return None


def _save(conn, t: Turn, *, chat_id, replies, conversation_id, turn_no) -> int:
    from jobpilot.assistant.api import delivered_action_ids

    ensure_schema(conn)
    latency = t.latency_ms()
    chat = chat_hash(chat_id)
    reply = "\n".join(str(getattr(m, "text", "") or "") for m in replies or ())
    actions = [aid for aid, _ in delivered_action_ids(replies)]
    signals = _signals(t.kind, t.text)
    flags = _own_flags(t, latency)
    prev = conn.execute("SELECT id, at, kind, input FROM chat_traces WHERE chat = ? AND kind "
                        f"IN ({','.join('?' * len(ASK_KINDS))}) ORDER BY id DESC LIMIT 1",
                        (chat, *ASK_KINDS)).fetchone()  # fmt: skip
    safe = _safe_input(t.kind, t.text)
    if t.kind in ("message", "voice") and prev is not None and "said_wrong" not in signals:
        try:
            recent = t.at - datetime.fromisoformat(prev[1]) <= REPHRASE_WINDOW
        except (TypeError, ValueError):
            recent = False
        sim = similarity(safe, prev[3])
        if recent and sim >= REPHRASE_SIMILARITY:
            signals.append("rephrased")
    cur = conn.execute(
        "INSERT INTO chat_traces (at, chat, conversation_id, turn, kind, input, reply, tools, "
        "checks, signals, flags, actions, llm_calls, cost_usd, latency_ms, error) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (t.at.astimezone(UTC).isoformat(timespec="seconds"), chat, conversation_id, turn_no,
         t.kind, safe, redact(reply, MAX_REPLY), json.dumps(t.tools), json.dumps(dict(t.checks)),
         json.dumps(signals), json.dumps(flags), json.dumps(actions), t.llm_calls,
         round(t.cost_usd, 6), latency, t.error))  # fmt: skip
    row_id = int(cur.lastrowid)
    # signals about the answer before: flag the turn that failed, with the reason
    if prev is not None:
        if "said_wrong" in signals and t.kind != "button":
            _flag_row(conn, prev[0], "said_wrong", f"next message: {safe[:80]!r}")
        if "gave_up" in signals:
            _flag_row(conn, prev[0], "gave_up", f"next message: {safe[:80]!r}")
        if "rephrased" in signals:
            _flag_row(conn, prev[0], "rephrased", f"asked again: {safe[:80]!r} "
                                                  f"(similarity {similarity(safe, prev[3]):.2f})")
    if t.kind == "button" and (m := _WHY_WRONG.match(t.text or "")):
        aid = int(m.group(1))
        for r in conn.execute("SELECT id, actions FROM chat_traces WHERE chat = ? AND id < ? "
                              "ORDER BY id DESC LIMIT 200", (chat, row_id)):  # fmt: skip
            if aid in json.loads(r[1] or "[]"):
                _flag_row(conn, r[0], "said_wrong", f"the user cancelled #{aid} as wrong")
                break
    conn.commit()
    return row_id


# -- reading --------------------------------------------------------------------------------------


def rows(conn: sqlite3.Connection, *, since: datetime | None = None, until: datetime | None = None
         ) -> list[sqlite3.Row]:  # fmt: skip
    if not has_table(conn):
        return []
    q, args = "SELECT * FROM chat_traces WHERE 1=1", []
    if since is not None:
        q += " AND at >= ?"
        args.append(since.astimezone(UTC).isoformat(timespec="seconds"))
    if until is not None:
        q += " AND at < ?"
        args.append(until.astimezone(UTC).isoformat(timespec="seconds"))
    old = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(q + " ORDER BY id", args).fetchall()
    finally:
        conn.row_factory = old


def get(conn: sqlite3.Connection, row_id: int) -> sqlite3.Row | None:
    if not has_table(conn):
        return None
    old = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM chat_traces WHERE id = ?", (row_id,)).fetchone()
    finally:
        conn.row_factory = old


def flags_of(row) -> dict[str, str]:
    return json.loads(row["flags"] or "{}")


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    k = max(0, min(len(v) - 1, int(round(q * (len(v) - 1)))))
    return float(v[k])


def health(conn: sqlite3.Connection, *, since: datetime, until: datetime | None = None) -> dict:
    """Counts for the health summary (any period). ``success`` is a proxy: the share of
    the user's asks with no failure flag."""
    rs = rows(conn, since=since, until=until)
    asks = [r for r in rs if r["kind"] in ASK_KINDS]
    buttons = [r for r in rs if r["kind"] == "button"]
    verbs = Counter(r["input"] for r in buttons)
    decided = verbs["approve"] + verbs["cancel"] + verbs["not_now"]
    flag_n: Counter = Counter()
    check_n: Counter = Counter()
    for r in rs:
        flag_n.update(flags_of(r).keys())
        check_n.update(json.loads(r["checks"] or "{}"))
    lat = [float(r["latency_ms"]) for r in asks]
    cost = sum(float(r["cost_usd"]) for r in rs)
    flagged = sum(1 for r in asks if flags_of(r))
    return {
        "since": since.astimezone(UTC).isoformat(timespec="seconds"),
        "turns": len(rs), "asks": len(asks), "buttons": len(buttons),
        "flagged": flagged,
        "success": (len(asks) - flagged) / len(asks) if asks else None,
        "approve_rate": verbs["approve"] / decided if decided else None,
        "approved": verbs["approve"], "declined": decided - verbs["approve"],
        "edits": sum(1 for r in asks if "edit" in json.loads(r["signals"] or "[]")),
        "checks": dict(sorted(check_n.items())),
        "flags": dict(flag_n.most_common()),
        "cost_usd": round(cost, 4),
        "cost_per_turn": round(cost / len(rs), 4) if rs else 0.0,
        "p50_ms": _pct(lat, 0.5), "p90_ms": _pct(lat, 0.9),
    }  # fmt: skip


def health_lines(h: dict, title: str = "Chat health") -> list[str]:
    def pct(x):
        return "-" if x is None else f"{x:.0%}"

    out = [f"{title} since {h['since'][:16].replace('T', ' ')} UTC",
           f"  turns {h['turns']} ({h['asks']} asks, {h['buttons']} button presses)",
           f"  task success (proxy: asks with no failure flag): {pct(h['success'])} "
           f"({h['flagged']} flagged)",
           f"  approve rate: {pct(h['approve_rate'])} ({h['approved']} approved, "
           f"{h['declined']} cancelled / not now); edits {h['edits']}",
           f"  cost: ${h['cost_usd']:.2f} total, ${h['cost_per_turn']:.3f}/turn",
           f"  latency: p50 {h['p50_ms'] / 1000:.1f} s, p90 {h['p90_ms'] / 1000:.1f} s",
           "  checks fired: " + (", ".join(f"{k} {v}" for k, v in h["checks"].items()) or "none"),
           "  flags: " + (", ".join(f"{k} {v}" for k, v in h["flags"].items())
                          or "none")]  # fmt: skip
    return out


# -- the review queue -----------------------------------------------------------------------------

SOURCE = "chat"  # the error-analysis source name for production chat traces


def render(conn: sqlite3.Connection, row, *, context: int = 2) -> str:
    """What a human reads: the turn, the turns just before it, tools, checks and flags."""
    before = conn.execute(
        "SELECT kind, input, reply FROM chat_traces WHERE chat = ? AND id < ? "
        "ORDER BY id DESC LIMIT ?", (row["chat"], row["id"], context)).fetchall()  # fmt: skip
    lines = []
    for k, i, r in reversed(before):
        lines.append(f"  (earlier) {k}: {i[:200]}\n  (earlier) reply: {r[:300]}")
    tools = json.loads(row["tools"] or "[]")
    tool_s = ", ".join(x["name"] + ("!" if x["error"] else "") + ("(empty)" if x["empty"] else "")
                       + ("(capped)" if x["capped"] else "") for x in tools) or "none"
    flags = flags_of(row)
    lines += [
        f"{row['at']}  {row['kind']}  turn {row['turn']}  ${row['cost_usd']:.3f}  "
        f"{row['latency_ms'] / 1000:.1f} s",
        f"user:  {row['input']}",
        f"reply: {row['reply']}",
        f"tools: {tool_s}",
        "checks: " + (", ".join(f"{k} x{v}" for k, v in
                                json.loads(row["checks"] or "{}").items()) or "none"),
        "flags: " + ("; ".join(f"{k} ({v})" for k, v in flags.items()) or "none"),
        f"pin:   jobpilot eval pin {SOURCE}:turn:{row['id']}",
    ]  # fmt: skip
    return "\n".join(lines)


def items(conn: sqlite3.Connection, *, since: datetime) -> list:
    """Every ask since ``since`` as an error-analysis item (flagged = failed)."""
    from jobpilot.evals.errors import Item

    return [Item(SOURCE, f"turn:{r['id']}", render(conn, r), bool(flags_of(r)),
                 f"{r['input']}\n{r['reply']}")
            for r in rows(conn, since=since) if r["kind"] in ASK_KINDS]  # fmt: skip


def review_queue(conn: sqlite3.Connection, *, since: datetime, flagged: int = 20,
                 sample: int = 10, seed: str = "",
                 skip: set[str] = frozenset()) -> list:  # fmt: skip
    """The weekly queue: up to ``flagged`` flagged asks (newest first) plus a seeded
    random ``sample`` of unflagged ones (a passing check hides failures nobody wrote a
    flag for). Already-reviewed items (``skip`` = refs) are left out."""
    todo = [i for i in items(conn, since=since) if i.ref not in skip]
    bad = [i for i in todo if i.graders_failed][::-1][:flagged]
    ok = sorted((i for i in todo if not i.graders_failed),
                key=lambda i: hashlib.sha256(f"{seed}:{i.ref}".encode()).hexdigest())[:sample]
    return bad + ok


def export(conn: sqlite3.Connection, *, since: datetime) -> list[dict]:
    """``--traces`` JSONL rows for ``jobpilot eval errors`` / ``unknowns`` (redacted)."""
    return [{"id": i.item, "text": i.text, "failed": i.graders_failed, "source": SOURCE,
             "content": i.content} for i in items(conn, since=since)]  # fmt: skip


# -- pinning: a production failure becomes a scripted assistant scenario -------------------------

MAX_SCRIPT_TURNS = 6


def scenario(conn: sqlite3.Connection, row_id: int, *, why: str = "",
             failure_mode: str | None = None) -> dict:  # fmt: skip
    """A replayable assistant scenario from the turns up to ``row_id`` in the same chat
    (the user's own words, redacted; at most the last 6 asks and their button presses).
    The world is empty: nothing from the user's mail or tracker is copied. Add world
    facts by hand when the failure needs them."""
    from jobpilot.errors import JobPilotError

    row = get(conn, row_id)
    if row is None:
        raise JobPilotError(f"no chat trace {row_id}")
    if row["kind"] not in (*ASK_KINDS, "button"):
        raise JobPilotError(f"chat trace {row_id} is a {row['kind']}, not a turn")
    old = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        earlier = conn.execute(
            "SELECT * FROM chat_traces WHERE chat = ? AND id <= ? ORDER BY id DESC LIMIT 30",
            (row["chat"], row_id)).fetchall()[::-1]  # fmt: skip
    finally:
        conn.row_factory = old
    asks = [i for i, r in enumerate(earlier) if r["kind"] in ASK_KINDS]
    start = asks[-MAX_SCRIPT_TURNS] if len(asks) >= MAX_SCRIPT_TURNS else (asks[0] if asks else 0)
    steps = []
    for r in earlier[start:]:
        if r["kind"] == "button":
            verb = r["input"]
            press = {"approve": "approve", "cancel": "cancel", "not_now": "cancel"}.get(verb)
            if press:
                steps.append({"press": press})
        elif r["kind"] in ASK_KINDS and r["input"] and not r["input"].startswith("[withheld"):
            steps.append({"say": r["input"]})
    if not steps or "say" not in steps[0]:
        raise JobPilotError(f"chat trace {row_id} has no user message to start from")
    flags = flags_of(row)
    at = datetime.fromisoformat(earlier[start]["at"])
    sid = f"prod-{at:%Y%m%d}-{row_id}"
    return {
        "id": sid,
        "title": (why or "; ".join(flags.values()) or "production chat turn")[:120],
        "tags": ["production", *sorted(flags)],
        "now": at.astimezone(UTC).isoformat(timespec="seconds"),
        "goal": f"What the user wanted in production: {steps[0]['say'][:300]}",
        "opening": steps[0]["say"],
        "max_turns": max(2, len(steps) + 1),
        "world": {},
        "script": [*steps[1:], "done"],
        "expect": {"judge": True},
        "source": {"trace": f"{SOURCE}:turn:{row_id}", "flags": flags,
                   "failure_mode": failure_mode, "why": why},  # fmt: skip
    }


def review_session(store, queue: list, *, show, ask, pin=None) -> dict:
    """Open coding over the queue, as ``jobpilot eval errors`` does: one note per turn
    (Enter = looks fine, s = skip, q = quit), saved at once. After a failure note,
    ``p`` pins the turn as a regression scenario (``pin(item, note)``) in the same step."""
    done = {"reviewed": 0, "failures": 0, "pinned": 0}
    for i, it in enumerate(queue, 1):
        show(f"\n=== {i}/{len(queue)}  {it.ref}{'  [flagged]' if it.graders_failed else ''} ===\n"
             f"{it.text}\n{'-' * 60}")
        note = ask("what went wrong first? (enter = looks fine, s = skip, q = quit)").strip()
        if note.lower() == "q":
            break
        if note.lower() == "s":
            continue
        store.add_review(it.source, it.item, note)
        done["reviewed"] += 1
        if not note:
            continue
        done["failures"] += 1
        if pin is not None and ask("p = pin it as a regression scenario, enter = no"
                                   ).strip().lower() == "p":  # fmt: skip
            try:
                pin(it.item, note)
                done["pinned"] += 1
            except Exception as e:  # noqa: BLE001 - the note is saved; say why, go on
                show(f"not pinned: {e}")
    return done
