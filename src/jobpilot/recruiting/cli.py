"""``jobpilot recruit ...``: the same capabilities as the Telegram commands.

Nothing here sends anything: ``approve`` creates Gmail drafts and LinkedIn handoff
entries after you confirm what it shows you."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

recruit_app = typer.Typer(
    no_args_is_help=True, help="Find roles and people, draft outreach (drafts only)."
)
answer_app = typer.Typer(no_args_is_help=True, help="Application-question co-writer.")
recruit_app.add_typer(answer_app, name="answer")
console = Console()


def _now() -> datetime:
    return datetime.now(UTC)


def _fail(msg: str) -> None:
    console.print(f"[red]Error:[/red] {escape(msg)}")
    raise typer.Exit(1)


def _say(text: str) -> None:
    console.print(text, markup=False, highlight=False)


@contextmanager
def _ctx(*, gmail: bool = False) -> Iterator:
    from jobpilot.config import load_config
    from jobpilot.errors import JobPilotError
    from jobpilot.recruiting.assistant import build_ctx
    from jobpilot.tracker.repo import Tracker

    try:
        cfg = load_config()
        tracker = Tracker.open(cfg.db_path)
    except JobPilotError as e:
        _fail(str(e))
    try:
        mail = None
        if gmail:
            from jobpilot import cli as main_cli

            try:
                mail = main_cli.make_mail_provider(cfg)
            except JobPilotError as e:
                console.print(
                    f"[yellow]Gmail unavailable ({escape(str(e))}); "
                    "no drafts or voice samples.[/yellow]"
                )
        try:
            yield build_ctx(cfg, tracker.conn, mail=mail, tracker=tracker)
        except JobPilotError as e:
            _fail(str(e))
    finally:
        tracker.close()


@recruit_app.command("roles")
def roles_cmd(
    refresh: bool = typer.Option(False, "--refresh", help="Search the boards now."),
    limit: int = typer.Option(10, "--limit", min=1, max=100),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Matching roles from the configured job boards, ranked with reasons."""
    from jobpilot.recruiting import roles

    with _ctx() as ctx:
        if refresh or not roles.suggested(ctx.conn, 1, include_picked=True):
            if not ctx.rp.companies:
                _fail("no companies in [recruiting] companies of profile.toml")
            rep = roles.sweep(ctx.conn, ctx.rp, now=_now())
            _say(
                f"Searched {len(rep.boards_ok)} board(s): {rep.total} open roles, "
                f"{len(rep.suggested)} match."
            )
            for k, e in rep.boards_failed.items():
                _say(f"  board failed (will retry next sweep): {k}: {e}")
        rows = roles.suggested(ctx.conn, limit, include_picked=True)
        if as_json:
            _say(json.dumps(rows, indent=1))
            return
        for r in rows:
            _say(
                f"{r['ref']:>5}  {r['score']:>3}  {r['title']} | {r['company']} | "
                f"{r['location']}\n        {'; '.join(r['reasons'])}\n        {r['url']}"
            )


@recruit_app.command("people")
def people_cmd(role: str = typer.Argument(..., help="R12 or the role key")) -> None:
    """Who to contact about one role (Apollo if set up: recruit setup-apollo; else web search)."""
    from jobpilot.recruiting import agent, people, roles

    with _ctx() as ctx:
        got = roles.get_role(ctx.conn, role)
        if got is None:
            _fail(f"no role {role}; see jobpilot recruit roles")
        r = got[0]
        res = people.find_people(r, agent.company_for(ctx.rp, r), ctx.rp, ctx.providers,
                                 conn=ctx.conn)  # fmt: skip
        people.save_people(ctx.conn, r.key, res.people, _now())
        for p in res.people:
            _say(
                f"- {p.name} | {p.title} | {p.kind} | {p.email or '-'} ({p.email_status}) | "
                f"{p.linkedin_url or '-'} | via {p.source}"
            )
        for n in res.notes:
            _say(f"  note: {n}")
        _say(f"(web search spend ${res.cost_usd:.2f}; model ${ctx.cost():.2f})")


