"""``jobpilot-admin``: operator commands for hosted JobPilot (run via ``railway ssh``).

- ``invite <email>``: add an address to the invite list (and remind you to add the same
  address as a Google test user, or Google blocks the sign-in).
- ``import-home --user u_x <path>``: move the founder's local home into hosted user
  ``u_x``: an online ``sqlite3`` backup of ``jobpilot.db``, ``config.toml`` and
  ``profile.toml``, and the already-paired Telegram chat copied into ``telegram_links``.
  ``token.json``, ``telegram.toml``, ``credentials.json``, logs and cassettes are never
  copied (the founder signs in on the web; the bot token is a Railway variable).
- ``trace --user u_x <run_id>``: ``jobpilot trace`` inside that tenant.
- ``trust-report [--html out.html]``: the Trust Ledger meter aggregated across tenants,
  counts only (job kind, action type, n, clean, Wilson CI). Logic: :mod:`jobpilot.evals.trust`.
- ``webhook set|info|delete``: point the bot at ``$PUBLIC_BASE_URL/telegram/webhook``.
  Never while a local ``jobpilot serve`` polls the same bot (getUpdates gets 409s).

Everything prints ids, codes and counts; nothing prints mail.
"""

from __future__ import annotations

import html
import os
import re
import shutil
import sqlite3
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import typer
from rich.console import Console

from jobpilot.hosted import data_root
from jobpilot.hosted.control import ControlDB, valid_user_id
from jobpilot.hosted.linking import link_telegram

admin_app = typer.Typer(no_args_is_help=True, help="Operate hosted JobPilot.")
webhook_app = typer.Typer(no_args_is_help=True, help="The bot's webhook (hosted mode).")
admin_app.add_typer(webhook_app, name="webhook")
console = Console()
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
COPIED_FILES = ("config.toml", "profile.toml")
FOUNDER_DAILY_CAP = 25.0
# what the hosted worker would have materialized (review #15), forced into the copied file
FOUNDER_CONFIG = (  # a tuple: no module-level mutable state under hosted/
    ("data_dir", '""'),  # a local path on the Mac
    ("hosted_mode", "true"),
    ("job_kinds_enabled", '["schedule_meeting"]'),
    ("daily_usd_cap", str(FOUNDER_DAILY_CAP)),
)


def _set_top_level(text: str, key: str, value: str) -> str:
    """Set ``key = value`` (raw TOML) among the top-level keys, before the first table."""
    head, sep, tables = text.partition("\n[")
    line = f"{key} = {value}"
    rx = re.compile(rf"^#?\s*{re.escape(key)}\s*=.*$", re.M)
    if re.search(rf"^{re.escape(key)}\s*=", head, re.M):
        head = re.sub(rf"^{re.escape(key)}\s*=.*$", line, head, count=1, flags=re.M)
    elif rx.search(head):
        head = rx.sub(line, head, count=1)
    else:
        head = head.rstrip("\n") + "\n" + line + "\n"
    return head + sep + tables
NEVER_COPIED = ("token.json", "telegram.toml", "credentials.json")


def _now() -> datetime:
    return datetime.now(UTC)


def _fail(message: str) -> None:
    console.print(f"[red]{message}[/red]")
    raise typer.Exit(1)


def _control() -> ControlDB:
    return ControlDB.open()


# -- invite ---------------------------------------------------------------------------------------


def add_invite(ctrl: ControlDB, email: str, *, invited_by: str, now: datetime) -> bool:
    cur = ctrl.conn.execute(
        "INSERT INTO invites (email, invited_by, created_at) VALUES (?, ?, ?) "
        "ON CONFLICT (email) DO NOTHING", (email.strip().lower(), invited_by, now.isoformat()))
    return cur.rowcount == 1


