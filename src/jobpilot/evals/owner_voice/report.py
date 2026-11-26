"""report.md / report.json for one data home: what is human-judged and what is a proxy,
numbers with CIs, spend, and the gaps."""

from __future__ import annotations

import json
from pathlib import Path

from jobpilot.evals.finetune.data import append_private


def _j(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


def _ci(d: dict) -> str:
    return f"{d['mean']} (95% CI {d['ci95'][0]} to {d['ci95'][1]})"


def gather(home: Path) -> dict:
    from jobpilot.evals.owner_voice import ab

    kind = home.name
    spend = _j(home.parent / "spend.json") or {"spent_usd": 0.0, "by_step": {}}
    return {"kind": kind, "build": _j(home / "build.json"),
            "sft": _j(home / "train-sft-1.5b.json"), "orpo": _j(home / "train-orpo-1.5b.json"),
            "prefacc": _j(home / "prefacc.json"), "proxy": _j(home / "proxy.json"),
            "ab": ab.report(home) if (home / "ab" / "trials.jsonl").exists() else {},
            "api_sends": [json.loads(x) for x in (home / "api_sends.jsonl").read_text().splitlines()
                          if x.strip()] if (home / "api_sends.jsonl").exists() else [],
            "notes": (home / "notes.md").read_text() if (home / "notes.md").exists() else "",
            "spend": {"spent_usd": spend.get("spent_usd", 0.0), "by_step": spend.get("by_step", {})}}  # fmt: skip


def _curve(t: dict | None) -> list[str]:
    if not t:
        return ["- not run"]
    tl, vl = t.get("train_loss") or [], [v for v in t.get("val_loss") or [] if v[1] is not None]
    out = [f"- model {t['model']}, {t['iters']} iterations, {t['seconds']} s "
           f"({t.get('it_per_s')} it/s, peak {t.get('peak_mem_gb')} GB)"]  # fmt: skip
    if tl:
        out.append(f"- train loss {tl[0][1]} (iter {tl[0][0]}) -> {tl[-1][1]} (iter {tl[-1][0]})")
    if vl:
        out.append(f"- validation loss {vl[0][1]} (iter {vl[0][0]}) -> {vl[-1][1]} (iter {vl[-1][0]})")
    return out


def _pick(prefacc: dict, prefix: str) -> dict | None:
    return next((v for k, v in prefacc.items() if k.split(" ")[0] == prefix), None)


def prefacc_caveats(r: dict) -> list[str]:
    """What the preference-accuracy table does and does not show."""
    from jobpilot.evals.stats import mcnemar_exact

    pa, out = r["prefacc"], []
    any_v = next(iter(pa.values()))
    split, src = any_v.get("split", "test"), any_v.get("rejected_source") or []
    n = any_v["n"]
    out.append(f"What this shows, and what it does not (n = {n} pairs, `{split}` split):")
    if split == "valid" and r.get("orpo"):
        out.append(f"- These {n} pairs were ORPO's validation set: its loss was tracked on them "
                   "during training, but no checkpoint was chosen with them (the last one is used).")
    if any(s in ("base_draft", "synthetic_generic_draft") for s in src):
        who = "the base model's own plain draft" if "base_draft" in src else \
            "a stock AI-register rendering"  # fmt: skip
        out.append(f"- The rejected side is always {who}. The base model rating its own draft "
                   "above the owner's email (a low base score) holds largely by construction, and "
                   "ORPO directly optimises the measured quantity.")
    sft, orpo = _pick(pa, "sft"), _pick(pa, "orpo")
    if sft and orpo and sft.get("hits") and orpo.get("hits") and len(sft["hits"]) == len(orpo["hits"]):
        b, c, p = mcnemar_exact([bool(x) for x in sft["hits"]], [bool(x) for x in orpo["hits"]])
        out.append(f"- SFT {sft['k']}/{sft['n']} vs ORPO {orpo['k']}/{orpo['n']}: exact McNemar "
                   f"p = {p:.3f} ({b} + {c} discordant pairs).")
    out.append("- It shows the model ranks the owner's real email above that kind of draft on "
               "unseen threads. It does NOT show the model prefers the owner's style over good "
               "drafts, or that its own drafts sound like the owner: that is the blind A/B.")
    return out


def render(r: dict, examples: list[tuple[str, dict[str, str]]] = ()) -> str:
    L = [f"# Owner-voice post-training report ({r['kind']} data)", ""]
    if r["kind"] == "synthetic":
        L += ["**This run uses SYNTHETIC mail**: a code-generated owner (\"Sam\") with a "
              "deliberately distinctive voice. It validates the pipeline (extraction, "
              "training, ORPO, generation, metrics, A/B tool) end to end; it says nothing about "
              "how well the method captures the real owner's voice, which is subtler than "
              "Sam's. No real email was read for this report.", ""]  # fmt: skip
    L += ["## What is human and what is proxy", "",
          "- **Human (the verdict)**: the blind A/B (`jobpilot eval voice-ab`), where the owner "
          "picks which of two emails sounds more like them, sources hidden and shuffled.",
          "- In owner-vs-system A/B trials the owner may recognise their own email by its "
          "content or memory, not its style: those trials are an upper bound on how easy it is "
          "to tell, and the model-vs-model trials are the cleaner comparison.",
          "- **Proxy (automatic, for iteration only)**: char n-gram cosine to the owner's real "
          "email, a stylometric distance to the owner's training mail, AI-ism counts and "
          "greeting/sign-off shape matches. They reward surface features; a system can game "
          "them without sounding like the owner.",
          "- **Preference accuracy** is model-internal (log-prob of the owner's email vs the "
          "rejected draft), not a judgment of output quality.", ""]  # fmt: skip
    b = r["build"] or {}
    L += ["## Data", "", "```", json.dumps(b, indent=1), "```", ""]
    L += ["## Human blind A/B", ""]
    if not r["ab"] or not any(v["decided"] for v in r["ab"].values()):
        L += ["**Not run yet: 0 human judgments.** No claim about which system sounds more "
              "like the owner can be made from this report.", ""]  # fmt: skip
    else:
        L += ["| Pairing (first vs second) | First wins / decided | Win rate (95% Wilson CI) | "
              "exact binomial p vs 50% | ties | skips |", "|---|---|---|---|---|---|"]  # fmt: skip
        for p, v in r["ab"].items():
            L.append(f"| {p.replace('|', ' vs ')} | {v['wins']}/{v['decided']} | {v['win_rate']} "
                     f"({v['ci95'][0]}-{v['ci95'][1]}) | {v['p_two_sided']} | {v['ties']} | {v['skips']} |")
        L.append("")
    L += ["## Training", "", "SFT (LoRA):", *_curve(r["sft"]), "", "ORPO (from the SFT adapter):",
          *_curve(r["orpo"]), ""]  # fmt: skip
    if r["prefacc"]:
        L += ["Held-out preference accuracy (mean log-prob of the owner's email > the rejected draft):", "",
              "| Model | Accuracy (95% Wilson CI) |", "|---|---|"]  # fmt: skip
        for name, v in r["prefacc"].items():
            L.append(f"| {name} | {v['k']}/{v['n']} = {v['rate']:.3f} ({v['ci95'][0]}-{v['ci95'][1]}) |")
        L += ["", *prefacc_caveats(r), ""]
    L += ["## Proxy metrics (NOT the verdict)", ""]
    px = r["proxy"]
    if not px:
        L += ["- not computed", ""]
    else:
        L += [f"{px['n_items']} test items every system answered. `owner-other-email` = a "
              "different email of the owner's (same intent) scored against this one: what the "
              "owner's own variation looks like.", "",
              "| System | char cosine (higher = closer) | style distance (lower = closer) | "
              "AI-isms / email | greeting shape match | sign-off shape match |",
              "|---|---|---|---|---|---|"]  # fmt: skip
        for s, m in px["systems"].items():
            L.append(f"| {s} | {_ci(m['char_cosine'])} | {_ci(m['style_distance'])} | "
                     f"{_ci(m['ai_isms'])} | {_ci(m['greeting_match'])} | {_ci(m['signoff_match'])} |")
        L += ["", "Char cosine mostly measures content overlap with the owner's real email (every "
              "system gets the same keyword brief), not voice; style distance is the more "
              "style-specific of the two.", "",
              "Paired differences (first - second, paired bootstrap 95% CI):", ""]
        for p, ms in px["paired"].items():
            L.append(f"- {p}: " + "; ".join(f"{m} {v['diff']} ({v['ci95'][0]} to {v['ci95'][1]})"
                                             for m, v in ms.items()))  # fmt: skip
        L.append("")
    if examples:
        L += ["## Examples (synthetic only)", ""]
        for title, by in examples:
            L += [f"### {title}", ""]
            for s, t in by.items():
                L += [f"**{s}**", "", "```", t, "```", ""]
    L += ["## Spend and what went to the API", "", f"- live Anthropic spend recorded in spend.json "
          f"(all data homes): ${r['spend']['spent_usd']:.2f} {r['spend']['by_step'] or ''}"]  # fmt: skip
    for a in r.get("api_sends") or []:
        L.append(f"- {a['at']}: {a['requests']} requests to {a['model']} (${a['cost_usd']}); "
                 f"each request: {a['per_request']}")
    if not r.get("api_sends"):
        L.append("- no API sends logged for this data home (api_sends.jsonl)")
    L.append("")
    L += ["## Known gaps", "",
          "- The content brief is keywords extracted from the owner's email: it carries some "
          "of the owner's word choice, which helps every system equally but makes the task "
          "easier than drafting from a bare intent.",
          "- Proxy metrics are fitted to the owner's training mail; they can be gamed by "
          "copying surface features (lower-case greeting, em dashes) without the rest.",
          "- AI-isms are not bad per se: compare each system with the owner's own rate "
          "(the `owner-other-email` row); some owners write \"I look forward to\" too.",
          "- `claude-voiceprompt` needs live spend; without an approved cap it is absent and "
          "the student is compared only with the base model prompted with the same examples.",
          "- Preference pairs from the app's own edits (`monitor_draft_outcomes`) exist only "
          "where the draft-outcome monitor has run; otherwise `selfpairs` uses the base "
          "model's plain draft as the rejected side, which is a weaker signal than real edits.",
          ""]  # fmt: skip
    if r.get("notes"):
        L += ["## Run notes", "", r["notes"].strip(), ""]
    if r["kind"] == "synthetic":
        L += ["- Synthetic owner: the voice comes from a finite phrase bank, so held-out emails "
              "reuse sentence templates seen in training (near-duplicate texts were removed, "
              "templates were not). Expect real-mail numbers to be much lower.",
              "- Synthetic preference pairs reject a stock AI-register rendering, which is far "
              "easier to tell apart than a real draft the owner lightly edited.", ""]  # fmt: skip
    return "\n".join(L)


def write_report(home: Path, n_examples: int = 3) -> Path:
    from jobpilot.evals.owner_voice.dataset import read_jsonl
    from jobpilot.evals.owner_voice.pipeline import drafts_by_system

    r = gather(home)
    examples = []
    if r["kind"] == "synthetic":
        test = read_jsonl(home / "rows-test.jsonl")
        drafts = drafts_by_system(home)
        for row in test[:: max(1, len(test) // n_examples)][:n_examples]:
            by = {s: d[row["id"]] for s, d in drafts.items() if d.get(row["id"])}
            examples.append((f"{row['intent']}: {row['subject']}", by))
    md, js = home / "report.md", home / "report.json"
    for p in (md, js):
        if p.exists():
            p.unlink()
    append_private(md, render(r, examples))
    append_private(js, json.dumps(r, indent=1))
    return md
