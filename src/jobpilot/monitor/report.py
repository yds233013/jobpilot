"""``jobpilot monitor report``: open findings, trends, clusters, feedback stats.

Terminal text by default; ``--html`` also writes a static page (inline SVG sparklines,
everything escaped, no scripts, CSP ``default-src 'none'``) to ``~/.jobpilot/reports/``.
:func:`health_lines` gives the daily digest its 2-3 line "Health" section.
"""

from __future__ import annotations

import html
import json
import sqlite3
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from jobpilot.monitor.store import SEVERITIES, SEVERITY_RANK, has_tables, now_s

TREND_DAYS = 14
BARS = "▁▂▃▄▅▆▇█"


@dataclass
class ReportData:
    generated: str
    open_by_severity: dict[str, int]
    open_findings: list[dict]
    trends: dict[str, list[int]]  # series name -> one value per day, oldest first
    days: list[str]
    clusters: list[dict]
    feedback: dict
    notes: list[str] = field(default_factory=list)
    notifications: dict = field(default_factory=dict)  # Phase 7: proactive texts


def _daily(conn, sql: str, params, days: list[str]) -> list[int]:
    counts = {r[0]: r[1] for r in conn.execute(sql, params)}
    return [int(counts.get(d, 0)) for d in days]


def feedback_stats(conn: sqlite3.Connection, *, now: datetime, days: int = 30) -> dict:
    lo = now_s(now - timedelta(days=days))
    acc, rej = conn.execute(
        """SELECT sum(status = 'accepted'), sum(status = 'rejected') FROM suggestions
           WHERE status IN ('accepted', 'rejected') AND kind != 'domain' AND decided_at >= ?""",
        (lo,),
    ).fetchone()
    acc, rej = int(acc or 0), int(rej or 0)
    out = {
        "window_days": days,
        "suggestions_accepted": acc,
        "suggestions_rejected": rej,
        "acceptance_rate": round(acc / (acc + rej), 3) if acc + rej else None,
    }
    rows = (
        conn.execute(
            "SELECT outcome, edit_distance FROM monitor_draft_outcomes WHERE draft_created_at >= ?",
            (lo,),
        ).fetchall()
        if has_tables(conn)
        else []
    )
    by = {
        k: sum(1 for r in rows if r["outcome"] == k)
        for k in ("sent", "pending", "deleted", "unknown")
    }
    known = by["sent"] + by["pending"] + by["deleted"]
    dists = [r["edit_distance"] for r in rows if r["edit_distance"] is not None]
    out.update(
        {
            "drafts": by,
            "draft_send_rate": round(by["sent"] / known, 3) if known else None,
            "median_edit_distance": round(statistics.median(dists), 3) if dists else None,
        }
    )
    return out


def report_data(conn: sqlite3.Connection, *, now: datetime) -> ReportData:
    from jobpilot.monitor.store import MonitorStore

    store = MonitorStore(conn)
    days = [
        (now - timedelta(days=TREND_DAYS - 1 - i)).date().isoformat() for i in range(TREND_DAYS)
    ]
    lo = days[0]
    open_rows = sorted(
        store.findings("open"), key=lambda r: (-SEVERITY_RANK[r["severity"]], r["id"])
    )
    by_sev = {s: sum(1 for r in open_rows if r["severity"] == s) for s in SEVERITIES}
    trends = {}
    for sev in SEVERITIES:
        trends[f"new {sev}"] = _daily(
            conn,
            """SELECT substr(first_seen, 1, 10), count(*) FROM monitor_findings
                     WHERE severity = ? AND first_seen >= ? GROUP BY 1""",
            (sev, lo),
            days,
        )
    for metric in ("suggestions_pending", "dead_letters"):
        vals = {
            r[0]: r[1]
            for r in conn.execute(
                """SELECT substr(at, 1, 10), max(value) FROM monitor_metrics WHERE name = ?
               AND at >= ? GROUP BY 1""",
                (metric, lo),
            )
        }
        if vals:
            last, series = 0.0, []
            for d in days:  # carry the last known value forward
                last = vals.get(d, last)
                series.append(int(last))
            trends[metric] = series
    clusters = [
        {
            "id": c["id"],
            "name": c["name"],
            "description": c["description"],
            "size": c["size"],
            "matched": c["matched"],
            "is_new": bool(c["is_new"]),
            "status": c["status"],
        }
        for c in store.clusters()
    ]
    clusters.sort(key=lambda c: (not c["is_new"], -c["size"], c["id"]))
    findings = [
        {
            "id": r["id"],
            "severity": r["severity"],
            "detector": r["detector"],
            "summary": r["summary"],
            "first_seen": r["first_seen"],
            "last_seen": r["last_seen"],
            "run_id": r["run_id"],
            "message_id": r["message_id"],
            "task_id": r["task_id"],
        }
        for r in open_rows
    ]
    from jobpilot.assistant.notify import notification_stats

    data = ReportData(
        now_s(now), by_sev, findings, trends, days, clusters, feedback_stats(conn, now=now)
    )
    data.notifications = notification_stats(conn, now=now)
    return data