@admin_app.command("invite")
def invite_cmd(
    emails: list[str] = typer.Argument(..., help="Gmail address(es) to invite"),
    by: str = typer.Option("admin", help="Who invited them (a code, e.g. founder)"),
) -> None:
    """Add Gmail addresses to the invite list."""
    ctrl = _control()
    try:
        for email in emails:
            if not _EMAIL.fullmatch(email.strip()):
                _fail(f"not an email address: {email!r}")
            new = add_invite(ctrl, email, invited_by=by, now=_now())
            console.print(f"{'invited' if new else 'already invited'}: {email.strip().lower()}")
    finally:
        ctrl.close()
    console.print("Also add each address as a test user: Google Cloud Console -> APIs & "
                  "Services -> OAuth consent screen -> Test users. Otherwise Google shows "
                  "\"Access blocked\".")  # fmt: skip


# -- import-home ----------------------------------------------------------------------------------


def import_home(ctrl: ControlDB, user_id: str, source: Path, *, now: datetime,
                root: Path | None = None, replace: bool = False) -> dict:  # fmt: skip
    """Copy a local home into tenant ``user_id``; returns what was done (counts/codes).

    Refuses a user that is not ``paused`` (pause first, so the worker can't create or
    write the tenant DB mid-copy), a source without ``jobpilot.db``, and an existing
    tenant DB unless ``replace``."""
    if not valid_user_id(user_id):
        raise ValueError("not a user id")
    user = ctrl.get_user(user_id)
    if user is None or user.status == "deleting":
        raise ValueError(f"no such user {user_id} (sign in on the web first)")
    if user.status != "paused":
        raise ValueError(f"pause {user_id} first so the worker isn't writing its DB")
    source = source.expanduser().resolve()
    src_db = source / "jobpilot.db"
    if not src_db.is_file():
        raise ValueError(f"{source} has no jobpilot.db")
    home = ((root or data_root()) / "users" / user_id).resolve()
    dest_db = home / "jobpilot.db"
    if dest_db.exists():
        if not replace:
            raise ValueError(f"{user_id} already has a jobpilot.db (pass --replace)")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    home.chmod(0o700)
    tmp = home / "jobpilot.db.importing"
    tmp.unlink(missing_ok=True)
    src = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)  # an online, consistent copy even while local serve runs
        finally:
            dst.close()
    finally:
        src.close()
    tmp.chmod(0o600)
    for suffix in ("-wal", "-shm"):
        Path(str(dest_db) + suffix).unlink(missing_ok=True)
    os.replace(tmp, dest_db)
    copied = []
    for name in COPIED_FILES:
        if (source / name).is_file():
            shutil.copyfile(source / name, home / name)
            (home / name).chmod(0o600)
            copied.append(name)
    chat_id = ""
    cfg_path = home / "config.toml"
    if cfg_path.is_file():
        raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        chat_id = str(raw.get("telegram_owner_chat_id") or "").strip()
        text = cfg_path.read_text(encoding="utf-8")
        for key, value in FOUNDER_CONFIG:
            text = _set_top_level(text, key, value)
        cfg_path.write_text(text, encoding="utf-8")
        tomllib.loads(text)  # still valid TOML
    ctrl.conn.execute("UPDATE users SET daily_usd_cap = ? WHERE user_id = ?",
                      (FOUNDER_DAILY_CAP, user_id))  # fmt: skip
    link = "none"
    if chat_id:
        link = link_telegram(ctrl, user_id, chat_id, chat_id, now=now)
    ctrl.audit(user_id, "import_home", now=now)
    return {"user_id": user_id, "db": "copied", "files": copied, "telegram_link": link}


@admin_app.command("import-home")
def import_home_cmd(
    source: Path = typer.Argument(..., help="The local home to import, e.g. a copy of ~/.jobpilot"),
    user: str = typer.Option(..., "--user", help="Hosted user id (u_...) the founder signed in as"),
    replace: bool = typer.Option(False, help="Replace the tenant's existing jobpilot.db"),
) -> None:
    """Import the founder's local home into a hosted user (keeps the paired chat)."""
    ctrl = _control()
    try:
        result = import_home(ctrl, user, source, now=_now(), replace=replace)
    except ValueError as e:
        _fail(str(e))
    finally:
        ctrl.close()
    console.print(f"imported into {result['user_id']}: db copied, files {result['files']}, "
                  f"telegram link: {result['telegram_link']}")  # fmt: skip
    console.print(f"Not copied: {', '.join(NEVER_COPIED)}. Stop the local `jobpilot serve` "
                  "before `jobpilot-admin webhook set`.")  # fmt: skip


