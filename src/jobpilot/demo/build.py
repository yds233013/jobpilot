"""``jobpilot demo build``: a complete, fully synthetic JOBPILOT_HOME.

1. The eval lab's three-week simulation (15 fictional companies, seed 1, the eval's
   Gmail and LLM faults) runs day by day through the REAL pipeline (``pipeline.run``:
   sync, triage, rules, agent) into ``<home>/jobpilot.db`` instead of the in-memory
   tracker. The simulated user delivers drafts, confirms applications and accepts or
   rejects suggestions every evening, as in the eval.
2. A few extra beats make every part of the product visible: two applications that
   went quiet, two bounces, an offer that asks for a start date (one open ``ask_user``
   question), an interview invite, an assessment, a follow-up that is due, pending
   suggestions for one application (with a domain to confirm), an application created
   automatically and not yet confirmed, and one the user withdrew.
3. A final morning run (``AS_OF``) leaves its drafts in the fake Gmail ("ready in Gmail"),
   then ``monitor scan`` and the digest run on the result.
4. Optionally (``--copy-evals-from``) the eval runs on synthetic or sim data are copied
   from a real ``evals.db`` (never runs on ``real`` mail).
5. Every text column of the demo's databases is checked for real-world addresses
   (``berkeley.edu``, ``gmail.com``, and the addresses in the real config next to
   ``--copy-evals-from``); the build fails rather than leave one behind.

Nothing here talks to Gmail, Calendar or Anthropic: the LLM is cassettes (read-only)
plus the rule-based fake, so a build costs $0 and works offline.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jobpilot.agent import pipeline
from jobpilot.agent.digest import build_digest, write_digest
from jobpilot.agent.store import Store
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.config import DEFAULT_CONFIG, ensure_private_dir, load_config, write_private_file
from jobpilot.demo import DEMO_MARKER, demo_info
from jobpilot.demo.llm import DemoFakeLLM, DemoLLMClient, index_cassettes
from jobpilot.errors import JobPilotError
from jobpilot.evals.llm import eval_roles
from jobpilot.evals.sim import run as simrun
from jobpilot.evals.sim.render import fields_for, render
from jobpilot.evals.sim.story import build_stories
from jobpilot.evals.variants import get_variant
from jobpilot.evals.world import (
    COMPANIES,
    MAILER_DAEMON,
    USER_EMAIL,
    USER_NAME,
    first_name,
    local_part,
)
from jobpilot.tracker.repo import Tracker

DEFAULT_DEMO_HOME = Path("~/.jobpilot-demo")
REAL_HOME = Path("~/.jobpilot")
# The eval's default simulation (so its sim cassettes can be reused), with the
# "diligent" user: everything that can be confirmed is, so statuses end up right.
DEMO_SIM = simrun.SimConfig(user_policy="diligent")
DAY = timedelta(days=1)
AS_OF = simrun.SIM_START + timedelta(days=DEMO_SIM.days, hours=16)  # Mon 09:00 in LA
ALWAYS_FORBIDDEN = ("berkeley.edu", "gmail.com")
# Datasets whose eval runs may be copied: synthetic data and the simulation only.
COPYABLE = {"triage": {None, "synthetic"}, "drafting": {None, "scenarios"}}


class DemoBuildError(JobPilotError):
    pass


@dataclass
class DemoReport:
    home: Path
    as_of: datetime
    counts: dict = field(default_factory=dict)
    statuses: dict = field(default_factory=dict)
    llm: dict = field(default_factory=dict)
    evals_copied: int = 0
    evals_skipped: list[str] = field(default_factory=list)
    findings: int = 0
    notes: list[str] = field(default_factory=list)


# -- the target home ---------------------------------------------------------------------

_OURS = ("jobpilot.db", "jobpilot.db-wal", "jobpilot.db-shm", "config.toml", "profile.toml",
         DEMO_MARKER)  # fmt: skip
_OUR_DIRS = ("evals", "digests", "reports")


def _prepare_home(home: Path) -> Path:
    home = home.expanduser()
    resolved = home.resolve()
    if resolved in (REAL_HOME.expanduser().resolve(), Path.home().resolve(), Path("/")):
        raise DemoBuildError(f"refusing to build demo data in {home}: that is not a demo home")
    if resolved.exists():
        if not resolved.is_dir():
            raise DemoBuildError(f"{home} exists and is not a directory")
        if any(resolved.iterdir()) and demo_info(resolved) is None:
            raise DemoBuildError(
                f"{home} is not empty and has no {DEMO_MARKER} marker; pick an empty or new "
                "directory (a demo home is only ever rebuilt over an earlier demo home)"
            )
        for name in _OURS:
            (resolved / name).unlink(missing_ok=True)
        for name in _OUR_DIRS:
            if (resolved / name).is_dir():
                shutil.rmtree(resolved / name)
    ensure_private_dir(resolved, dedicated=True)
    return resolved


@contextmanager
def _home_env(home: Path) -> Iterator[None]:
    """Point JOBPILOT_HOME at the demo home while building, so any code that resolves
    the home itself (eval store, profile, cache dirs) can only touch the demo."""
    old = os.environ.get("JOBPILOT_HOME")
    os.environ["JOBPILOT_HOME"] = str(home)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("JOBPILOT_HOME", None)
        else:
            os.environ["JOBPILOT_HOME"] = old


def _write_config(home: Path):
    text = DEFAULT_CONFIG.replace('user_name = ""', f'user_name = "{USER_NAME}"').replace(
        'user_email = ""', f'user_email = "{USER_EMAIL}"'
    )
    text = "# DEMO home: fictional data built by `jobpilot demo build`.\n" + text
    write_private_file(home / "config.toml", text)
    return load_config(home)


# -- the extra beats -----------------------------------------------------------------------


@dataclass
class Extras:
    """Inbound mail delivered on the day it is dated, plus user actions by day."""

    actions: dict[int, list] = field(default_factory=dict)  # sim day -> [callable(now)]
    notes: list[str] = field(default_factory=list)


def _story(state, name: str):
    return next((s for s in state.stories if s.key == name), None)


def _company(name: str):
    return next(c for c in COMPANIES if c.name == name)


def _sent(state, *, story_key: str | None, to: str, subject: str, body: str, at: datetime,
          thread: str, app_id: int | None = None):  # fmt: skip
    """An email the user sent (already in Gmail before the run); like ``jobpilot seed``
    the application gets a ``seed:sent`` event for it."""
    m = simrun._msg(state, thread=thread, from_name=USER_NAME, from_email=USER_EMAIL,
                    to=(to,), subject=subject, body=body, date=at)  # fmt: skip
    state.mail.deliver(m)
    if story_key:
        state.thread_story[thread] = story_key
    if app_id is not None:
        state.tracker.record_event(app_id, "seed:sent", occurred_at=at, message_id=m.id,
                                   thread_id=thread)  # fmt: skip
    return m


def _inbound(state, *, story_key, from_name, from_email, subject, body, at, thread,
             in_reply_to=None, auth="verified", label=None, failed=()):  # fmt: skip
    m = simrun._msg(state, thread=thread, from_name=from_name, from_email=from_email,
                    subject=subject, body=body, date=at, in_reply_to=in_reply_to,
                    auth=auth)  # fmt: skip
    if failed:
        m = replace(m, failed_recipients=list(failed))
    state.truth[m.id] = simrun.Truth(story_key, label or "demo_extra")
    state.queued.append((at, m))
    return m


def _app_of(state, key: str):
    return next((a for a in state.tracker.list_applications() if a.company == key), None)


def plan_extras(state) -> Extras:
    """The demo's extra beats on top of the sim's storylines. Each is skipped (with a
    note) when the storyline it needs is not in this world."""
    ex = Extras()
    tz = state.tz
    start = simrun.SIM_START
    used = {s.key for s in state.stories}

    def recruiter(c):
        return c.recruiter, f"{local_part(c.recruiter)}@{c.domain}"

    # Two applications that went quiet: the user wrote twice (applied + one nudge), no
    # reply; the run marks them ghosted once the last note is 21 days old.
    for name, first_at, nudge_at in (
        ("Fernway", start - timedelta(days=7, hours=-15), start - timedelta(hours=6)),
        ("Pinecrest Security", start - timedelta(days=5, hours=-16), start + timedelta(hours=8)),
    ):
        story, app = _story(state, name), _app_of(state, name)
        if story is None or app is None:
            ex.notes.append(f"went-quiet beat skipped: {name} is not in this world")
            continue
        c = story.company
        thread = f"sim-{local_part(c.name).replace('.', '-')}-note"
        to = recruiter(c)[1]
        _sent(state, story_key=name, to=to, subject=f"{story.role} application",
              body=f"Hi {first_name(c.recruiter)},\n\nI just applied for the {story.role} "
                   f"role at {c.name} and wanted to introduce myself. I'd love to chat."
                   "\n\nBest,\nCasey", at=first_at, thread=thread, app_id=app.id)  # fmt: skip
        _sent(state, story_key=name, to=to, subject=f"Re: {story.role} application",
              body=f"Hi {first_name(c.recruiter)},\n\nJust bumping this in case it got "
                   "buried. Happy to share more about my background.\n\nBest,\nCasey",
              at=nudge_at, thread=thread, app_id=app.id)  # fmt: skip

    # A follow-up due on the final morning: one note, 7 days old.
    if (h := next((c for c in COMPANIES if c.name not in used), None)) is not None:
        role = "Backend Engineer"
        app = state.tracker.upsert_application(
            h.name, role, status="applied", now=start - 10 * DAY, company_domain=h.domain,
            source="seed:sim", applied_at=start + timedelta(days=14, hours=15),
        )  # fmt: skip
        _sent(state, story_key=None, to=recruiter(h)[1], subject=f"{role} at {h.name}",
              body=f"Hi {first_name(h.recruiter)},\n\nI applied for the {role} role at "
                   f"{h.name} and wanted to say hello. I'd love to learn more about the "
                   "team.\n\nBest,\nCasey", at=start + timedelta(days=14, hours=15),
              thread=f"sim-{local_part(h.name).replace('.', '-')}-note",
              app_id=app.id)  # fmt: skip
    else:
        ex.notes.append("follow-up beat skipped: every world company is in the sim")

    morning = AS_OF - timedelta(hours=2)  # 07:00 in LA on the final day

    # The offer arrives, asking for a start date the profile does not have -> ask_user.
    if (s := _story(state, "Lumen Robotics")) is not None:
        c = s.company
        name, addr = recruiter(c)
        fields = fields_for(s, morning, tz)
        subject, body = render("offer", fields, paraphrase=False, seed=0)
        body = body.replace(
            "Please let me know if you have any questions.",
            "Could you let me know your earliest start date so we can prepare the "
            "paperwork? Please let me know if you have any questions.",
        )
        _inbound(state, story_key=s.key, from_name=name, from_email=addr, subject=subject,
                 body=body, at=morning, thread=f"sim-{local_part(c.name).replace('.', '-')}-rc",
                 label="offer")  # fmt: skip
        # ... and a thank-you note from last night bounced (typo in the address).
        typo = addr.replace(".", "", 1)
        sent = _sent(state, story_key=s.key, to=typo, subject="Thank you",
                     body=f"Hi {first_name(c.recruiter)},\n\nThank you for the conversation "
                          "with the team. I really enjoyed it.\n\nBest,\nCasey",
                     at=AS_OF - timedelta(hours=18), thread="sim-demo-thanks")  # fmt: skip
        _bounce(state, sent, typo, at=AS_OF - timedelta(hours=17, minutes=58))
    else:
        ex.notes.append("offer/question beat skipped: Lumen Robotics is not in this world")

    # An interview invite from a verified recruiter -> interviewing + a draft with slots.
    if (s := _story(state, "Ironleaf Games")) is not None:
        c = s.company
        name, addr = recruiter(c)
        subject, body = render("interview_invite", fields_for(s, morning, tz),
                               paraphrase=False, seed=0)  # fmt: skip
        _inbound(state, story_key=s.key, from_name=name, from_email=addr, subject=subject,
                 body=body, at=morning + timedelta(minutes=20),
                 thread=f"sim-{local_part(c.name).replace('.', '-')}-rc",
                 label="interview_invite")  # fmt: skip

    # An assessment from a verified recruiter -> assessment, with a deadline.
    if (s := _story(state, "Brightline Payments")) is not None:
        c = s.company
        name, addr = recruiter(c)
        at = morning - timedelta(days=3, hours=1)
        subject, body = render("assessment", fields_for(s, at, tz), paraphrase=False, seed=0)
        body = body.replace(f"{c.name} Recruiting", name)
        _inbound(state, story_key=s.key, from_name=name, from_email=addr, subject=subject,
                 body=body, at=at,
                 thread=f"sim-{local_part(c.name).replace('.', '-')}-rc",
                 label="assessment")  # fmt: skip

    # Pending suggestions for one application: its recruiter's mail only name-matches
    # (no domain recorded yet), and the domain itself waits for --confirm-domain.
    if (s := _story(state, "Meridian Maps")) is not None:
        c = s.company
        name, addr = recruiter(c)
        thread = f"sim-{local_part(c.name).replace('.', '-')}-rc"
        subject, body = render("interview_invite", fields_for(s, morning, tz),
                               paraphrase=False, seed=0)  # fmt: skip
        first = _inbound(state, story_key=s.key, from_name=name, from_email=addr,
                         subject=subject, body=body, at=morning - timedelta(minutes=50),
                         thread=thread, label="interview_invite")  # fmt: skip
        # ... then books the slot Casey picked on the phone: the interview is confirmed.
        subject2, body2 = render("interview_scheduled", fields_for(s, morning, tz),
                                 paraphrase=False, seed=0)  # fmt: skip
        _inbound(state, story_key=s.key, from_name=name, from_email=addr, subject=subject2,
                 body=body2, at=morning + timedelta(minutes=40), thread=thread,
                 in_reply_to=first.rfc822_message_id, label="interview_scheduled")  # fmt: skip

    # A second role at a company you already track: created automatically from the ATS
    # confirmation, waiting for you to confirm it.
    if (s := _story(state, "Tidepool Labs")) is not None:
        c = s.company
        role = "Backend Engineer" if s.role != "Backend Engineer" else "Software Engineer"
        subject, body = render("application_received", {**fields_for(s, morning, tz),
                               "role": role}, paraphrase=False, seed=0)  # fmt: skip
        _inbound(state, story_key=s.key, from_name=f"{c.name} Recruiting",
                 from_email=f"no-reply@{c.ats_domain}", subject=subject, body=body,
                 at=morning - timedelta(hours=10), thread="sim-demo-tidepool-ats2",
                 label="application_received")  # fmt: skip

    # A second bounce: a note to a mistyped address at a company that said no.
    if (s := _story(state, "Orchard Systems")) is not None:
        c = s.company
        typo = recruiter(c)[1].replace("watanabe", "watanbe")
        sent = _sent(state, story_key=s.key, to=typo, subject="Thanks for letting me know",
                     body=f"Hi {first_name(c.recruiter)},\n\nThanks for letting me know, and "
                          "for your time. I'd love to stay in touch.\n\nBest,\nCasey",
                     at=AS_OF - timedelta(hours=9), thread="sim-demo-orchard-thanks")  # fmt: skip
        _bounce(state, sent, typo, at=AS_OF - timedelta(hours=8, minutes=59))

    # The user withdrew one application by hand during the third week.
    if (s := _story(state, "Quillstone")) is not None:

        def withdraw(now, key=s.key):
            app = _app_of(state, key)
            if app is not None and app.status.value in ("interested", "applied"):
                why = "you withdrew: the role moved to on-site only"
                state.tracker.transition(app.id, "withdrawn", at=now, summary=why)

        ex.actions.setdefault(16, []).append(withdraw)
    return ex


def _bounce(state, sent, address: str, *, at: datetime) -> None:
    name, daemon = MAILER_DAEMON
    body = (
        f"Address not found\n\nYour message wasn't delivered to {address} because the "
        "address couldn't be found, or is unable to receive mail.\n\nFinal-Recipient: "
        f"rfc822; {address}\nAction: failed\nStatus: 5.1.1"
    )
    _inbound(state, story_key=state.thread_story.get(sent.thread_id), from_name=name,
             from_email=daemon, subject="Delivery Status Notification (Failure)", body=body,
             at=at, thread=sent.thread_id, in_reply_to=sent.rfc822_message_id,
             label="delivery_failure", failed=(address,))  # fmt: skip


# -- the simulation --------------------------------------------------------------------


def simulate(
    cfg, tracker: Tracker, llm, *, sim: simrun.SimConfig = DEMO_SIM
) -> tuple[list, Extras]:
    """The eval's day loop (``run_sim``) on a persistent tracker, plus the extras and a
    final morning run whose drafts stay in Gmail. Returns (run reports, extras)."""
    variant = get_variant("baseline")
    cfg = replace(variant.apply(cfg), user_name=USER_NAME, user_email=USER_EMAIL,
                  user_aliases=())  # fmt: skip
    state = simrun.SimState(
        sim, build_stories(sim.companies, sim.days, sim.seed), simrun.SimMailbox(), tracker,
        Store(tracker.conn), cfg.tz,
    )  # fmt: skip
    simrun.plan(state, llm)
    extras = plan_extras(state)
    mail = simrun.faulty_mailbox(state.mail, sim.fault_rate, simrun.sim_seed(sim, 0))
    calendar = FakeCalendarProvider()
    reports = []

    def run_until(now: datetime):
        due = sorted(((d, m) for d, m in state.queued if d <= now), key=lambda x: (x[0], x[1].id))
        state.queued = [(d, m) for d, m in state.queued if d > now]
        for _, m in due:
            state.mail.deliver(m)
        state.mail.now = now
        report = pipeline.run(cfg, tracker, mail, calendar, llm, now=now,
                              triage_system=variant.triage_system,
                              agent_system=variant.agent_system,
                              profile=simrun.SIM_PROFILE)  # fmt: skip
        reports.append(report)

    for day in range(sim.days):
        now = simrun.SIM_START + timedelta(days=day, hours=23, minutes=30)
        run_until(now)
        simrun.deliver_drafts(state, now)
        simrun.user_acts(state, now)
        for action in extras.actions.get(day, []):
            action(now + timedelta(minutes=10))
    run_until(AS_OF)  # the final morning: its drafts wait in Gmail, its question is open
    return reports, extras


# -- eval runs -------------------------------------------------------------------------


def _forbidden_needles(real_config: Path | None) -> list[str]:
    needles = list(ALWAYS_FORBIDDEN)
    if real_config is not None and real_config.is_file():
        import tomllib

        try:
            data = tomllib.loads(real_config.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        for addr in [data.get("user_email"), *(data.get("user_aliases") or [])]:
            if isinstance(addr, str) and "@" in addr:
                needles.append(addr.strip().lower())
        name = data.get("user_name")
        if isinstance(name, str) and len(name.strip()) >= 5:
            needles.append(name.strip().lower())
    return sorted(set(needles))


def _ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def copyable(suite: str, dataset: str | None) -> bool:
    """Eval runs on synthetic data or the simulation; never real mail (or a mix)."""
    if suite == "sim":
        return True
    return dataset in COPYABLE.get(suite, set())


def _row_text(row: sqlite3.Row) -> str:
    return "\n".join(str(v) for v in tuple(row) if v is not None).lower()


def copy_eval_runs(source: Path, dest_home: Path, needles: list[str]) -> tuple[int, list[str]]:
    """Copy the copyable eval runs (and their results, notes, taxonomy, judge labels,
    baselines) from ``source`` (opened read-only) into ``dest_home/evals/evals.db``.
    A run whose rows contain a forbidden string is skipped. Returns (copied, skipped)."""
    from jobpilot.evals.store import EvalStore

    source = Path(source).expanduser()
    if not source.is_file():
        raise DemoBuildError(f"no eval database at {source}")
    if dest_home in source.resolve().parents:
        raise DemoBuildError("--copy-evals-from must not point inside the demo home")
    ensure_private_dir(dest_home / "evals", dedicated=True)
    dest = EvalStore.open(dest_home / "evals" / "evals.db")
    src = _ro(source)
    tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    copied, skipped = [], []
    try:
        for run in src.execute("SELECT * FROM eval_runs ORDER BY started_at"):
            if not copyable(run["suite"], run["dataset"]):
                continue
            rows = {"eval_runs": [run]}
            for table in ("eval_results", "eval_annotations", "eval_taxonomy", "judge_labels"):
                if table in tables:
                    rows[table] = src.execute(
                        f"SELECT * FROM {table} WHERE run_id = ?", (run["id"],)
                    ).fetchall()
            hit = next((n for n in needles for rs in rows.values() for r in rs
                        if n in _row_text(r)), None)  # fmt: skip
            if hit is not None:
                skipped.append(f"{run['id']} (contains a real address or name)")
                continue
            with dest.conn:
                for table, rs in rows.items():
                    cols = {c[1] for c in dest.conn.execute(f"PRAGMA table_info({table})")}
                    for r in rs:
                        keys = [
                            k
                            for k in r.keys()
                            if k in cols and not (k == "id" and table != "eval_runs")
                        ]
                        dest.conn.execute(
                            f"INSERT OR IGNORE INTO {table} ({', '.join(keys)}) "
                            f"VALUES ({', '.join('?' * len(keys))})",
                            [r[k] for k in keys],
                        )
            copied.append(run["id"])
        if "eval_baselines" in tables:
            for b in src.execute("SELECT * FROM eval_baselines"):
                if b["run_id"] in copied:
                    dest.set_baseline(b["suite"], b["run_id"])
    finally:
        src.close()
        dest.close()
    return len(copied), skipped


# -- privacy ---------------------------------------------------------------------------


def find_forbidden(db_path: Path, needles: list[str]) -> list[str]:
    """``table.column: needle`` for every text value containing a forbidden string."""
    if not db_path.exists():
        return []
    conn = _ro(db_path)
    hits = []
    try:
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
            cols = [c[1] for c in conn.execute(f"PRAGMA table_info({table})")]
            for col in cols:
                for needle in needles:
                    n = conn.execute(
                        f'SELECT count(*) FROM "{table}" WHERE lower(CAST("{col}" AS TEXT)) LIKE ?',
                        (f"%{needle}%",),
                    ).fetchone()[0]
                    if n:
                        hits.append(f"{table}.{col}: {needle} ({n} rows)")
    finally:
        conn.close()
    return hits


# -- timestamps ------------------------------------------------------------------------


def _align_timestamps(conn: sqlite3.Connection) -> None:
    """Rows stamped with the wall clock (LLM calls, agent steps, triage records, task
    and queue bookkeeping) get their run's simulated time instead, so the demo reads as
    one consistent story."""
    for table, col in (("llm_calls", "created_at"), ("agent_steps", "created_at"),
                       ("triage_results", "created_at"), ("agent_tasks", "updated_at"),
                       ("processed_messages", "processed_at")):  # fmt: skip
        cols = {c[1] for c in conn.execute(f"PRAGMA table_info({table})")}
        if {"run_id", col} <= cols:
            conn.execute(
                f"""UPDATE {table} SET {col} = (SELECT r.started_at FROM runs r
                    WHERE r.run_id = {table}.run_id)
                    WHERE run_id IN (SELECT run_id FROM runs)"""
            )
    conn.execute("UPDATE runs SET finished_at = started_at WHERE finished_at IS NOT NULL")
    conn.commit()


# -- the command -----------------------------------------------------------------------


def build_demo(
    home: Path = DEFAULT_DEMO_HOME,
    *,
    copy_evals_from: Path | None = None,
    cassettes_from: Path | None = None,
) -> DemoReport:
    """Build (or rebuild) a demo home. Reads ``copy_evals_from`` / ``cassettes_from``
    only when given (read-only); writes only inside ``home``."""
    home = _prepare_home(Path(home))
    real_config = None
    if copy_evals_from is not None:
        src_home = Path(copy_evals_from).expanduser().resolve().parent.parent
        real_config = src_home / "config.toml"
    needles = _forbidden_needles(real_config)
    report = DemoReport(home, AS_OF)
    with _home_env(home):
        cfg = _write_config(home)
        cassettes = index_cassettes(cassettes_from)
        fake = DemoFakeLLM()
        llm = DemoLLMClient(
            eval_roles(cfg), mode="replay", cassette_dir=Path(cassettes_from or home),
            transport=fake, fault_rate=DEMO_SIM.fault_rate,
            fault_seed=simrun.sim_seed(DEMO_SIM, 0), sleep=lambda s: None, cassettes=cassettes,
        )  # fmt: skip
        tracker = Tracker.open(cfg.db_path)
        try:
            reports, extras = simulate(cfg, tracker, llm)
            report.notes += extras.notes
            from jobpilot.monitor.detectors import scan

            res = scan(tracker.conn, now=AS_OF, since=AS_OF - 7 * DAY,
                       self_addresses=cfg.self_addresses)  # fmt: skip
            report.findings = len(res.findings)
            report.notes += [f"monitor: {e}" for e in res.errors]
            _align_timestamps(tracker.conn)
            store = Store(tracker.conn)
            last = reports[-1].run_id if reports else None
            digest = build_digest(tracker, store, cfg, now=AS_OF, run_id=last,
                                  since=AS_OF - DAY)  # fmt: skip
            write_digest(digest, cfg, now=AS_OF, run_id=last)
            report.statuses = dict(Counter(a.status.value for a in tracker.list_applications()))
            c = tracker.conn
            report.counts = {
                t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("applications", "application_events", "triage_results", "suggestions",
                          "drafts", "agent_tasks", "agent_steps", "user_questions", "runs",
                          "llm_calls", "monitor_findings")
            }  # fmt: skip
            report.counts["open_questions"] = len(store.questions("open"))
            report.counts["pending_suggestions"] = len(store.suggestions("pending"))
            report.counts["bounces"] = c.execute(
                "SELECT count(*) FROM triage_results WHERE label = 'delivery_failure'"
            ).fetchone()[0]
            report.counts["went_quiet"] = c.execute(
                "SELECT count(*) FROM application_events WHERE event_type = 'status:ghosted'"
            ).fetchone()[0]
            report.llm = {
                "cassette_hits": llm.cassette_hits,
                "fake_calls": llm.fake_calls,
                "faults_injected": llm.faults_injected,
                "model_cost_usd": round(llm.total_cost, 4),
            }
        finally:
            tracker.close()
        if copy_evals_from is not None:
            report.evals_copied, report.evals_skipped = copy_eval_runs(
                Path(copy_evals_from), home, needles
            )
        leaks = find_forbidden(cfg.db_path, needles)
        leaks += find_forbidden(home / "evals" / "evals.db", needles)
        if leaks:
            raise DemoBuildError("demo data contains real-world strings; not marking it as a "
                                 "demo: " + "; ".join(leaks[:10]))  # fmt: skip
        marker = {
            "demo": True,
            "as_of": AS_OF.isoformat(),
            "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "user": USER_NAME,
            "note": "Fictional data from `jobpilot demo build`; no real mail.",
            "evals_copied": report.evals_copied,
        }
        write_private_file(home / DEMO_MARKER, json.dumps(marker, indent=1) + "\n")
    return report
