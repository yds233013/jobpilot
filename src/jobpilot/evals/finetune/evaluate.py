"""The report: student vs production vs baselines, scored honestly (review changes 21, 28).

Primary metric: label agreement with the Opus annotator on the 300 held-out founder
emails (never trained on), reported as *agreement*, not accuracy: nobody human-labelled
them. Three-way agreement (student, production Sonnet, Opus) and every disagreement by
label pair. The golden set is scored in its three strata, reported separately: 7 human-
adjudicated (counts, not percentages), 25 where the Opus annotator agreed with production
and 7 auto-resolved equivalences; production's score on the last two is inflated by
construction (those labels were anchored on production's answer).

Baselines: a keyword rule set (no learning) and TF-IDF + logistic regression trained on
the same training rows as the student. Student predictions come from :func:`predict`
(MLX, on-device); without them the report says the student was not run.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path

import numpy as np

from jobpilot.evals.finetune.data import STUDENT_SYSTEM, read_rows
from jobpilot.evals.trust import wilson

KEYWORDS: tuple[tuple[str, str], ...] = (  # first match wins
    ("delivery_failure", r"delivery status notification|address not found|undeliverable|"
                         r"mailer-daemon|wasn't delivered"),
    ("job_alert", r"job alert|jobs? (?:you may|for you)|new jobs|recommended jobs|"
                  r"jobs matching"),
    ("offer", r"\boffer letter\b|pleased to offer|extend (?:you )?an offer"),
    ("rejection", r"not (?:to )?mov(?:e|ing) forward|other candidates|unfortunately|"
                  r"will not be|decided not to|regret to inform"),
    ("assessment", r"assessment|coding challenge|take-home|hackerrank|codesignal"),
    ("interview_rescheduled", r"reschedul|moved (?:your|the) interview|new time"),
    ("interview_scheduled", r"^invitation:|interview (?:is )?(?:confirmed|scheduled)|"
                            r"calendar invite"),
    ("interview_invite", r"\binterview\b|schedule (?:a )?(?:call|chat|time)|availability"),
    ("application_received", r"application (?:was )?received|thank(?:s| you) for applying|"
                             r"received your application"),
    ("recruiter_outreach", r"came across your profile|reaching out about|opportunity at"),
    ("application_followup_from_company", r"your application|next steps|following up"),
)  # fmt: skip
KEYWORD_DEFAULT = "not_job_related"


def keyword_label(prompt: str) -> str:
    email = prompt.split("<untrusted_email>")[-1].lower()
    for label, pat in KEYWORDS:
        if re.search(pat, email, re.M):
            return label
    return KEYWORD_DEFAULT


def _train_xy(data_dir: Path) -> tuple[list[str], list[str]]:
    xs, ys = [], []
    for r in read_rows(data_dir / "train.jsonl"):
        xs.append(r["messages"][1]["content"])
        ys.append(json.loads(r["messages"][2]["content"])["label"])
    return xs, ys


def tfidf_model(data_dir: Path):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    xs, ys = _train_xy(data_dir)
    m = make_pipeline(TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True),
                      LogisticRegression(max_iter=2000, C=4.0))  # fmt: skip
    m.fit(xs, ys)
    return m


# -- the student -------------------------------------------------------------------------------


def parse_student(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        out = json.loads(m.group(0)) if m else None
    except ValueError:
        return None
    return out if isinstance(out, dict) and "label" in out else None


def predict(home: Path, rows: list[dict], *, model: str, adapter: Path, name: str) -> Path:
    """Student answers for ``rows`` into ``predictions-<name>.jsonl`` (resumable)."""
    from mlx_lm import generate, load

    out = home / f"predictions-{name}.jsonl"
    done = {r["message_id"] for r in read_rows(out)} if out.exists() else set()
    mdl, tok = load(model, adapter_path=str(adapter))
    with open(out, "a", encoding="utf-8") as f:
        for r in rows:
            if r["message_id"] in done:
                continue
            msgs = [{"role": "system", "content": STUDENT_SYSTEM},
                    {"role": "user", "content": r["prompt"]}]  # fmt: skip
            prompt = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)
            t0 = time.monotonic()
            text = generate(mdl, tok, prompt=prompt, max_tokens=256, verbose=False)
            f.write(json.dumps({"message_id": r["message_id"], "text": text,
                                "latency_ms": int((time.monotonic() - t0) * 1000)}) + "\n")  # fmt: skip
            f.flush()
    return out


# -- scoring -----------------------------------------------------------------------------------


def _rate(hits: list[bool]) -> dict:
    k, n = sum(hits), len(hits)
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "rate": k / n if n else None, "ci95": [round(lo, 3), round(hi, 3)]}


def _paired(a: list[bool], b: list[bool]) -> dict:
    """b - a with a paired bootstrap 95% CI (rows resampled jointly)."""
    from jobpilot.evals.stats import paired_bootstrap_diff

    d, lo, hi = paired_bootstrap_diff([float(x) for x in a], [float(x) for x in b])
    return {"diff": round(d, 4), "ci95": [round(lo, 4), round(hi, 4)]}


def _evidence_ok(quotes, source: str) -> bool | None:
    from jobpilot.agent.triage import normalize_text

    qs = [q for q in quotes or [] if str(q).strip()]
    if not qs:
        return None
    hay = normalize_text(source)
    return all(normalize_text(str(q)) in hay for q in qs)


def _pct(xs: list[float], q: float) -> float | None:
    return float(np.percentile(xs, q)) if xs else None


def production_cost(db_path: Path) -> dict:
    """Production triage $/email and latency, from the founder's own llm_calls (read-only)."""
    from jobpilot.evals.labeling import open_readonly

    conn = open_readonly(db_path)
    try:
        rows = conn.execute("SELECT cost_usd, latency_ms FROM llm_calls WHERE role = 'triage' "
                            "AND error IS NULL").fetchall()  # fmt: skip
    finally:
        conn.close()
    cost = [r[0] for r in rows if r[0] is not None]
    lat = [r[1] for r in rows if r[1] is not None]
    return {"n_calls": len(rows), "usd_per_1k": round(1000 * float(np.mean(cost)), 2) if cost
            else None, "p50_ms": _pct(lat, 50), "p95_ms": _pct(lat, 95)}  # fmt: skip


