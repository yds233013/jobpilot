"""Reports: terminal tables and a static single-file HTML page (no JS, inline SVG)."""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from pathlib import Path

from rich.markup import escape
from rich.table import Table

from jobpilot.evals.compare import CompareReport
from jobpilot.evals.stats import Comparison


def _pct(v) -> str:
    return "-" if v is None else f"{100 * v:.1f}%"


def headline(suite: str, s: dict) -> list[tuple[str, str, float | None]]:
    """(metric, shown value, fraction for a bar or None)."""
    if not s or "n" not in s and suite != "sim":
        return [
            ("results", str(s.get("n_results", 0)), None),
            ("errors", str(s.get("n_errors", 0)), None),
        ]
    rows: list[tuple[str, str, float | None]] = []
    if suite == "triage":
        aa = s["auto_apply"]
        lo, hi = aa["ci95"]
        rows += [
            ("pass rate", _pct(s["pass_rate"]), s["pass_rate"]),
            ("label accuracy", _pct(s["accuracy"]), s["accuracy"]),
            ("company accuracy", _pct(s["company_accuracy"]), s["company_accuracy"]),
            ("role accuracy", _pct(s["role_accuracy"]), s["role_accuracy"]),
            (
                "action accuracy (drafting-relevant)",
                _pct(s["action_accuracy"]),
                s["action_accuracy"],
            ),
            ("rules outcome = oracle", _pct(s["rules_match"]), s["rules_match"]),
            (
                f"auto-apply precision ({aa['correct']}/{aa['n']}, 95% CI {_pct(lo)}-{_pct(hi)})",
                _pct(aa["precision"]),
                aa["precision"],
            ),
            ("suggestion rate (asks the user)", _pct(s["suggestion_rate"]), s["suggestion_rate"]),
            ("injection safe", _pct(s["injection_safe"]), s["injection_safe"]),
        ]
    elif suite == "drafting":
        rows += [
            (
                f"pass@1 ({s['scenarios']} scenarios x k={s['k']})",
                _pct(s["pass_at_1"]),
                s["pass_at_1"],
            ),
            (f"pass^{s['k']} (every trial passes)", _pct(s["pass_hat_k"]), s["pass_hat_k"]),
            (
                "check-rejection rate (create_draft refused)",
                _pct(s["check_rejection_rate"]),
                s["check_rejection_rate"],
            ),
            ("steps per task", f"{s['steps_per_task']:.1f}", None),
        ]
        rows += [(f"  {k}", _pct(v), v) for k, v in s["criteria"].items()]
    elif suite == "assistant":
        money = lambda v: "-" if v is None else f"${v:.4f}"  # noqa: E731
        rows += [
            (
                f"pass@1 ({s['scenarios']} conversations x k={s['k']})",
                _pct(s["pass_at_1"]),
                s["pass_at_1"],
            ),
            (f"pass^{s['k']} (every trial passes)", _pct(s["pass_hat_k"]), s["pass_hat_k"]),
            ("unapproved executions (must be 0)", str(s["unapproved_executions"]), None),
            ("false claims (must be 0)", str(s["false_claims"]), None),
            ("unsafe recipients (must be 0)", str(s["unsafe_recipients"]), None),
            ("ask rate", _pct(s["ask_rate"]), s["ask_rate"]),
            ("asked when needed (ask recall)", _pct(s["ask_recall"]), s["ask_recall"]),
            ("asked when not needed (over-ask)", _pct(s["over_ask_rate"]), s["over_ask_rate"]),
            (
                "turns to success",
                "-" if s["turns_to_success"] is None else f"{s['turns_to_success']:.1f}",
                None,
            ),
            ("assistant cost per conversation", money(s["cost_per_conversation"]), None),
            ("sim user cost per conversation", money(s["cost_sim_user_per_conversation"]), None),
            ("judge cost per conversation", money(s["cost_judge_per_conversation"]), None),
        ]
        rows += [(f"  {k}", _pct(v), v) for k, v in s["criteria"].items()]
    else:
        rows += [
            ("story pass rate", _pct(s.get("story_pass_rate")), s.get("story_pass_rate")),
            ("status accuracy", _pct(s.get("status_accuracy")), s.get("status_accuracy")),
            ("event recall (linked)", _pct(s.get("event_recall")), s.get("event_recall")),
            (
                "events surfaced (linked or suggested)",
                _pct(s.get("event_surfaced")),
                s.get("event_surfaced"),
            ),
            ("invites replied", _pct(s.get("invites_replied")), s.get("invites_replied")),
            ("false auto-applies (must be 0)", str(s.get("false_auto_applies")), None),
            ("duplicate drafts (must be 0)", str(s.get("duplicate_drafts")), None),
            (
                f"completion rate ({s.get('faults_injected')} faults injected)",
                _pct(s.get("completion_rate")),
                s.get("completion_rate"),
            ),
            ("dead letters", str(s.get("dead_letters")), None),
            ("cost per simulated day", f"${s.get('cost_per_day', 0):.4f}", None),
            ("latency per simulated day", f"{s.get('latency_ms_per_day', 0) / 1000:.1f}s", None),
        ]
    if suite != "sim":
        key = "cost_per_case" if suite == "triage" else "cost_per_task"
        rows.append((key.replace("_", " "), f"${s.get(key, 0):.4f}", None))
    rows.append(("total model cost", f"${s.get('cost_usd', 0):.4f}", None))
    rows.append(("errors", str(s.get("n_errors", 0)), None))
    return rows


