"""The one place a tenant is opened, and the context every hosted unit of work runs in.

A unit of work (one chat update, one pipeline tick, one jobs tick) is::

    ctx = open_tenant(user_id, control=control)
    with tenant_scope(ctx):
        ...  # fresh Assistant / Tracker / providers from ctx.cfg, closed afterwards

``current_tenant`` is a contextvar, so threads and tasks never see each other's tenant.
Nothing in ``hosted/`` caches user data at module level.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jobpilot.config import Config, load_config
from jobpilot.errors import JobPilotError
from jobpilot.hosted import data_root
from jobpilot.hosted.control import ControlDB, valid_user_id


class TenantMismatch(JobPilotError):
    """A path, capability, token or chat that belongs to another tenant (or to none)."""


@dataclass(frozen=True)
class TenantContext:
    user_id: str
    home: Path  # $JOBPILOT_DATA/users/<user_id>, resolved
    cfg: Config  # loaded from home/config.toml
    chat_id: str | None  # from control.telegram_links only; None until linked


current_tenant: ContextVar[TenantContext | None] = ContextVar("current_tenant", default=None)


def tenant_home(user_id: str, root: Path | None = None) -> Path:
    if not valid_user_id(user_id):
        raise TenantMismatch("not a user id")
    return ((root or data_root()) / "users" / user_id).resolve()


def open_tenant(user_id: str, *, control: ControlDB, root: Path | None = None
                ) -> TenantContext:  # fmt: skip
    """Refuses (``TenantMismatch``) a malformed id, an unknown or non-active user, and a
    missing tenant folder or ``config.toml``: it never creates anything, so a delete in
    progress cannot be undone by a late tick."""
    home = tenant_home(user_id, root)
    user = control.get_user(user_id)
    if user is None or user.status != "active":
        raise TenantMismatch(f"tenant {user_id} is not active")
    if not (home / "config.toml").is_file():
        raise TenantMismatch(f"tenant {user_id} has no home")
    cfg = load_config(home)
    # The users row is the source of truth for the zone (the web's /account changes it;
    # config.toml is written once), so briefs and quiet hours follow a change at once.
    if user.timezone and user.timezone != cfg.timezone:
        try:
            ZoneInfo(user.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            pass  # an unknown zone in the row: keep the file's
        else:
            cfg = dataclasses.replace(cfg, timezone=user.timezone)
    return TenantContext(user_id, home, cfg, control.chat_id_for(user_id))


@contextmanager
def tenant_scope(ctx: TenantContext) -> Iterator[TenantContext]:
    """Set ``current_tenant`` for one unit of work. Re-entering the same tenant is fine;
    nesting a different tenant raises."""
    outer = current_tenant.get()
    if outer is not None and outer.user_id != ctx.user_id:
        raise TenantMismatch("a tenant scope is already active for another user")
    token = current_tenant.set(ctx)
    try:
        yield ctx
    finally:
        current_tenant.reset(token)


def require_tenant() -> TenantContext:
    ctx = current_tenant.get()
    if ctx is None:
        raise TenantMismatch("no tenant scope is active")
    return ctx


def _under(path: Path, home: Path) -> bool:
    try:
        path.relative_to(home)
    except ValueError:
        return False
    return True


def check_tenant_path(path: Path | str, *, control: ControlDB | None = None) -> None:
    """Raise ``TenantMismatch`` unless ``path`` resolves under the active tenant's home,
    that home (and its ``config.toml``) still exists and, with ``control``, the user is
    still active. Runs before ``tracker.db.connect`` creates a missing file, so a tick
    racing a delete can never re-create the user's folder or DB."""
    if str(path) == ":memory:":
        return
    ctx = require_tenant()
    home = ctx.home.resolve()
    target = Path(path).expanduser().resolve()
    if not _under(target, home):
        raise TenantMismatch("a database outside the current tenant's home")
    if not (home / "config.toml").is_file():
        raise TenantMismatch(f"tenant {ctx.user_id} has no home")
    if control is not None:
        user = control.get_user(ctx.user_id)
        if user is None or user.status != "active":
            raise TenantMismatch(f"tenant {ctx.user_id} is not active")


def install_path_guard(control: ControlDB | None = None) -> Callable[[], None]:
    """Hosted only: register a ``tracker.db`` connect hook that raises ``TenantMismatch``
    unless the resolved path is under ``require_tenant().home`` (and that home exists and
    the user is active). Called once at worker start-up; returns the remover."""
    from jobpilot.tracker import db

    return db.register_connect_hook(lambda path: check_tenant_path(path, control=control))


def open_tenant_db(ctx: TenantContext) -> sqlite3.Connection:
    """The tenant's ``jobpilot.db`` for hosted code that needs a raw connection (the
    notifier). The only ``db.connect`` under ``hosted/``; the path guard still applies."""
    from jobpilot.tracker import db

    if current_tenant.get() is not ctx:
        raise TenantMismatch("open the tenant DB inside its own tenant scope")
    return db.connect(ctx.cfg.db_path)


def read_tenant_db(user_id: str, *, root: Path | None = None) -> sqlite3.Connection | None:
    """A READ-ONLY connection to a tenant's DB whatever the user's status (the alarm must
    see a paused tenant too); None when the folder or DB is gone. Never creates a file
    and never writes, so it needs no tenant scope."""
    path = tenant_home(user_id, root) / "jobpilot.db"
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn
