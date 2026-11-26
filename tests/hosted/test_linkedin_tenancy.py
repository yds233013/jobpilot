"""Hosted: a tenant's LinkedIn connections export (sent as a Telegram file) lands in that
tenant's own DB only, parsed in memory: never a file on the server, never visible to
another tenant. The real worker, channel and outbox; fake Telegram; no network."""

from __future__ import annotations

from types import SimpleNamespace

from test_recruiting_tenancy import (  # noqa: F401 - fixtures
    _db,
    _home,
    _scoped,
    fresh_gate_cache,
    two,
)
from test_worker import hosted  # noqa: F401 - fixture

from jobpilot.hosted import linking
from jobpilot.hosted.tenancy import tenant_scope
from jobpilot.recruiting import connections
from jobpilot.recruiting.config import Company
from jobpilot.recruiting.evals.scenarios_advisor import LINKEDIN_CSV

ACME = Company(name="Acme", ats="greenhouse", board="acme")
ROLE = SimpleNamespace(company="Acme", title="Machine Learning Engineer", department="Search")


def _send_file(w, uid, data, **kw):
    before = len(w.sent_texts(w.chats[uid]))
    update = w.fake.document(data, chat_id=w.chats[uid], **kw)
    assert linking.store_update(w.control, update, now=w.clock())
    w.drain()
    return w.sent_texts(w.chats[uid])[before:]


def _count(w, uid):
    with _db(w, uid) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name = "
                         "'recruit_linkedin_connections'").fetchone():  # fmt: skip
            return None
        return c.execute("SELECT count(*) FROM recruit_linkedin_connections").fetchone()[0]


def test_a_tenants_connections_stay_in_its_own_db(two):  # noqa: F811
    w = two
    a, b = w.users
    sent = _send_file(w, a, LINKEDIN_CSV)
    assert sent and sent[-1].startswith("Imported 3 LinkedIn connections")
    assert "Maya" not in sent[-1]
    assert _count(w, a) == 3 and _count(w, b) is None
    # B's people search never sees A's connection
    for uid, n in ((a, 1), (b, 0)):
        ctx, make = _scoped(w, uid)
        with tenant_scope(ctx):
            asst = make()
            try:
                got = connections.people_at(asst.recruit_ctx().conn, ACME, ROLE)
            finally:
                asst.close()
        assert len(got) == n and all(p.name == "Maya Chen" for p in got)
    # B imports its own: A's stays as it was
    _send_file(w, b, b"First Name,Last Name,Company\nLi,Wu,Globex\n")
    assert _count(w, a) == 3 and _count(w, b) == 1


def test_the_file_is_never_written_to_the_server_and_strangers_cannot_import(two):  # noqa: F811
    w = two
    a, b = w.users
    _send_file(w, a, LINKEDIN_CSV)
    for p in w.root.rglob("*"):
        assert p.suffix.lower() != ".csv", p
        if p.is_file() and p.suffix not in (".db", ".db-wal", ".db-shm", "") and \
                p.stat().st_size < 1_000_000:  # fmt: skip
            assert b"maya-chen-ml" not in p.read_bytes(), p
    # a forwarded file (someone else's connections) and a non-CSV are not imported
    _send_file(w, b, LINKEDIN_CSV, forwarded=True)
    reply = _send_file(w, b, b"x", file_name="notes.docx")
    assert _count(w, b) is None and "Connections.csv" in reply[-1]
    assert (_home(w, a) / "jobpilot.db").exists()
    # a resume PDF (2026-11-05) is read in memory too: never a file on the server, and
    # nothing saved without the tap
    from test_recruit_advisor import RESUME_LINES, _pdf

    from jobpilot.recruiting import structured

    reply = _send_file(w, b, _pdf(RESUME_LINES), file_name="resume.pdf")
    assert reply[0].startswith("Got your resume") and "Initrode" in reply[1]
    assert _count(w, b) is None
    assert not any(p.suffix.lower() == ".pdf" for p in w.root.rglob("*"))
    assert not structured.path(_home(w, b)).exists()
