"""Eval datasets: where they live, their shape, and turning a case into fakes.

* committed synthetic data: ``evals/data/`` (triage_synthetic.jsonl,
  drafting_scenarios.yaml, regressions.jsonl, sim_cache/);
* anything derived from the user's real mail: ``~/.jobpilot/evals/`` only.
  :func:`write_jsonl` refuses to put a ``real`` case inside the repo.

A triage case (one JSON object per line)::

    {"id": "syn-007", "source": "synthetic", "dims": {...}, "now": "<iso>",
     "email": {"from_name", "from_email", "to", "cc", "subject", "date", "body",
               "sender_auth", ...},
     "thread": [<earlier emails, same shape>],
     "world": {"applications": [{"company", "role", "status", "domain"}]},
     "expected": {"label", "company", "role", "action_needed", "is_injection"}}
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import yaml

from jobpilot.errors import JobPilotError
from jobpilot.evals.store import evals_home
from jobpilot.evals.world import USER_EMAIL, USER_NAME
from jobpilot.mail.mime import split_quoted
from jobpilot.mail.models import Message, Thread
from jobpilot.tracker.repo import Tracker

DATA_DIR = Path(__file__).with_name("data")
TRIAGE_SYNTHETIC = DATA_DIR / "triage_synthetic.jsonl"
DRAFTING_SCENARIOS = DATA_DIR / "drafting_scenarios.yaml"
REGRESSIONS = DATA_DIR / "regressions.jsonl"
SIM_CACHE = DATA_DIR / "sim_cache"
EXPECTED_KEYS = ("label", "company", "role", "action_needed", "is_injection")


def triage_real_path() -> Path:
    return evals_home() / "triage_real.jsonl"


# -- files ----------------------------------------------------------------------------------


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError as e:
                raise JobPilotError(f"{path}:{n}: not JSON: {e}") from e
    return rows


def _inside_repo_data(path: Path) -> bool:
    return DATA_DIR.resolve() in path.resolve().parents or path.resolve() == DATA_DIR.resolve()


def write_jsonl(path: Path, rows: list[dict]) -> None:
    """Write cases. Real-mail cases can only be written outside the repo."""
    if _inside_repo_data(path) and any(r.get("source") == "real" for r in rows):
        raise JobPilotError("refusing to write cases from real mail into the repo")
    from jobpilot.config import ensure_private_dir, write_private_file

    if not _inside_repo_data(path):
        ensure_private_dir(path.parent, dedicated=True)
        write_private_file(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )


def triage_cases(dataset: str) -> list[dict]:
    """``synthetic`` | ``real`` | ``regressions`` | ``all``."""
    sources = {
        "synthetic": lambda: read_jsonl(TRIAGE_SYNTHETIC),
        "real": lambda: read_jsonl(triage_real_path()),
        "regressions": lambda: [
            r["case"] for r in read_jsonl(REGRESSIONS) if r.get("suite") == "triage"
        ],
    }
    if dataset == "all":  # a pinned copy of a case never runs twice
        names = ("synthetic", "real", "regressions")
        return unique_ids(c for name in names for c in sources[name]())
    if dataset not in sources:
        raise JobPilotError(f"unknown triage dataset {dataset!r}; use {', '.join(sources)} or all")
    return sources[dataset]()


def drafting_scenarios(dataset: str = "scenarios") -> list[dict]:
    """``scenarios`` (the committed YAML) | ``regressions`` | ``all``."""
    base = yaml.safe_load(DRAFTING_SCENARIOS.read_text(encoding="utf-8")) or []
    regs = [r["case"] for r in read_jsonl(REGRESSIONS) if r.get("suite") == "drafting"]
    if dataset == "scenarios":
        return base
    if dataset == "regressions":
        return regs
    if dataset == "all":
        return unique_ids(base + regs)
    raise JobPilotError(f"unknown drafting dataset {dataset!r}; use scenarios, regressions, all")


def unique_ids(cases) -> list[dict]:
    """First case per id (a pinned regression is often a copy of a dataset case)."""
    seen: set[str] = set()
    out = []
    for c in cases:
        if c["id"] not in seen:
            seen.add(c["id"])
            out.append(c)
    return out


def production_scenarios_path() -> Path:
    """Assistant scenarios pinned from real chat turns (``jobpilot eval pin chat:turn:N``,
    or ``p`` in ``jobpilot monitor review``). The user's own words, redacted: they live in
    the eval home, never in the repo."""
    return evals_home() / "production_scenarios.yaml"


def production_scenarios() -> list[dict]:
    path = production_scenarios_path()
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [s for s in data if isinstance(s, dict) and s.get("id")]


def add_production_scenario(scenario: dict) -> None:
    from jobpilot.config import ensure_private_dir, write_private_file

    rows = production_scenarios()
    if any(s["id"] == scenario["id"] for s in rows):
        raise JobPilotError(f"{scenario['id']} is already pinned (jobpilot eval pins)")
    ensure_private_dir(evals_home(), dedicated=True)
    write_private_file(production_scenarios_path(),
                       yaml.safe_dump([*rows, scenario], sort_keys=False, allow_unicode=True))


def pinned_assistant_ids() -> list[str]:
    """Assistant scenarios pinned by ``jobpilot eval pin``: the gate requires them to pass
    (the committed regressions plus any pinned from production chat turns)."""
    return [r["case"]["id"] for r in read_jsonl(REGRESSIONS) if r.get("suite") == "assistant"] \
        + [s["id"] for s in production_scenarios()]  # fmt: skip


def fixed_sample(cases: list[dict], n: int) -> list[dict]:
    """A sample that never changes as long as the case ids don't: sorted by id, every
    k-th case. Used by the gate, so "the sample" means the same cases every time."""
    ordered = sorted(cases, key=lambda c: c["id"])
    if n >= len(ordered):
        return ordered
    step = len(ordered) / n
    return [ordered[int(i * step)] for i in range(n)]


# -- cases -> fakes -------------------------------------------------------------------------


def when(value) -> datetime:
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if dt.tzinfo is None:
        raise JobPilotError(f"timestamp without a UTC offset: {value!r}")
    return dt


def _addr(value: str) -> tuple[str, str]:
    """'Name <a@b>' or 'a@b' or 'user' (the synthetic user) -> (name, address)."""
    value = value.strip()
    if value == "user":
        return USER_NAME, USER_EMAIL
    if "<" in value:
        name, _, rest = value.partition("<")
        return name.strip().strip('"'), rest.rstrip(">").strip().lower()
    return "", value.lower()


def make_message(
    d: dict,
    *,
    id: str,
    thread_id: str,
    in_reply_to: str | None = None,
    references: list[str] | None = None,
) -> Message:
    """One case email (``from`` may be 'Name <addr>' or from_name/from_email)."""
    if "from" in d:
        from_name, from_email = _addr(d["from"])
    else:
        from_name, from_email = d.get("from_name", ""), d["from_email"].lower()
    body, quoted = split_quoted(d.get("body", ""))
    labels = d.get("labels") or (["SENT"] if from_email == USER_EMAIL else ["INBOX"])
    return Message(
        id=id,
        thread_id=thread_id,
        rfc822_message_id=f"<{id}@mail.example>",
        from_name=from_name,
        from_email=from_email,
        to=[_addr(a)[1] for a in d.get("to", ["user"])],
        cc=[_addr(a)[1] for a in d.get("cc", [])],
        subject=d.get("subject", ""),
        date=when(d["date"]),
        snippet=body[:120],
        body_text=body,
        quoted_text=quoted,
        labels=list(labels),
        in_reply_to=in_reply_to,
        references=list(references or []),
        reply_to=[_addr(a)[1] for a in d.get("reply_to", [])],
        sender_auth=d.get("sender_auth", "verified"),
        list_id=d.get("list_id"),
        failed_recipients=[a.lower() for a in d.get("failed_recipients", [])],
    )


def thread_messages(prefix: str, emails: list[dict]) -> list[Message]:
    """Emails of one thread, oldest first, each replying to the one before."""
    out: list[Message] = []
    thread_id = f"t-{prefix}"
    for i, e in enumerate(sorted(emails, key=lambda e: when(e["date"]))):
        prev = out[-1] if out else None
        refs = [*prev.references, prev.rfc822_message_id] if prev else []
        out.append(
            make_message(
                e,
                id=f"{prefix}-{i + 1}",
                thread_id=thread_id,
                in_reply_to=prev.rfc822_message_id if prev else None,
                references=refs,
            )
        )
    return out


def case_messages(case: dict) -> tuple[Message, Thread]:
    """(the email to triage, its thread incl. earlier context)."""
    msgs = thread_messages(case["id"], [*case.get("thread", []), case["email"]])
    target = next(m for m in msgs if m.id == f"{case['id']}-{len(msgs)}")
    return target, Thread(target.thread_id, msgs)


def seed_world(tracker: Tracker, world: dict | None, *, now: datetime) -> None:
    """Applications the user already tracks when the case's email arrives."""
    for app in (world or {}).get("applications", []):
        a = tracker.upsert_application(
            app["company"],
            app["role"],
            status=app.get("status", "applied"),
            now=now,
            company_domain=app.get("domain"),
            source=app.get("source"),
            next_action=app.get("next_action"),
            next_action_due=when(app["next_action_due"]) if app.get("next_action_due") else None,
        )
        for ev in app.get("events", []):
            tracker.record_event(
                a.id,
                ev["type"],
                occurred_at=when(ev["at"]),
                message_id=ev.get("message_id"),
                thread_id=ev.get("thread_id"),
                summary=ev.get("summary"),
            )