NI_MARGIN = -0.03  # review change 28: LB of the paired difference vs production >= -3 pts


def _majority(data_dir: Path) -> str:
    _, ys = _train_xy(data_dir)
    return Counter(ys).most_common(1)[0][0] if ys else KEYWORD_DEFAULT


def evaluate(home: Path, *, db_path: Path | None = None, student: str | None = None) -> dict:
    """Score everything that exists in ``home``; returns the report dict."""
    from jobpilot.evals.finetune.data import refuse_unsafe
    from jobpilot.evals.stats import cohen_kappa

    refuse_unsafe(inputs=[p for p in (db_path, home / "data") if p], output=home)
    data = home / "data"
    held = read_rows(data / "heldout.jsonl")
    gold = read_rows(data / "golden.jsonl")
    opus = {r["message_id"]: (r["annotation"] or {}).get("label")
            for r in read_rows(home / "annotator.jsonl")}  # fmt: skip
    tfidf = tfidf_model(data)
    majority = _majority(data)

    def preds(path):
        return {r["message_id"]: r for r in read_rows(path)} if path and path.exists() else {}

    sp = preds(home / f"predictions-{student}.jsonl" if student else None)
    gpred = preds(home / f"predictions-{student}-golden.jsonl" if student else None)

    def student_label(r, table):  # a missing or unparseable answer is an invalid answer
        p = table.get(r["message_id"])
        return ((parse_student(p.get("text", "")) or {}).get("label") if p else None)

    rows = [r for r in held if opus.get(r["message_id"])]
    systems: dict[str, list] = {
        "production_sonnet": [r["production"]["label"] for r in rows],
        "majority_class": [majority for _ in rows],
        "keyword": [keyword_label(r["prompt"]) for r in rows],
        "tfidf_logreg": list(tfidf.predict([r["prompt"] for r in rows])) if rows else [],
    }
    if sp:
        systems["student"] = [student_label(r, sp) for r in rows]
    ref = [opus[r["message_id"]] for r in rows]
    agree = {k: [a == b for a, b in zip(v, ref, strict=True)] for k, v in systems.items()}
    mix = Counter(ref)
    top2 = sum(n for _, n in mix.most_common(2))
    per_label = {lab: {k: _rate([a == lab for a, b in zip(v, ref, strict=True) if b == lab])
                       for k, v in systems.items()} for lab, _ in mix.most_common()}  # fmt: skip
    kappa = {}
    for k, v in systems.items():
        try:
            kv = float(cohen_kappa([x or "?" for x in v], ref))
            kappa[k] = None if kv != kv else round(kv, 3)  # nan: a one-label system
        except Exception:  # noqa: BLE001 - one-class systems have no kappa
            kappa[k] = None
    report: dict = {
        "heldout": {"n": len(rows), "of": len(held), "reference": "Opus annotator (not human)",
                    "label_mix_opus": dict(mix),
                    "top2_share": round(top2 / len(ref), 3) if ref else None,
                    "agreement_with_opus": {k: _rate(v) for k, v in agree.items()},
                    "cohen_kappa_vs_opus": kappa, "per_label_agreement": per_label},  # fmt: skip
    }
    vs = {}
    for k, v in agree.items():
        if k != "production_sonnet":
            d = _paired(agree["production_sonnet"], v)
            vs[k] = {**d, "ni_pass": d["ci95"][0] >= NI_MARGIN}
    report["heldout"]["vs_production"] = vs
    pairs: dict[str, Counter] = {}
    for k, v in systems.items():
        pairs[k] = Counter(f"{b} -> {a}" for a, b in zip(v, ref, strict=True) if a != b)
    report["heldout"]["disagreements_by_label_pair"] = {k: dict(c.most_common())
                                                        for k, c in pairs.items()}  # fmt: skip
    if "student" in systems:
        s_, p_ = systems["student"], systems["production_sonnet"]
        report["heldout"]["three_way_all_agree"] = _rate(
            [a == b == c for a, b, c in zip(s_, p_, ref, strict=True)])  # fmt: skip
        report["heldout"]["student_vs_production"] = _rate([a == b for a, b in zip(s_, p_, strict=True)])
        outs = [parse_student((sp.get(r["message_id"]) or {}).get("text", "")) for r in rows]
        report["student_validity"] = {
            "missing_predictions": sum(r["message_id"] not in sp for r in rows),
            "invalid_json_rate": _rate([o is None for o in outs]),
            "evidence_substring_valid": _rate([v for o, r in zip(outs, rows, strict=True)
                                               if o and (v := _evidence_ok(o.get("evidence"),
                                                         r["evidence_source"])) is not None]),
        }  # fmt: skip
        lat = [sp[r["message_id"]]["latency_ms"] for r in rows if r["message_id"] in sp]
        report["student_latency"] = {"p50_ms": _pct(lat, 50), "p95_ms": _pct(lat, 95),
                                     "usd_per_1k": 0.0, "note": "on-device, marginal cost only"}  # fmt: skip
    strata: dict = {}
    for name in ("human", "annotator_agreed", "auto_resolved"):
        g = [r for r in gold if r["stratum"] == name]
        row = {"n": len(g)}
        exp = [r["expected"]["label"] for r in g]
        cands = {"production_sonnet": [(r["production"] or {}).get("label") for r in g],
                 "majority_class": [majority for _ in g],
                 "keyword": [keyword_label(r["prompt"]) for r in g],
                 "tfidf_logreg": list(tfidf.predict([r["prompt"] for r in g])) if g else []}  # fmt: skip
        if gpred:
            cands["student"] = [student_label(r, gpred) for r in g]
        for k, v in cands.items():
            hits = sum(a == b for a, b in zip(v, exp, strict=True))
            row[k] = f"{hits}/{len(g)}" if name == "human" else _rate(
                [a == b for a, b in zip(v, exp, strict=True)])  # fmt: skip
        strata[name] = row
    report["golden_strata"] = strata
    if db_path and Path(db_path).exists():
        report["production_cost"] = production_cost(Path(db_path))
    spend = home / "spend.json"
    if spend.exists():
        led = json.loads(spend.read_text())
        caps = [c["cap_usd"] for c in led.get("cap_history", [])]
        report["experiment_spend"] = {"spent_usd": led["spent_usd"], "by_step": led["by_step"],
                                      "cap_history": caps}  # fmt: skip
    manifest = data / "manifest.json"
    if manifest.exists():
        m = json.loads(manifest.read_text())
        report["data"] = {k: m.get(k) for k in ("train", "valid", "train_sources", "heldout",
                                                "golden", "golden_strata", "overlap",
                                                "synthetic_rows_used")}  # fmt: skip
    syn = read_rows(home / "synthetic.jsonl")
    report["synthetic_generator"] = dict(Counter((r.get("case") or {}).get("generator_model")
                                                 for r in syn))  # fmt: skip
    report["majority_label"] = majority
    report["student"] = student or "not run"
    return report


