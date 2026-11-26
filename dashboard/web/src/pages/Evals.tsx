import { useState } from "react";
import type { CompareData, EvalRun, EvalRunDetail, TaxonomyRow } from "../api";
import { CiBar } from "../components/CiBar";
import { Card, Empty, ErrorBox, Link, Loading, Pill } from "../components/common";
import { Heatmap } from "../components/Heatmap";
import { VerdictBanner } from "../components/VerdictBanner";
import { label, pct, pp, usd, when } from "../lib/format";
import { navigate } from "../lib/router";
import { useApi } from "../lib/useApi";

/** Why the pill says what it says: the target is on the CI's lower bound, not the
 * point estimate, so 12/12 = 100% can still be "CI below 99%". */
export function autoApplyExplanation(aa: NonNullable<EvalRun["auto_apply"]>): string {
  const lo = aa.ci95[0];
  const target = pct(aa.target, 0);
  const point = `${aa.correct}/${aa.n} auto-applied changes were correct (point estimate ${pct(aa.precision)})`;
  if (aa.precision !== null && lo >= aa.target)
    return `${point}, and even the lower bound of the 95% CI (${pct(lo)}) meets the ${target} target.`;
  if (aa.precision !== null && aa.precision >= aa.target)
    return `${point}, but the lower bound of the 95% CI is ${pct(lo)}, under the ${target} target: ${aa.n} auto-applies are too few to show precision is at least ${target}. More cases (not a better model) would move it.`;
  return `${point}; the lower bound of the 95% CI is ${pct(lo)}, under the ${target} target.`;
}

export function AutoApplyCell({ r }: { r: EvalRun }) {
  const aa = r.auto_apply;
  if (!aa) return <span className="muted">–</span>;
  const ok = aa.precision !== null && aa.ci95[0] >= aa.target;
  const why = autoApplyExplanation(aa);
  return (
    <span title={why}>
      {pct(aa.precision)} <span className="muted small">[{pct(aa.ci95[0], 0)}–{pct(aa.ci95[1], 0)}] n={aa.n}</span>{" "}
      {aa.n > 0 && (
        <span title={why}>
          <Pill tone={ok ? "good" : "warn"}>{ok ? `CI meets ${pct(aa.target, 0)}` : `CI below ${pct(aa.target, 0)}`}</Pill>
        </span>
      )}
    </span>
  );
}

