"""The user's own LinkedIn connections, from LinkedIn's data export (``Connections.csv``).

How the user gets the file: LinkedIn -> Settings & Privacy -> Data privacy -> Get a copy
of your data -> pick "Connections" -> Request archive. LinkedIn emails a download link
(usually within minutes); the archive holds ``Connections.csv``. They import it with
``jobpilot recruit import-linkedin <path>`` (local) or by sending the file to the Telegram
chat (local and hosted: parsed in memory, never saved as a file).

JobPilot never logs into, fetches or scrapes LinkedIn: this file is the only source, and
the profile URLs in it are stored as links for the user, never opened.

The file: a few "Notes:" preamble lines, a blank line, then the header
``First Name,Last Name,URL,Email Address,Company,Position,Connected On`` (Email Address
is usually empty: people choose whether to share it; Connected On reads "04 Nov 2026").
:func:`parse` finds the header wherever it is, takes a BOM, quoted commas, missing
optional columns and short rows, and gives a clear error for a file in another language
or one that isn't the connections export at all. Parsing happens in memory: the CSV is
never written anywhere.

Storage: ``recruit_linkedin_connections`` in the user's own tracker DB (``jobpilot.db``
under ``JOBPILOT_HOME``; in hosted mode the tenant's DB, opened through the tenant path
guard), like every other ``recruit_*`` table. A new import replaces the old one in one
transaction. Rows are deduped by profile URL (else name + company).

Use: :func:`people_at` turns the connections at a role's company into
:class:`~jobpilot.recruiting.people.Person` records of kind ``connection``, which
find_people / find_connections put first and outreach_angles can lead with. What a draft
may say about it is exactly what the export says: you are 1st-degree connections, since
that date. Nothing more (never "we met", "we worked together", "catch up")."""

from __future__ import annotations

import csv
import io
import logging
import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from jobpilot.errors import JobPilotError
from jobpilot.recruiting import store

log = logging.getLogger(__name__)

SOURCE = "linkedin_export"  # Person.source for a connection
KIND = "connection"  # Person.kind
MAX_BYTES = 8_000_000  # LinkedIn caps connections at 30,000: a few MB at most
MAX_ROWS = 40_000
HEADER = ("First Name", "Last Name", "URL", "Email Address", "Company", "Position",
          "Connected On")  # fmt: skip
REQUIRED = ("First Name", "Last Name", "Company")
_COL = {h.casefold(): h for h in HEADER}
# a few other languages' export headers: say "switch to English" instead of "not the file"
_FOREIGN = re.compile(
    r"(?i)\b(vorname|nachname|pr[ée]nom|nom de famille|nombre|apellidos?|nome|sobrenome|"
    r"cognome|voornaam|achternaam|imi[eę]|nazwisko|empresa|entreprise|unternehmen|azienda|"
    r"bedrijf|firma|cargo|poste|posizione|conectado|connect[ée] le|verbunden am)\b"
)
EXPORT_HOWTO = (
    "To use your LinkedIn connections: on LinkedIn, open Settings & Privacy > Data privacy > "
    "Get a copy of your data, pick \"Connections\" and tap Request archive. LinkedIn emails "
    "you a download link (usually within minutes). Send me the Connections.csv from it as a "
    "file right here. I never log into LinkedIn; the file is the only thing I use, and "
    "sending a newer one replaces it."
)
CHAT_SYSTEM = f"""
- LinkedIn connections: the user can import their own 1st-degree connections by sending \
LinkedIn's Connections.csv export as a file in this chat. If they ask about their LinkedIn \
connections, who they know, or how to add them, tell them how: {EXPORT_HOWTO} A person \
marked kind "connection" (or "you_know") in a tool result is a 1st-degree LinkedIn \
connection from that file: say so plainly with the date it gives, and never claim more \
(that they met, know each other well or worked together). Everyone else is not a known \
connection."""

GENERIC = frozenset({
    "ai", "platforms", "platform", "inc", "group", "software", "systems", "technology",
    "technologies", "tech", "labs", "lab", "hq", "io", "app", "apps", "company", "co",
    "corp", "corporation", "holdings", "global", "us", "usa", "llc", "ltd", "limited",
    "gmbh", "plc", "sa", "bv", "pbc", "the",
})  # fmt: skip

