"""The blind A/B: the owner is the judge (``jobpilot eval voice-ab``).

Each trial is one held-out item and two emails written for it by two different
sources, shown as A and B in a random order; the sources are never shown. The owner
answers "which sounds more like you?" (A, B, tie, skip). Answers are appended to
``ab/judgments.jsonl`` as they are given, so a session can stop and resume.

Pairings (when the drafts exist):

* ``student`` vs ``claude-voiceprompt``: the main question (does the fine-tune beat
  Claude prompted with the owner's examples?);
* ``owner`` vs each system: calibration. The share of trials where the system is picked
  over the owner's own email is the "passes as me" rate (50% = indistinguishable);
* ``student`` vs ``base-voiceprompt``: the adapter vs prompting at equal model size.

The report gives, per pairing, the first source's win rate over decided trials (ties
excluded and counted), a Wilson 95% CI and an exact two-sided binomial p against 50%.
"""

from __future__ import annotations

import json
import math
import random
from datetime import UTC, datetime
from pathlib import Path

from jobpilot.evals.finetune.data import append_private
from jobpilot.evals.owner_voice.dataset import read_jsonl
from jobpilot.evals.trust import wilson

# The short session: these six pairings, round-robin, so any prefix is balanced across the
# fine-tuned SFT model, ORPO, Claude and the owner's real email.
CORE = (("student", "claude-voiceprompt"), ("student-orpo", "claude-voiceprompt"),
        ("owner", "student"), ("owner", "student-orpo"), ("owner", "claude-voiceprompt"),
        ("student", "student-orpo"))  # fmt: skip
EXTRA = (("student", "base-voiceprompt"), ("owner", "base-voiceprompt"))
PAIRINGS = CORE + EXTRA
SESSION = 24  # ~5-8 minutes at 15-20 s a pair
COVERAGE = 0.9  # every system with drafts must cover this share of the items
CHOICES = {"a": "A", "b": "B", "t": "tie", "s": "skip"}


def binom_two_sided(k: int, n: int) -> float:
    """Exact two-sided binomial test p-value against p = 0.5."""
    if n == 0:
        return 1.0
    pk = math.comb(n, k)
    return min(1.0, sum(math.comb(n, i) for i in range(n + 1) if math.comb(n, i) <= pk) / 2**n)


def make_trials(home: Path, items: list[dict], drafts: dict[str, dict[str, str]],
                *, seed: int = 0, pairings=PAIRINGS) -> list[dict]:  # fmt: skip
    """Every (item, pairing) where both sources have a non-empty email, each with a random
    A/B side, in a seeded order built for short sessions: round-robin over the pairings
    (core ones first), each round on items not used yet in it, so the first ``SESSION``
    trials are balanced and later sessions just continue the queue.

    Written to ``ab/trials.jsonl`` and kept, except that it is rebuilt while no answer has
    been recorded and the set of systems with drafts changed (e.g. ORPO drafts arrived)."""
    path, meta = home / "ab" / "trials.jsonl", home / "ab" / "meta.json"
    present = sorted({x for pr in pairings for x in pr if drafts.get(x)})
    if path.exists():
        old = json.loads(meta.read_text()).get("systems") if meta.exists() else None
        if old == present or read_jsonl(home / "ab" / "judgments.jsonl"):
            return read_jsonl(path)
        path.unlink()
    ids = [it["id"] for it in items]
    cover = {x: sum(bool(drafts[x].get(i)) for i in ids) for x in present}
    thin = {x: k for x, k in cover.items() if ids and k < COVERAGE * len(ids)}
    if thin:  # a half-generated system would be frozen into the queue
        raise ValueError("drafts incomplete, finish generating first: " + ", ".join(
            f"{x} {k}/{len(ids)}" for x, k in sorted(thin.items())))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    rng = random.Random(seed)
    queues: dict[str, list[dict]] = {}
    for x, y in pairings:
        q = []
        for it in items:
            tx, ty = drafts.get(x, {}).get(it["id"]), drafts.get(y, {}).get(it["id"])
            if not tx or not ty or tx.strip() == ty.strip():
                continue
            a, b = (x, y) if rng.random() < 0.5 else (y, x)
            q.append({"item": it["id"], "pairing": f"{x}|{y}", "a": a, "b": b})
        rng.shuffle(q)
        if q:
            queues[f"{x}|{y}"] = q
    trials: list[dict] = []
    core = {f"{x}|{y}" for x, y in CORE}
    for tier in ([n for n in queues if n in core], [n for n in queues if n not in core]):
        while any(queues[n] for n in tier):  # core pairings first, extras after them all
            used: set[str] = set()  # one round: each pairing once, on distinct items
            for name in tier:
                q = queues[name]
                if not q:
                    continue
                k = next((i for i, t in enumerate(q) if t["item"] not in used), 0)
                t = q.pop(k)
                used.add(t["item"])
                trials.append(t)
    for i, t in enumerate(trials):
        t["trial"] = i
        append_private(path, json.dumps(t) + "\n")
    from jobpilot.evals.owner_voice import write_private

    write_private(meta, json.dumps({"systems": present, "seed": seed}))
    return trials


def _render(item: dict, ta: str, tb: str) -> str:
    what = {"cold_outreach": "a cold email", "follow_up": "a follow-up (no reply yet)",
            "reply": "a reply"}.get(item["intent"], item["intent"])  # fmt: skip
    lines = [f"Situation: {what} to {item.get('to_name') or 'them'} - subject: {item['subject']}"]
    if item.get("context"):
        lines.append("Their message:\n  " + item["context"][:600].replace("\n", "\n  "))
    lines += ["", "---- A ----", ta, "", "---- B ----", tb, ""]
    return "\n".join(lines)