export function EvalsPage() {
  const { data, error } = useApi<{ empty: boolean; runs: EvalRun[]; baselines: Record<string, string> }>("/api/evals/runs");
  const [picked, setPicked] = useState<string[]>([]);
  const [suite, setSuite] = useState("all");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  if (data.empty) return <Empty>No eval runs yet: <code>jobpilot eval run --suite triage --variant baseline</code>.</Empty>;
  const runs = data.runs.filter((r) => suite === "all" || r.suite === suite);
  const toggle = (id: string) =>
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p.slice(-1), id]));
  const pickedRuns = picked.map((id) => data.runs.find((r) => r.id === id)!).filter(Boolean);
  const sameSuite = pickedRuns.length === 2 && pickedRuns[0].suite === pickedRuns[1].suite;
  return (
    <div className="page">
      <div className="page-head">
        <h1>Evals</h1>
        <select value={suite} onChange={(e) => setSuite(e.target.value)} aria-label="suite">
          <option value="all">all suites</option>
          <option value="triage">triage</option>
          <option value="drafting">drafting</option>
          <option value="sim">sim</option>
          <option value="assistant">assistant</option>
        </select>
        <button disabled={!sameSuite} onClick={() => navigate(`/evals/compare?a=${encodeURIComponent(picked[0])}&b=${encodeURIComponent(picked[1])}`)}>
          Compare {picked.length}/2 {pickedRuns.length === 2 && !sameSuite ? "(same suite only)" : ""}
        </button>
      </div>
      <p className="muted small">Tick a baseline (A) first, then a candidate (B).</p>
      <div className="table-wrap">
        <table className="data">
          <thead>
            <tr>
              <th></th><th>Run</th><th>Suite</th><th>Variant</th><th>Dataset</th><th>n</th><th>k</th>
              <th>Primary metric</th><th>Auto-apply precision (95% CI)</th><th>Cost</th><th>Date</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id} className={picked.includes(r.id) ? "picked" : ""}>
                <td>
                  <input type="checkbox" aria-label={`pick ${r.id}`} checked={picked.includes(r.id)} onChange={() => toggle(r.id)} />
                  {picked.indexOf(r.id) >= 0 && <span className="ab">{picked.indexOf(r.id) === 0 ? "A" : "B"}</span>}
                </td>
                <td>
                  <Link to={`/evals/${encodeURIComponent(r.id)}`}>{r.id}</Link>
                  {data.baselines[r.suite] === r.id && <Pill tone="accent">baseline</Pill>}
                  {r.status !== "ok" && <Pill tone="warn">{r.status}</Pill>}
                </td>
                <td>{r.suite}</td>
                <td>{r.variant}</td>
                <td title={r.dataset ? `dataset: ${r.dataset}` : "default dataset"}>{r.dataset_kind ?? r.dataset ?? "–"}</td>
                <td>{r.n}</td>
                <td>{r.k}</td>
                <td>{r.primary_metric}: <strong>{pct(r.primary_value)}</strong></td>
                <td><AutoApplyCell r={r} /></td>
                <td>{usd(r.cost_usd)}</td>
                <td>{when(r.started_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function TaxonomyTable({ rows }: { rows: TaxonomyRow[] }) {
  if (!rows.length)
    return <p className="muted">No taxonomy yet: annotate failures, then <code>jobpilot eval taxonomy &lt;run&gt;</code>.</p>;
  return (
    <table className="data">
      <thead><tr><th>Category</th><th>Count</th><th>Description</th><th>Cases</th></tr></thead>
      <tbody>
        {rows.map((t) => (
          <tr key={t.category}>
            <td><strong>{t.category}</strong></td>
            <td>{t.count}</td>
            <td>{t.description}</td>
            <td className="small mono">{t.case_ids.slice(0, 6).join(", ")}{t.case_ids.length > 6 ? " …" : ""}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function EvalRunPage({ id }: { id: string }) {
  const { data, error } = useApi<EvalRunDetail>(`/api/evals/runs/${encodeURIComponent(id)}`);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const r = data.run;
  return (
    <div className="page">
      <p><Link to="/evals">← Evals</Link></p>
      <div className="page-head">
        <h1>{r.id}</h1>
        <Pill>{r.suite}</Pill> <Pill tone="accent">{r.variant}</Pill> <span className="muted">{r.dataset_kind ?? r.dataset ?? ""} · {when(r.started_at)} · {usd(r.cost_usd)}</span>
      </div>
      <div className="grid-2">
        <Card title="Metrics">
          <table className="data">
            <tbody>
              {data.headline.map((h) => (
                <tr key={h.metric}>
                  <td>{h.metric}</td>
                  <td className="num">{h.value}</td>
                  <td className="barcell">{h.fraction !== null && <span className="bar" style={{ width: `${Math.max(0, Math.min(1, h.fraction)) * 100}%` }} />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        {data.per_label && (
          <Card title="Per-label precision / recall / F1">
            <table className="data">
              <thead><tr><th>Label</th><th>P</th><th>R</th><th>F1</th><th>Support</th></tr></thead>
              <tbody>
                {Object.entries(data.per_label).map(([lab, m]) => (
                  <tr key={lab}>
                    <td>{label(lab)}</td><td>{pct(m.precision, 0)}</td><td>{pct(m.recall, 0)}</td><td>{pct(m.f1, 0)}</td><td>{m.support}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        )}
      </div>
      {data.confusion && data.confusion.labels.length > 0 && (
        <Card title="Confusion matrix">
          <Heatmap labels={data.confusion.labels} matrix={data.confusion.matrix} />
        </Card>
      )}
      <Card title={`Failures (${data.failures.length})`}>
        {data.failures.length ? (
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Case</th><th>Input</th><th>Expected</th><th>Actual</th><th>Note</th></tr></thead>
              <tbody>
                {data.failures.map((f) => (
                  <tr key={f.key}>
                    <td className="mono small">{f.key}</td>
                    <td>{f.input}</td>
                    <td>{f.expected}</td>
                    <td className="pre">{f.actual}</td>
                    <td>{f.note ?? <span className="muted">–</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted">No failures.</p>
        )}
      </Card>
      <Card title="Error-analysis taxonomy">
        <TaxonomyTable rows={data.taxonomy} />
      </Card>
    </div>
  );
}

export function ComparePage({ a, b }: { a: string; b: string }) {
  const { data, error } = useApi<CompareData>(a && b ? `/api/evals/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}` : null);
  if (!a || !b) return <Empty>Pick two runs on the <Link to="/evals">Evals</Link> page.</Empty>;
  if (error)
    return (
      <div className="page">
        <p><Link to="/evals">← Evals</Link></p>
        <div className="verdict verdict-warn" role="status">
          <div className="verdict-word">CANNOT COMPARE</div>
          <div className="verdict-detail">{error}</div>
        </div>
      </div>
    );
  if (!data) return <Loading />;
  const fmt = (c: { metric: string }, v: number) => (c.metric.includes("cost") ? `${v >= 0 ? "+" : ""}${v.toFixed(4)}` : pp(v));
  return (
    <div className="page">
      <p><Link to="/evals">← Evals</Link></p>
      <h1>Compare: {data.suite}</h1>
      <p className="small">
        A = <Link to={`/evals/${encodeURIComponent(data.run_a.id)}`}>{data.run_a.id}</Link> ({data.run_a.variant}, {data.datasets[0]}) · B ={" "}
        <Link to={`/evals/${encodeURIComponent(data.run_b.id)}`}>{data.run_b.id}</Link> ({data.run_b.variant}, {data.datasets[1]})
      </p>
      {data.warnings.map((w) => (
        <div key={w} className={w.startsWith("WARNING") ? "error" : "warning"}>{w}</div>
      ))}
      <VerdictBanner verdict={data.verdict} primary={data.primary} />
      <Card title={`95% CI of the difference (B − A) on ${data.primary.metric}`}>
        <CiBar c={data.primary} />
        <p className="muted small">Shaded band: ± minimum detectable effect ({pp(data.primary.mde)}). Differences inside it are never called better or worse.</p>
      </Card>
      <Card title="Secondary metrics (CI only, no verdict)">
        <div className="table-wrap">
          <table className="data">
            <thead><tr><th>Metric</th><th>A</th><th>B</th><th>Diff</th><th>95% CI</th><th>p</th><th>n</th><th>Test</th></tr></thead>
            <tbody>
              {data.secondary.map((c) => (
                <tr key={c.metric}>
                  <td>{c.metric}{!c.higher_is_better && <span className="muted small"> (lower is better)</span>}</td>
                  <td>{c.metric.includes("cost") ? usd(c.a) : pct(c.a)}</td>
                  <td>{c.metric.includes("cost") ? usd(c.b) : pct(c.b)}</td>
                  <td className={c.improved ? "good" : Math.abs(c.diff) < 1e-12 ? "" : "bad"}>{fmt(c, c.diff)}</td>
                  <td>[{fmt(c, c.ci[0])}, {fmt(c, c.ci[1])}]</td>
                  <td>{c.p_value === null ? "–" : c.p_value.toFixed(3)}</td>
                  <td>{c.n}</td>
                  <td className="small">{c.test}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {Object.keys(data.unpaired).length > 0 && (
          <>
            <h3>Not paired</h3>
            <ul className="plain small mono">
              {Object.entries(data.unpaired).map(([k, v]) => (
                <li key={k}>{k}: A={JSON.stringify(v.a)} · B={JSON.stringify(v.b)}</li>
              ))}
            </ul>
          </>
        )}
        {data.only_in_one > 0 && <p className="muted small">{data.only_in_one} results present in only one run were ignored.</p>}
      </Card>
      <div className="grid-2">
        <Card title="Error-analysis taxonomy: A"><TaxonomyTable rows={data.taxonomy.a} /></Card>
        <Card title="Error-analysis taxonomy: B"><TaxonomyTable rows={data.taxonomy.b} /></Card>
      </div>
    </div>
  );
}
