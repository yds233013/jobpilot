import { useState } from "react";
import { getJson, type LlmCall, type MessageBody, type TraceMessage, type TraceRun, type TraceRunRow, type TraceTask } from "../api";
import { Card, Empty, ErrorBox, Evidence, GmailLink, Link, Loading, Pill } from "../components/common";
import { label, pct, usd, when } from "../lib/format";
import { useApi } from "../lib/useApi";

const enc = encodeURIComponent;

export function TracesPage() {
  const { data, error } = useApi<{ empty: boolean; runs: TraceRunRow[] }>("/api/traces/runs");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  if (data.empty || !data.runs.length) return <Empty>No runs traced yet: <code>jobpilot run --dry-run</code> records one.</Empty>;
  return (
    <div className="page">
      <h1>Traces</h1>
      <div className="table-wrap">
        <table className="data">
          <thead><tr><th>Run</th><th>Command</th><th>Status</th><th>Messages</th><th>LLM cost</th><th>Started</th><th>Finished</th></tr></thead>
          <tbody>
            {data.runs.map((r) => (
              <tr key={r.run_id}>
                <td><Link to={`/traces/${enc(r.run_id)}`}>{r.run_id}</Link></td>
                <td>{r.command}{r.dry_run && <Pill>dry run</Pill>}</td>
                <td><Pill tone={r.status === "ok" ? "good" : r.status === "running" ? "neutral" : "warn"}>{r.status}</Pill></td>
                <td>{r.n_triage}</td>
                <td>{usd(r.cost_usd)}</td>
                <td>{when(r.started_at)}</td>
                <td>{when(r.finished_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function TraceRunPage({ run }: { run: string }) {
  const { data, error } = useApi<TraceRun>(`/api/traces/runs/${enc(run)}`);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const r = data.run;
  return (
    <div className="page">
      <p><Link to="/traces">← Traces</Link></p>
      <div className="page-head">
        <h1>Run {r.run_id}</h1>
        <Pill tone={r.status === "ok" ? "good" : "warn"}>{r.status}</Pill>
        {r.dry_run && <Pill>dry run</Pill>}
        <span className="muted">{r.command} · {when(r.started_at)} → {when(r.finished_at)} · {usd(r.cost_usd)}</span>
      </div>
      <Card title={`Messages (${data.messages.length})`}>
        <div className="table-wrap">
          <table className="data">
            <thead><tr><th>Message</th><th>Triage</th><th>Label</th><th>Conf</th><th>Decision</th><th>Reason</th><th>Cost</th></tr></thead>
            <tbody>
              {data.messages.map((m) => (
                <tr key={`${m.source}:${m.message_id}`}>
                  <td>
                    <Link to={`/traces/${enc(r.run_id)}/messages/${enc(m.message_id)}`}>{m.subject ?? m.message_id}</Link>
                    <div className="muted small">{m.from ?? (m.cached ? "" : "not cached")} {m.source === "seed" && <Pill>seed</Pill>}</div>
                  </td>
                  <td>{m.status}</td>
                  <td>{label(m.label)}</td>
                  <td>{m.confidence === null ? "" : m.confidence.toFixed(2)}</td>
                  <td>{m.decision ?? "–"}</td>
                  <td className="small">{m.reason}</td>
                  <td>{usd(m.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Card title={`Agent tasks (${data.tasks.length})`}>
        {data.tasks.length ? (
          <ul className="plain">
            {data.tasks.map((t) => (
              <li key={t.task_key} className="row">
                <Link to={`/traces/${enc(r.run_id)}/tasks/${enc(t.task_key)}`}>{t.task_key}</Link> {label(t.kind)} for {t.application ?? "?"}{" "}
                <Pill tone={t.state === "done" ? "good" : "warn"}>{t.state ?? "?"}</Pill>{" "}
                <span className="muted small">{t.llm_calls} LLM calls · {usd(t.cost_usd)} · {t.outcome}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">{r.dry_run ? "Dry runs never call the agent." : "No agent tasks in this run."}</p>
        )}
      </Card>
      {data.other_calls.length > 0 && (
        <Card title="Other LLM calls"><CallsTable calls={data.other_calls} /></Card>
      )}
    </div>
  );
}

function CallsTable({ calls }: { calls: LlmCall[] }) {
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr><th>#</th><th>Step</th><th>Model</th><th>In</th><th>Out</th><th>Cache r/w</th><th>Cost</th><th>Latency</th><th>Stop</th></tr></thead>
        <tbody>
          {calls.map((c) => <CallRow key={c.id} c={c} />)}
        </tbody>
      </table>
    </div>
  );
}

function CallRow({ c }: { c: LlmCall }) {
  return (
    <tr>
      <td>{c.id}</td>
      <td className="mono small">{c.step}</td>
      <td>{c.model}</td>
      <td>{c.input_tokens}</td>
      <td>{c.output_tokens}</td>
      <td>{c.cache_read_tokens}/{c.cache_write_tokens}</td>
      <td>{usd(c.cost_usd)}</td>
      <td>{c.latency_ms} ms</td>
      <td className="small">{c.error ? <span className="bad">{c.error.slice(0, 80)}</span> : c.stop_reason}</td>
    </tr>
  );
}

function ShowEmail({ messageId }: { messageId: string }) {
  const [body, setBody] = useState<MessageBody | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const toggle = () => {
    if (!open && !body)
      getJson<MessageBody>(`/api/messages/${enc(messageId)}/body`).then(setBody).catch((e: Error) => setErr(e.message));
    setOpen(!open);
  };
  return (
    <div className="show-email">
      <label className="switch">
        <input type="checkbox" checked={open} onChange={toggle} /> show email (from the local cache)
      </label>
      {open && err && <ErrorBox error={err} />}
      {open && body && (
        <div className="email">
          <div className="small"><strong>{body.subject}</strong> · {body.from} · {when(body.date)} <GmailLink href={body.gmail_link} /></div>
          <pre>{body.body ?? `(headers only cached) ${body.snippet}`}</pre>
        </div>
      )}
    </div>
  );
}

function Detail({ d }: { d: Record<string, unknown> }) {
  const rows = Object.entries(d).filter(([k, v]) => v !== null && v !== undefined && v !== "" && k !== "evidence" && k !== "evidence_failures");
  return (
    <dl className="kv small">
      {rows.map(([k, v]) => (
        <div key={k} className="kv-row">
          <dt>{label(k)}</dt>
          <dd>{typeof v === "object" ? <code>{JSON.stringify(v)}</code> : k === "confidence" && typeof v === "number" ? pct(v, 0) : String(v)}</dd>
        </div>
      ))}
    </dl>
  );
}

export function TraceMessagePage({ run, message }: { run: string; message: string }) {
  const { data, error } = useApi<TraceMessage>(`/api/traces/runs/${enc(run)}/messages/${enc(message)}`);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return (
    <div className="page">
      <p><Link to={`/traces/${enc(data.run_id)}`}>← Run {data.run_id}</Link></p>
      <h1>Message {data.message_id}</h1>
      <p className="muted small">Summaries and evidence quotes only. The email itself stays hidden unless you ask for it.</p>
      <ShowEmail messageId={data.message_id} />
      <ol className="steps">
        {data.steps.map((s, i) => (
          <li key={i} className={`step step-${s.kind}`}>
            <h3><span className="step-n">{i + 1}</span> {s.title}</h3>
            {s.kind === "triage" && <Evidence quotes={(s.detail.evidence as string[]) ?? []} failures={(s.detail.evidence_failures as string[]) ?? []} />}
            <Detail d={s.detail} />
          </li>
        ))}
      </ol>
    </div>
  );
}

function payloadText(p: unknown): string {
  if (typeof p === "string") return p;
  return JSON.stringify(p, null, 2);
}

export function TraceTaskPage({ run, task }: { run: string; task: string }) {
  const { data, error } = useApi<TraceTask>(`/api/traces/runs/${enc(run)}/tasks/${enc(task)}`);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const t = data.task;
  return (
    <div className="page">
      <p><Link to={`/traces/${enc(data.run_id)}`}>← Run {data.run_id}</Link></p>
      <div className="page-head">
        <h1>Task {data.task_key}</h1>
        {t && <Pill tone={t.state === "done" ? "good" : "warn"}>{t.state}</Pill>}
        {t?.application_id && <Link to={`/pipeline/${t.application_id}`}>{t.application}</Link>}
        <GmailLink href={t?.gmail_link ?? null} />
      </div>
      {data.prompt_summary && <p className="small">Prompt: {data.prompt_summary}</p>}
      <p className="small">
        {data.llm_calls.length} LLM calls · {data.totals.input_tokens} in / {data.totals.output_tokens} out tokens · {usd(data.totals.cost_usd)} ·{" "}
        {(data.totals.latency_ms / 1000).toFixed(1)} s
      </p>
      {t?.message_id && <ShowEmail messageId={t.message_id} />}
      <ol className="steps">
        {data.steps.map((s, i) => (
          <li key={i} className={`step step-${s.kind}${s.is_error ? " step-error" : ""}`}>
            <h3>
              <span className="step-n">{s.step}</span> {s.kind === "llm" ? "model turn" : s.kind.replace("_", " ")}
              {s.tool_name && <code> {s.tool_name}</code>}
              {s.is_error && <Pill tone="bad">error</Pill>}
              {s.draft_check && (
                <Pill tone={s.draft_check.passed ? "good" : "bad"}>draft checks {s.draft_check.passed ? "passed" : "rejected"}</Pill>
              )}
            </h3>
            {s.call && (
              <p className="small muted">
                {s.call.model} · {s.call.input_tokens} in / {s.call.output_tokens} out · {usd(s.call.cost_usd)} · {s.call.latency_ms} ms · {s.call.stop_reason}
              </p>
            )}
            {s.draft_check && s.draft_check.reasons.length > 0 && (
              <ul className="small bad">{s.draft_check.reasons.map((r, j) => <li key={j}>{r}</li>)}</ul>
            )}
            <pre className="payload">{payloadText(s.payload)}</pre>
          </li>
        ))}
      </ol>
      {data.final && (
        <Card title="Final decision">
          <p><Pill tone={data.final.state === "done" ? "good" : "warn"}>{data.final.state}</Pill> {data.final.outcome}</p>
        </Card>
      )}
    </div>
  );
}