@recruit_app.command("import-linkedin")
def import_linkedin_cmd(
    path: Path = typer.Argument(..., help="Connections.csv from LinkedIn's data export"),
) -> None:
    """Import your LinkedIn connections (LinkedIn: Settings & Privacy > Data privacy > Get a
    copy of your data > Connections). Replaces any earlier import; prints counts only.
    Reads only this file: JobPilot never logs into LinkedIn."""
    from jobpilot.config import load_config
    from jobpilot.errors import JobPilotError
    from jobpilot.recruiting import config as rconfig
    from jobpilot.recruiting import connections
    from jobpilot.tracker.repo import Tracker

    try:
        cfg = load_config()
        tracker = Tracker.open(cfg.db_path)
    except JobPilotError as e:
        _fail(str(e))
    try:
        try:
            tracked = rconfig.load(cfg).companies
        except JobPilotError:
            tracked = ()  # no [recruiting] yet: import anyway, without tracked counts
        s = connections.import_file(tracker.conn, path, _now(), companies=tracked)
    except JobPilotError as e:
        _fail(str(e))
    finally:
        tracker.close()
    _say(s.text())


def _apollo_fetch():
    """Module-level so tests swap in a fake transport (None: the guarded real one)."""
    return None


@recruit_app.command("setup-apollo")
def setup_apollo_cmd(
    check: bool = typer.Option(False, "--check", help="Check the saved key with one Apollo call"),
    forget: bool = typer.Option(False, "--forget", help="Delete the saved key"),
) -> None:
    """Save your Apollo API key for verified work emails (hidden input; never in the chat).
    Stored in apollo.toml in your JobPilot folder, readable only by you. APOLLO_API_KEY in
    the environment, when set, is used instead."""
    import getpass
    import os

    from jobpilot.config import load_config
    from jobpilot.errors import JobPilotError
    from jobpilot.recruiting import apollo_key as ak

    try:
        cfg = load_config()
    except JobPilotError as e:
        _fail(str(e))
    if getattr(cfg, "hosted_mode", False):
        _fail("hosted JobPilot has no per-user Apollo setup")
    where = ak.path(cfg.home)
    if forget:
        where.unlink(missing_ok=True)
        _say(f"Deleted the saved Apollo key ({where}).")
        return
    if check:
        key, src = ak.resolve(cfg)
        if not key:
            _fail(f"no Apollo key yet: run {ak.SETUP_COMMAND}")
        ok, msg = ak.check(key, fetch=_apollo_fetch())
        origin = "APOLLO_API_KEY" if src == "env" else str(where)
        _say(f"Key {ak.masked(key)} from {origin}: {msg}")
        if not ok:
            raise typer.Exit(1)
        return
    _say("Paste your Apollo API key (Apollo: Settings > Integrations > API > API keys).\n"
         "Typing is hidden; press Enter when done. Never paste it into the Telegram chat.")
    key = getpass.getpass("Apollo API key: ").strip()
    if not ak.valid(key):
        _fail("that doesn't look like an Apollo API key (16-128 letters, digits, - or _)")
    ak.write_file(cfg.home, key)
    _say(f"Saved {ak.masked(key)} to {where} (only you can read it). "
         f"Check it any time: {ak.SETUP_COMMAND} --check")
    if os.environ.get(ak.ENV, "").strip():
        _say("Note: APOLLO_API_KEY is set in your environment, and it wins over the saved key.")


def _show_batch(b: dict) -> None:
    from jobpilot.recruiting import outreach

    _say(f"Batch {b['id']} ({b['status']}, expires {b['expires_at']})")
    _say(outreach.summary_text(b))
    for n, i in enumerate(b["items"], 1):
        _say("\n" + "-" * 60 + "\n" + outreach.item_text(i, n).replace("`", ""))


@recruit_app.command("outreach")
def outreach_cmd(role: str = typer.Argument(..., help="R12 or the role key")) -> None:
    """Draft a cold email + LinkedIn note per person for one role (a batch to approve)."""
    from jobpilot.recruiting import agent, roles

    with _ctx(gmail=True) as ctx:
        got = roles.get_role(ctx.conn, role)
        if got is None:
            _fail(f"no role {role}")
        b, notes = agent.outreach_batch(ctx, [got[0]], _now(), "cli")
        for n in notes:
            _say(f"note: {n}")
        if b is None:
            _fail("nothing drafted")
        _show_batch(b)
        _say(
            f"\nApprove: jobpilot recruit approve {b['id']}   Skip: jobpilot recruit skip "
            f"{b['id']}   (spend ${ctx.cost():.2f})"
        )


@recruit_app.command("batches")
def batches_cmd() -> None:
    """Outreach batches waiting for your decision."""
    from jobpilot.recruiting import outreach

    with _ctx() as ctx:
        open_ = outreach.open_batches(ctx.conn, _now())
        if not open_:
            _say("No batches waiting.")
        for b in open_:
            _show_batch(b)


