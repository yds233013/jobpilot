"""The ``recruit`` background job: works on its own schedule and finishes the legwork.

Once a day (``[recruiting] sweep_hour``, local time; also on demand with ``/recruit`` or
``jobpilot recruit sweep``) it:

1. sweeps the job boards (failing boards are retried, skipped and reported),
2. picks the best new matching roles (``max_roles_per_sweep``),
3. finds the right people for each (``max_people_per_role``),
4. drafts a cold email + LinkedIn note per person (checked; weak drafts are dropped),
5. texts the user ONE batched message ("New roles for you: ... I drafted an email and a
   LinkedIn note for 3 people: ...") with [Approve all] [Review] [Skip]. (In chat, where
   the user asked, each person's draft is its own message instead: ``item_cards``.)

It also finishes application answers whose questions the user has answered.

It runs from the jobs engine's entry point (``Assistant.run_jobs``: the local service's
notify loop and ``jobpilot recruit sweep``), only when ``job_kinds_enabled`` contains
``recruit``. One sweep at a time (a lease), at most once per local day, and spend is
capped per sweep (``max_usd_per_sweep``: model tokens + web searches). Nothing outward
happens without a tap: approval creates Gmail drafts and a LinkedIn handoff list; the
user sends everything themselves."""

from __future__ import annotations

import logging
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from jobpilot.errors import CassetteMissError, LLMError, LLMUnavailableError
from jobpilot.recruiting import answers, outreach, people, roles, store
from jobpilot.recruiting.ats import Role
from jobpilot.recruiting.config import Company, RecruitingProfile
from jobpilot.recruiting.http import Fetch

log = logging.getLogger(__name__)
KIND = "recruit"


@dataclass
class Ctx:
    """Everything one sweep needs; tests and the gate build it with fakes."""

    cfg: object
    rp: RecruitingProfile
    conn: sqlite3.Connection
    llm: object  # LLMClient (fake transport in tests)
    mail: object | None
    voice: object
    providers: list
    home: Path
    fetch: Fetch | None = None
    sleep: object = None
    tracker: object = None
    spent: float = 0.0
    notes: list[str] = field(default_factory=list)
    # role key -> the people the user was just shown for it: drafting uses exactly them
    # (a second search found different people, so the chat named Audrey and drafted for
    # Kevin, 2026-11-02)
    known_people: dict = field(default_factory=dict)
    # company_brief's web search (brief.Search); None: the web_search tool on ``llm``
    brief_search: object = None
    # board discovery's web search (discover.Search); None: Claude + web_search
    search: object = None
    # the web_research tool's search (research.Search) and page reader (web.Reader);
    # None: Claude + web_search, and JobPilot's own read-only browser when it is installed
    web_search: object = None
    web_reader: object = None

    def cost(self) -> float:
        return self.spent + float(getattr(self.llm, "total_cost", 0.0) or 0.0)


@dataclass
class Out:
    text: str
    buttons: tuple[tuple[str, str], ...] = ()


def batch_buttons(b: dict) -> tuple[tuple[str, str], ...]:
    bid, n = b["id"], b["nonce"]
    return (
        ("Approve all", f"rc:ok:{bid}:{n}"),
        ("Review", f"rc:rv:{bid}:{n}"),
        ("Skip", f"rc:no:{bid}:{n}"),
    )


def item_buttons(b: dict, item_id: int) -> tuple[tuple[str, str], ...]:
    """Under one person's draft card (the card says who and #id; the buttons act on it)."""
    bid, n = b["id"], b["nonce"]
    return (
        ("Approve", f"rc:oki:{bid}:{item_id}:{n}"),
        ("Skip", f"rc:noi:{bid}:{item_id}:{n}"),
    )


def item_cards(b: dict) -> list[Out]:
    """One message per person with the whole draft and its own Approve / Skip: what the
    chat shows instead of a summary + "tap Review" (the user asked to see the drafts in
    every 2026-11-03 practice run that drafted)."""
    return [Out(outreach.item_text(i), item_buttons(b, i["id"])) for i in outreach.live_items(b)]


def company_for(rp: RecruitingProfile, role: Role) -> Company:
    for c in rp.companies:
        if c.board.lower() == role.board:
            return c
    return Company(name=role.company, ats=role.ats, board=role.board)