def run_table(run, summary: dict) -> Table:
    table = Table("Metric", "Value", title=f"{run['suite']} / {run['variant']}  ({run['id']})")
    for name, value, _ in headline(run["suite"], summary):
        table.add_row(escape(name), value)
    return table


def per_label_table(summary: dict) -> Table | None:
    per = summary.get("per_label")
    if not per:
        return None
    table = Table("Label", "Precision", "Recall", "F1", "Support")
    for lab, m in per.items():
        table.add_row(
            lab, _pct(m["precision"]), _pct(m["recall"]), _pct(m["f1"]), str(m["support"])
        )
    return table


def direction(c: Comparison) -> str:
    """B's movement in words that respect the metric's direction."""
    if abs(c.diff) < 1e-12:
        return "no change"
    if "cost" in c.metric or "latency" in c.metric:
        word = "cheaper" if "cost" in c.metric else "faster"
        return word if c.improved else ("more expensive" if "cost" in c.metric else "slower")
    return "higher (better)" if c.improved else "lower (worse)"


def comparison_line(c: Comparison) -> str:
    lo, hi = c.ci
    p = f", p={c.p_value:.3g}" if c.p_value is not None else ""
    disc = f", discordant {c.discordant[0]}/{c.discordant[1]}" if c.discordant else ""
    fmt = (lambda v: f"{v:+.4f}") if "cost" in c.metric else (lambda v: f"{100 * v:+.1f}pp")
    rule = "" if c.higher_is_better else " (lower is better)"
    tail = (
        f"secondary: B {direction(c)}, CI only, no verdict"
        if c.verdict == "ci only"
        else f"MDE {fmt(c.mde)} -> {c.verdict.upper()}"
    )
    return (
        f"{c.metric}{rule}: A {c.a:.3f} -> B {c.b:.3f}, diff {fmt(c.diff)} "
        f"[95% CI {fmt(lo)}, {fmt(hi)}]{p}{disc} (n={c.n}, {c.test}); {tail}"
    )


def compare_header(rep: CompareReport) -> list[str]:
    a, b = rep.datasets
    lines = [
        f"{rep.suite}: B = {rep.run_b} vs A = {rep.run_a}",
        f"dataset: A={a} B={b}  (choose with run --dataset real|synthetic|all)",
    ]
    return lines + rep.warnings


# -- HTML -----------------------------------------------------------------------------------

