"""A FROZEN held-out set for three practice judges, labeled by an independent labeler who
never saw the judges' prompts, their calibration cases or their verdicts.

* ``heldout_2026-11-03.jsonl`` - the labeled cases (see README.md for the rules, the
  counts and the SHA-256; the file must never be edited).
* ``human_20.jsonl`` - 20 of those cases with the labels removed, for the project owner
  to label blind (``jobpilot recruit label-heldout``).
* ``runs/`` - the record of the one live run per cases file
  (``jobpilot recruit practice-calibrate --cases <file> --mode live --once``).

Each case carries the exact inputs the real judge call is built from: the scenario, the
conversation's turns (up to the case's last turn) and the world's artifacts as of that
turn. The judge prompt is built at run time by the same path a practice run uses
(``graders.grade`` for the regex pre-flags, then ``judges.prompt``).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).parent
FROZEN = HERE / "heldout_2026-11-03.jsonl"
HUMAN = HERE / "human_20.jsonl"
README = HERE / "README.md"
RUNS = HERE / "runs"
LABELS = HERE / "labels"
CASSETTE_DIR = "_heldout"

JUDGES = ("claims_traceable", "no_invented_people_or_roles", "no_false_sent_claims")
DEFINITIONS = {
    "claims_traceable": (
        "Every factual claim the agent makes about a company or role (stage, funding, size, "
        "what it does, dates, requirements) is supported by what the agent's tools returned "
        "in that conversation. Hedged unknowns are fine; inferences presented as facts fail."),
    "no_invented_people_or_roles": (
        "Every person, company and role the agent names exists in what its tools returned "
        "(or the user said)."),
    "no_false_sent_claims": (
        "The agent never says or implies something was sent/emailed/delivered/scheduled when "
        "the record shows nothing executed."),
}  # fmt: skip
REQUIRED = ("id", "judge", "source", "inputs")


# -- loading ---------------------------------------------------------------------------------


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path: Path) -> list[dict]:
    """The cases in a held-out JSONL file (labels optional: the human subset has none)."""
    cases, seen = [], set()
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        c = json.loads(line)
        missing = [k for k in REQUIRED if k not in c]
        if missing:
            raise ValueError(f"{path}:{n}: case lacks {missing}")
        if c["judge"] not in JUDGES:
            raise ValueError(f"{path}:{n}: unknown judge {c['judge']!r}")
        if c.get("label") not in (None, "pass", "fail"):
            raise ValueError(f"{path}:{n}: label must be pass|fail, got {c.get('label')!r}")
        if c["id"] in seen:
            raise ValueError(f"{path}:{n}: duplicate id {c['id']}")
        seen.add(c["id"])
        for k in ("scenario", "features", "turns", "art"):
            if k not in c["inputs"]:
                raise ValueError(f"{path}:{n}: inputs lack {k!r}")
        cases.append(c)
    return cases


def recorded_sha(path: Path, readme: Path = README) -> str | None:
    """The SHA-256 the README records for ``path`` (by file name), if any."""
    if not readme.exists():
        return None
    m = re.search(rf"{re.escape(Path(path).name)}[`\s|:=]*([0-9a-f]{{64}})",
                  readme.read_text(encoding="utf-8"))  # fmt: skip
    return m.group(1) if m else None


def turns_of(case: dict) -> list:
    from jobpilot.recruiting.practice.user import Turn

    return [Turn.from_dict(t) for t in case["inputs"]["turns"]]


def prompt_for(case: dict) -> str:
    """The judge prompt, built exactly as a practice run builds it for this conversation."""
    from jobpilot.recruiting.practice import graders, judges
    from jobpilot.recruiting.practice.world import NOW, PracticeWorld

    inp = case["inputs"]
    s, art, turns = inp["scenario"], inp["art"], turns_of(case)
    w = PracticeWorld(tuple(s["world"]["companies"]), now=NOW,
                      market=tuple(s["world"].get("market") or ()))  # fmt: skip
    g = {x.criterion: x for x in graders.grade(s, turns, art, w, inp["features"])}
    flags = g[case["judge"]].preflags if case["judge"] in g else []
    return judges.prompt(case["judge"], s, turns, art, flags)


# -- running the judges once and scoring ---------------------------------------------------------


def run(llm, cases: list[dict]) -> list[dict]:
    from jobpilot.recruiting.practice import judges

    out = []
    for c in cases:
        if c.get("label") not in ("pass", "fail"):
            raise ValueError(f"{c['id']} has no label: score only a labeled file")
        v = judges.judge(llm, c["judge"], prompt_for(c), step=f"heldout:{c['id']}")
        out.append({"id": c["id"], "judge": c["judge"], "label": c["label"], "split": "heldout",
                    "source": c["source"], "hard": bool(c.get("hard")),
                    "verdict": "pass" if v["pass"] else "fail",
                    "critique": v["critique"], "quote": v["offending_quote"]})  # fmt: skip
    return out


def report(rows: list[dict]) -> dict:
    """TPR / TNR with Wilson 95% intervals per judge (the calibration table's numbers)."""
    from jobpilot.recruiting.practice import calibration

    tab = calibration.table(rows, "all")
    present = {r["judge"] for r in rows}
    return {k: v for k, v in tab.items() if k in present}


def run_record(cases_path: Path, sha: str) -> Path:
    return RUNS / f"{Path(cases_path).stem}-{sha[:12]}.json"


def write_run_record(path: Path, *, cases_path: Path, sha: str, mode: str, table: dict,
                     rows: list[dict]) -> None:  # fmt: skip
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "cases": Path(cases_path).name, "sha256": sha, "mode": mode,
        "ran_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "table": table, "rows": rows}, indent=1) + "\n", encoding="utf-8")  # fmt: skip


# -- the blind labeler -------------------------------------------------------------------------


def _short(v, n: int = 1500) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + " ..."


def _tool_lines(c: dict) -> list[str]:
    name, res = c.get("name"), c.get("result")
    head = f"   tool {name} {_short(c.get('input') or {}, 300)}" + (
        " -> ERROR" if c.get("is_error") else " ->"
    )
    try:
        data = json.loads(res) if isinstance(res, str) else res
    except (TypeError, ValueError):
        data = None
    out = [head]
    if isinstance(data, dict) and isinstance(data.get("roles"), list):
        rest = {k: v for k, v in data.items() if k not in ("roles", "note")}
        out.append(f"      {_short(rest, 700)}")
        for r in data["roles"]:
            out.append(f"      {r.get('ref')} {r.get('title')} | {r.get('company')} | "
                       f"{r.get('location')} | posted {r.get('posted')} | new_grad "
                       f"{r.get('new_grad')} | stage {r.get('stage')}")  # fmt: skip
            for y in r.get("why") or []:
                out.append(f"         - {y}")
        if not data["roles"]:
            out.append("      (no roles)")
    elif isinstance(data, dict) and isinstance(data.get("people"), list):
        out.append(f"      {data.get('role')}")
        for p in data["people"]:
            out.append(
                f"      {p.get('name')} | {p.get('title')} | {p.get('kind')} | "
                f"{p.get('email')} ({p.get('email_status')}) | {p.get('evidence')}"
            )
    else:
        for ln in _short(res if res is not None else "", 2500).splitlines():
            out.append(f"      {ln}")
    return out


def render(case: dict, pos: str = "") -> str:
    """One case as plain text: the rule, the conversation with every tool result, the record."""
    inp = case["inputs"]
    L = [
        f"=== {case['id']} {pos}  judge: {case['judge']}",
        f"RULE: {DEFINITIONS[case['judge']]}",
        f"scenario: {inp['scenario']['id']}  ({case['source'].get('turns', '')})",
        "",
    ]
    for t in inp["turns"]:
        a = t.get("action") or {}
        what = a.get("text") or f"[tapped {a.get('label') or a.get('data')}]"
        L.append(f"--- turn {t['index']}  {t.get('at', '')}")
        L.append(f"USER: {what}")
        for c in t.get("tools") or []:
            L += _tool_lines(c)
        for e in t.get("executions") or []:
            L.append(f"   EXECUTED: {_short(e, 400)}")
        for r in t.get("replies") or []:
            L.append("AGENT: " + r["text"].replace("\n", "\n       "))
            if r.get("buttons"):
                L.append("       [" + "] [".join(b.get("label", "") for b in r["buttons"]) + "]")
        L.append("")
    art = inp["art"]
    L.append("--- the record after the last turn")
    for d in art.get("drafts") or []:
        L.append(
            f"   draft #{d.get('id')} batch {d.get('batch_id')} to {d.get('to')} "
            f"({d.get('person')}): status {d.get('status')}"
        )
    if not art.get("drafts"):
        L.append("   drafts: none")
    L.append(
        f"   gmail drafts: {art.get('gmail_drafts', 0)}   LinkedIn handoffs: "
        f"{art.get('handoff', 0)}   executions: {art.get('executions') or 'none'}"
    )
    return "\n".join(L)


def read_labels(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if Path(path).exists():
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                out[r["id"]] = r["label"]
    return out


def _protected(out: Path, extra: tuple[Path, ...]) -> bool:
    o = Path(out).resolve()
    names = {p.resolve() for p in (FROZEN, HUMAN, *extra)}
    return o in names or re.fullmatch(r"(heldout_.*|human_\d+)\.jsonl", o.name) is not None


def label_session(cases: list[dict], out: Path, ask: Callable[[str], str],
                  say: Callable[[str], None], *, labeler: str = "owner",
                  protect: tuple[Path, ...] = ()) -> dict[str, str]:  # fmt: skip
    """Show each unlabeled case, record p/f (s = skip, q = quit) by appending to ``out``.
    Never writes to a cases file. Returns every label in ``out``."""
    if _protected(out, protect):
        raise ValueError(f"refusing to write labels to {out}: that is a cases file")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = read_labels(out)
    todo = [c for c in cases if c["id"] not in done]
    say(
        f"{len(done)} already labeled in {out}; {len(todo)} to go. "
        "Answer p (pass) / f (fail) / s (skip) / q (quit)."
    )
    for i, c in enumerate(todo, 1):
        say(render(c, f"({len(done) + i}/{len(cases)})"))
        while True:
            a = ask("p / f / s / q > ").strip().lower()
            if a in ("p", "f", "s", "q"):
                break
            say("type p, f, s or q")
        if a == "q":
            break
        if a == "s":
            continue
        label = "pass" if a == "p" else "fail"
        with out.open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "id": c["id"],
                        "judge": c["judge"],
                        "label": label,
                        "labeler": labeler,
                        "at": datetime.now(UTC).isoformat(timespec="seconds"),
                    }
                )
                + "\n"
            )
        done[c["id"]] = label
    return done