def draft_role(
    ctx: Ctx, role: Role, now: datetime, *, limit: int | None = None, ask: str = ""
) -> tuple[list, list[str]]:
    """People + passing drafts for one role: ([(person id, role, person row, draft)], notes)."""
    from jobpilot.recruiting import restrictions

    company = company_for(ctx.rp, role)
    rules = restrictions.dnc_rules(ctx.conn)
    rp = restrictions.corrected(ctx.conn, ctx.rp)  # corrected facts bind before the Save tap
    if restrictions.company_blocked(rules, role.company):
        return [], [f"{role.company}: on your do-not-contact list, so I didn't look for anyone "
                    "there"]
    if role.key in ctx.known_people:
        res = people.PeopleResult(list(ctx.known_people[role.key])[: limit or None], [])
    else:
        res = people.find_people(role, company, ctx.rp, ctx.providers, limit=limit,
                                 conn=ctx.conn)  # their LinkedIn connections first  # fmt: skip
    ctx.spent += res.cost_usd
    notes = list(res.notes)
    keep = [p for p in res.people if not restrictions.person_blocked(rules, p.name, role.company)]
    if len(keep) < len(res.people):  # never drafted for, however they were found
        n = len(res.people) - len(keep)
        notes.append(f"{role.company}: skipped {n} person{'s' * (n != 1)} on your "
                     "do-not-contact list")
        res = people.PeopleResult(keep, res.notes, res.cost_usd)
    if not res.people:
        notes.append(f"{role.company}: nobody found for {role.title}")
        return [], notes
    ids = people.save_people(ctx.conn, role.key, res.people, now)
    items = []
    for pid, p in zip(ids, res.people, strict=True):
        if ctx.cost() >= ctx.rp.max_usd_per_sweep:
            notes.append(f"stopped at the ${ctx.rp.max_usd_per_sweep:.2f} spend cap")
            break
        try:
            d = outreach.write(ctx.llm, ctx.voice, role, p, rp, ask=ask)
        except CassetteMissError:
            raise
        except LLMError as e:
            notes.append(f"{p.name}: couldn't draft ({e})")
            continue
        if d.problems:
            notes.append(f"{p.name}: dropped a weak draft ({d.problems[0]})")
            continue
        row = dict(ctx.conn.execute("SELECT * FROM recruit_people WHERE id = ?", (pid,)).fetchone())
        items.append((pid, role, row, d))
    return items, notes


def outreach_batch(
    ctx: Ctx, picked: list[Role], now: datetime, origin: str, *, ask: str = ""
) -> tuple[dict | None, list[str]]:
    items, notes = [], []
    for role in picked:
        if ctx.cost() >= ctx.rp.max_usd_per_sweep:
            notes.append(f"stopped at the ${ctx.rp.max_usd_per_sweep:.2f} spend cap")
            break
        got, n = draft_role(ctx, role, now, ask=ask)
        items += got
        notes += n
        roles.set_status(ctx.conn, role.key, "picked")
    if not items:
        return None, notes
    bid = outreach.create_batch(ctx.conn, origin, items, now, summary="")
    b = outreach.batch(ctx.conn, bid)
    return b, notes


MAX_ATTEMPTS_PER_DAY = 3
RETRY_AFTER = timedelta(hours=2)  # after a failed attempt: 2 h, then 4 h


def due(conn: sqlite3.Connection, rp: RecruitingProfile, now: datetime, tz) -> bool:
    """After sweep_hour, once per local day; a sweep that died is retried at most
    MAX_ATTEMPTS_PER_DAY times, backing off (each attempt may spend up to the cap)."""
    local = now.astimezone(tz)
    day = local.date().isoformat()
    if local.hour < rp.sweep_hour or store.get_state(conn, "last_sweep_day") == day:
        return False
    att = store.get_state(conn, "sweep_attempts") or {}
    if att.get("day") != day:
        return True
    n = int(att.get("n", 0))
    if n >= MAX_ATTEMPTS_PER_DAY:
        return False
    return now >= datetime.fromisoformat(att["at"]) + RETRY_AFTER * (2 ** max(0, n - 1))


def _record_attempt(conn: sqlite3.Connection, now: datetime, tz) -> None:
    day = now.astimezone(tz).date().isoformat()
    att = store.get_state(conn, "sweep_attempts") or {}
    n = int(att.get("n", 0)) + 1 if att.get("day") == day else 1
    store.set_state(conn, "sweep_attempts", {"day": day, "n": n, "at": store.now_s(now)})