# -- trace ----------------------------------------------------------------------------------------


@admin_app.command("trace")
def trace_cmd(
    run_id: str = typer.Argument(..., help="Run id (or a unique prefix)"),
    user: str = typer.Option(..., "--user", help="Hosted user id (u_...)"),
) -> None:
    """`jobpilot trace` for one tenant (operator debugging; disclosed on the landing page)."""
    from jobpilot import cli
    from jobpilot.hosted.tenancy import TenantMismatch, open_tenant, tenant_scope

    ctrl = _control()
    try:
        try:
            ctx = open_tenant(user, control=ctrl)
        except TenantMismatch as e:
            _fail(str(e))
    finally:
        ctrl.close()
    old = os.environ.get("JOBPILOT_HOME")
    os.environ["JOBPILOT_HOME"] = str(ctx.home)
    try:
        with tenant_scope(ctx):
            cli.trace_cmd(run_id)
    finally:
        if old is None:
            os.environ.pop("JOBPILOT_HOME", None)
        else:
            os.environ["JOBPILOT_HOME"] = old


@admin_app.command("health")
def health_cmd(
    user: str = typer.Option(..., "--user", help="Hosted user id (u_...)"),
    days: int = typer.Option(7, "--days", min=1, max=3650),
) -> None:
    """Chat health for one tenant, read-only from their own DB: counts only, no text."""
    from datetime import timedelta

    from jobpilot.hosted.tenancy import TenantMismatch, read_tenant_db
    from jobpilot.monitor import turns

    try:
        conn = read_tenant_db(user)
    except TenantMismatch as e:
        _fail(str(e))
    if conn is None:
        _fail(f"{user} has no database")
    try:
        h = turns.health(conn, since=datetime.now(UTC) - timedelta(days=days))
    finally:
        conn.close()
    for line in turns.health_lines(h, f"Chat health for {user}"):
        console.print(line, highlight=False, markup=False)


# -- rotate-keys ----------------------------------------------------------------------------------


def rotate_keys(ctrl: ControlDB, keys, *, now: datetime) -> dict:
    """Re-encrypt every ``google_tokens`` row not under ``keys.current_id``. Idempotent:
    rows already current are skipped, so a second run changes nothing. Each row is
    rewritten with a compare-and-set on its old ciphertext, so a refresh the worker
    writes meanwhile wins and that row is simply picked up by the next run. A row no key
    in the ring decrypts is counted, never deleted."""
    from jobpilot.hosted.crypto import TokenDecryptError, decrypt, encrypt

    counts = {"rotated": 0, "current": 0, "undecryptable": 0, "raced": 0}
    rows = ctrl.conn.execute("SELECT user_id, ciphertext, key_id FROM google_tokens "
                             "ORDER BY user_id").fetchall()  # fmt: skip
    for r in rows:
        if r["key_id"] == keys.current_id:
            counts["current"] += 1
            continue
        old = bytes(r["ciphertext"])
        try:
            plain = decrypt(old, user_id=r["user_id"], key_id=r["key_id"], keys=keys)
        except TokenDecryptError:
            counts["undecryptable"] += 1
            continue
        kid, blob = encrypt(plain, user_id=r["user_id"], keys=keys)
        cur = ctrl.conn.execute(
            "UPDATE google_tokens SET ciphertext = ?, key_id = ? WHERE user_id = ? "
            "AND key_id = ? AND ciphertext = ?", (blob, kid, r["user_id"], r["key_id"], old))
        counts["rotated" if cur.rowcount == 1 else "raced"] += 1
    ctrl.audit(None, "keys_rotated", now=now)
    return counts


