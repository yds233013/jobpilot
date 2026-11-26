"""``jobpilot eval errors``: error analysis as one workflow (Hamel Husain's method).

1. **Sample** traces: from eval runs (passes AND failures: a passing grader hides
   failures nobody wrote a grader for) and, optionally, the product's own traces
   (triage results and agent tasks in the local DB, opened read-only).
2. **Open coding**: the human reads each trace and writes one free-text note about the
   first thing that went wrong, or presses Enter for "looks fine". Every reviewed item
   is stored (``error_reviews``), so percentages are "of what was reviewed".
3. **Axial coding**: failure notes that have no mode yet are grouped. Offline TF-IDF
   clustering (default) or an LLM (``--propose llm``) only PROPOSES groups; the human
   accepts, renames, merges into a known mode, or rejects and codes notes one by one.
   Modes live in ``failure_modes`` and are shared across runs, so the taxonomy grows.
4. **Table**: mode, count, % of reviewed, % of failures, example ids, plus a saturation
   line (how many reviews since a new mode last appeared).

The confirmed modes are also written to ``eval_taxonomy`` per source, so the production
monitor's unknown-unknowns pass (``jobpilot monitor discover``) counts them as known.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from jobpilot.evals.store import EvalStore, Result

APP = "app"  # the source name of the product's own traces
SATURATION_WINDOW = 20  # reviews with no new mode before we call the taxonomy saturated
MERGE_SIMILARITY = 0.3  # a proposed group this close to a known mode is offered as a merge
TFIDF_DISTANCE = 0.85  # notes are short: a looser threshold than the monitor's 0.8


@dataclass(frozen=True)
class Item:
    source: str  # eval run id | "app"
    item: str  # "case_id#trial" | "triage:<id>" | "task:<key>"
    text: str  # what the human reads
    graders_failed: bool | None = None  # None: no graders (production traces)
    content: str = ""  # what the system saw and produced, without labels (for clustering)

    @property
    def ref(self) -> str:
        return f"{self.source}:{self.item}"

    @property
    def case_id(self) -> str | None:
        """The eval case behind the item (None for production and file traces)."""
        if self.source == APP or self.source.startswith("trace:") or "#" not in self.item:
            return None
        return self.item.rpartition("#")[0]

    @property
    def body(self) -> str:
        return self.content or self.text


# -- 1. sampling ----------------------------------------------------------------------------


def result_text(r: Result) -> str:
    from jobpilot.evals.analysis import case_summary

    inp, exp, act = case_summary(r)
    verdict = "ERROR" if r.error else ("FAIL" if not r.outcome else "pass")
    return (
        f"input:    {inp}\nexpected: {exp}\ngraders:  {verdict}\nactual:\n{act.strip()[:2500]}\n"
        f"trace:    jobpilot eval trace {r.run_id} {r.case_id} --trial {r.trial}"
    )


def result_content(r: Result) -> str:
    """Input and output only: no grader verdicts, ids or command lines, which would make
    every trace of a run look alike to TF-IDF."""
    from jobpilot.evals.analysis import case_summary

    inp, _, act = case_summary(r)
    thread = (r.outputs.get("judge_inputs") or {}).get("thread", "")
    return f"{inp}\n{thread[-1500:]}\n{act}"


def run_items(store: EvalStore, run_id: str) -> list[Item]:
    return [
        Item(run_id, r.key, result_text(r), not r.outcome, result_content(r))
        for r in store.results(run_id)
        if r.is_case
    ]


def app_items(db_path: Path, tz, *, since_days: int = 14) -> list[Item]:
    """Triage results that called the LLM and finished agent tasks from the product DB,
    opened read-only (nothing is created or written there)."""
    from datetime import UTC, datetime, timedelta

    from jobpilot.evals.labeling import open_readonly
    from jobpilot.monitor.discover import Unit, render_unit
    from jobpilot.monitor.store import now_s

    since = now_s(datetime.now(UTC) - timedelta(days=since_days))
    conn = open_readonly(db_path)
    try:
        units = [
            Unit(f"triage:{r['id']}", r["message_id"], None)
            for r in conn.execute(
                "SELECT id, message_id FROM triage_results WHERE status != 'skipped' "
                "AND created_at >= ? ORDER BY id",
                (since,),
            )
        ] + [
            Unit(f"task:{t['task_key']}", t["message_id"], t["task_key"])
            for t in conn.execute(
                "SELECT task_key, message_id FROM agent_tasks WHERE updated_at >= ? "
                "AND state NOT IN ('pending', 'running') ORDER BY id",
                (since,),
            )
        ]
        return [Item(APP, u.unit, render_unit(conn, u, tz)) for u in units]
    except sqlite3.OperationalError:  # an old or empty DB without these tables
        return []
    finally:
        conn.close()


def file_items(path: Path) -> list[Item]:
    """A generic trace source: JSONL, one trace per line, written by any job or branch
    (recruiting, relationships, apply, ...)::

        {"id": "<unique within the source>", "text": "<what a human should read>",
         "failed": true|false|null, "source": "<optional; default trace:<file stem>>",
         "content": "<optional: input + output only, for clustering>"}

    Read only; the reviews are stored under ``source`` like any other trace."""
    from jobpilot.errors import JobPilotError
    from jobpilot.evals.datasets import read_jsonl

    out = []
    for n, row in enumerate(read_jsonl(Path(path)), 1):
        if not isinstance(row, dict) or not row.get("id") or not row.get("text"):
            raise JobPilotError(f"{path}:{n}: a trace needs an id and a text")
        failed = row.get("failed")
        out.append(
            Item(
                str(row.get("source") or f"trace:{Path(path).stem}"),
                str(row["id"]),
                str(row["text"]),
                None if failed is None else bool(failed),
                str(row.get("content") or ""),
            )
        )
    return out


def _h(seed: int, it: Item) -> str:
    return hashlib.sha256(f"{seed}:{it.ref}".encode()).hexdigest()


def sample_items(
    items: list[Item],
    n: int,
    *,
    seed: int = 0,
    skip: set[str] = frozenset(),
    failures_only: bool = False,
    failure_share: float = 0.5,
) -> list[Item]:
    """Deterministic sample of ``n`` items not reviewed yet (``skip`` = refs). Eval items
    are mixed: up to ``failure_share`` grader failures, the rest passes (and whatever is
    left fills the gap); production items have no grader verdict and are just hashed."""
    todo = sorted((i for i in items if i.ref not in skip), key=lambda i: _h(seed, i))
    if failures_only:
        return [i for i in todo if i.graders_failed is not False][:n]
    fails = [i for i in todo if i.graders_failed]
    rest = [i for i in todo if not i.graders_failed]
    k = min(len(fails), round(n * failure_share))
    picked = fails[:k] + rest[: n - k]
    picked += [i for i in fails[k:]][: n - len(picked)]
    return sorted(picked, key=lambda i: _h(seed, i))


# -- 2. open coding -------------------------------------------------------------------------


def open_code(
    store: EvalStore,
    items: list[Item],
    *,
    show: Callable[[str], None],
    ask: Callable[[str], str],
) -> tuple[int, int]:
    """One note per item: Enter = looks fine, ``s`` = skip, ``q`` = stop. Each answer is
    saved at once (quitting never loses work). Returns (reviewed, failures noted)."""
    reviewed = failed = 0
    for i, it in enumerate(items, 1):
        show(f"\n=== {i}/{len(items)}  {it.ref} ===\n{it.text}\n{'-' * 60}")
        note = ask("what went wrong first? (enter = looks fine, s = skip, q = quit)").strip()
        if note.lower() == "q":
            break
        if note.lower() == "s":
            continue
        store.add_review(it.source, it.item, note)
        if note and it.case_id is not None and it.item.rpartition("#")[2].isdigit():
            # an eval-run trace: the older failures/annotate/taxonomy commands see it too
            store.annotate(it.source, it.case_id, int(it.item.rpartition("#")[2]), note)
        reviewed += 1
        failed += bool(note)
    return reviewed, failed


# -- 3. axial coding ------------------------------------------------------------------------


@dataclass
class Proposal:
    name: str
    description: str
    review_ids: list[int]
    proposed_by: str
    merge_into: str | None = None  # a known mode this group looks like


def uncoded_failures(store: EvalStore, sources: list[str] | None = None) -> dict[int, str]:
    """review id -> note, for failures with no mode yet."""
    rows = store.reviews() if not sources else [r for s in sources for r in store.reviews(s)]
    return {r["id"]: r["note"] for r in rows if r["failed"] and not r["mode"]}


def _mode_docs(store: EvalStore) -> dict[str, str]:
    """Each known mode as one text: its name, description and member notes."""
    docs = {
        name: f"{name.replace('_', ' ')} {m['description']}"
        for name, m in store.failure_modes().items()
    }
    for r in store.reviews():
        if r["mode"] in docs:
            docs[r["mode"]] += f"\n{r['note']}"
    return docs


def _suggest_merges(store: EvalStore, props: list[Proposal], notes: dict[int, str]) -> None:
    from jobpilot.evals.textsim import cosine, tfidf

    docs = _mode_docs(store)
    if not docs or not props:
        return
    names = list(docs)
    groups = ["\n".join(notes[i] for i in p.review_ids) for p in props]
    x, _ = tfidf([docs[n] for n in names] + groups)
    sims = cosine(x[len(names) :], x[: len(names)])
    for p, row in zip(props, sims, strict=True):
        best = int(row.argmax())
        if row[best] >= MERGE_SIMILARITY:
            p.merge_into = names[best]


def propose_tfidf(store: EvalStore, notes: dict[int, str]) -> list[Proposal]:
    """Offline grouping: TF-IDF + agglomerative clustering of the notes; each group is
    named after its top terms. Free and deterministic; names are rough on purpose."""
    from jobpilot.evals.textsim import cluster_sentences, snake, tfidf, top_terms

    ids = sorted(notes)
    texts = [notes[i] for i in ids]
    x, vocab = tfidf(texts)
    props = []
    for g in cluster_sentences(texts, TFIDF_DISTANCE):
        terms = top_terms(x, vocab, g) if len(vocab) else []
        name = snake("_".join(terms) or texts[g[0]][:30])
        props.append(
            Proposal(
                name=name,
                description=f"Notes mentioning {', '.join(terms) or 'this'} "
                f'(e.g. "{texts[g[0]][:80]}")',
                review_ids=[ids[j] for j in g],
                proposed_by="tfidf",
            )
        )
    _suggest_merges(store, props, notes)
    return props


def propose_llm(store: EvalStore, llm, notes: dict[int, str]) -> list[Proposal]:
    """An LLM proposes groups (the existing taxonomy prompt); ids it drops or invents are
    corrected in code by :func:`jobpilot.evals.analysis.build_taxonomy`."""
    from jobpilot.evals.analysis import build_taxonomy
    from jobpilot.evals.textsim import snake

    cats = build_taxonomy(llm, {str(k): v for k, v in notes.items()})
    model = llm.roles["analyst"].model
    props = [
        Proposal(snake(c["name"]), c["description"], [int(i) for i in c["case_ids"]], model)
        for c in cats
    ]
    _suggest_merges(store, props, notes)
    return props


def _pick_mode(store: EvalStore, getkey, ask, show) -> str | None:
    modes = list(store.failure_modes())
    if not modes:
        show("no known modes yet")
        return None
    show("  ".join(f"{i + 1}={m}" for i, m in enumerate(modes)))
    if len(modes) <= 9:
        k = getkey()
        return modes[int(k) - 1] if k.isdigit() and 1 <= int(k) <= len(modes) else None
    ans = ask("mode number or name").strip()
    if ans.isdigit() and 1 <= int(ans) <= len(modes):
        return modes[int(ans) - 1]
    return ans if ans in modes else None


def _new_mode(store: EvalStore, ask, proposed_by: str, default: str = "") -> str | None:
    from jobpilot.evals.textsim import snake

    name = ask(f"new mode name{f' [{default}]' if default else ''}").strip() or default
    if not name:
        return None
    name = snake(name)
    if name not in store.failure_modes():
        desc = ask("one-sentence description").strip() or name.replace("_", " ")
        store.add_failure_mode(name, desc, proposed_by)
    return name


def axial_code(
    store: EvalStore,
    proposals: list[Proposal],
    notes: dict[int, str],
    *,
    getkey: Callable[[], str],
    ask: Callable[[str], str],
    show: Callable[[str], None],
) -> int:
    """The human confirms each proposed group. Returns the number of notes coded."""
    coded = 0
    for n, p in enumerate(proposals, 1):
        lines = "\n".join(f"  - {notes[i]}" for i in p.review_ids)
        hint = f"\n  looks like known mode: {p.merge_into}" if p.merge_into else ""
        show(
            f"\n--- proposed group {n}/{len(proposals)} ({p.proposed_by}): {p.name} "
            f"({len(p.review_ids)} note(s)) ---\n  {p.description}\n{lines}{hint}"
        )
        show(
            f"[y] accept{' (merge into ' + p.merge_into + ')' if p.merge_into else ''}  "
            "[r]ename  [m]erge into a known mode  [x] reject: code one by one  [s]kip  [q]uit"
        )
        k = getkey().lower()
        if k == "q":
            break
        mode = None
        if k in ("y", "\r", "\n"):
            mode = p.merge_into or p.name
            if mode not in store.failure_modes():
                store.add_failure_mode(mode, p.description, p.proposed_by)
        elif k == "r":
            mode = _new_mode(store, ask, f"human (from {p.proposed_by})", p.name)
        elif k == "m":
            mode = _pick_mode(store, getkey, ask, show)
        elif k == "x":
            for rid in p.review_ids:
                show(f"note: {notes[rid]}\n[m] known mode  [n]ew mode  [s] leave uncoded")
                kk = getkey().lower()
                one = (
                    _pick_mode(store, getkey, ask, show)
                    if kk == "m"
                    else _new_mode(store, ask, "human")
                    if kk == "n"
                    else None
                )
                if one:
                    store.code_review(rid, one)
                    coded += 1
            continue
        if mode:
            for rid in p.review_ids:
                store.code_review(rid, mode)
            coded += len(p.review_ids)
    return coded


def sync_taxonomy(store: EvalStore) -> None:
    """Mirror the coded modes into ``eval_taxonomy`` per source (what older reports and
    the production monitor read as "known failure categories")."""
    modes = store.failure_modes()
    by_source: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for r in store.reviews():
        if r["mode"]:
            by_source[r["source"]][r["mode"]].append(r["item"])
    for source, groups in by_source.items():
        cats = [
            {"name": m, "description": modes[m]["description"], "case_ids": ids}
            for m, ids in groups.items()
        ]
        store.save_taxonomy(source, cats, "human-confirmed")


# -- 4. the failure-mode table --------------------------------------------------------------


@dataclass
class ModeRow:
    mode: str
    description: str
    count: int
    pct_reviewed: float
    pct_failures: float
    examples: list[str]


@dataclass
class FailureTable:
    reviewed: int
    failed: int
    uncoded: int
    rows: list[ModeRow] = field(default_factory=list)
    # reviews since the last one that brought a new mode OR is still an uncoded failure
    # (an uncoded note may be a new mode: it cannot count towards saturation)
    since_new_mode: int = 0

    @property
    def saturated(self) -> bool:
        return bool(self.rows) and self.uncoded == 0 and self.since_new_mode >= SATURATION_WINDOW

    def saturation_line(self) -> str:
        if not self.rows:
            return "no failure modes coded yet"
        if self.uncoded:
            return (
                f"not saturated: {self.uncoded} failure note(s) are not coded yet (each may be "
                "a new mode); code them first"
            )
        verdict = (
            "looks saturated: keep fixing, not reviewing"
            if self.saturated
            else f"not saturated yet: review until {SATURATION_WINDOW} in a row bring no new mode"
        )
        return (
            f"{self.since_new_mode} review(s) since one brought a new failure mode (or an "
            f"uncoded failure); {verdict}"
        )


def failure_table(store: EvalStore, sources: list[str] | None = None) -> FailureTable:
    rows = store.reviews() if not sources else [r for s in sources for r in store.reviews(s)]
    rows = sorted(rows, key=lambda r: (r["created_at"], r["id"]))
    modes = store.failure_modes()
    members: dict[str, list] = defaultdict(list)
    first_seen: dict[str, int] = {}
    last_open = -1  # the newest uncoded failure
    for idx, r in enumerate(rows):
        if r["mode"]:
            members[r["mode"]].append(r)
            first_seen.setdefault(r["mode"], idx)
        elif r["failed"]:
            last_open = idx
    last_new = max([*first_seen.values(), last_open]) if first_seen else -1
    failed = sum(1 for r in rows if r["failed"])
    table = FailureTable(
        reviewed=len(rows),
        failed=failed,
        uncoded=sum(1 for r in rows if r["failed"] and not r["mode"]),
        since_new_mode=len(rows) - 1 - last_new if first_seen else 0,
    )
    for mode, ms in sorted(members.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        table.rows.append(
            ModeRow(
                mode=mode,
                description=modes[mode]["description"] if mode in modes else "",
                count=len(ms),
                pct_reviewed=len(ms) / len(rows),
                pct_failures=len(ms) / failed if failed else 0.0,
                examples=[f"{m['source']}:{m['item']}" for m in ms[:2]],
            )
        )
    return table


def table_markdown(t: FailureTable, title: str = "Failure modes") -> str:
    out = [
        f"# {title}",
        "",
        f"Reviewed {t.reviewed} trace(s); {t.failed} with a failure note "
        f"({(t.failed / t.reviewed if t.reviewed else 0):.0%}); {t.uncoded} not coded yet.",
        f"Saturation: {t.saturation_line()}.",
        "",
        "Shares are of the REVIEWED sample (half grader failures by default), not "
        "production prevalence.",
        "",
        "| Mode | Count | share of reviewed sample | % of failures | Example | Description |",
        "|---|---:|---:|---:|---|---|",
    ]
    for r in t.rows:
        out.append(
            f"| {r.mode} | {r.count} | {r.pct_reviewed:.0%} | {r.pct_failures:.0%} | "
            f"`{r.examples[0]}` | {r.description} |"
        )
    out += [
        "",
        "Pin an example so it stays fixed: `jobpilot eval pin <example>` (then fix, then "
        "`jobpilot eval gate`).",
    ]
    return "\n".join(out) + "\n"
