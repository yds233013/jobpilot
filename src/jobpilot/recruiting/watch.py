"""Saved searches: "keep looking for GTM engineering roles at early-stage startups,
new-grad friendly, posted this week".

A saved search is a set of ``find_roles`` filters the user confirmed with a Save tap
(``recruit_watches``). Nothing in a posting, a search result or the model can write one:
the chat tool only *proposes* (the exact filters, shown with Save / Not right), and the
daily run reads the stored filters and never rewrites them.

Once a day (after the ``[recruiting]`` sweep), :func:`run` re-runs each active search
(tracked boards, plus web discovery when the search asked for it, inside discovery's
per-UTC-day budget) and texts ONLY roles it never texted before (``recruit_watch_shown``,
one row per role, across all searches; roles already in an outreach batch count as
shown): at most :data:`MAX_PER_TEXT` per message, one short line each. Nothing at all
when nothing is new. Quiet hours, the hourly cap and one text per search per day hold
(see :mod:`jobpilot.recruiting.pace`).

"Shown" is by role key AND by a normalized (company, title, location) signature, so a
reposted role (new posting id) or a company moving ATS is not news again. What matches
when the search is saved, and every role ``find_roles`` showed in that conversation, is
the baseline (never texted); a search whose baseline failed texts nothing until a later
run has made one.

Spend: the per-run cap (``max_usd_per_sweep``) is checked before each search; inside one
search, the web search costs at most ``discover.MAX_USD_PER_CALL`` and the posting labels
at most ``classify.MAX_PER_CALL`` model calls; BOTH are paid from discovery's per-UTC-day
budget (``discover.MAX_USD_PER_DAY``), which is shared with chat ``find_roles``."""

from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from jobpilot.errors import CassetteMissError, JobPilotError
from jobpilot.recruiting import pace, roles, store, yc

log = logging.getLogger(__name__)
KIND = "saved_search"  # notifications_sent kind
MAX_PER_TEXT = 3
MAX_ACTIVE = 5
SWEEP_GRACE = timedelta(hours=3)  # the day's sweep didn't finish by then: search anyway
DDL = """
CREATE TABLE IF NOT EXISTS recruit_watches (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    args        TEXT NOT NULL,              -- the confirmed find_roles filters, JSON
    status      TEXT NOT NULL CHECK (status IN ('active', 'stopped')),
    created_at  TEXT NOT NULL,
    stopped_at  TEXT,
    last_day    TEXT,                       -- local day of the last finished run
    last_note   TEXT,                       -- e.g. "web search skipped: budget"
    baselined   INTEGER NOT NULL DEFAULT 0  -- 1 once what already matched is recorded
);
CREATE TABLE IF NOT EXISTS recruit_watch_shown (
    role_key    TEXT PRIMARY KEY,
    watch_id    INTEGER NOT NULL,
    how         TEXT NOT NULL CHECK (how IN ('texted', 'baseline')),
    sig         TEXT,                       -- company | title | location, normalized
    shown_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_recruit_watch_shown_sig ON recruit_watch_shown (sig);
"""
FILTER_KEYS = ("keywords", "role_family", "posted_within_days", "new_grad_only",
               "early_stage_only", "discover", "query")  # fmt: skip


def ensure(conn: sqlite3.Connection) -> sqlite3.Connection:
    store.ensure_schema(conn)
    for stmt in DDL.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    return conn


# -- the filters ------------------------------------------------------------------------------


def clean_args(a: dict) -> dict:
    """The find_roles filters of a tool call, validated (anything else is dropped)."""
    days = a.get("posted_within_days")
    out = {
        "keywords": " ".join(str(a.get("keywords") or "").split())[:80] or None,
        "role_family": " ".join(str(a.get("role_family") or "").split())[:80] or None,
        "posted_within_days": days if isinstance(days, int) and not isinstance(days, bool)
        and 0 < days <= 365 else None,
        "new_grad_only": a.get("new_grad_only") is True,
        "early_stage_only": a.get("early_stage_only") is True,
        "discover": a.get("discover") is True,
        "query": " ".join(str(a.get("query") or "").split())[:200] or None,
    }  # fmt: skip
    if not out["discover"]:
        out["query"] = None
    return out