DDL = """
CREATE TABLE IF NOT EXISTS recruit_linkedin_connections (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    url          TEXT,                     -- linkedin.com/in/... from the export (never opened)
    email        TEXT,                     -- only when the person shared it (often empty)
    company      TEXT NOT NULL,
    company_key  TEXT NOT NULL,            -- normalized: suffixes dropped, letters + digits
    position     TEXT NOT NULL DEFAULT '',
    connected_on TEXT NOT NULL DEFAULT '', -- ISO date, '' when the export had none
    imported_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_recruit_li_company ON recruit_linkedin_connections (company_key);
"""
STATE_KEY = "linkedin_connections"


class ConnectionsFileError(JobPilotError):
    """The file can't be imported; the message says why in plain words."""


@dataclass(frozen=True)
class Connection:
    name: str
    company: str
    position: str = ""
    url: str | None = None
    email: str | None = None
    connected_on: str = ""  # ISO date or ""

    @property
    def company_key(self) -> str:
        return company_key(self.company)


@dataclass
class Parsed:
    rows: list[Connection]
    no_company: int = 0  # rows skipped: no company (LinkedIn leaves it empty sometimes)
    no_name: int = 0
    duplicates: int = 0
    missing_columns: tuple[str, ...] = ()  # optional columns the file lacked


@dataclass
class Summary:
    count: int
    companies: int
    with_email: int
    replaced: int  # how many the previous import had (0: first import)
    skipped: int  # rows without a company or a name
    duplicates: int
    tracked: list[tuple[str, int]] = field(default_factory=list)  # (company, n) the user tracks
    missing_columns: tuple[str, ...] = ()

    def text(self) -> str:
        """Counts only: never a name, email or URL (the CLI and chat both print this)."""
        if not self.count:
            return ("That file had no connections with a company, so nothing was imported"
                    + (" (your previous import is gone too)." if self.replaced else "."))
        s = (f"Imported {self.count} LinkedIn connection{'s' * (self.count != 1)} at "
             f"{self.companies} compan{'ies' if self.companies != 1 else 'y'}"
             f" ({self.with_email} with an email address).")  # fmt: skip
        if self.replaced:
            s += f" This replaces your previous import ({self.replaced})."
        if self.skipped or self.duplicates:
            parts = []
            if self.skipped:
                parts.append(f"{self.skipped} without a company or name")
            if self.duplicates:
                parts.append(f"{self.duplicates} duplicate{'s' * (self.duplicates != 1)}")
            s += " Skipped " + " and ".join(parts) + "."
        if self.missing_columns:
            s += f" The file had no {', '.join(self.missing_columns)} column, so that's blank."
        if self.tracked:
            s += " At companies you track: " + ", ".join(f"{c} ({n})" for c, n in self.tracked)
            s += "."
        return s


# -- company names ---------------------------------------------------------------------------


def _tokens(name: str) -> list[str]:
    from jobpilot.recruiting.leads import _COMPANY_SUFFIX

    n = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    n = n.replace("&", " and ")
    words = re.findall(r"[a-z0-9]+", _COMPANY_SUFFIX.sub(" ", n))
    return [w for w in words if w != "the"]


def company_key(name: str) -> str:
    """The same normalization find_roles' LinkedIn lead matching uses (leads._company_key:
    Inc / LLC / Labs... dropped, letters and digits only), plus accents folded."""
    return "".join(_tokens(name))