def sparkline(values: list[int]) -> str:
    top = max(values) if values else 0
    if top <= 0:
        return BARS[0] * len(values)
    return "".join(BARS[min(len(BARS) - 1, round(v / top * (len(BARS) - 1)))] for v in values)


def _pct(v) -> str:
    return "-" if v is None else f"{v:.0%}"


def text_lines(d: ReportData, *, max_findings: int = 25) -> list[str]:
    out = [f"JobPilot monitor report ({d.generated})", ""]
    out.append(
        "Open findings: " + ", ".join(f"{d.open_by_severity[s]} {s}" for s in reversed(SEVERITIES))
    )
    for f in d.open_findings[:max_findings]:
        out.append(f"  f{f['id']:<4} {f['severity']:<5} {f['detector']:<26} {f['summary']}")
    if len(d.open_findings) > max_findings:
        out.append(f"  ... {len(d.open_findings) - max_findings} more (--html for all)")
    out += ["", f"Trends (last {TREND_DAYS} days, oldest first):"]
    for name, series in d.trends.items():
        out.append(f"  {name:<20} {sparkline(series)}  (now {series[-1]}, max {max(series)})")
    out += ["", "Clusters (latest discover):"]
    if not d.clusters:
        out.append("  none (run jobpilot monitor discover)")
    for c in d.clusters:
        tag = "NEW" if c["is_new"] else f"= {c['matched']}"
        out.append(f"  c{c['id']:<4} [{tag}] {c['name']} ({c['size']}): {c['description']}")
    fb = d.feedback
    out += [
        "",
        f"Feedback (last {fb['window_days']} days):",
        f"  suggestion acceptance {_pct(fb['acceptance_rate'])} "
        f"({fb['suggestions_accepted']} accepted / {fb['suggestions_rejected']} rejected)",
        f"  draft send rate {_pct(fb['draft_send_rate'])} (sent {fb['drafts']['sent']}, "
        f"waiting {fb['drafts']['pending']}, deleted {fb['drafts']['deleted']}, "
        f"unknown {fb['drafts']['unknown']})",
        "  median edit distance "
        + ("-" if fb["median_edit_distance"] is None else f"{fb['median_edit_distance']:.2f}"),
    ]
    from jobpilot.assistant.notify import notification_lines

    out += ["", "Notifications (texts from jobpilot serve):", *notification_lines(d.notifications)]
    return out


def _svg(values: list[int], w: int = 140, h: int = 28) -> str:
    top = max(values) or 1
    step = w / max(1, len(values) - 1)
    pts = " ".join(
        f"{i * step:.1f},{h - 2 - (v / top) * (h - 4):.1f}" for i, v in enumerate(values)
    )
    return (
        f'<svg class=spark viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
        f'aria-label="trend"><polyline fill="none" stroke="currentColor" stroke-width="1.5" '
        f'points="{pts}"/></svg>'
    )