def describe(args: dict) -> str:
    """The filters in plain words, e.g. "GTM engineering roles, new-grad friendly,
    early-stage, posted in the last 7 days, plus a web search for other companies"."""
    what = args.get("role_family") or args.get("keywords") or "your target"
    parts = [f"{what} roles"]
    if args.get("role_family") and args.get("keywords"):
        parts[0] = f"{args['role_family']} roles with “{args['keywords']}” in the title"
    if args.get("new_grad_only"):
        parts.append("new-grad friendly")
    if args.get("early_stage_only"):
        parts.append("early-stage")
    if args.get("posted_within_days"):
        parts.append(f"posted in the last {args['posted_within_days']} days")
    parts.append("your tracked companies" + (
        " plus a web search for other companies" + (f" (“{args['query']}”)" if args.get(
            "query") else "") if args.get("discover") else " only"))  # fmt: skip
    return ", ".join(parts)


def default_name(args: dict) -> str:
    return (args.get("role_family") or args.get("keywords") or "target roles")[:40]


def _words(args: dict) -> list[str]:
    return re.findall(r"[a-z0-9+#]+", (args.get("keywords") or "").lower())


_ALIAS = {"ml": ("machine learning", " ml", "ml "), "ai": (" ai", "ai ", "applied ai")}


def _hit(title: str, words: list[str]) -> bool:
    t = f" {title.lower()} "
    return all(any(x in t for x in _ALIAS.get(w, (w,))) for w in words)


# -- saved searches ---------------------------------------------------------------------------


@dataclass
class Watch:
    id: int
    name: str
    args: dict
    status: str
    created_at: str
    last_day: str | None
    last_note: str | None
    baselined: bool = False

    @classmethod
    def from_row(cls, r) -> Watch:
        return cls(r["id"], r["name"], json.loads(r["args"]), r["status"], r["created_at"],
                   r["last_day"], r["last_note"], bool(r["baselined"]))  # fmt: skip


def active(conn: sqlite3.Connection) -> list[Watch]:
    ensure(conn)
    return [Watch.from_row(r) for r in conn.execute(
        "SELECT * FROM recruit_watches WHERE status = 'active' ORDER BY id")]  # fmt: skip


def get(conn: sqlite3.Connection, wid: int) -> Watch | None:
    ensure(conn)
    r = conn.execute("SELECT * FROM recruit_watches WHERE id = ?", (wid,)).fetchone()
    return Watch.from_row(r) if r else None


def same(conn: sqlite3.Connection, args: dict) -> Watch | None:
    want = clean_args(args)
    return next((w for w in active(conn) if clean_args(w.args) == want), None)


class TooMany(JobPilotError):
    pass


def save(conn: sqlite3.Connection, name: str, args: dict, now: datetime) -> Watch:
    """Only called for the owner's Save tap (see proactive.py). Raises TooMany at
    MAX_ACTIVE active searches (several proposals tapped one after another included)."""
    ensure(conn)
    if (w := same(conn, args)) is not None:
        return w
    with store.transaction(conn):
        n = conn.execute("SELECT count(*) FROM recruit_watches WHERE status = 'active'"
                         ).fetchone()[0]  # fmt: skip
        if n >= MAX_ACTIVE:
            raise TooMany(f"you already have {MAX_ACTIVE} saved searches; stop one first")
        cur = conn.execute(
            "INSERT INTO recruit_watches (name, args, status, created_at) VALUES "
            "(?, ?, 'active', ?)",
            (name[:40] or default_name(args), json.dumps(clean_args(args)), store.now_s(now)),
        )
    return get(conn, cur.lastrowid)


def stop(conn: sqlite3.Connection, wid: int, now: datetime) -> bool:
    ensure(conn)
    with store.transaction(conn):
        cur = conn.execute(
            "UPDATE recruit_watches SET status = 'stopped', stopped_at = ? WHERE id = ? "
            "AND status = 'active'",
            (store.now_s(now), wid),
        )
    return cur.rowcount == 1


def find(conn: sqlite3.Connection, which: str) -> list[Watch]:
    """Active searches matching "2", "#2", "the GTM search", "GTM"."""
    which = (which or "").strip().lower()
    ws = active(conn)
    if m := re.fullmatch(r"#?(\d{1,6})", which):
        return [w for w in ws if w.id == int(m.group(1))]
    stop_words = {"the", "my", "search", "searches", "saved", "one", "roles", "role", "for",
                  "watch", "jobs", "job", "a", "of", "all"}  # fmt: skip
    want = set(re.findall(r"[a-z0-9+#]+", which)) - stop_words
    if not want:
        return ws if re.findall(r"[a-z]+", which) == ["all"] else []
    return [w for w in ws if want <= set(re.findall(
        r"[a-z0-9+#]+", f"{w.name} {describe(w.args)}".lower()))]  # fmt: skip


