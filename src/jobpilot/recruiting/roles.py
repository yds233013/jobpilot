"""The role finder: sweep the configured boards, normalize, dedupe, rank with reasons.

Ranking is deterministic and explainable (no model): every point comes with a reason
the user sees ("title matches 'Machine Learning Engineer'", "Senior: you target new
grad"). A board that fails is retried with backoff, then skipped and reported; the
sweep always finishes with whatever the other boards returned ("recovering on its own":
the next sweep tries it again, and the user hears about a board only after it failed
3 sweeps in a row, once a week at most). Suggest only: nothing is applied to."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from jobpilot.recruiting import store
from jobpilot.recruiting.ats import Role, fetch_board
from jobpilot.recruiting.config import ATS, ATS_CLASSIC, RecruitingProfile
from jobpilot.recruiting.http import Fetch, FetchError

REPORT_AFTER_FAILURES = 3
REPORT_EVERY = timedelta(days=7)

_SYNONYMS = (
    (r"\bml\b", "machine learning"),
    (r"\bai\b", "artificial intelligence"),
    (r"\bswe\b", "software engineer"),
    (r"\bsde\b", "software engineer"),
    (r"\bsr\.?\b", "senior"),
    (r"\bjr\.?\b", "junior"),
    (r"\beng\b", "engineer"),
    (r"\bengineering\b", "engineer"),
    (r"\bdeveloper\b", "engineer"),
    (r"\bmle\b", "machine learning engineer"),
    (r"\bnew[- ]grad(uate)?\b", "new grad"),
    (r"\bentry[- ]level\b", "new grad"),
    (r"\bearly[- ]career\b", "new grad"),
    (r"\buniversity grad(uate)?\b", "new grad"),
    (r"\binternship\b", "intern"),
    (r"\bsoftware engineer(ing)?\b", "software engineer"),
)
_STOP = {"and", "or", "of", "the", "a", "an", "for", "to", "in", "at", "with", "-", "&", "/"}
# words that say the level or stage, not the job: half a target's words matching only on
# these is no close title ("Founding Account Executive" is not close to "Founding
# Engineer"; j_jj_yc_empty_check_again offered it to a new-grad engineer as "one of your
# target roles")
_MODIFIERS = {"founding", "senior", "sr", "junior", "jr", "lead", "staff", "principal",
              "new", "grad", "entry", "level", "i", "ii", "iii"}

# (level, pattern) in the order they are checked; the first match wins
_LEVELS = (
    ("intern", r"\bintern\b|\bco-?op\b"),
    ("director", r"\b(director|vp|vice president|head of|chief)\b"),
    # a people manager; "Product Manager" / "Program Manager" / "Account Manager" are job
    # names, not a level (a practice run's fit check said an "Associate Product Manager (New
    # Grad)" title "says manager", 2026-11-05)
    ("manager", r"\b(engineering manager|(?<!product )(?<!program )(?<!project )(?<!account )"
                r"(?<!community )(?<!success )(?<!partner )manager)\b"),
    ("principal", r"\b(principal|distinguished|fellow)\b"),
    ("staff", r"\bstaff\b"),
    ("senior", r"\b(senior|lead|iii|iv|l5|l6|group product manager)\b"),
    ("new grad", r"\bnew grad\b"),
    ("junior", r"\b(junior|associate|i)\b"),
    ("mid", r"\b(ii|l4)\b"),
)
_RANK = {
    "intern": 0,
    "new grad": 1,
    "junior": 1,
    "mid": 2,
    "senior": 3,
    "staff": 4,
    "principal": 5,
    "manager": 4,
    "director": 6,
}


def norm_text(text: str) -> str:
    t = " " + re.sub(r"[(),|:;]", " ", (text or "").lower()) + " "
    for pat, rep in _SYNONYMS:
        t = re.sub(pat, rep, t)
    return " ".join(t.split())


def tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9+#.]+", norm_text(text)) if w not in _STOP]


def seniority_of(title: str) -> str | None:
    t = norm_text(title)
    for level, pat in _LEVELS:
        if re.search(pat, t):
            return level
    return None


@dataclass
class Ranked:
    role: Role
    score: int
    reasons: list[str] = field(default_factory=list)
    title_match: bool = False
    excluded: str | None = None
    location_ok: bool | None = None  # None: the user named no locations

    @property
    def good(self) -> bool:
        """Suggested: a target title, not excluded, a location the user named (if any)."""
        return self.excluded is None and self.title_match and self.location_ok is not False


# A posting whose location field lists offices but whose text offers remote work: Figma's
# "From the New York or San Francisco hub, or remote in the United States" was dropped for
# a remote-only user (practice re-run 2026-11-05). Read one sentence at a time; a negated
# or office-only sentence never counts.
_REMOTE_OFFER = re.compile(
    r"(?i)\b(?:or|fully|100%|work|working|also|open to)\s+remote(?:ly)?\b|"
    r"\bremote[- ](?:first|friendly|ok|okay|eligible)\b|"
    r"\bremote\s+(?:in|within|from|across)\s+(?:the\s+)?(?:us|u\.s\.|usa|united states|"
    r"north america|canada|uk|europe|eu)\b")
_REMOTE_NO = re.compile(r"(?i)\b(?:not|no|isn['’]?t|non)[- ]remote\b|\bnot (?:a |fully )?remote|"
                        r"\bno remote\b|\bin[- ]office only\b|\bonsite only\b")


def _remote_offered(description: str) -> str:
    for s in re.split(r"(?<=[.!?;])\s+|\n+", description or ""):
        if _REMOTE_OFFER.search(s) and not _REMOTE_NO.search(s):
            s = " ".join(s.split())
            return s if len(s) <= 120 else s[:119] + "…"
    return ""


def _location_ok(role: Role, wanted: tuple[str, ...]) -> tuple[bool | None, str]:
    if not wanted:
        return None, ""
    places = [role.location, *role.extra_locations]
    blob = " | ".join(p.lower() for p in places if p)
    for w in wanted:
        wl = w.lower().strip()
        if wl == "remote" and role.remote:
            return True, "remote"
        if wl == "remote" and (said := _remote_offered(role.description)):
            return True, f"remote: the posting says “{said}”"
        core = re.split(r",| area| bay area", wl)[0].strip()
        if core and core in blob:
            return True, w
        if wl in ("san francisco bay area", "bay area", "sf") and re.search(
            r"san francisco|bay area|palo alto|mountain view|menlo park|san mateo|"
            r"oakland|berkeley|sunnyvale|san jose|redwood city",
            blob,
        ):
            return True, w
    return False, role.location or "unknown"


def rank(role: Role, rp: RecruitingProfile, now: datetime | None = None) -> Ranked:
    """Score 0-100 with a reason for every point won or lost."""
    r = Ranked(role, 0)
    title = norm_text(role.title)
    hay = f"{title} {norm_text(role.department)}"
    for kw in rp.exclude_keywords:
        if kw and (kw in hay or kw in role.description.lower()[:3000]):
            r.excluded = f"mentions {kw!r}, which you excluded"
            return r
    best, best_reason = 0, ""
    for target in rp.target_roles:
        t = norm_text(target)
        tt = [w for w in tokens(target)]
        have = set(tokens(role.title))
        if t and re.search(rf"(?<![a-z]){re.escape(t)}(?![a-z])", title):
            pts, why = 55, f"title matches “{target}”"
        elif tt and all(w in have for w in tt):
            pts, why = 45, f"title has every word of “{target}”"
        elif tt and sum(w in have for w in tt) / len(tt) >= 0.5 and len(tt) > 1 and any(
                w in have for w in tt if w not in _MODIFIERS):  # fmt: skip
            pts, why = 25, f"title is close to “{target}”"
        else:
            continue
        if pts > best:
            best, best_reason = pts, why
    if best:
        r.score += best
        r.title_match = True
        r.reasons.append(best_reason)
    elif rp.target_roles:
        r.reasons.append("title is not one of your target roles")
    level = seniority_of(role.title)
    if rp.seniority:
        wanted = {_RANK[s] for s in rp.seniority}
        if level is None:
            r.score += 10
            r.reasons.append("no seniority in the title")
        elif _RANK[level] in wanted or level in rp.seniority:
            r.score += 25
            r.reasons.append(f"seniority fits ({level})")
        else:
            r.score -= 35
            r.reasons.append(f"title says {level}; you target {', '.join(rp.seniority)}")
    ok, where = _location_ok(role, rp.locations)
    r.location_ok = ok
    if ok is True:
        r.score += 15
        r.reasons.append(f"location fits ({where})")
    elif ok is False:
        r.score -= 20
        r.reasons.append(f"location {where} is not in your list")
    if role.posted_at and now:
        try:
            age = now - datetime.fromisoformat(role.posted_at)
            if age <= timedelta(days=7):
                r.score += 5
                r.reasons.append("posted in the last week")
        except ValueError:
            pass
    r.score = max(0, min(100, r.score))
    return r


def dedupe(roles: list[Role]) -> list[Role]:
    """One per key, and one per (company, title, location): boards list the same
    opening twice (two ATS, or one per department)."""
    seen_keys, seen_sig, out = set(), set(), []
    for r in roles:
        sig = (norm_text(r.company), norm_text(r.title), norm_text(r.location))
        if r.key in seen_keys or sig in seen_sig:
            continue
        seen_keys.add(r.key)
        seen_sig.add(sig)
        out.append(r)
    return out


@dataclass
class SweepReport:
    boards_ok: list[str] = field(default_factory=list)
    boards_failed: dict[str, str] = field(default_factory=dict)  # company key -> error
    to_report: list[str] = field(default_factory=list)  # failing long enough to tell the user
    total: int = 0
    suggested: list[Ranked] = field(default_factory=list)  # ranked, best first, >= min_score
    new_keys: list[str] = field(default_factory=list)  # suggested roles first seen now

    def as_dict(self) -> dict:
        return {
            "boards_ok": self.boards_ok,
            "boards_failed": self.boards_failed,
            "to_report": self.to_report,
            "total": self.total,
            "suggested": [x.role.key for x in self.suggested],
            "new": self.new_keys,
        }


def _board_row(conn, key):
    return conn.execute("SELECT * FROM recruit_boards WHERE company_key = ?", (key,)).fetchone()


def sweep(
    conn: sqlite3.Connection,
    rp: RecruitingProfile,
    *,
    now: datetime,
    fetch: Fetch | None = None,
    sleep=None,
) -> SweepReport:
    store.ensure_schema(conn)
    rep = SweepReport()
    found: list[Role] = []
    for c in rp.companies:
        row = _board_row(conn, c.key)
        try:
            ats, roles = fetch_board(
                c, fetch=fetch, sleep=sleep, resolved=row["resolved"] if row else None,
                ats_order=ATS if rp.web_research else ATS_CLASSIC,
            )
        except FetchError as e:
            fails = (row["failures"] if row else 0) + 1
            rep.boards_failed[c.key] = str(e)[:300]
            reported = row["reported_at"] if row else None
            due = reported is None or datetime.fromisoformat(reported) <= now - REPORT_EVERY
            if fails >= REPORT_AFTER_FAILURES and due:
                rep.to_report.append(c.name)
            with store.transaction(conn):
                conn.execute(
                    """INSERT INTO recruit_boards (company_key, failures, last_error, reported_at)
                       VALUES (?, ?, ?, ?) ON CONFLICT(company_key) DO UPDATE SET
                       failures = excluded.failures, last_error = excluded.last_error,
                       reported_at = excluded.reported_at""",
                    (
                        c.key,
                        fails,
                        str(e)[:300],
                        store.now_s(now) if c.name in rep.to_report else reported,
                    ),
                )
            continue
        rep.boards_ok.append(c.key)
        with store.transaction(conn):
            conn.execute(
                """INSERT INTO recruit_boards (company_key, resolved, last_ok_at, failures)
                   VALUES (?, ?, ?, 0) ON CONFLICT(company_key) DO UPDATE SET
                   resolved = excluded.resolved, last_ok_at = excluded.last_ok_at,
                   failures = 0, last_error = NULL, reported_at = NULL""",
                (c.key, ats, store.now_s(now)),
            )
        found += roles
    roles = dedupe(found)
    rep.total = len(roles)
    ranked = sorted((rank(r, rp, now) for r in roles), key=lambda x: (-x.score, x.role.key))
    ok_boards = {k.split(":", 1)[1] for k in rep.boards_ok}
    with store.transaction(conn):
        for x in ranked:
            r = x.role
            good = x.good and x.score >= rp.min_score
            prev = conn.execute(
                "SELECT status FROM recruit_roles WHERE key = ?", (r.key,)
            ).fetchone()
            status = (
                prev["status"]
                if prev and prev["status"] in ("picked", "dismissed")
                else ("suggested" if good else "new")
            )
            if prev is None and good:
                rep.new_keys.append(r.key)
            conn.execute(
                """INSERT INTO recruit_roles (key, company, title, location, url, data, score,
                       reasons, status, first_seen, last_seen)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET company = excluded.company,
                   title = excluded.title, location = excluded.location, url = excluded.url,
                   data = excluded.data, score = excluded.score, reasons = excluded.reasons,
                   status = excluded.status, last_seen = excluded.last_seen""",
                (
                    r.key,
                    r.company,
                    r.title,
                    r.location,
                    r.url,
                    json.dumps(r.as_dict()),
                    x.score,
                    json.dumps(x.reasons if not x.excluded else [x.excluded]),
                    status,
                    store.now_s(now),
                    store.now_s(now),
                ),
            )
            if good and status == "suggested":
                rep.suggested.append(x)
        # a posting gone from a board that answered: closed (keep the row, mark it gone)
        seen = {x.role.key for x in ranked}
        for row in conn.execute(
            "SELECT key FROM recruit_roles WHERE status IN ('new', 'suggested')"
        ).fetchall():
            ats, board, _ = row["key"].split(":", 2)
            if board in ok_boards and row["key"] not in seen:
                conn.execute(
                    "UPDATE recruit_roles SET status = 'gone' WHERE key = ?", (row["key"],)
                )
    with store.transaction(conn):
        conn.execute(
            "INSERT INTO recruit_sweeps (started_at, finished_at, report) VALUES (?, ?, ?)",
            (store.now_s(now), store.now_s(now), json.dumps(rep.as_dict())),
        )
    return rep


def get_role(conn: sqlite3.Connection, ref: str) -> tuple[Role, int, list[str], str] | None:
    """A role by key or by its short number (``R12`` / ``12`` = rowid)."""
    store.ensure_schema(conn)
    ref = (ref or "").strip()
    m = re.fullmatch(r"[Rr]?(\d{1,9})", ref)
    row = conn.execute(
        "SELECT rowid AS n, * FROM recruit_roles WHERE " + ("rowid = ?" if m else "key = ?"),
        (int(m.group(1)) if m else ref,),
    ).fetchone()
    if row is None:
        return None
    return (
        Role.from_dict(json.loads(row["data"])),
        row["score"],
        json.loads(row["reasons"]),
        f"R{row['n']}",
    )


def suggested(
    conn: sqlite3.Connection, limit: int = 10, *, include_picked: bool = False
) -> list[dict]:
    store.ensure_schema(conn)
    statuses = ("suggested", "picked") if include_picked else ("suggested",)
    # a role from a board found by discovery (not a tracked board) never lists here, even
    # once it is picked for outreach: it has no score or reasons from this ranking
    marks = ",".join("?" * len(statuses))
    rows = conn.execute(
        f"SELECT rowid AS n, * FROM recruit_roles r WHERE status IN ({marks})"
        """ AND NOT EXISTS (SELECT 1 FROM recruit_discovered d
               WHERE substr(r.key, 1, length(d.key) + 1) = d.key || ':'
               AND NOT EXISTS (SELECT 1 FROM recruit_boards b
                   WHERE b.company_key IN (d.key, 'auto:' || lower(d.board))))"""
        " ORDER BY score DESC, first_seen DESC, key LIMIT ?",
        (*statuses, limit),
    ).fetchall()
    return [
        {
            "ref": f"R{r['n']}",
            "key": r["key"],
            "company": r["company"],
            "title": r["title"],
            "location": r["location"],
            "url": r["url"],
            "score": r["score"],
            "reasons": json.loads(r["reasons"]),
            "status": r["status"],
        }
        for r in rows
    ]


def set_status(conn: sqlite3.Connection, key: str, status: str) -> None:
    with store.transaction(conn):
        conn.execute("UPDATE recruit_roles SET status = ? WHERE key = ?", (status, key))


def utcnow() -> datetime:
    return datetime.now(UTC)
