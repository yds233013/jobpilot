import type { MonitorData } from "../api";
import { Card, Empty, ErrorBox, Link, Loading, Pill } from "../components/common";
import { Sparkline } from "../components/Sparkline";
import { day } from "../lib/format";
import { useApi } from "../lib/useApi";

const SEVERITIES = ["alert", "warn", "info"];
const tone = (s: string) => (s === "alert" ? "bad" : s === "warn" ? "warn" : "neutral");

export function MonitorPage() {
  const { data, error } = useApi<MonitorData>("/api/monitor");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  if (!data.findings_table && !data.clusters_table)
    return (
      <Empty>
        Monitoring is not set up yet: the <code>monitor_findings</code> / <code>monitor_clusters</code> tables do not exist. Run{" "}
        <code>jobpilot monitor scan</code> once it is available.
      </Empty>
    );
  const detectors = Object.keys(data.trends).filter((k) => k.startsWith("detector:"));
  return (
    <div className="page">
      <h1>Monitor</h1>
      <div className="tiles">
        {SEVERITIES.map((s) => (
          <div key={s} className={`tile tile-${tone(s)}`}>
            <div className="tile-n">{data.counts[s] ?? 0}</div>
            <div className="tile-l">open {s}</div>
            <Sparkline values={data.trends[s] ?? data.days.map(() => 0)} label={`${s} per day`} />
          </div>
        ))}
      </div>
      <p className="muted small">Sparklines: findings first seen per day, {day(data.days[0])} – {day(data.days[data.days.length - 1])}.</p>
      <Card title={`Open findings (${data.findings.length})`}>
        {data.findings.length ? (
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Severity</th><th>Detector</th><th>Summary</th><th>Run</th><th>First seen</th></tr></thead>
              <tbody>
                {data.findings.map((f) => (
                  <tr key={f.id}>
                    <td><Pill tone={tone(f.severity)}>{f.severity}</Pill></td>
                    <td className="mono small">{f.detector}</td>
                    <td>
                      {f.summary}
                      {f.details !== null && f.details !== undefined && typeof f.details === "object" && Object.keys(f.details as object).length > 0 && (
                        <details><summary className="small muted">details</summary><pre>{JSON.stringify(f.details, null, 2)}</pre></details>
                      )}
                    </td>
                    <td className="small">
                      {f.run_id ? (
                        f.message_id ? (
                          <Link to={`/traces/${encodeURIComponent(f.run_id)}/messages/${encodeURIComponent(f.message_id)}`}>{f.run_id}</Link>
                        ) : (
                          <Link to={`/traces/${encodeURIComponent(f.run_id)}`}>{f.run_id}</Link>
                        )
                      ) : "–"}
                    </td>
                    <td className="small">{day(f.first_seen)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted">{data.findings_table ? "No open findings." : "No findings table yet."}</p>
        )}
      </Card>
      {detectors.length > 0 && (
        <Card title="Trend per detector">
          <ul className="plain spark-list">
            {detectors.map((k) => (
              <li key={k}>
                <span className="mono small">{k.slice("detector:".length)}</span>
                <Sparkline values={data.trends[k]} label={k} />
                <span className="small">{data.trends[k].reduce((x, y) => x + y, 0)}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {Object.keys(data.metrics ?? {}).length > 0 && (
        <Card title="Monitor metrics">
          <ul className="plain spark-list">
            {Object.entries(data.metrics).map(([name, pts]) => (
              <li key={name}>
                <span className="mono small">{name}</span>
                <Sparkline values={pts.map((p) => p.value)} label={name} />
                <span className="small">{Number(pts[pts.length - 1].value.toFixed(3))}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <Card title={`Discovered clusters (${data.clusters.length})`}>
        {data.clusters.length ? (
          <ul className="plain">
            {data.clusters.map((c) => (
              <li key={c.id} className="cluster">
                <div>
                  <strong>{c.name}</strong> {c.is_new ? <Pill tone="bad">NEW</Pill> : c.matched && <Pill>matches {c.matched}</Pill>}{" "}
                  {c.status && c.status !== "open" && <Pill>{c.status}</Pill>} <span className="muted small">{c.size} traces</span>
                </div>
                {c.description && <p className="small">{c.description}</p>}
                {c.examples.length > 0 && (
                  <ul className="small examples">
                    {c.examples.map((e, i) => <li key={i}>{e}</li>)}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">{data.clusters_table ? "No clusters." : "No clusters table yet (jobpilot monitor discover)."}</p>
        )}
      </Card>
    </div>
  );
}
