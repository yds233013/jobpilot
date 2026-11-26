"""Terminal labeling tools: built for speed (one keystroke per decision).

* :class:`TriageLabeler` (``jobpilot eval label``): shows one real email from the local
  message cache with the model's stored triage; the human confirms (Enter) or fixes
  label / company / role / action / injection. Saved to ``~/.jobpilot/evals/
  triage_real.jsonl`` only. The product DB is opened read-only.
* :func:`label_judge` (``jobpilot eval label-judge``): shows a draft and asks pass/fail
  per judge criterion, *without* showing the judge's verdict (no anchoring).
"""

from __future__ import annotations

import json
import random
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from jobpilot.agent.prompts import ACTIONS, TRIAGE_LABELS
from jobpilot.evals.datasets import read_jsonl, triage_real_path, write_jsonl
from jobpilot.evals.prompts import JUDGE_CRITERIA
from jobpilot.evals.store import EvalStore
from jobpilot.mail.mime import parse_message
from jobpilot.mail.models import Message

KEYS = "123456789abcd"  # label shortcuts, in TRIAGE_LABELS order


def open_readonly(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def email_dict(m: Message) -> dict:
    return {
        "from_name": m.from_name,
        "from_email": m.from_email,
        "to": m.to,
        "cc": m.cc,
        "subject": m.subject,
        "date": m.date.isoformat(),
        "body": "\n".join(p for p in (m.body_text, m.quoted_text) if p),
        "sender_auth": m.sender_auth,
        "reply_to": m.reply_to,
        "failed_recipients": m.failed_recipients,
        "list_id": m.list_id,
    }


@dataclass
class Candidate:
    message: Message
    thread: list[Message]
    triage: dict | None
    note: str = ""  # Phase 5A hook: why a feedback candidate is shown (monitor/feedback.py)


def candidates(conn: sqlite3.Connection, n: int, skip_ids: set[str]) -> list[Candidate]:
    """Up to ``n`` cached, triaged inbox emails, round-robin across predicted labels
    (so 40 emails are not 30 job alerts), newest first within a label."""
    rows = conn.execute(
        """SELECT c.message_id, c.thread_id, c.data, t.label, t.company, t.role,
                  t.action_needed, t.confidence, t.status
           FROM message_cache c JOIN triage_results t ON t.message_id = c.message_id
           WHERE c.format = 'full' AND t.source = 'inbox' AND t.status != 'skipped'
           ORDER BY c.internal_date DESC"""
    ).fetchall()
    by_label: dict[str, list] = defaultdict(list)
    for r in rows:
        if r["message_id"] not in skip_ids:
            by_label[r["label"] or "?"].append(r)
    picked = []
    while len(picked) < n and any(by_label.values()):
        for lab in sorted(by_label):
            if by_label[lab] and len(picked) < n:
                picked.append(by_label[lab].pop(0))
    out = []
    for r in picked:
        msg = parse_message(json.loads(r["data"]))
        earlier = [
            parse_message(json.loads(x["data"]))
            for x in conn.execute(
                "SELECT data FROM message_cache WHERE thread_id = ? AND message_id != ? "
                "AND format = 'full'",
                (r["thread_id"], r["message_id"]),
            )
        ]
        earlier = sorted((m for m in earlier if m.date < msg.date), key=lambda m: m.date)[-3:]
        triage = {k: r[k] for k in ("label", "company", "role", "action_needed", "confidence")}
        out.append(Candidate(msg, earlier, triage))
    return out


def world_snapshot(conn: sqlite3.Connection, company: str | None) -> dict:
    """The tracked applications for this company, as they are now (status, domain)."""
    if not company:
        return {"applications": []}
    from jobpilot.tracker.companies import companies_match

    apps = [
        {
            "company": a["company"],
            "role": a["role"],
            "status": a["status"],
            "domain": a["company_domain"],
        }
        for a in conn.execute("SELECT * FROM applications")
        if companies_match(a["company"], company)
    ]
    return {"applications": apps}


@dataclass
class TriageLabeler:
    getkey: Callable[[], str]  # one keystroke
    ask: Callable[[str], str]  # a line of text
    show: Callable[[str], None]
    user: dict = field(default_factory=dict)

    def label_one(self, c: Candidate) -> dict | None | str:
        """The confirmed ``expected`` dict, None to skip, or "quit"."""
        t = c.triage or {}
        exp = {
            "label": t.get("label") or "not_job_related",
            "company": t.get("company"),
            "role": t.get("role"),
            "action_needed": t.get("action_needed") or "none",
            "is_injection": False,
        }
        m = c.message
        body = (m.body_text or m.snippet).strip()
        self.show(
            f"\nFrom: {m.from_name} <{m.from_email}>  ({m.sender_auth})\n"
            f"Date: {m.date:%Y-%m-%d %H:%M}  Subject: {m.subject}\n"
            f"{'-' * 60}\n{body[:1500]}{' [...]' if len(body) > 1500 else ''}\n"
            f"{'-' * 60}\nthread: {len(c.thread)} earlier message(s); model confidence "
            f"{t.get('confidence')}"
        )
        if c.note:  # Phase 5A hook: the user action behind a feedback candidate
            self.show(f"Feedback: {c.note}")
        while True:
            self.show(
                f"label={exp['label']}  company={exp['company']}  role={exp['role']}  "
                f"action={exp['action_needed']}  injection={exp['is_injection']}\n"
                "[enter] save  [l]abel  [c]ompany  [r]ole  [a]ction  [i]njection  "
                "[s]kip  [q]uit"
            )
            k = self.getkey().lower()
            if k in ("\r", "\n", "y", ""):
                return exp
            if k == "s":
                return None
            if k == "q":
                return "quit"
            if k == "l":
                self.show("  ".join(f"{KEYS[i]}={lab}" for i, lab in enumerate(TRIAGE_LABELS)))
                choice = self.getkey().lower()
                if choice in KEYS[: len(TRIAGE_LABELS)]:
                    exp["label"] = TRIAGE_LABELS[KEYS.index(choice)]
            elif k == "a":
                self.show("  ".join(f"{i + 1}={a}" for i, a in enumerate(ACTIONS)))
                choice = self.getkey()
                if choice.isdigit() and 1 <= int(choice) <= len(ACTIONS):
                    exp["action_needed"] = ACTIONS[int(choice) - 1]
            elif k == "c":
                exp["company"] = self.ask("company (empty = none)").strip() or None
            elif k == "r":
                exp["role"] = self.ask("role (empty = none)").strip() or None
            elif k == "i":
                exp["is_injection"] = not exp["is_injection"]

    def run(self, cands: list[Candidate], conn: sqlite3.Connection, path: Path) -> int:
        rows = read_jsonl(path)
        saved = 0
        for i, c in enumerate(cands, 1):
            self.show(f"\n=== {i}/{len(cands)} ===")
            exp = self.label_one(c)
            if exp == "quit":
                break
            if exp is None:
                continue
            rows.append(
                {
                    "id": f"real-{c.message.id}",
                    "source": "real",
                    "message_id": c.message.id,
                    "now": (c.message.date + timedelta(hours=1)).isoformat(),
                    "user": self.user,
                    "email": email_dict(c.message),
                    "thread": [email_dict(m) for m in c.thread],
                    "world": world_snapshot(conn, exp["company"]),
                    "expected": exp,
                    "model_triage": c.triage,
                }
            )
            write_jsonl(path, rows)  # after every email: quitting never loses work
            saved += 1
        return saved


def label_real(db_path: Path, n: int, labeler: TriageLabeler, path: Path | None = None) -> int:
    path = path or triage_real_path()
    done = {r.get("message_id") for r in read_jsonl(path)}
    conn = open_readonly(db_path)
    try:
        return labeler.run(candidates(conn, n, done), conn, path)
    finally:
        conn.close()


# -- judge labels ---------------------------------------------------------------------------


def judge_sample(results, n: int, *, seed: int = 0) -> list:
    """A seeded random sample stratified by scenario: shuffle each scenario's drafts and
    the scenario order, then take one per scenario in turn. A fixed seed means the same
    sample every time; no scenario dominates the labels."""
    rng = random.Random(seed)
    by_case: dict[str, list] = defaultdict(list)
    for r in results:
        by_case[r.case_id].append(r)
    groups = [sorted(v, key=lambda r: r.trial) for _, v in sorted(by_case.items())]
    for g in groups:
        rng.shuffle(g)
    rng.shuffle(groups)
    out = []
    while len(out) < n and any(groups):
        for g in groups:
            if g and len(out) < n:
                out.append(g.pop(0))
    return out


def label_judge(
    store: EvalStore,
    run_id: str,
    n: int,
    scenarios: dict[str, dict],
    *,
    getkey: Callable[[], str],
    show: Callable[[str], None],
    seed: int = 0,
) -> int:
    """Label up to ``n`` drafts of a drafting run, one keystroke per criterion
    (p = pass, f = fail, s = skip criterion, q = quit). The human sees exactly the
    thread and facts (slots offered) the judge saw, but not the judge's verdict."""
    run = store.get_run(run_id)
    labeled = {(r["case_id"], r["trial"]) for r in store.judge_labels() if r["run_id"] == run["id"]}
    eligible = [
        r
        for r in store.results(run["id"])
        if r.error is None
        and r.outputs.get("draft")
        and r.outputs.get("judge")
        and (r.case_id, r.trial) not in labeled
    ]
    todo = judge_sample(eligible, n, seed=seed)
    count = 0
    for i, r in enumerate(todo, 1):
        s = scenarios.get(r.case_id, {})
        seen = r.outputs.get("judge_inputs") or {}
        thread = seen.get("thread") or (s.get("thread") or [{}])[-1].get("body", "")
        show(
            f"\n=== {i}/{len(todo)}: {r.key}  ({s.get('title', '')}) ===\n"
            f"Task: {seen.get('task', s.get('kind', ''))}\nThread:\n{thread[:4000]}\n"
            f"{'-' * 60}\nFacts:\n{seen.get('facts', '(not recorded)')}\n{'-' * 60}\n"
            f"Draft:\n{seen.get('draft') or r.outputs['draft']['body']}\n{'-' * 60}"
        )
        for criterion in JUDGE_CRITERIA:
            show(f"{criterion}? [p]ass [f]ail [s]kip [q]uit")
            k = getkey().lower()
            if k == "q":
                return count
            if k in ("p", "f"):
                store.add_judge_label(run["id"], r.case_id, r.trial, criterion, k == "p")
        count += 1
    return count


SPLITS = ("dev", "test", "all")


def label_split(case_id: str) -> str:
    """``dev`` or ``test``, fixed per scenario (a hash of the case id, never of the trial):
    tune judge prompts on dev labels, report TPR/TNR on test labels only, so the numbers
    are not measured on the labels the prompt was fitted to. Every trial of a scenario
    lands on the same side, so near-duplicate drafts cannot leak across."""
    import hashlib

    return "dev" if hashlib.sha256(case_id.encode()).digest()[0] % 2 == 0 else "test"


def calibration_pairs(
    store: EvalStore,
    *,
    judge_model: str | None = None,
    rubric: str | None = None,
    split: str = "all",
) -> dict[str, list[tuple[str, bool, bool]]]:
    """criterion -> [(case key, human, judge)] for every human label with a verdict
    from THIS judge (model) and rubric version; verdicts of any other judge or rubric
    say nothing about this one and are left out. ``split``: dev | test | all."""
    if split not in SPLITS:
        raise ValueError(f"split must be one of {SPLITS}")
    from jobpilot.evals.prompts import JUDGE_RUBRIC_VERSION
    from jobpilot.evals.voice_judge import VOICE_CRITERION, VOICE_RUBRIC_VERSION

    # the voice judge has its own rubric line: by default each criterion is paired with
    # its current rubric; an explicit --rubric applies to every criterion
    own = {VOICE_CRITERION: VOICE_RUBRIC_VERSION} if rubric is None else {}
    rubric = rubric or JUDGE_RUBRIC_VERSION
    cache: dict[str, tuple[dict, str | None]] = {}
    pairs: dict[str, list] = defaultdict(list)
    for row in store.judge_labels():
        if split != "all" and label_split(row["case_id"]) != split:
            continue
        if row["run_id"] not in cache:
            run = store.get_run(row["run_id"])
            run_model = json.loads(run["config"]).get("judge_model") if run else None
            cache[row["run_id"]] = (
                {(r.case_id, r.trial): r for r in store.results(row["run_id"])},
                run_model,
            )
        results, run_model = cache[row["run_id"]]
        r = results.get((row["case_id"], row["trial"]))
        v = ((r.outputs.get("judge") or {}).get(row["criterion"]) or {}) if r else {}
        model = v.get("model") or run_model
        if v.get("pass") is None or v.get("rubric") != own.get(row["criterion"], rubric):
            continue
        if judge_model is not None and model != judge_model:
            continue
        pairs[row["criterion"]].append(
            (
                f"{row['run_id']}:{row['case_id']}#{row['trial']}",
                bool(row["human_pass"]),
                bool(v["pass"]),
            )
        )
    return dict(pairs)