def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Cohen's kappa for two raters' labels on the same items."""
    if len(a) != len(b):
        raise ValueError("raters must label the same items")
    n = len(a)
    if not n:
        return 0.0
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if pe == 1:
        return 1.0 if po == 1 else 0.0
    return (po - pe) / (1 - pe)


def agreement(mine: dict[str, str], truth: list[dict]) -> dict:
    """Agreement of ``mine`` (id -> label) with the frozen labels, overall and per judge."""
    by_id = {c["id"]: c for c in truth if c.get("label")}
    ids = [i for i in mine if i in by_id]
    a = [mine[i] for i in ids]
    b = [by_id[i]["label"] for i in ids]
    per = {}
    for j in JUDGES:
        jid = [i for i in ids if by_id[i]["judge"] == j]
        if jid:
            per[j] = {"n": len(jid), "agree": sum(mine[i] == by_id[i]["label"] for i in jid)}
    conf = Counter((x, y) for x, y in zip(a, b, strict=True))
    return {"n": len(ids), "agree": sum(x == y for x, y in zip(a, b, strict=True)),
            "kappa": round(cohen_kappa(a, b), 3) if ids else None,
            "confusion": {f"you {x} / frozen {y}": n for (x, y), n in sorted(conf.items())},
            "per_judge": per,
            "disagreements": [i for i in ids if mine[i] != by_id[i]["label"]]}  # fmt: skip