def run_session(home: Path, items: dict[str, dict], drafts: dict[str, dict[str, str]], *,
                ask=input, show=print, limit: int | None = None,
                only: str | None = None) -> int:  # fmt: skip
    """Ask about every unjudged trial (``only``: one pairing); returns how many answers
    were recorded. ``q`` stops."""
    trials = read_jsonl(home / "ab" / "trials.jsonl")
    done = {j["trial"] for j in read_jsonl(home / "ab" / "judgments.jsonl")}
    todo = [t for t in trials if t["trial"] not in done and (not only or t["pairing"] == only)]
    n = 0
    for t in todo[: limit or len(todo)]:
        item = items[t["item"]]
        show(f"\n=== {len(done) + n + 1}/{len(trials)} ===")
        show(_render(item, drafts[t["a"]][t["item"]], drafts[t["b"]][t["item"]]))
        while True:
            ans = (ask("Which sounds more like you? [a/b/t=tie/s=skip/q=quit] ") or "").strip().lower()
            if ans in CHOICES or ans == "q":
                break
        if ans == "q":
            break
        choice = CHOICES[ans]
        winner = t["a"] if choice == "A" else t["b"] if choice == "B" else None
        append_private(home / "ab" / "judgments.jsonl", json.dumps({
            "trial": t["trial"], "item": t["item"], "pairing": t["pairing"], "choice": choice,
            "winner": winner, "at": datetime.now(UTC).isoformat(timespec="seconds")}) + "\n")
        n += 1
    return n


def report(home: Path) -> dict:
    """Per pairing ``x|y``: x's wins over decided trials, Wilson CI, exact binomial p."""
    js = read_jsonl(home / "ab" / "judgments.jsonl")
    trials = read_jsonl(home / "ab" / "trials.jsonl")
    out = {}
    for pairing in dict.fromkeys(t["pairing"] for t in trials):
        x, _ = pairing.split("|")
        mine = [j for j in js if j["pairing"] == pairing]
        decided = [j for j in mine if j["winner"]]
        k = sum(j["winner"] == x for j in decided)
        n = len(decided)
        lo, hi = wilson(k, n)
        out[pairing] = {"first": x, "wins": k, "decided": n,
                        "ties": sum(j["choice"] == "tie" for j in mine),
                        "skips": sum(j["choice"] == "skip" for j in mine),
                        "trials": sum(t["pairing"] == pairing for t in trials),
                        "win_rate": round(k / n, 3) if n else None,
                        "ci95": [round(lo, 3), round(hi, 3)],
                        "p_two_sided": round(binom_two_sided(k, n), 4)}  # fmt: skip
    return out


NAMES = {"student": "the fine-tuned model (SFT)", "student-orpo": "the fine-tuned model (ORPO)",
         "claude-voiceprompt": "Claude with your examples", "owner": "your real email",
         "base-voiceprompt": "the untuned small model"}  # fmt: skip
MIN_DECIDED = 8


def pooled(rep: dict, firsts: tuple[str, ...], second: str) -> dict | None:
    """Wins of any of ``firsts`` against ``second``, pooled (e.g. SFT and ORPO vs Claude)."""
    rs = [rep[f"{x}|{second}"] for x in firsts if f"{x}|{second}" in rep]
    if not rs:
        return None
    k, n = sum(r["wins"] for r in rs), sum(r["decided"] for r in rs)
    lo, hi = wilson(k, n)
    return {"wins": k, "decided": n, "win_rate": round(k / n, 3) if n else None,
            "ci95": [round(lo, 3), round(hi, 3)], "p_two_sided": round(binom_two_sided(k, n), 4)}


FOOLED_MIN = 8


def verdict(rep: dict) -> str:
    """One plain-English line: a fine-tuned model (SFT and ORPO pooled) against Claude, and
    how often a system was picked over the owner's own email (only once n is sensible)."""
    r = pooled(rep, ("student", "student-orpo"), "claude-voiceprompt")
    if not r or r["decided"] < MIN_DECIDED:
        n = r["decided"] if r else 0
        return (f"Too few answers to call it yet ({n} decided fine-tuned-vs-Claude pairs; need "
                f"{MIN_DECIDED}). Run voice-ab again for another short session.")
    lo, hi = r["ci95"]
    pct = f"{r['wins']}/{r['decided']}, 95% CI {lo:.0%}-{hi:.0%}"
    if lo > 0.5:
        head = f"a fine-tuned model sounds more like you than Claude ({pct})"
    elif hi < 0.5:
        head = f"Claude sounds more like you than a fine-tuned model (fine-tuned won {pct})"
    else:
        head = (f"no clear winner yet between a fine-tuned model and Claude (fine-tuned won "
                f"{pct}; more sessions narrow it)")
    parts = [head + " [SFT and ORPO pooled: same judge, similar models, so the trials are not "
             "independent and the CI is optimistic]"]
    for x in ("student", "student-orpo", "claude-voiceprompt"):
        f = rep.get(f"owner|{x}")
        if f and f["decided"] >= FOOLED_MIN:
            k = f["decided"] - f["wins"]
            flo, fhi = wilson(k, f["decided"])
            parts.append(f"{NAMES[x]} was picked over your real email {k}/{f['decided']} times "
                         f"(95% CI {flo:.0%}-{fhi:.0%})")
    return "Verdict: " + "; ".join(parts) + "."
