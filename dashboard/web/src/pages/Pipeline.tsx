import { useState } from "react";
import { postJson, type ApplicationDetail, type BulkAcceptResult, type Meta, type PipelineData } from "../api";
import { Card, Empty, ErrorBox, Evidence, GmailLink, Link, Loading, Pill } from "../components/common";
import { Kanban } from "../components/Kanban";
import { day, eventText, label, pct, when } from "../lib/format";
import { useApi } from "../lib/useApi";

export function PipelinePage() {
  const { data, error } = useApi<PipelineData>("/api/pipeline");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  if (data.empty) return <Empty>No applications yet: run <code>jobpilot seed</code> or <code>jobpilot run</code>.</Empty>;
  const total = data.applications.length;
  return (
    <div className="page">
      <div className="page-head">
        <h1>Pipeline</h1>
        <span className="muted">{total} applications</span>
      </div>
      <Kanban apps={data.applications} statuses={data.statuses} />
    </div>
  );
}

function AcceptAll({ appId, pending, onDone }: { appId: number; pending: number; onDone: () => void }) {
  const [domain, setDomain] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<BulkAcceptResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await postJson<BulkAcceptResult>(`/api/actions/applications/${appId}/accept-all`, domain ? { confirm_domain: domain } : {});
      setRes(r);
      if (!r.needs_domain) setDomain("");
      onDone();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const needs = res?.needs_domain;
  return (
    <div className="actions bulk">
      {needs && (
        <input aria-label="confirm domain" placeholder={`type ${needs} to confirm`} value={domain} onChange={(e) => setDomain(e.target.value)} />
      )}
      <button disabled={busy || (!needs && pending === 0) || (!!needs && domain.trim().toLowerCase() !== needs)} onClick={run}>
        {needs ? "Confirm domain and continue" : `Accept all ${pending} pending`}
      </button>
      <span className="muted small">oldest first, each through the normal accept checks</span>
      {res && (
        <p className="small">
          {res.accepted.length ? `Accepted ${res.accepted.map((i) => `#${i}`).join(", ")}. ` : ""}
          {res.also_applied.length ? `Also applied with the domain: ${res.also_applied.map((i) => `#${i}`).join(", ")}. ` : ""}
          {needs
            ? `Stopped at #${res.stopped_at}: it records ${needs} as the company's domain, so its verified mail will update this application. Type it to confirm.`
            : res.error
              ? `Stopped at #${res.stopped_at}: ${res.error}`
              : res.remaining
                ? `${res.remaining} still pending.`
                : "All done."}
        </p>
      )}
      {err && <span className="error-inline">{err}</span>}
    </div>
  );
}

export function ApplicationPage({ id, meta }: { id: string; meta?: Meta | null }) {
  const { data, error, reload } = useApi<ApplicationDetail>(`/api/applications/${encodeURIComponent(id)}`);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const a = data.application;
  const pending = data.suggestions.filter((s) => s.status === "pending").length;
  return (
    <div className="page">
      <p><Link to="/pipeline">← Pipeline</Link></p>
      <div className="page-head">
        <h1>
          {a.company} / {a.role}
        </h1>
        <Pill tone="accent">{a.status}</Pill>
        {data.unconfirmed && <Pill tone="warn">auto-created, unconfirmed</Pill>}
      </div>
      <dl className="kv">
        <dt>Domain</dt><dd>{a.company_domain ?? <span className="muted">none recorded</span>}</dd>
        <dt>Applied</dt><dd>{day(a.applied_at)}</dd>
        <dt>Last contact</dt><dd>{when(a.last_contact_at)}</dd>
        <dt>Next action</dt><dd>{a.next_action ? `${a.next_action} (due ${day(a.next_action_due)})` : "–"}</dd>
        <dt>Source</dt><dd>{a.source ?? "–"}</dd>
      </dl>
      <Card title="Timeline">
        {data.timeline.length ? (
          <ol className="timeline">
            {data.timeline.map((e) => (
              <li key={e.id}>
                <div className="tl-head">
                  <span className="tl-when">{when(e.occurred_at)}</span>
                  <strong title={e.event_type}>{eventText(e.event_type, e.text)}</strong>
                  {e.summary && <span> – {e.summary}</span>}
                  <GmailLink href={e.gmail_link} />
                </div>
                {e.triage && (
                  <div className="tl-body">
                    {e.triage.summary && <p>{e.triage.summary}</p>}
                    <p className="small">
                      triage <Pill tone="accent">{label(e.triage.label)}</Pill> confidence {pct(e.triage.confidence, 0)} · sender{" "}
                      {e.triage.sender_class ?? "?"} / auth {e.triage.sender_auth ?? "?"} · status {e.triage.status}
                    </p>
                    <Evidence quotes={e.triage.evidence} failures={e.triage.evidence_failures} />
                    <p className="small why">
                      <strong>Why the tracker changed:</strong> {e.triage.decision ?? "–"} — {e.triage.decision_reason ?? "no reason recorded"}
                    </p>
                  </div>
                )}
              </li>
            ))}
          </ol>
        ) : (
          <p className="muted">No events.</p>
        )}
      </Card>
      <div className="grid-2">
        <Card title="Suggestions">
          {!!meta?.allow_actions && data.suggestions.length > 0 && <AcceptAll appId={a.id} pending={pending} onDone={reload} />}
          {data.suggestions.length ? (
            <ul className="plain">
              {data.suggestions.map((s) => (
                <li key={s.id} className="row">
                  #{s.id} <Pill>{s.kind}</Pill> {s.change} <Pill tone={s.status === "pending" ? "warn" : "neutral"}>{s.status}</Pill>
                  <span className="muted small"> {s.reason}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">None.</p>
          )}
        </Card>
        <Card title="Drafts and agent tasks">
          <ul className="plain">
            {data.drafts.map((d) => (
              <li key={`d${d.id}`} className="row">
                {label(d.kind)} draft <Pill tone={d.state === "created" ? "good" : "warn"}>{d.state}</Pill> {day(d.created_at)} <GmailLink href={d.gmail_link} />
              </li>
            ))}
            {data.tasks.map((t) => (
              <li key={t.task_key} className="row">
                {t.run_id ? (
                  <Link to={`/traces/${encodeURIComponent(t.run_id)}/tasks/${encodeURIComponent(t.task_key)}`} title={t.task_key}>
                    {t.title ?? label(t.kind)} task
                  </Link>
                ) : (
                  <span title={t.task_key}>{t.title ?? label(t.kind)} task</span>
                )}{" "}
                <Pill tone={t.state === "done" ? "good" : "warn"}>{t.state}</Pill> <span className="muted small">{t.outcome}</span>
              </li>
            ))}
            {!data.drafts.length && !data.tasks.length && <li className="muted">None.</li>}
          </ul>
        </Card>
      </div>
    </div>
  );
}