def _fmt_rate(r) -> str:
    if isinstance(r, str):
        return r
    if r is None or r["rate"] is None:
        return "n/a"
    return f"{100 * r['rate']:.1f}% ({r['k']}/{r['n']}, 95% CI {100 * r['ci95'][0]:.1f}-" \
           f"{100 * r['ci95'][1]:.1f})"  # fmt: skip


def markdown(rep: dict) -> str:
    h, d = rep["heldout"], rep.get("data") or {}
    strata = d.get("golden_strata") or {k: v["n"] for k, v in rep["golden_strata"].items()}
    gens = ", ".join(f"{n} by {m}" for m, n in (rep.get("synthetic_generator") or {}).items())
    src = d.get("train_sources") or {}
    lines = ["# Triage distillation report", "",
             f"Student: **{rep['student']}**. Nothing here changes production (review change 28).", "",
             "## What is human-labelled and what is not", "",
             f"- Held-out set: {h['of']} founder emails, never trained on (by thread); "
             f"{h['n']} have an annotation. Reference = the **Opus annotator, not a human**. "
             "Numbers are *agreement with Opus*, not accuracy. The annotator ran production's "
             "own triage prompt, so its errors are correlated with production's: agreement "
             "between them overstates how often either is right.",
             f"- Golden set: {d.get('golden', sum(strata.values()))} rows; only "
             f"**{strata.get('human', 0)} are human-adjudicated**. {strata.get('annotator_agreed', 0)} "
             f"are Opus agreeing with production and {strata.get('auto_resolved', 0)} auto-resolved "
             "equivalences: on those, any system trained on production's labels (production "
             "itself, the student, TF-IDF) is inflated by construction.",
             f"- Training targets are production Sonnet's labels (distillation): "
             f"{src.get('synthetic', 0)} synthetic emails ({gens or 'none'}) from code-sampled "
             f"tuples, plus {src.get('founder', 0)} of the founder's own other emails.",
             f"- The held-out mix is lopsided: two labels are {100 * (h.get('top2_share') or 0):.0f}% "
             f"of it, so a majority-class guess ({rep.get('majority_label')}) is the floor to beat.",
             "", f"## Held-out: agreement with the Opus annotator (n = {h['n']})", "",
             "| System | Agreement | Cohen's kappa |", "|---|---|---|"]  # fmt: skip
    for k, v in h["agreement_with_opus"].items():
        kap = h.get("cohen_kappa_vs_opus", {}).get(k)
        lines.append(f"| {k} | {_fmt_rate(v)} | {'n/a' if kap is None else kap} |")
    lines += ["", f"Paired difference vs production (bootstrap 95% CI); non-inferiority needs the "
              f"lower bound >= {100 * NI_MARGIN:.0f} pts:", ""]
    for k, v in h["vs_production"].items():
        verdict = "passes" if v["ni_pass"] else "**fails**"
        lines.append(f"- {k}: {100 * v['diff']:+.1f} pts ({100 * v['ci95'][0]:+.1f} to "
                     f"{100 * v['ci95'][1]:+.1f}): {verdict} the non-inferiority bar")  # fmt: skip
    if "three_way_all_agree" in h:
        lines.append(f"- three-way agreement (student = production = Opus): "
                     f"{_fmt_rate(h['three_way_all_agree'])}")  # fmt: skip
    lines += ["", "### Per-label agreement with Opus (rows Opus gave that label)", "",
              "| Opus label | n | " + " | ".join(h["agreement_with_opus"]) + " |",
              "|---|---|" + "---|" * len(h["agreement_with_opus"])]  # fmt: skip
    for lab, row in h.get("per_label_agreement", {}).items():
        n = next(iter(row.values()))["n"]
        lines.append(f"| {lab} | {n} | " + " | ".join(
            "n/a" if v["rate"] is None else f"{100 * v['rate']:.0f}%" for v in row.values()) + " |")
    lines += ["", "### Disagreements by label pair (Opus label -> system label)", ""]
    for k, c in h["disagreements_by_label_pair"].items():
        lines.append(f"- **{k}** ({sum(c.values())}): " + (", ".join(f"{p}: {n}" for p, n in c.items())
                                                            or "none"))  # fmt: skip
    cols = [k for k in rep["golden_strata"]["human"] if k != "n"]
    lines += ["", "## Golden set, by stratum (reported separately)", "",
              "| Stratum | n | " + " | ".join(cols) + " |", "|---|---|" + "---|" * len(cols)]  # fmt: skip
    for name, row in rep["golden_strata"].items():
        lines.append(f"| {name} | {row['n']} | " + " | ".join(_fmt_rate(row[k]) for k in cols) + " |")
    lines += ["", "_The human stratum is counts only (n is tiny). The other two are inflated by "
              "construction for anything trained on production's labels._", "",
              "## Cost and latency", ""]  # fmt: skip
    if pc := rep.get("production_cost"):
        lines.append(f"- production Sonnet triage: ${pc['usd_per_1k']}/1k emails, p50 "
                     f"{pc['p50_ms']:.0f} ms, p95 {pc['p95_ms']:.0f} ms (founder's llm_calls, "
                     f"n={pc['n_calls']})")  # fmt: skip
    if sl := rep.get("student_latency"):
        lines.append(f"- student on-device: p50 {sl['p50_ms']:.0f} ms, p95 {sl['p95_ms']:.0f} ms, "
                     "$0/1k marginal")  # fmt: skip
    else:
        lines.append("- student: not run yet (no predictions file)")
    if sv := rep.get("student_validity"):
        lines.append(f"- student invalid JSON: {_fmt_rate(sv['invalid_json_rate'])} "
                     f"({sv['missing_predictions']} missing); evidence quotes that are "
                     f"substrings: {_fmt_rate(sv['evidence_substring_valid'])}")  # fmt: skip
    if es := rep.get("experiment_spend"):
        caps = es.get("cap_history") or []
        lines.append(f"- experiment API spend: ${es['spent_usd']:.2f} (fine-tune steps only; "
                     f"cap history ${', $'.join(f'{c:.2f}' for c in caps) or 'n/a'}; the task-wide "
                     "cap of $15 also covers live eval runs, in eval_spend.json)")  # fmt: skip
    lines += ["", "## Data", "", "```", json.dumps(rep.get("data"), indent=1), "```", ""]
    return "\n".join(lines)


def write_report(home: Path, rep: dict) -> Path:
    from jobpilot.config import write_private_file

    write_private_file(home / "report.json", json.dumps(rep, indent=1))
    write_private_file(home / "report.md", markdown(rep))
    return home / "report.md"