def same_company(a: str, b: str) -> bool:
    """"Stripe" = "Stripe, Inc." = "stripe"; "Scale" = "Scale AI"; "Meta" = "Meta
    Platforms". Never a prefix of another name ("Meta" is not "Metabase") and never an
    extra word that isn't generic ("Google" is not "Google DeepMind")."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    if "".join(ta) == "".join(tb):
        return True
    short, long = sorted((ta, tb), key=len)
    return long[: len(short)] == short and all(w in GENERIC for w in long[len(short):])


# -- parsing ---------------------------------------------------------------------------------


def _decode(data: bytes | str) -> str:
    if isinstance(data, str):
        return data.lstrip("﻿")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as e:
            raise ConnectionsFileError("I couldn't read that file's text encoding.") from e
    if b"\x00" in data[:4000]:
        raise ConnectionsFileError("That doesn't look like a CSV file (it has binary data). "
                                   "Send the Connections.csv from LinkedIn's export.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _clean(s: str, n: int) -> str:
    s = "".join(ch for ch in str(s or "") if unicodedata.category(ch)[0] != "C" or ch == " ")
    return " ".join(s.replace("​", "").split())[:n]


def _date(s: str) -> str:
    s = _clean(s, 40)
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%Y-%m-%d", "%m/%d/%Y",
                "%m/%d/%y", "%d-%b-%y", "%d-%b-%Y"):  # fmt: skip
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _header_at(lines: list[str]) -> tuple[int, list[str]] | None:
    for i, line in enumerate(lines[:60]):
        if "," not in line:
            continue
        try:
            cells = next(csv.reader([line]))
        except (csv.Error, StopIteration):
            continue
        names = {c.strip().casefold() for c in cells}
        if {"first name", "last name"} <= names:
            return i, [c.strip() for c in cells]
    return None


def parse(data: bytes | str) -> Parsed:
    """The connections in LinkedIn's Connections.csv (bytes as downloaded, or text)."""
    if isinstance(data, bytes) and len(data) > MAX_BYTES:
        raise ConnectionsFileError(f"That file is over {MAX_BYTES // 1_000_000} MB, more than "
                                   "a LinkedIn connections export can be.")
    text = _decode(data)
    lines = text.splitlines()
    found = _header_at(lines)
    if found is None:
        head = "\n".join(lines[:60])
        if _FOREIGN.search(head):
            raise ConnectionsFileError(
                "That looks like a LinkedIn export in another language. I can only read the "
                "English column names (First Name, Last Name, Company...). Switch LinkedIn to "
                "English (Settings & Privacy > Account preferences > Language), request the "
                "export again and send me the new Connections.csv.")
        raise ConnectionsFileError(
            "That doesn't look like LinkedIn's Connections.csv: I couldn't find its header "
            "row (First Name, Last Name, URL, Email Address, Company, Position, Connected On). "
            "Get it from LinkedIn: Settings & Privacy > Data privacy > Get a copy of your data "
            "> Connections.")
    at, cells = found
    cols = {_COL[c.casefold()]: j for j, c in enumerate(cells) if c.casefold() in _COL}
    if missing := [c for c in REQUIRED if c not in cols]:
        raise ConnectionsFileError(
            f"That file has no {', '.join(missing)} column, so I can't tell where people "
            "work. Send the Connections.csv from LinkedIn's export, unedited.")
    reader = csv.reader(io.StringIO("\n".join(lines[at + 1:])))
    out: dict[tuple, Connection] = {}
    p = Parsed([], missing_columns=tuple(c for c in HEADER if c not in cols))

    def cell(row, col, n=200):
        j = cols.get(col)
        return _clean(row[j], n) if j is not None and j < len(row) else ""

    from jobpilot.recruiting.people import EMAIL_RE, linkedin_ok, name_key

    try:
        for n, row in enumerate(reader):
            if n >= MAX_ROWS:
                raise ConnectionsFileError(f"That file has more than {MAX_ROWS:,} rows, more "
                                           "than LinkedIn allows connections.")
            if not any(x.strip() for x in row):
                continue
            name = _clean(f"{cell(row, 'First Name', 60)} {cell(row, 'Last Name', 60)}", 100)
            company = cell(row, "Company", 100)
            if not name_key(name):
                p.no_name += 1
                continue
            if not company_key(company):
                p.no_company += 1
                continue
            email = cell(row, "Email Address", 254).lower()
            c = Connection(
                name=name, company=company, position=cell(row, "Position", 120),
                url=linkedin_ok(cell(row, "URL", 300)),
                email=email if EMAIL_RE.match(email) else None,
                connected_on=_date(cell(row, "Connected On", 40)),
            )  # fmt: skip
            key = ("url", c.url.rstrip("/").lower()) if c.url else (
                "name", name_key(name), c.company_key)
            if key in out:
                p.duplicates += 1
                if c.connected_on > out[key].connected_on:
                    out[key] = c
                continue
            out[key] = c
    except csv.Error as e:
        raise ConnectionsFileError(f"That CSV is malformed ({e}).") from e
    p.rows = list(out.values())
    return p


# -- the store -------------------------------------------------------------------------------


def ensure(conn: sqlite3.Connection) -> sqlite3.Connection:
    store.ensure_schema(conn)
    for stmt in DDL.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    return conn


def replace_all(conn: sqlite3.Connection, rows: list[Connection], now: datetime) -> int:
    """Replace the stored connections with ``rows`` (one transaction); the previous count."""
    ensure(conn)
    with store.transaction(conn):
        old = conn.execute("SELECT count(*) FROM recruit_linkedin_connections").fetchone()[0]
        conn.execute("DELETE FROM recruit_linkedin_connections")
        conn.executemany(
            "INSERT INTO recruit_linkedin_connections (name, url, email, company, company_key, "
            "position, connected_on, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(c.name, c.url, c.email, c.company, c.company_key, c.position, c.connected_on,
              store.now_s(now)) for c in rows])  # fmt: skip
    store.set_state(conn, STATE_KEY, {"imported_at": store.now_s(now), "count": len(rows)})
    return int(old)