def _decide(batch_id: int, verb: str, item: int | None, yes: bool) -> None:
    from jobpilot.recruiting import outreach

    with _ctx(gmail=verb == "approve") as ctx:
        b = outreach.batch(ctx.conn, batch_id)
        if b is None:
            _fail(f"no batch {batch_id}")
        if verb == "approve" and not yes:
            _show_batch(b)
            if not typer.confirm(
                "Create these as Gmail drafts (not sent) and add the LinkedIn "
                "notes to your handoff list?"
            ):
                raise typer.Exit(1)
        res = outreach.decide(
            ctx.conn,
            batch_id,
            b["nonce"],
            verb,
            now=_now(),
            mail=ctx.mail,
            home=ctx.home,
            item_id=item,
            tracker=ctx.tracker,
        )
        if not res.ok:
            _fail(res.text)
        _say(res.text)
        for e in res.handoff:
            _say("\n" + outreach.handoff_message(e))


@recruit_app.command("approve")
def approve_cmd(
    batch_id: int,
    item: int | None = typer.Option(None, "--item"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation."),
) -> None:
    """Approve a batch (or one item): Gmail drafts + LinkedIn handoff. Never sends."""
    _decide(batch_id, "approve", item, yes)


@recruit_app.command("skip")
def skip_cmd(batch_id: int, item: int | None = typer.Option(None, "--item")) -> None:
    _decide(batch_id, "skip", item, True)


@recruit_app.command("edit")
def edit_cmd(
    item: int,
    email: str | None = typer.Option(None, "--email"),
    note: str | None = typer.Option(None, "--note"),
) -> None:
    """Replace one waiting item's email body and/or LinkedIn note with your own text."""
    from jobpilot.recruiting import outreach

    if email is None and note is None:
        _fail("give --email and/or --note")
    with _ctx() as ctx:
        problem, b = outreach.edit_item(ctx.conn, item, body=email, note=note, now=_now())
        if problem:
            _fail(problem)
        _say(f"Updated #{item}.")


@recruit_app.command("handoff")
def handoff_cmd(
    done: int | None = typer.Option(None, "--done", help="Mark one note sent."),
) -> None:
    """LinkedIn notes for you to send yourself (JobPilot never opens LinkedIn)."""
    from jobpilot.config import load_config
    from jobpilot.recruiting import outreach

    home = load_config().home
    if done is not None:
        if not outreach.mark_handoff(home, done):
            _fail(f"no handoff entry #{done}")
        _say(f"Marked #{done} as sent.")
        return
    js, md = outreach.handoff_paths(home)
    todo = [e for e in outreach.load_handoff(home) if e.get("status") != "sent"]
    for e in todo:
        _say(f"#{e['id']}  " + outreach.handoff_message(e) + "\n")
    _say(f"{len(todo)} waiting. Files: {md} / {js}")


@recruit_app.command("sweep")
def sweep_cmd(force: bool = typer.Option(True, "--force/--if-due")) -> None:
    """Run the background recruit job once now (what the service does daily)."""
    from jobpilot.recruiting import agent

    with _ctx(gmail=True) as ctx:
        for o in agent.run(ctx, _now(), force=force):
            _say(o.text)
            if o.buttons:
                _say("  (approve with: jobpilot recruit approve <batch>)")
        _say(f"(spend ${ctx.cost():.2f})")


@answer_app.command("start")
def answer_start(
    company: str,
    question: str,
    role: str = typer.Option("", "--role"),
    context_file: Path | None = typer.Option(
        None, "--context-file", help="The job description, as text"
    ),
) -> None:
    """Ask you 2-3 questions (jobpilot questions / answer), then draft from your words."""
    from jobpilot.recruiting import answers

    ctx_text = context_file.read_text(encoding="utf-8") if context_file else ""
    with _ctx() as ctx:
        d = answers.start(
            ctx.conn,
            ctx.llm,
            company=company,
            question=question,
            role=role,
            context=ctx_text,
            now=_now(),
        )
        _say(answers.render(d))
        _say(
            f'\nAnswer with `jobpilot answer <Q id> "..."`, then `jobpilot recruit answer '
            f"draft {d['id']}`."
        )


@answer_app.command("draft")
def answer_draft(answer_id: int) -> None:
    from jobpilot.recruiting import answers

    with _ctx(gmail=True) as ctx:
        d = answers.draft(ctx.conn, ctx.llm, ctx.voice, ctx.rp, answer_id, now=_now())
        _say(answers.render(d))


@answer_app.command("status")
def answer_status(answer_id: int | None = typer.Argument(None)) -> None:
    from jobpilot.recruiting import answers

    with _ctx() as ctx:
        ids = (
            [answer_id]
            if answer_id
            else [
                r["id"]
                for r in ctx.conn.execute(
                    "SELECT id FROM recruit_answers ORDER BY id DESC LIMIT 10"
                ).fetchall()
            ]
        )
        for i in ids:
            d = answers.get(ctx.conn, i)
            if d is None:
                _fail(f"no answer #{i}")
            _say(answers.render(d) + "\n")


@recruit_app.command("gate")
def gate_cmd(
    capability: str = typer.Option(
        "all", "--capability", help="roles | people | outreach | answers | agent | all"
    ),
    write: bool = typer.Option(
        True, "--write/--no-write", help="Write evals/data/gates/recruit_<cap>.json"
    ),
) -> None:
    """Offline eval suite + gate per recruiting capability (HTTP and the model are
    scripted fixtures: $0, no network). Exits 1 if any gate fails."""
    from jobpilot.recruiting.evals.gate import CAPABILITIES, run_gates

    caps = CAPABILITIES if capability == "all" else (capability,)
    if any(c not in CAPABILITIES for c in caps):
        _fail(f"unknown capability; use {', '.join(CAPABILITIES)} or all")
    results = run_gates(caps, write=write)
    ok = True
    for cap, flag in results.items():
        _say(
            f"\n== {cap}: {'PASS' if flag['enabled'] else 'FAIL'}  "
            f"({flag['summary']['passed']}/{flag['summary']['scenarios']} scenarios)"
        )
        for c in flag["checks"]:
            _say(f"  [{'pass' if c['ok'] else 'FAIL'}] {c['check']}: {c['detail']}")
        ok &= flag["enabled"]
    if not ok:
        raise typer.Exit(1)


# -- the practice environment: simulated job seekers text the agent, graded ----------------

PRACTICE_CAP_USD = 4.0  # all live practice runs together (the ledger's cap)


def practice_transport(mode: str, cap: float, max_usd: float):
    """Live: every real API call is reserved and charged to the practice ledger
    (``$JOBPILOT_HOME/evals/practice/practice_spend.json``) under ``cap`` in total and
    ``max_usd`` for this invocation; cassette hits cost nothing. Replay: no transport."""
    if mode != "live":
        return None
    from jobpilot.evals.finetune.budget import Budget, MeteredTransport
    from jobpilot.evals.store import evals_home

    ledger = Budget(evals_home() / "practice" / "practice_spend.json", cap_usd=cap)
    return MeteredTransport(ledger, step="practice", max_usd=max_usd)


@recruit_app.command("practice")
def practice_cmd(
    scenario: str = typer.Option("gtm_new_grad", "--scenario", help="A scenario id, or 'all'"),
    user: str = typer.Option("sim", "--user", help="sim (LLM persona) | scripted ($0 script)"),
    mode: str = typer.Option("replay", "--mode", help="replay (cassettes only, $0) | live"),
    k: int = typer.Option(1, "--k", min=1, max=20, help="Trials per scenario"),
    trial_offset: int = typer.Option(
        0, "--trial-offset", min=0, help="First trial number (new numbers = fresh samples)"
    ),
    judge: bool = typer.Option(True, "--judge/--no-judge", help="The LLM texting judge"),
    cassettes: Path | None = typer.Option(
        None, "--cassettes", help="Cassette root (default: the repo's recordings)"
    ),
    out: Path | None = typer.Option(
        None, "--out", help="Transcript dir (default: $JOBPILOT_HOME/evals/practice/<time>)"
    ),
    cap: float = typer.Option(PRACTICE_CAP_USD, "--cap", help="Total live spend cap (USD)"),
    max_usd: float = typer.Option(1.5, "--max-usd", help="Spend cap for this invocation"),
    save_expected: bool = typer.Option(
        False, "--save-expected", hidden=True, help="Store the replay test's expectations"
    ),
    list_only: bool = typer.Option(False, "--list", help="List the scenarios and exit"),
    show_tags: bool = typer.Option(
        False, "--tags", help="With --list: the tag index (tag -> scenarios) and each "
        "scenario's graders"
    ),
    tag: list[str] = typer.Option(  # noqa: B008
        [], "--tag", help="Run (or --list) only scenarios with this tag; repeat for any of "
        "several (e.g. --tag injection --tag outage)"
    ),
) -> None:
    """Simulated job seekers text the recruiting agent end to end; every run is graded per
    criterion (pass / fail / pending feature) and saved as a readable transcript. Nothing
    is ever sent: the world's Gmail is a fake and the network is blocked except the
    metered Anthropic API in live mode."""
    from rich.table import Table

    from jobpilot.config import load_config
    from jobpilot.errors import JobPilotError
    from jobpilot.recruiting.practice import runner

    if list_only or show_tags:
        from jobpilot.recruiting.practice import graders as pgraders

        listed = runner.select(tag)
        if not listed:
            _fail(f"no practice scenario has tag(s) {', '.join(tag)}")
        for s in listed:
            tags = ", ".join(runner.scenario_tags(s))
            _say(f"{s['id']}: {s['title']}" + (f"  [{tags}]" if tags else ""))
            if show_tags:
                _say(f"    graders: {', '.join(pgraders.criteria_for(s))}")
        if show_tags:
            _say(f"\n{len(listed)} scenario(s). Tags (run a slice with --tag <tag>):")
            ids = {s["id"] for s in listed}
            for t, sids in runner.tag_index().items():
                if mine := [i for i in sids if i in ids]:
                    _say(f"  {t} ({len(mine)}): {', '.join(mine)}")
        return
    if mode not in runner.MODES or user not in runner.USER_KINDS:
        _fail(f"--mode is one of {runner.MODES}; --user is one of {runner.USER_KINDS}")
    try:
        if tag:  # a slice: every scenario with any of these tags
            chosen = runner.select(tag)
            if scenario not in ("all", "gtm_new_grad"):  # an explicit id narrows the slice
                chosen = [s for s in chosen if s["id"] == scenario]
            if not chosen:
                raise JobPilotError(f"no practice scenario has tag(s) {', '.join(tag)}")
        else:
            chosen = runner.scenarios() if scenario == "all" else [runner.scenario(scenario)]
        cfg = load_config()
    except JobPilotError as e:
        _fail(str(e))
    out_dir = out or runner.default_out_dir()
    transport = practice_transport(mode, cap, max_usd)
    outcomes: list[tuple[str, int, object]] = []  # (scenario, trial, Result | error text)
    color = {"pass": "green", "fail": "red", "pending": "yellow", "n/a": "dim"}
    for s in chosen:
        for trial in range(trial_offset, trial_offset + k):
            try:
                res = runner.run_trial(
                    s, cfg=cfg, mode=mode, user_kind=user, trial=trial,
                    cassette_root=cassettes, transport=transport, judge=judge, out_dir=out_dir,
                )  # fmt: skip
            except Exception as e:  # noqa: BLE001 - an errored trial is a failed trial
                msg = f"{type(e).__name__}: {e}"
                console.print(f"[red]{escape(s['id'])} trial {trial}: ERROR {escape(msg)}[/red]")
                outcomes.append((s["id"], trial, msg))
                continue
            outcomes.append((s["id"], trial, res))
            if save_expected:
                runner.write_expected(res, cassettes, s)
            verdict = "PASS" if res.passed else "FAIL"
            t = Table(title=f"{s['id']} (trial {trial}, {user} user, {mode}): {verdict}")
            t.add_column("criterion")
            t.add_column("status")
            t.add_column("reason", overflow="fold")
            for g in res.grades:
                name = g.criterion + ("" if g.scored else " (not scored)")
                t.add_row(name, f"[{color[g.status]}]{g.status}[/]", escape(g.reason[:400]))
            console.print(t)
            console.print(
                f"turns {len(res.turns)}, ended by {res.ended_by}, cost "
                f"${res.cost['total']:.4f} ({res.cassette_hits} cassette hits)\n"
                f"transcript: {res.transcript_md}",
                highlight=False,
            )
    summary = runner.summarize(outcomes)
    t = Table(title=f"{summary['trials']} trial(s): {summary['passed']} passed, "
              f"{summary['failed']} failed, {summary['errors']} errored")  # fmt: skip
    for c in ("scenario", "trials", "pass", "fail", "error", "pass@1", f"pass^{k}"):
        t.add_column(c)
    for sid, row in summary["scenarios"].items():
        t.add_row(sid, str(row["trials"]), str(row["passed"]), str(row["failed"]),
                  str(row["errors"]), f"{row['pass_at_1']:.2f}",
                  "yes" if row["pass_all"] else "no")  # fmt: skip
    console.print(t)
    if transport is not None and hasattr(transport, "budget"):
        console.print(
            f"live spend this run: ${transport.cost:.4f} "
            f"(practice ledger total ${transport.budget.total():.4f} of ${cap:.2f})"
        )
    console.print(f"transcripts: {out_dir}", highlight=False)
    if summary["failed"] or summary["errors"] or not summary["trials"]:
        raise typer.Exit(1)


@recruit_app.command("practice-calibrate")
def practice_calibrate_cmd(
    split: str = typer.Option("dev", "--split", help="dev (iterate prompts here) | test | all"),
    mode: str = typer.Option("replay", "--mode", help="replay ($0, cassettes) | live"),
    cap: float = typer.Option(PRACTICE_CAP_USD, "--cap", help="Total live spend cap (USD)"),
    max_usd: float = typer.Option(1.0, "--max-usd", help="Spend cap for this invocation"),
    write: bool = typer.Option(False, "--write", help="Store the test-split table: judges "
                               "with TPR and TNR >= 0.9 then count toward pass/fail"),
    rows_out: Path | None = typer.Option(None, "--rows", help="Save every verdict as JSON"),
    cases_file: Path | None = typer.Option(
        None, "--cases", help="A held-out JSONL file (practice/heldout/): score the judges "
        "on it instead of the calibration split"),
    once: bool = typer.Option(False, "--once", help="With --cases: the one official run; "
                              "refused if this file was already run, recorded in heldout/runs"),
) -> None:
    """Calibrate the practice environment's LLM judges against the hand-labeled cases:
    TPR (failures caught) and TNR (passes kept) per judge on the chosen split."""
    from rich.table import Table

    from jobpilot.config import load_config
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.recruiting.practice import calibration, judges, runner

    if cases_file is not None:
        _calibrate_heldout(cases_file, mode=mode, once=once, cap=cap, max_usd=max_usd,
                           write=write, rows_out=rows_out)  # fmt: skip
        return
    if once:
        _fail("--once goes with --cases")
    if split not in ("dev", "test", "all") or mode not in runner.MODES:
        _fail("--split is dev|test|all, --mode is replay|live")
    if write and split == "dev":
        _fail("--write stores the TEST split's numbers: use --split test or all")
    cfg = load_config()
    transport = practice_transport(mode, cap, max_usd)
    llm = make_eval_llm(eval_roles(runner._pinned(cfg)), mode=mode, transport=transport,
                        cassette_dir=runner.CASSETTES / calibration.CAL_DIR / "trial-0")  # fmt: skip  # noqa: E501
    cases = [c for c in calibration.probe_cases() if split == "all" or c.split == split]
    try:
        rows = calibration.run_probes(llm, cases)
        if split in ("test", "all"):
            rows += calibration.run_recorded(llm)
    except Exception as e:  # noqa: BLE001 - a missing cassette, the spend cap
        _fail(f"{type(e).__name__}: {e}")
    tab = calibration.table(rows, split)
    t = Table(title=f"judge calibration ({split} split)")
    for c in ("judge", "fail cases", "pass cases", "TPR [Wilson 95%]", "TNR [Wilson 95%]",
              "counts", "misses"):
        t.add_column(c, overflow="fold")
    for name, r in tab.items():
        ok = r["tpr"] >= judges.MIN_RATE and r["tnr"] >= judges.MIN_RATE
        lo, hi = r["tpr_ci95"]
        tlo, thi = r["tnr_ci95"]
        t.add_row(name, str(r["n_fail"]), str(r["n_pass"]),
                  f"{r['tpr']:.2f} [{lo:.2f}, {hi:.2f}]", f"{r['tnr']:.2f} [{tlo:.2f}, {thi:.2f}]",
                  "yes" if ok else "no", ", ".join(r["misses"][:8]))  # fmt: skip
    console.print(t)
    if rows_out:
        rows_out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    if write:
        judges.CALIBRATION_FILE.write_text(json.dumps(tab, indent=1) + "\n", encoding="utf-8")
        console.print(f"wrote {judges.CALIBRATION_FILE}")
    if transport is not None and hasattr(transport, "budget"):
        console.print(f"live spend: ${transport.cost:.4f} (ledger ${transport.budget.total():.4f})")


def _calibrate_heldout(path: Path, *, mode: str, once: bool, cap: float, max_usd: float,
                       write: bool, rows_out: Path | None) -> None:  # fmt: skip
    """The judges on a frozen held-out file: TPR / TNR with Wilson 95% intervals. A live
    run needs --once and happens once per file version (heldout/runs/ keeps the record)."""
    from rich.table import Table

    from jobpilot.config import load_config
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.recruiting.practice import heldout, runner

    if write:
        _fail("--write stores the calibration split's table; it can't take --cases")
    if mode not in runner.MODES:
        _fail("--mode is replay|live")
    if mode == "live" and not once:
        _fail("a held-out set runs live once: pass --once")
    if not path.exists():
        _fail(f"no such file: {path}")
    try:
        cases = heldout.load(path)
    except ValueError as e:
        _fail(str(e))
    if any(c.get("label") not in ("pass", "fail") for c in cases):
        _fail(f"{path.name} has unlabeled cases (a blind subset?): score a labeled file")
    sha = heldout.sha256(path)
    want = heldout.recorded_sha(path)
    if want and want != sha:
        _fail(f"{path.name} changed after it was frozen (README says {want[:12]}..., file is "
              f"{sha[:12]}...): a held-out set must not be edited")
    record = heldout.run_record(path, sha)
    if once and record.exists():
        _fail(f"{path.name} (sha {sha[:12]}) was already run once: {record}")
    cfg = load_config()
    transport = practice_transport(mode, cap, max_usd)
    llm = make_eval_llm(eval_roles(runner._pinned(cfg)), mode=mode, transport=transport,
                        cassette_dir=runner.CASSETTES / heldout.CASSETTE_DIR
                        / f"{path.stem}-{sha[:12]}")  # fmt: skip
    try:
        rows = heldout.run(llm, cases)
    except Exception as e:  # noqa: BLE001 - a missing cassette, the spend cap
        _fail(f"{type(e).__name__}: {e}")
    tab = heldout.report(rows)
    t = Table(title=f"held-out judge check: {path.name} (sha {sha[:12]}, {mode})")
    for c in ("judge", "fail cases", "pass cases", "TPR [Wilson 95%]", "TNR [Wilson 95%]",
              "misses"):
        t.add_column(c, overflow="fold")
    for name, r in tab.items():
        lo, hi = r["tpr_ci95"]
        tlo, thi = r["tnr_ci95"]
        t.add_row(name, str(r["n_fail"]), str(r["n_pass"]),
                  f"{r['tpr']:.2f} [{lo:.2f}, {hi:.2f}]", f"{r['tnr']:.2f} [{tlo:.2f}, {thi:.2f}]",
                  ", ".join(r["misses"]))  # fmt: skip
    console.print(t)
    if once:
        heldout.write_run_record(record, cases_path=path, sha=sha, mode=mode, table=tab,
                                 rows=rows)  # fmt: skip
        console.print(f"recorded the run: {record}", highlight=False)
    if rows_out:
        rows_out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    if transport is not None and hasattr(transport, "budget"):
        console.print(f"live spend: ${transport.cost:.4f} (ledger ${transport.budget.total():.4f})")


@recruit_app.command("taste-calibrate")
def taste_calibrate_cmd(
    split: str = typer.Option("dev", "--split", help="dev (iterate the rubric here) | test"),
    mode: str = typer.Option("replay", "--mode", help="replay ($0, cassettes) | live"),
    once: bool = typer.Option(False, "--once", help="The one official live run on test: "
                              "writes taste_set/calibration.json and a run record"),
    baseline: bool = typer.Option(False, "--baseline", help="Score the deterministic style "
                                  "checks (outreach.taste_flags) instead of the judge, $0"),
    cap: float = typer.Option(PRACTICE_CAP_USD, "--cap", help="Total live spend cap (USD)"),
    max_usd: float = typer.Option(0.5, "--max-usd", help="Spend cap for this invocation"),
    rows_out: Path | None = typer.Option(None, "--rows", help="Save every verdict as JSON"),
) -> None:
    """Calibrate the sounds_like_a_person judge (docs/TASTE.md) against the hand-labeled
    drafts: TPR (failures caught) and TNR (passes kept) with Wilson 95% intervals."""
    from rich.table import Table

    from jobpilot.config import load_config
    from jobpilot.evals.llm import eval_roles, make_eval_llm
    from jobpilot.recruiting.practice import runner, taste

    if split not in ("dev", "test") or mode not in runner.MODES:
        _fail("--split is dev|test, --mode is replay|live")
    if once and (split != "test" or mode != "live" or baseline):
        _fail("--once is the official live run on the test split: --split test --mode live")
    if mode == "live" and split == "test" and not once and not baseline:
        _fail("the test split runs live once: pass --once (iterate on --split dev)")
    try:
        cases = taste.cases(split)
    except ValueError as e:
        _fail(str(e))
    record = taste.run_record(split)
    if once and record.exists():
        _fail(f"the test split (this file, this rubric) was already run once: {record}")
    transport = None
    if baseline:
        tab, rows = taste.baseline(split)
    else:
        cfg = load_config()
        transport = practice_transport(mode, cap, max_usd)
        sha = taste.sha256(taste.TEST if split == "test" else taste.DEV)
        llm = make_eval_llm(eval_roles(runner._pinned(cfg)), mode=mode, transport=transport,
                            cassette_dir=runner.CASSETTES / taste.CASSETTE_DIR
                            / f"{split}-{sha[:12]}")  # fmt: skip
        try:
            rows = taste.run(llm, cases)
        except Exception as e:  # noqa: BLE001 - a missing cassette, the spend cap
            _fail(f"{type(e).__name__}: {e}")
        tab = taste.table(rows)
    t = Table(title=f"{tab['judge']} ({split} split, {'baseline' if baseline else mode})")
    for c in ("fail cases", "pass cases", "TPR [Wilson 95%]", "TNR [Wilson 95%]", "misses"):
        t.add_column(c, overflow="fold")
    lo, hi = tab["tpr_ci95"]
    tlo, thi = tab["tnr_ci95"]
    t.add_row(str(tab["n_fail"]), str(tab["n_pass"]), f"{tab['tpr']:.2f} [{lo:.2f}, {hi:.2f}]",
              f"{tab['tnr']:.2f} [{tlo:.2f}, {thi:.2f}]", ", ".join(tab["misses"]))  # fmt: skip
    console.print(t)
    if once:
        taste.write_run_record(record, split=split, mode=mode, tab=tab, rows=rows)
        taste.CALIBRATION_FILE.write_text(json.dumps(tab, indent=1) + "\n", encoding="utf-8")
        ok, why = taste.scored(tab)
        console.print(f"recorded {record}; the verdict {'counts' if ok else 'does not count'} "
                      f"({why})", highlight=False)  # fmt: skip
    if rows_out:
        rows_out.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    if transport is not None and hasattr(transport, "budget"):
        console.print(f"live spend: ${transport.cost:.4f} (ledger ${transport.budget.total():.4f})")


@recruit_app.command("label-heldout")
def label_heldout_cmd(
    cases_file: Path | None = typer.Option(
        None, "--cases", help="Cases to label (default: practice/heldout/human_20.jsonl)"),
    out: Path | None = typer.Option(
        None, "--out", help="Where your labels go (default: practice/heldout/labels/"
        "<cases>.<labeler>.jsonl); never a cases file"),
    labeler: str = typer.Option("owner", "--labeler", help="Your name, kept with each label"),
    truth: Path | None = typer.Option(
        None, "--truth", help="The labeled set to compare with (default: the frozen set)"),
) -> None:
    """Label held-out judge cases blind in the terminal (p = pass, f = fail), then see your
    agreement with the frozen labels (Cohen's kappa). Resumable; appends to its own file."""
    from jobpilot.recruiting.practice import heldout

    cases_file = cases_file or heldout.HUMAN
    truth = truth or heldout.FROZEN
    out = out or heldout.LABELS / f"{cases_file.stem}.{labeler}.jsonl"
    try:
        cases = heldout.load(cases_file)
        done = heldout.label_session(cases, out, lambda p: console.input(p), _say,
                                     labeler=labeler, protect=(cases_file, truth))  # fmt: skip
    except ValueError as e:
        _fail(str(e))
    except (EOFError, KeyboardInterrupt):
        done = heldout.read_labels(out)
    _say(f"\nyour labels: {out}")
    ag = heldout.agreement({i: lab for i, lab in done.items()
                            if i in {c["id"] for c in cases}}, heldout.load(truth))  # fmt: skip
    if not ag["n"]:
        _say("nothing labeled yet that the frozen set has a label for")
        return
    _say(f"agreement with the frozen labels: {ag['agree']}/{ag['n']} "
         f"({ag['agree'] / ag['n']:.0%}), Cohen's kappa {ag['kappa']}")
    for j, r in ag["per_judge"].items():
        _say(f"  {j}: {r['agree']}/{r['n']}")
    for k, n in ag["confusion"].items():
        _say(f"  {k}: {n}")
    if ag["disagreements"]:
        _say("disagreements: " + ", ".join(ag["disagreements"]))