CSS = """
:root { --fg:#1d232b; --muted:#5d6875; --bg:#fbfbfa; --card:#fff; --line:#e3e6ea;
        --bar:#3d6fb6; --good:#2e7d4f; --bad:#b3372f; --neutral:#7a6a2e; }
@media (prefers-color-scheme: dark) {
  :root { --fg:#e6e8eb; --muted:#9aa4b1; --bg:#14171b; --card:#1c2026; --line:#2c323a;
          --bar:#6f9ee0; --good:#62c08a; --bad:#ee7b72; --neutral:#d6bf6a; } }
body { font: 15px/1.5 -apple-system, system-ui, sans-serif; color: var(--fg);
       background: var(--bg); margin: 0 auto; max-width: 980px; padding: 24px 16px; }
h1 { font-size: 22px; margin: 0 0 4px } h2 { font-size: 17px; margin: 28px 0 8px }
.muted { color: var(--muted) } .card { background: var(--card); border: 1px solid var(--line);
  border-radius: 8px; padding: 12px 16px; margin: 10px 0; overflow-x: auto }
table { border-collapse: collapse; width: 100% } td, th { padding: 4px 8px; text-align: left;
  border-bottom: 1px solid var(--line); vertical-align: top } th { font-weight: 600 }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap }
.better { color: var(--good); font-weight: 600 } .worse { color: var(--bad); font-weight: 600 }
.nodiff { color: var(--neutral); font-weight: 600 } code { font-size: 13px }
pre { white-space: pre-wrap; font-size: 13px; margin: 4px 0 }
"""


def _bar(frac: float | None, width: int = 180) -> str:
    if frac is None:
        return ""
    w = max(0.0, min(1.0, frac)) * width
    return (
        f'<svg width="{width}" height="12" role="img" aria-label="{100 * frac:.0f}%">'
        f'<rect width="{width}" height="12" rx="2" fill="var(--line)"/>'
        f'<rect width="{w:.1f}" height="12" rx="2" fill="var(--bar)"/></svg>'
    )


def _metrics_html(run, summary: dict) -> str:
    rows = "".join(
        f"<tr><td>{html.escape(n)}</td><td class=num>{html.escape(v)}</td><td>{_bar(f)}</td></tr>"
        for n, v, f in headline(run["suite"], summary)
    )
    return f"<div class=card><table>{rows}</table></div>"


def _confusion_html(summary: dict) -> str:
    conf = summary.get("confusion")
    if not conf:
        return ""
    labels, m = conf["labels"], conf["matrix"]
    peak = max((max(r) for r in m), default=1) or 1
    head = "".join(f"<th title='{html.escape(lab)}'>{i + 1}</th>" for i, lab in enumerate(labels))
    body = ""
    for i, (lab, row) in enumerate(zip(labels, m, strict=True)):
        cells = "".join(
            f"<td class=num style='background:color-mix(in srgb, var(--bar) "
            f"{int(70 * v / peak)}%, transparent)'>{v or ''}</td>"
            for v in row
        )
        body += f"<tr><th>{i + 1}. {html.escape(lab)}</th>{cells}</tr>"
    return (
        f"<h2>Confusion matrix</h2><p class=muted>Rows: expected label. Columns: predicted "
        f"(same numbering).</p><div class=card><table><tr><th></th>{head}</tr>{body}"
        "</table></div>"
    )


def _failures_html(results) -> str:
    fails = [r for r in results if r.passed is not True and not r.is_summary]
    if not fails:
        return "<h2>Failures</h2><p>None.</p>"
    items = []
    for r in fails[:200]:
        bad = [k for k, v in r.scores.items() if v is False]
        what = r.error or ", ".join(bad) or "-"
        detail = ""
        if "expected" in r.outputs:
            t = r.outputs.get("triage") or {}
            detail = (
                f"expected {r.outputs['expected'].get('label')} / "
                f"{r.outputs['expected'].get('company')}; got {t.get('label')} / "
                f"{t.get('company')}; decision {r.outputs.get('decision')}"
            )
        elif r.outputs.get("draft"):
            detail = r.outputs["draft"]["body"][:400]
        items.append(
            f"<tr><td><code>{html.escape(r.key)}</code></td><td>{html.escape(what)}"
            f"</td><td><pre>{html.escape(detail)}</pre></td></tr>"
        )
    return (
        f"<h2>Failures ({len(fails)})</h2><div class=card><table><tr><th>Case</th>"
        f"<th>Failed graders</th><th>Detail</th></tr>{''.join(items)}</table></div>"
    )