def shown_count(conn: sqlite3.Connection, wid: int) -> int:
    ensure(conn)
    return conn.execute(
        "SELECT count(*) FROM recruit_watch_shown WHERE watch_id = ? AND how = 'texted'", (wid,)
    ).fetchone()[0]


_SUFFIX = re.compile(r"(?i)[,.]?\s*\b(inc|llc|ltd|corp|co|gmbh)\b\.?\s*$")
_TAG = re.compile(r"\([^)]*\)|\[[^\]]*\]")  # "(New Grad)", "[Remote]"


def signature(company: str, title: str, location: str) -> str:
    """A role across reposts and ATS moves: the company without "Inc.", the title without
    parenthetical tags, the location's first part ("San Francisco, CA" -> "san
    francisco"; "Remote - US" -> "remote")."""

    def n(x):
        return " ".join(re.findall(r"[a-z0-9]+", (x or "").lower()))

    loc = re.split(r"[,;/|(]|\s[-–—]\s", (location or "").strip())[0]
    return f"{n(_SUFFIX.sub('', company or ''))}|{n(_TAG.sub(' ', title or ''))}|{n(loc)}"


def _sig(role) -> str:
    return signature(role.company, role.title, role.location)


def _shown(conn: sqlite3.Connection) -> tuple[set[str], set[str]]:
    """(role keys, signatures) already shown: texted, baseline, or in an outreach batch."""
    keys, sigs = set(), set()
    for r in conn.execute("SELECT role_key, sig FROM recruit_watch_shown"):
        keys.add(r[0])
        if r[1]:
            sigs.add(r[1])
    for r in conn.execute(
        "SELECT DISTINCT d.role_key, r.company, r.title, r.location FROM recruit_drafts d "
        "LEFT JOIN recruit_roles r ON r.key = d.role_key"
    ):
        keys.add(r[0])
        if r[1] is not None:
            sigs.add(signature(r[1], r[2], r[3]))
    return keys, sigs


def mark_shown(conn: sqlite3.Connection, wid: int, found, how: str, now: datetime) -> None:
    """``found``: Roles, or (role key, signature or None) pairs."""
    pairs = [(r.key, _sig(r)) if hasattr(r, "key") else tuple(r) for r in found]
    with store.transaction(conn):
        for k, sig in pairs:
            conn.execute(
                "INSERT INTO recruit_watch_shown (role_key, watch_id, how, sig, shown_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(role_key) DO NOTHING",
                (k, wid, how, sig, store.now_s(now)),
            )


# -- running one search -----------------------------------------------------------------------


@dataclass
class Matches:
    kept: list = field(default_factory=list)  # filters.Verdict, best first
    notes: list[str] = field(default_factory=list)  # for the log and "what are you watching"
    searched: bool = False  # a new (paid) web search ran