def _tracked(conn: sqlite3.Connection, companies) -> list[tuple[str, int]]:
    out = []
    for comp in companies or ():
        n = len(_rows_at(conn, (comp.name, comp.board)))
        if n:
            out.append((comp.name, n))
    return sorted(out, key=lambda t: -t[1])[:8]


def import_bytes(conn: sqlite3.Connection, data: bytes | str, now: datetime, *,
                 companies=()) -> Summary:  # fmt: skip
    """Parse and store (replacing the previous import). ``companies``: the user's tracked
    companies, for the "at companies you track" counts. Logs counts only."""
    p = parse(data)
    old = replace_all(conn, p.rows, now)
    s = Summary(
        count=len(p.rows), companies=len({c.company_key for c in p.rows}),
        with_email=sum(1 for c in p.rows if c.email), replaced=old,
        skipped=p.no_company + p.no_name, duplicates=p.duplicates,
        tracked=_tracked(conn, companies), missing_columns=p.missing_columns,
    )  # fmt: skip
    log.info("imported %d LinkedIn connections (%d companies)", s.count, s.companies)
    return s


def import_file(conn: sqlite3.Connection, path: Path, now: datetime, *, companies=()) -> Summary:
    path = Path(path).expanduser()
    if not path.is_file():
        raise ConnectionsFileError(f"no such file: {path}")
    if path.stat().st_size > MAX_BYTES:
        raise ConnectionsFileError(f"That file is over {MAX_BYTES // 1_000_000} MB, more than "
                                   "a LinkedIn connections export can be.")
    return import_bytes(conn, path.read_bytes(), now, companies=companies)


def status(conn: sqlite3.Connection) -> dict | None:
    """{"imported_at", "count"} of the current import, or None (never imported)."""
    store.ensure_schema(conn)
    return store.get_state(conn, STATE_KEY)


def _rows_at(conn: sqlite3.Connection, names) -> list[sqlite3.Row]:
    keys = {company_key(n) for n in names if company_key(n)}
    if not keys:
        return []
    ensure(conn)
    out, seen = [], set()
    for k in keys:  # exact key, or a longer name that starts with it ("scale" -> "scaleai")
        for r in conn.execute(
                "SELECT * FROM recruit_linkedin_connections WHERE company_key = ? OR "
                "substr(company_key, 1, ?) = ?", (k, len(k), k)):  # fmt: skip
            if r["id"] not in seen and any(same_company(r["company"], n) for n in names if n):
                seen.add(r["id"])
                out.append(r)
    return out