@admin_app.command("rotate-keys")
def rotate_keys_cmd() -> None:
    """Re-encrypt Google tokens under the first (current) key of $TOKEN_ENC_KEYS. Keep the
    old key in the list until this reports 0 left on old keys."""
    from jobpilot.hosted.crypto import KeyRing

    keys = KeyRing.from_env()
    ctrl = _control()
    try:
        c = rotate_keys(ctrl, keys, now=_now())
        left = ctrl.conn.execute("SELECT count(*) FROM google_tokens WHERE key_id != ?",
                                 (keys.current_id,)).fetchone()[0]  # fmt: skip
    finally:
        ctrl.close()
    console.print(f"key {keys.current_id}: rotated {c['rotated']}, already current "
                  f"{c['current']}, raced {c['raced']}, undecryptable {c['undecryptable']}; "
                  f"{left} row(s) still on an old key")  # fmt: skip
    if c["undecryptable"]:
        raise typer.Exit(1)


# -- trust-report ---------------------------------------------------------------------------------


def trust_rows(ctrl: ControlDB, root: Path | None = None) -> tuple[list[dict], list[str]]:
    """Aggregate ``trust.meter`` cells over every active tenant: counts only. Returns
    (rows, notes); a note is a code like ``ledger_reader_missing``, never mail text."""
    from jobpilot.evals import trust
    from jobpilot.hosted.tenancy import TenantMismatch, open_tenant, tenant_scope

    reader = getattr(trust, "outcomes_from_db", None)  # D: Outcome rows from a tenant DB
    if not callable(reader):
        return [], ["ledger_reader_missing"]
    totals: dict[tuple[str, str], list[int]] = {}
    notes = []
    users = [r[0] for r in ctrl.conn.execute("SELECT user_id FROM users WHERE status = 'active'")]
    for user_id in users:
        try:
            ctx = open_tenant(user_id, control=ctrl, root=root)
        except TenantMismatch:
            notes.append("tenant_skipped")
            continue
        with tenant_scope(ctx):
            try:
                cells = trust.meter(reader(ctx.cfg.db_path))
            except NotImplementedError:
                return [], ["meter_not_implemented"]
        for c in cells:
            t = totals.setdefault((c.job_kind, c.action_type), [0, 0, 0])
            t[0], t[1], t[2] = t[0] + c.n, t[1] + c.clean, t[2] + c.provisional
    rows = []
    for (kind, action), (n, clean, provisional) in sorted(totals.items()):
        lo, hi = trust.wilson(clean, n)
        rows.append({"job_kind": kind, "action_type": action, "n": n, "clean": clean,
                     "provisional": provisional, "lower": lo, "upper": hi,
                     "note": trust.NOT_ENOUGH if n < trust.MIN_N else ""})  # fmt: skip
    return rows, notes


def trust_html(rows: list[dict], notes: list[str], *, now: datetime) -> str:
    esc = html.escape
    body = "".join(
        f"<tr><td>{esc(r['job_kind'])}</td><td>{esc(r['action_type'])}</td><td>{r['n']}</td>"
        f"<td>{r['clean']}</td><td>{r['provisional']}</td>"
        f"<td>{r['lower']:.1%}–{r['upper']:.1%}</td><td>{esc(r['note'])}</td></tr>"
        for r in rows) or '<tr><td colspan="7">No decided outcomes yet.</td></tr>'  # fmt: skip
    note = f"<p>Notes: {esc(', '.join(sorted(set(notes))))}</p>" if notes else ""
    return (
        "<!doctype html><meta charset='utf-8'><title>JobPilot trust report</title>"
        "<style>body{font:15px system-ui;margin:24px;max-width:860px}td,th{padding:4px 10px;"
        "border-bottom:1px solid #ddd;text-align:left}</style>"
        f"<h1>Trust report</h1><p>Generated {esc(now.isoformat(timespec='minutes'))}. "
        "All tenants, counts only. Clean = sent unedited and no bad outcome within 72 h; "
        "provisional = still inside that window (not counted). Wilson 95% intervals assume "
        "independent trials; one person's taps are not fully independent.</p>"
        "<table><tr><th>job kind</th><th>action</th><th>n decided</th><th>clean</th>"
        f"<th>provisional</th><th>95% CI</th><th></th></tr>{body}</table>{note}"
    )