def matches(ctx, args: dict, now: datetime, *, new_search: bool = True) -> Matches:
    """The roles a saved search finds now: the same filters and checks as find_roles
    (every role a live board posting; a definite "no" drops it, unknown stays). The
    web search for other companies runs only inside discovery's daily budget; with
    ``new_search=False`` only a search cached this week is reused (no spend)."""
    from jobpilot.recruiting import classify, discover, filters
    from jobpilot.recruiting.ats import Role

    args = clean_args(args)
    words = _words(args)
    f = filters.Filters(role_family=(yc.without_yc_words(args["role_family"] or "") or None
                                     if yc.asked_for(args["query"]) else args["role_family"]),
                        posted_within_days=args["posted_within_days"],
                        new_grad_only=args["new_grad_only"],
                        early_stage_only=args["early_stage_only"])  # fmt: skip
    out = Matches()
    mine = {(c.ats, c.board.lower()) for c in ctx.rp.companies}
    if f.role_family or words:
        rows = ctx.conn.execute(
            "SELECT data FROM recruit_roles WHERE status IN ('new', 'suggested', 'picked')"
        ).fetchall()
        pool = [Role.from_dict(json.loads(r["data"])) for r in rows]
        pool = [r for r in pool if (r.ats, r.board) in mine or ("auto", r.board) in mine]
    else:
        pool = [roles.get_role(ctx.conn, r["key"])[0]
                for r in roles.suggested(ctx.conn, 200, include_picked=True)]  # fmt: skip
    evidence = {}
    yc_roles = None
    if args["discover"] and yc.asked_for(args["query"]):  # free: YC's own pages, every run
        try:
            yc_roles = yc.jobs(ctx.conn, now, ctx.fetch)
        except yc.YCUnavailable as e:
            out.notes.append(f"YC's job pages couldn't be read: {e}")
    if yc_roles is not None:
        pool = list(yc_roles)
        out.searched = True
    elif args["discover"]:
        q = (args["query"] or filters.FAMILY_SEARCH.get(filters.family_key(f.role_family) or "")
             or f.role_family or " ".join(ctx.rp.target_roles[:1]))  # fmt: skip
        cached = (store.get_state(ctx.conn, f"discover:{discover._qkey(q)}") or {}).get("at", "")
        if not new_search and cached < store.now_s(now - discover.CACHE_FOR):
            out.notes.append("web search not run yet")
        else:
            search = ctx.search if ctx.search is not None else discover.WebSearch(ctx.llm)
            try:
                d = discover.discover(ctx.conn, q, search, now=now, tracked=ctx.rp.companies,
                                      fetch=ctx.fetch, sleep=ctx.sleep)  # fmt: skip
            except discover.DiscoveryBudget as e:
                out.notes.append(f"web search skipped: {e}")
            except CassetteMissError:
                raise
            except JobPilotError as e:
                out.notes.append(f"web search failed: {e}")
            except Exception as e:  # noqa: BLE001 - the tracked results still count
                log.exception("saved search discovery failed")
                out.notes.append(f"web search failed: {type(e).__name__}")
            else:
                got = d.roles
                if not f.role_family and not words:
                    got = [r for r in got if roles.rank(r, ctx.rp, now).title_match]
                pool += got
                evidence = d.evidence
                out.searched = d.searched
                ctx.spent += d.cost_usd
    pool = [r for r in roles.dedupe(pool) if not words or _hit(r.title, words)]
    verdicts = [filters.prefilter(r, f, now, rp=ctx.rp) for r in pool]
    from jobpilot.recruiting import restrictions

    st = restrictions.standing(ctx.conn, getattr(ctx.cfg, "home", None))
    labeler = classify.Labeler(ctx.llm, ctx.conn, now) if ctx.llm is not None else None
    domains = {c.board.lower(): c.domain for c in ctx.rp.companies}
    for v in sorted((v for v in verdicts if v.kept),
                    key=lambda v: v.role.posted_at or "", reverse=True):  # fmt: skip
        src = evidence.get(v.role.board, [])
        lab = (labeler.labels(v.role, src, domains.get(v.role.board, ""))
               if labeler and v.role.ats != "yc"
               else filters.rule_labels(v.role, src))  # fmt: skip
        filters.finish(v, f, lab)
        filters.standing_drop(v, ctx.rp, f, st)  # the sweep's screen (filters.screen)
    if labeler is not None:
        ctx.spent += labeler.cost
        out.notes += labeler.notes[:2]
    out.kept = sorted((v for v in verdicts if v.kept), key=lambda v: v.sort_key())
    return out


def baseline(ctx, w: Watch, now: datetime, also=()) -> int:
    """What matches already is not "new" (the user just searched): recorded as shown,
    with ``also`` (role keys the chat showed). Raises on any failure: the caller then
    leaves the search un-baselined, and it texts nothing until a baseline succeeds."""
    m = matches(ctx, w.args, now, new_search=False)
    found = [v.role for v in m.kept]
    extra = []
    for k in also:
        got = roles.get_role(ctx.conn, k)
        extra.append((got[0].key, _sig(got[0])) if got else (k, None))
    mark_shown(ctx.conn, w.id, [*found, *extra], "baseline", now)
    with store.transaction(ctx.conn):
        ctx.conn.execute("UPDATE recruit_watches SET baselined = 1 WHERE id = ?", (w.id,))
    return len(found)


def _why(v) -> str:
    from jobpilot.assistant.channels.telegram import md_literal

    parts = []
    if v.new_grad is True:
        parts.append("new-grad friendly")
    if v.early_stage is True:
        parts.append("early-stage")
    if v.age_days is not None and v.posted:
        parts.append("posted today" if v.age_days <= 0 else f"posted {v.age_days}d ago")
    if not parts and v.reasons:
        parts.append(md_literal(_clip(v.reasons[0], 60)))
    return ", ".join(parts) or "matches your filters"