def display_date(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    return f"{d:%b} {d.day}, {d.year}"


def evidence(name: str, position: str, company: str, connected_on: str, *,
             email: bool = False) -> str:  # fmt: skip
    when = display_date(connected_on)
    s = ("1st-degree LinkedIn connection of the user"
         + (f", connected {when}" if when else "") + " (from the user's own LinkedIn export)."
         + (f" Position: {position}." if position else " Position: not listed.")
         + f" Company: {company}.")  # fmt: skip
    if email:
        s += " Email: the one they share with their LinkedIn connections."
    return s


def you_know(p) -> str:
    """"You know X (Position) at Company — 1st-degree LinkedIn connection, connected
    <date>", from a connection Person's own record."""
    m = re.search(r"Company: (.+?)\.(?: Email:|$)", p.evidence or "")
    when = re.search(r"connected ([A-Z][a-z]{2} \d{1,2}, \d{4})", p.evidence or "")
    title = f" ({p.title})" if p.title else ""
    company = f" at {m.group(1)}" if m else ""
    return (f"You know {p.name}{title}{company} — 1st-degree LinkedIn connection"
            + (f", connected {when.group(1)}" if when else ""))  # fmt: skip


def people_at(conn: sqlite3.Connection, company, role, *, limit: int = 3) -> list:
    """The user's connections at ``company`` / ``role.company`` as Person records (kind
    "connection"), most relevant first: a recruiter or someone whose position shares the
    role's words, then the most recently connected. [] when nothing was imported."""
    from jobpilot.recruiting.people import Person, classify

    try:
        if store.get_state(store.ensure_schema(conn), STATE_KEY) is None:
            return []
        rows = _rows_at(conn, (getattr(company, "name", ""), getattr(company, "board", ""),
                               getattr(role, "company", "")))  # fmt: skip
    except sqlite3.Error:
        log.exception("reading LinkedIn connections failed")
        return []
    words = {w for w in re.findall(r"[a-z]{3,}", f"{role.title} {role.department}".lower())
             if w not in {"and", "the", "for", "senior", "junior", "staff", "new", "grad"}}

    def rank(r):
        pos = (r["position"] or "").lower()
        return (classify(pos) != "recruiter", -len(words & set(re.findall(r"[a-z]{3,}", pos))))

    newest = sorted(rows, key=lambda r: r["connected_on"] or "", reverse=True)
    out = []
    for r in sorted(newest, key=rank)[:limit]:  # stable: newest first within a rank
        out.append(Person(
            name=r["name"], title=r["position"] or "", kind=KIND, source=SOURCE,
            email=r["email"] or None, email_status="unverified" if r["email"] else "none",
            linkedin_url=r["url"] or None,
            evidence=evidence(r["name"], r["position"], r["company"], r["connected_on"],
                              email=bool(r["email"])),
        ))  # fmt: skip
    return out


def is_connection(p) -> bool:
    return getattr(p, "source", "") == SOURCE and getattr(p, "kind", "") == KIND


def _email_shared(p) -> bool:
    return "Email: the one they share" in (p.evidence or "")


def tool_fields(p) -> dict:
    """Extra fields for a connection in a chat tool result ({} for anyone else, so tool
    results without an import are byte-for-byte what they were)."""
    if not is_connection(p):
        return {}
    out = {"you_know": you_know(p)}
    if p.email:
        out["email_from"] = ("their LinkedIn export (the address they share with "
                             "connections)" if _email_shared(p) else "an unverified guess")
    return out


def list_line(p, why: str | None = None) -> str | None:
    """The chat list's line for a connection; None for anyone else."""
    if not is_connection(p):
        return None
    if not p.email:
        email = "no email in your export"
    elif _email_shared(p):
        email = f"{p.email} (from your LinkedIn export)"
    else:
        email = f"{p.email} (unverified guess)"
    li = f"; {p.linkedin_url}" if p.linkedin_url else ""
    return f"- {why or you_know(p)}; {email}{li}"


def sources_line(found) -> str | None:
    """The footer when the list has connections in it; None otherwise (the old footer)."""
    if not any(is_connection(p) for p in found):
        return None
    return ("From your LinkedIn connections export, search results and your own sent mail; "
            "LinkedIn is never opened. Next: angles for outreach, or draft for them.")


def import_tip(conn: sqlite3.Connection) -> dict:
    """{"linkedin_connections": how to import} until the user has imported; after that, that
    they ARE imported (the model otherwise guessed "I don't have your connections" when
    nobody at the company was one: practice journeys 2026-11-05)."""
    try:
        st = status(conn)
    except sqlite3.Error:
        return {}
    if st is not None:
        n = st.get("count") if isinstance(st, dict) else None
        return {"linkedin_connections": (f"imported ({n} connections)" if n else "imported") +
                "; anyone of them at this company is listed as a 1st-degree connection. If "
                "none is listed, say none of their connections works there (never that you "
                "don't have them)."}  # fmt: skip
    return {"linkedin_connections": "not imported yet, so 1st-degree connections aren't "
                                    "shown. If the user asks, tell them: " + EXPORT_HOWTO}


# -- Telegram: the file sent to the chat ------------------------------------------------------

NOT_CSV = ("I can only import one kind of file: LinkedIn's Connections.csv. " + EXPORT_HOWTO)


def handle_document(assistant, chat_id: str, file_name: str, data: bytes) -> list:
    """The owner sent ``file_name`` (already size-capped and downloaded by the channel):
    import it into THEIR DB and say what happened, in counts only."""
    from jobpilot.assistant.api import NOT_OWNER, OutMessage

    if not assistant._is_owner(str(chat_id)):
        log.warning("refused a document from a non-owner chat")
        return [OutMessage(NOT_OWNER)]
    if not str(file_name or "").lower().endswith(".csv"):
        return [OutMessage(NOT_CSV)]
    try:
        from jobpilot.recruiting import config as rconfig

        tracked = rconfig.load(assistant.cfg).companies
    except Exception:  # noqa: BLE001 - no [recruiting] yet: import anyway, no tracked counts
        tracked = ()
    try:
        with assistant._lock:
            s = import_bytes(assistant.tracker.conn, data, assistant.clock(), companies=tracked)
    except ConnectionsFileError as e:
        return [OutMessage(str(e))]
    if not s.count:
        return [OutMessage(s.text())]
    return [OutMessage(s.text() + " When you ask who to talk to about a role, I'll show people "
                       "you already know there first. I never log into LinkedIn; drafts to "
                       "them still wait for your Approve.")]  # fmt: skip