def d_report(ctrl: ControlDB, root: Path | None = None) -> tuple[list[dict], str] | None:
    """D's report (``trust.report_rows`` / ``report_html`` over ``outcomes_from_db`` per
    tenant), once sprint-D is on main; None until then (the local fallback is used)."""
    from jobpilot.evals import trust
    from jobpilot.hosted.tenancy import TenantMismatch, open_tenant, tenant_scope

    rows_fn, html_fn = getattr(trust, "report_rows", None), getattr(trust, "report_html", None)
    reader = getattr(trust, "outcomes_from_db", None)
    if not (callable(rows_fn) and callable(html_fn) and callable(reader)):
        return None
    cells: dict[str, list] = {}
    users = [r[0] for r in ctrl.conn.execute("SELECT user_id FROM users WHERE status = 'active'")]
    for user_id in users:
        try:
            ctx = open_tenant(user_id, control=ctrl, root=root)
        except TenantMismatch:
            continue
        with tenant_scope(ctx):
            cells[user_id] = trust.meter(reader(ctx.cfg.db_path))
    rows = rows_fn(cells)
    return rows, html_fn(rows)


@admin_app.command("trust-report")
def trust_report_cmd(
    out: Path = typer.Option(None, "--html", help="Write an HTML report here"),
) -> None:
    """Trust Ledger meter across all tenants (counts only)."""
    ctrl = _control()
    try:
        from_d = d_report(ctrl)
        if from_d is None:
            rows, notes = trust_rows(ctrl)
    finally:
        ctrl.close()
    if from_d is not None:
        rows, page = from_d
        for r in rows:
            console.print(f"{r['job_kind']:<18} {r['action_type']:<10} n={r['n']:<4} "
                          f"clean={r['clean']:<4} CI {r['wilson_lower']:.1%}-"
                          f"{r['wilson_upper']:.1%} tenants={r['tenants']}")  # fmt: skip
        if not rows:
            console.print("no decided outcomes")
        if out:
            out.write_text(page, encoding="utf-8")
            console.print(f"wrote {out}")
        return
    for r in rows:
        console.print(f"{r['job_kind']:<18} {r['action_type']:<10} n={r['n']:<4} "
                      f"clean={r['clean']:<4} CI {r['lower']:.1%}-{r['upper']:.1%} {r['note']}")
    if not rows:
        console.print("no decided outcomes" + (f" ({', '.join(notes)})" if notes else ""))
    if out:
        out.write_text(trust_html(rows, notes, now=_now()), encoding="utf-8")
        console.print(f"wrote {out}")


# -- webhook --------------------------------------------------------------------------------------


def _bot():
    from jobpilot.assistant.channels.telegram import TelegramAPI

    token = os.environ.get("TELEGRAM_BOT_TOKEN") or ""
    if not token:
        _fail("TELEGRAM_BOT_TOKEN is not set")
    return TelegramAPI(token)


def webhook_url() -> str:
    base = (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
    if not base.startswith("https://"):
        _fail("PUBLIC_BASE_URL must be set to the https:// domain")
    return f"{base}/telegram/webhook"


def webhook_summary(info: dict) -> str:
    """URL, pending count and last error code/date (Telegram's error text is dropped)."""
    return (f"url={info.get('url') or '-'} pending={info.get('pending_update_count', 0)} "
            f"last_error_date={info.get('last_error_date') or '-'} "
            f"max_connections={info.get('max_connections') or '-'}")  # fmt: skip


@webhook_app.command("set")
def webhook_set_cmd() -> None:
    """setWebhook to $PUBLIC_BASE_URL/telegram/webhook with $TELEGRAM_WEBHOOK_SECRET."""
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET") or ""
    api = _bot()
    api.set_webhook(webhook_url(), secret)
    console.print(webhook_summary(api.get_webhook_info()))


@webhook_app.command("info")
def webhook_info_cmd() -> None:
    console.print(webhook_summary(_bot().get_webhook_info()))


@webhook_app.command("delete")
def webhook_delete_cmd() -> None:
    """Back to long polling (e.g. before a local `jobpilot serve` takes the bot again)."""
    _bot().delete_webhook()
    console.print("webhook deleted; pending updates are kept for getUpdates")


def main() -> None:
    admin_app()