def _clip(s: str, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def digest_text(w: Watch, picked: list, refs: dict[str, str], more: int) -> str:
    from jobpilot.assistant.channels.telegram import md_literal

    lines = [f"New for your “{md_literal(w.name)}” search:"]
    for v in picked:
        r = v.role
        where = f" ({md_literal(_clip(r.location, 30))})" if r.location else ""
        lines.append(f"• {refs[r.key]} {md_literal(_clip(r.title, 60))}, "
                     f"{md_literal(_clip(r.company, 30))}{where}: {_why(v)}")  # fmt: skip
    if more:
        lines.append(f"(+{more} more next time)")
    lines.append(f"Say “people for {refs[picked[0].role.key]}” or “stop the "
                 f"{md_literal(w.name)} search”.")  # fmt: skip
    return "\n".join(lines)


def _due(ctx, w: Watch, now: datetime, day: str) -> bool:
    local = now.astimezone(ctx.cfg.tz)
    if w.last_day == day or local.hour < ctx.rp.sweep_hour:
        return False
    if not ctx.rp.companies or store.get_state(ctx.conn, "last_sweep_day") == day:
        return True
    start = local.replace(hour=ctx.rp.sweep_hour, minute=0, second=0, microsecond=0)
    return local >= start + SWEEP_GRACE  # the sweep keeps failing: don't wait forever


def _finish(conn, w: Watch, day: str, note: str | None) -> None:
    with store.transaction(conn):
        conn.execute("UPDATE recruit_watches SET last_day = ?, last_note = ? WHERE id = ?",
                     (day, note, w.id))  # fmt: skip


def run(ctx, now: datetime, *, pace_cfg=None) -> list:
    """Each active saved search, once per local day: returns agent.Out texts (one per
    search with something new; nothing otherwise). ``pace_cfg``: the config whose quiet
    hours and hourly cap apply (the assistant's; ``ctx.cfg`` by default)."""
    from jobpilot.recruiting import agent, discover

    conn = ensure(ctx.conn)
    pc = pace_cfg if pace_cfg is not None else ctx.cfg
    ws = active(conn)
    day = now.astimezone(ctx.cfg.tz).date().isoformat()
    ws = [w for w in ws if _due(ctx, w, now, day)]
    if not ws or pace.quiet(pc, now):
        return []  # quiet hours: the next tick after they end runs them
    owner = secrets.token_hex(6)
    if not store.claim_lease(conn, "watch", owner, now):
        return []
    out = []
    try:
        for w in ws:
            w = get(conn, w.id)
            if w is None or w.status != "active" or w.last_day == day:
                continue
            if ctx.cost() >= ctx.rp.max_usd_per_sweep:
                log.info("saved search %s skipped today: the $%.2f per-run cap is spent",
                         w.id, ctx.rp.max_usd_per_sweep)  # fmt: skip
                _finish(conn, w, day, "skipped: the day's spend cap was used up")
                continue
            if not w.baselined:  # its baseline failed at save time: make one, text nothing
                try:
                    baseline(ctx, w, now)
                    _finish(conn, w, day, "baseline made today; new roles from tomorrow")
                except CassetteMissError:
                    raise
                except Exception:  # noqa: BLE001 - fail closed: no digest without a baseline
                    log.exception("saved search %s: baseline failed again", w.id)
                    _finish(conn, w, day, "skipped: couldn't record what already matched")
                continue
            if pace.room(conn, pc, now) <= 0:
                log.info("saved search %s waits: the hourly text cap is full", w.id)
                break  # the next tick retries (nothing marked)
            before = ctx.cost()
            try:
                m = matches(ctx, w.args, now)
            except CassetteMissError:
                raise
            except Exception:  # noqa: BLE001 - one search never stops the others
                log.exception("saved search %s failed", w.id)
                _finish(conn, w, day, "failed: see the log")
                continue
            for n in m.notes:
                log.info("saved search %s: %s", w.id, n)
            log.info("saved search %s cost $%.4f", w.id, ctx.cost() - before)
            note = "; ".join(m.notes)[:300] or None
            keys, sigs = _shown(conn)
            new, fresh = [], set()
            for v in m.kept:  # a repost / an ATS move of a shown role is not news
                sig = _sig(v.role)
                if v.role.key in keys or sig in sigs or sig in fresh:
                    continue
                fresh.add(sig)
                new.append(v)
            if not new:
                _finish(conn, w, day, note)
                continue
            picked = new[:MAX_PER_TEXT]
            refs = discover.remember(conn, [v.role for v in picked], now)
            text = digest_text(w, picked, refs, len(new) - len(picked))
            if not pace.record(conn, pc, KIND, f"watch:{w.id}", text, now):
                _finish(conn, w, day, note)  # already texted today (another process)
                continue
            mark_shown(conn, w.id, [v.role for v in picked], "texted", now)
            _finish(conn, w, day, note)
            out.append(agent.Out(text))
    finally:
        store.release_lease(conn, "watch", owner)
    return out