def html_page(d: ReportData) -> str:
    e = html.escape
    body = [
        f"<h1>JobPilot monitor</h1><p class=muted>{e(d.generated)}</p>",
        "<div class=tiles>"
        + "".join(
            f"<div class='tile {s}'><b>{d.open_by_severity[s]}</b><span>{s}</span></div>"
            for s in reversed(SEVERITIES)
        )
        + "</div>",
        "<h2>Open findings</h2>",
    ]
    if d.open_findings:
        body.append(
            "<table><tr><th>ID</th><th>Severity</th><th>Detector</th><th>Summary</th>"
            "<th>Last seen</th></tr>"
        )
        for f in d.open_findings:
            body.append(
                f"<tr><td>f{f['id']}</td><td class={e(f['severity'])}>"
                f"{e(f['severity'])}</td><td>{e(f['detector'])}</td>"
                f"<td>{e(f['summary'])}</td><td>{e(f['last_seen'][:16])}</td></tr>"
            )
        body.append("</table>")
    else:
        body.append("<p class=muted>Nothing open.</p>")
    body.append(
        f"<h2>Trends</h2><p class=muted>Last {TREND_DAYS} days, {e(d.days[0])} to "
        f"{e(d.days[-1])}</p><table>"
    )
    for name, series in d.trends.items():
        body.append(
            f"<tr><td>{e(name)}</td><td>{_svg(series)}</td>"
            f"<td>now {series[-1]}, max {max(series)}</td></tr>"
        )
    body.append("</table><h2>Clusters (latest discover)</h2>")
    if d.clusters:
        body.append("<ul>")
        for c in d.clusters:
            tag = "<b class=new>NEW</b>" if c["is_new"] else f"matches {e(c['matched'] or '')}"
            body.append(
                f"<li>c{c['id']} {tag} <b>{e(c['name'])}</b> ({c['size']}): "
                f"{e(c['description'])}</li>"
            )
        body.append("</ul>")
    else:
        body.append("<p class=muted>None yet.</p>")
    fb = d.feedback
    med = "-" if fb["median_edit_distance"] is None else f"{fb['median_edit_distance']:.2f}"
    body.append(
        f"<h2>Feedback</h2><p class=muted>Last {fb['window_days']} days</p><ul>"
        f"<li>Suggestion acceptance {_pct(fb['acceptance_rate'])} "
        f"({fb['suggestions_accepted']} accepted, {fb['suggestions_rejected']} rejected)</li>"
        f"<li>Draft send rate {_pct(fb['draft_send_rate'])} (sent {fb['drafts']['sent']}, "
        f"waiting {fb['drafts']['pending']}, deleted {fb['drafts']['deleted']}, unknown "
        f"{fb['drafts']['unknown']})</li><li>Median edit distance {med}</li></ul>"
    )
    from jobpilot.assistant.notify import notification_lines

    body.append("<h2>Notifications</h2><ul>" + "".join(
        f"<li>{e(line.strip())}</li>" for line in notification_lines(d.notifications)
    ) + "</ul>")  # fmt: skip
    style = (
        ":root{color-scheme:light dark;--fg:#1d1d1f;--bg:#fff;--muted:#6b6b70;--line:#ddd;"
        "--alert:#b42318;--warn:#a15c00;--info:#2f5fa7}"
        "@media (prefers-color-scheme:dark){:root{--fg:#ececf0;--bg:#16161a;--muted:#9a9aa3;"
        "--line:#33333a;--alert:#ff8a80;--warn:#ffc266;--info:#8fb5ff}}"
        "body{font:15px/1.5 system-ui,sans-serif;color:var(--fg);background:var(--bg);"
        "max-width:960px;margin:2rem auto;padding:0 16px}h2{margin-top:1.8rem;font-size:1.1rem}"
        ".muted{color:var(--muted)}table{border-collapse:collapse;width:100%}"
        "td,th{border-bottom:1px solid var(--line);padding:.35rem .5rem;text-align:left;"
        "vertical-align:top}.tiles{display:flex;gap:12px;flex-wrap:wrap}"
        ".tile{border:1px solid var(--line);border-radius:8px;padding:.6rem 1rem;min-width:90px}"
        ".tile b{display:block;font-size:1.6rem}.alert{color:var(--alert)}.warn{color:var(--warn)}"
        ".info{color:var(--info)}.new{color:var(--alert)}.spark{color:var(--info)}"
    )
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width, initial-scale=1">'
        "<meta http-equiv=Content-Security-Policy content=\"default-src 'none'; "
        "style-src 'unsafe-inline'\"><title>JobPilot monitor</title>"
        f"<style>{style}</style></head><body>" + "".join(body) + "</body></html>"
    )


def write_html(d: ReportData, folder, now: datetime):
    from jobpilot.config import ensure_private_dir, write_private_file

    folder = ensure_private_dir(folder, dedicated=True)
    path = folder / f"monitor-{now:%Y-%m-%d-%H%M}.html"
    write_private_file(path, html_page(d))
    return path


def health_lines(conn: sqlite3.Connection, max_lines: int = 3) -> list[str]:
    """For the digest: at most ``max_lines`` lines, and none when nothing is open.
    Read-only: never creates the monitor tables."""
    if not has_tables(conn):
        return []
    rows = conn.execute(
        "SELECT * FROM monitor_findings WHERE status = 'open' ORDER BY id"
    ).fetchall()
    new = conn.execute(
        """SELECT name, size FROM monitor_clusters WHERE is_new = 1 AND status = 'open'
           AND discover_id = (SELECT discover_id FROM monitor_clusters ORDER BY id DESC LIMIT 1)
           ORDER BY size DESC, id"""
    ).fetchall()
    if not rows and not new:
        return []
    lines = []
    if rows:
        counts = {s: sum(1 for r in rows if r["severity"] == s) for s in SEVERITIES}
        lines.append(
            "Open monitor findings: "
            + ", ".join(f"{counts[s]} {s}" for s in reversed(SEVERITIES) if counts[s])
            + " (jobpilot monitor report)"
        )
        worst = sorted(rows, key=lambda r: (-SEVERITY_RANK[r["severity"]], -r["id"]))[0]
        lines.append(f"Top: f{worst['id']} {worst['severity']}: {worst['summary']}")
    if new:
        lines.append(
            f"{len(new)} NEW pattern(s) from discover: "
            + "; ".join(f"{n['name']} ({n['size']})" for n in new[:2])
        )
    return lines[:max_lines]


def as_json(d: ReportData) -> str:
    return json.dumps(d.__dict__, indent=1, sort_keys=True, default=str)