def run(ctx: Ctx, now: datetime, *, force: bool = False) -> list[Out]:
    """One sweep (if due, or ``force``) plus finished application answers. Never raises
    for a board, provider or model failure: it reports and finishes."""
    conn = store.ensure_schema(ctx.conn)
    tz = ctx.cfg.tz
    out: list[Out] = []
    out += finish_answers(ctx, now)
    if not force and not due(conn, ctx.rp, now, tz):
        return out
    owner = secrets.token_hex(6)
    if not store.claim_lease(conn, "sweep", owner, now):
        return out
    try:
        if not force and not due(conn, ctx.rp, now, tz):  # another sweep just finished
            return out
        _record_attempt(conn, now, tz)  # before any spend: a crash can't retry every tick
        if not ctx.rp.companies:
            store.set_state(conn, "last_sweep_day", now.astimezone(tz).date().isoformat())
            return (
                out
                + [
                    Out(
                        "Role finder: no companies in [recruiting] companies of "
                        "profile.toml yet, so there was nothing to search."
                    )
                ]
                if force
                else out
            )
        rep = roles.sweep(conn, ctx.rp, now=now, fetch=ctx.fetch, sleep=ctx.sleep)
        from jobpilot.recruiting import filters, restrictions

        st = restrictions.standing(conn, getattr(ctx.cfg, "home", None))
        screened = [(x.role, filters.screen(x.role, ctx.rp, now, standing=st))
                    for x in rep.suggested]  # fmt: skip
        pool = [r for r, v in screened if v.kept]
        skipped = [(r, v.dropped_for) for r, v in screened if not v.kept]
        new = set(rep.new_keys)
        picked = sorted(pool, key=lambda r: (r.key not in new,))[: ctx.rp.max_roles_per_sweep]
        b, notes = (None, [])
        if picked:
            try:
                b, notes = outreach_batch(ctx, picked, now, "agent")
            except LLMUnavailableError as e:
                notes = [f"the model is unavailable ({e}); I'll try again tomorrow"]
                for r in picked:  # not picked after all: they come back next sweep
                    roles.set_status(conn, r.key, "suggested")
        notes = sorted(dict.fromkeys(notes), key=lambda n: "spend cap" not in n)  # cap first
        if b is not None:
            text = outreach.summary_text(b)
            if notes:
                text += "\n\nNotes: " + "; ".join(notes[:4])
            out.append(Out(text, batch_buttons(b)))
        elif picked:
            out.append(
                Out(
                    f"Found {len(picked)} new matching role(s) "
                    f"({'; '.join(f'{r.title} at {r.company}' for r in picked)}) but drafted "
                    "nothing: "
                    + "; ".join(notes[:4] or ["no people found"])
                    + "\nSee them with /roles."
                )
            )
        elif force:
            out.append(Out(f"Searched {len(rep.boards_ok)} board(s): no new matching roles."))
        if rep.to_report:
            out.append(
                Out(
                    f"Heads up: I couldn't read the job board of "
                    f"{', '.join(rep.to_report)} for a few days running. I'll keep "
                    "retrying; check the company name in [recruiting] companies."
                )
            )
        store.set_state(conn, "last_sweep_day", now.astimezone(tz).date().isoformat())
        store.set_state(
            conn,
            "last_sweep",
            {
                "at": store.now_s(now),
                "cost_usd": round(ctx.cost(), 4),
                "report": rep.as_dict(),
                "notes": notes[:20],
                "picked": [{"company": r.company, "title": r.title} for r in picked],
                "skipped": [{"company": r.company, "title": r.title, "why": why}
                            for r, why in skipped[:10]],
            },
        )
        return out
    finally:
        store.release_lease(conn, "sweep", owner)


def finish_answers(ctx: Ctx, now: datetime) -> list[Out]:
    out = []
    for d in answers.waiting(ctx.conn):
        state = answers.ready(d)
        if state == "waiting":
            continue
        try:
            d = answers.draft(ctx.conn, ctx.llm, ctx.voice, ctx.rp, d["id"], now=now)
        except CassetteMissError:
            raise
        except LLMError as e:
            log.warning("application answer %s: %s", d["id"], e)
            continue
        out.append(Out(answers.render(d)))
    return out