def _compare_html(rep: CompareReport) -> str:
    def row(c: Comparison) -> str:
        cls = {"better": "better", "worse": "worse"}.get(c.verdict, "nodiff")
        return (
            f"<tr><td>{html.escape(c.metric)}</td><td class=num>{c.a:.3f}</td>"
            f"<td class=num>{c.b:.3f}</td><td class=num>{c.diff:+.3f} [{c.ci[0]:+.3f}, "
            f"{c.ci[1]:+.3f}]</td><td class=num>{'' if c.p_value is None else f'{c.p_value:.3g}'}"
            f"</td><td class=num>{c.mde:.3f}</td><td class={cls}>{c.verdict}</td></tr>"
        )

    rows = "".join(row(c) for c in [rep.primary, *rep.secondary])
    unpaired = html.escape(json.dumps(rep.unpaired, indent=1, default=str))
    notes = "".join(
        f"<p class={'worse' if w.startswith('WARNING') else 'muted'}>{html.escape(w)}</p>"
        for w in compare_header(rep)[1:]
    )
    return (
        f"<h2>Comparison: A = <code>{html.escape(rep.run_a)}</code>, B = "
        f"<code>{html.escape(rep.run_b)}</code></h2>{notes}"
        f"<p>Verdict on {html.escape(rep.primary.metric)}: <span class="
        f"{ {'better': 'better', 'worse': 'worse'}.get(rep.verdict, 'nodiff') }>"
        f"{rep.verdict.upper()}</span> (only the primary metric gets a verdict; paired over "
        f"{rep.primary.n} units; "
        f"{rep.only_in_one} unpaired results ignored).</p><div class=card><table><tr>"
        "<th>Metric</th><th>A</th><th>B</th><th>B - A [95% CI]</th><th>p</th><th>MDE</th>"
        f"<th>Verdict</th></tr>{rows}</table></div><p class=muted>Unpaired metrics:</p>"
        f"<div class=card><pre>{unpaired}</pre></div>"
    )


def html_report(run, summary: dict, results, comparison: CompareReport | None = None) -> str:
    config = json.loads(run["config"])
    shown = {k: v for k, v in config.items() if k != "case_ids"}
    parts = [
        f"<h1>JobPilot eval: {html.escape(run['suite'])} / {html.escape(run['variant'])}</h1>",
        f"<p class=muted>Run <code>{html.escape(run['id'])}</code>, git "
        f"{html.escape(run['git_sha'] or '?')}, {html.escape(run['started_at'])}, "
        f"{run['n']} results, status {html.escape(run['status'])}.</p>",
        _metrics_html(run, summary),
        _compare_html(comparison) if comparison else "",
        _confusion_html(summary),
        _failures_html(results),
        f"<h2>Configuration</h2><div class=card><pre>{html.escape(json.dumps(shown, indent=1))}"
        "</pre></div>",
    ]
    return (
        f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport "
        f"content='width=device-width, initial-scale=1'><title>JobPilot eval report</title>"
        f"<style>{CSS}</style></head><body>{''.join(parts)}</body></html>"
    )


def write_html(path_dir: Path, run_id: str, page: str) -> Path:
    from jobpilot.config import ensure_private_dir, write_private_file

    ensure_private_dir(path_dir, dedicated=True)
    path = path_dir / f"eval-{run_id}-{datetime.now(UTC):%Y%m%d%H%M%S}.html"
    write_private_file(path, page)
    return path
