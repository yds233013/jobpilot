import { useState } from "react";
import { postJson, type DraftReady, type Health, type Meta, type Question, type Suggestion, type Today as TodayData } from "../api";
import { Card, Empty, ErrorBox, Evidence, GmailLink, Link, Loading, Pill } from "../components/common";
import { label, usd, when } from "../lib/format";
import { useApi } from "../lib/useApi";

function HealthCard({ h }: { h: Health }) {
  const r = h.latest_run;
  const monitor = h.monitor_open ? Object.entries(h.monitor_open) : [];
  const problems = h.dead_letters + h.drafts_needing_review + h.agent_tasks_needing_attention;
  return (
    <Card title="Health" extra={<Pill tone={problems || r?.status === "failed" ? "warn" : "good"}>{problems ? `${problems} to check` : "ok"}</Pill>}>
      <dl className="kv">
        <dt>Last run</dt>
        <dd>
          {r ? (
            <>
              <Link to={`/traces/${encodeURIComponent(r.run_id)}`}>{r.run_id}</Link> · {r.command}
              {r.dry_run ? " (dry run)" : ""} · <Pill tone={r.status === "ok" ? "good" : "warn"}>{r.status}</Pill> ·{" "}
              {when(r.started_at)} · {usd(r.cost_usd)}
            </>
          ) : (
            "no runs yet"
          )}
        </dd>
        <dt>Queue</dt>
        <dd>{h.queued_messages} waiting · {h.dead_letters} dead letters</dd>
        <dt>Drafts / agent</dt>
        <dd>{h.drafts_needing_review} drafts need review · {h.agent_tasks_needing_attention} agent tasks need attention</dd>
        <dt>LLM cost (7 days)</dt>
        <dd>{usd(h.llm_cost_7d)}</dd>
        <dt>Monitor</dt>
        <dd>
          {h.monitor_open === null ? (
            <span className="muted">not set up</span>
          ) : monitor.length ? (
            monitor.map(([sev, n]) => (
              <Pill key={sev} tone={sev === "alert" ? "bad" : sev === "warn" ? "warn" : "neutral"}>
                {n} {sev}
              </Pill>
            ))
          ) : (
            "no open findings"
          )}
        </dd>
      </dl>
    </Card>
  );
}

function SuggestionCard({ s, actions, onDone }: { s: Suggestion; actions: boolean; onDone: () => void }) {
  const [domain, setDomain] = useState("");
  const [noDomain, setNoDomain] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const act = async (verb: "accept" | "reject") => {
    setBusy(true);
    setErr(null);
    try {
      const body = verb === "accept" && s.domain ? (noDomain ? { no_domain: true } : { confirm_domain: domain }) : {};
      await postJson(`/api/actions/suggestions/${s.id}/${verb}`, body);
      onDone();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="sugg">
      <div className="sugg-head">
        <strong>#{s.id}</strong> <Pill>{s.kind}</Pill> {s.application_id ? <Link to={`/pipeline/${s.application_id}`}>{s.target}</Link> : s.target}
        {s.label && <Pill tone="accent">{label(s.label)}</Pill>}
        <GmailLink href={s.gmail_link} />
      </div>
      {s.summary && <p>{s.summary}</p>}
      <p className="muted small">
        {s.change && <>change: {s.change} · </>}why: {s.reason}
        {s.domain && <> · records domain <code>{s.domain}</code></>}
      </p>
      <Evidence quotes={s.evidence} />
      {actions && (
        <div className="actions">
          {s.domain && (
            <>
              <input aria-label="confirm domain" placeholder={`type ${s.domain} to confirm`} value={domain}
                disabled={noDomain} onChange={(e) => setDomain(e.target.value)} />
              <label className="small">
                <input type="checkbox" checked={noDomain} onChange={(e) => setNoDomain(e.target.checked)} /> don't record it
              </label>
            </>
          )}
          <button disabled={busy || (!!s.domain && !noDomain && domain.trim().toLowerCase() !== s.domain)} onClick={() => act("accept")}>
            Accept
          </button>
          <button className="secondary" disabled={busy} onClick={() => act("reject")}>
            Reject
          </button>
          {err && <span className="error-inline">{err}</span>}
        </div>
      )}
    </li>
  );
}

function QuestionItem({ q, actions, onDone }: { q: Question; actions: boolean; onDone: () => void }) {
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const send = async (body: { answer?: string; cancel?: boolean }) => {
    setBusy(true);
    setErr(null);
    try {
      await postJson(`/api/actions/questions/${q.id}/answer`, body);
      onDone();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="sugg">
      <div className="sugg-head">
        <strong>#{q.id}</strong> {q.application_id && q.target ? <Link to={`/pipeline/${q.application_id}`}>{q.target}</Link> : q.target}
        <GmailLink href={q.gmail_link} />
      </div>
      <p>{q.question}</p>
      {q.why && <p className="muted small">why: {q.why}</p>}
      {actions ? (
        <div className="actions">
          {q.options.map((o) => (
            <button key={o} className="secondary" disabled={busy} onClick={() => setAnswer(o)}>
              {o}
            </button>
          ))}
          <input aria-label="your answer" placeholder="your answer" value={answer} onChange={(e) => setAnswer(e.target.value)} />
          <button disabled={busy || !answer.trim()} onClick={() => send({ answer })}>
            Answer
          </button>
          <button className="secondary" disabled={busy} onClick={() => send({ cancel: true })} title="No draft for this one">
            Skip
          </button>
          {err && <span className="error-inline">{err}</span>}
        </div>
      ) : (
        <p className="small">
          {q.options.map((o) => (
            <Pill key={o}>{o}</Pill>
          ))}{" "}
          <span className="muted">
            answer with <code>jobpilot answer {q.id} "…"</code>
          </span>
        </p>
      )}
    </li>
  );
}

function QuestionsCard({ items, actions, onDone }: { items: Question[]; actions: boolean; onDone: () => void }) {
  return (
    <Card title={<>Questions for you {items.length > 0 && <Pill tone="warn">{items.length}</Pill>}</>}>
      {items.length ? (
        <>
          <p className="muted small">A reply is waiting on your answer; the next run drafts it.</p>
          <ul className="plain">
            {items.map((q) => (
              <QuestionItem key={q.id} q={q} actions={actions} onDone={onDone} />
            ))}
          </ul>
        </>
      ) : (
        <p className="muted">No questions.</p>
      )}
    </Card>
  );
}

function DraftsCard({ items, folder }: { items: DraftReady[]; folder?: string }) {
  return (
    <Card
      title={<>Drafts ready in Gmail {items.length > 0 && <Pill tone="good">{items.length}</Pill>}</>}
      extra={folder ? <GmailLink href={folder}>all drafts</GmailLink> : undefined}
    >
      {items.length ? (
        <ul className="digest">
          {items.map((d) => (
            <li key={d.id}>
              <strong>{d.title}</strong> · {d.target ? <Link to={`/pipeline/${d.application_id}`}>{d.target}</Link> : "?"}{" "}
              <span className="muted small">{when(d.created_at)}</span> <GmailLink href={d.gmail_link} />
            </li>
          ))}
          <li className="muted small">Review and send them yourself: JobPilot never sends.</li>
        </ul>
      ) : (
        <p className="muted">No new drafts.</p>
      )}
    </Card>
  );
}

function ConfirmButton({ id, onDone }: { id: number; onDone: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  return (
    <>
      <button
        onClick={() =>
          postJson(`/api/actions/applications/${id}/confirm`)
            .then(onDone)
            .catch((e: Error) => setErr(e.message))
        }
      >
        Confirm
      </button>
      {err && <span className="error-inline">{err}</span>}
    </>
  );
}

export function TodayPage({ meta }: { meta: Meta | null }) {
  const [hours, setHours] = useState(24);
  const { data, error, loading, reload } = useApi<TodayData>(`/api/today?hours=${hours}`);
  const actions = !!meta?.allow_actions;
  if (error) return <ErrorBox error={error} />;
  if (!data) return loading ? <Loading /> : null;
  if (data.empty)
    return <Empty>No JobPilot database yet. Run <code>jobpilot run</code> (or <code>jobpilot seed</code>) first.</Empty>;
  const sections = data.sections.filter((s) => !["suggestions", "to_confirm", "run", "questions", "drafts"].includes(s.key));
  return (
    <div className="page">
      <div className="page-head">
        <h1>{data.title}</h1>
        <label className="small">
          look back{" "}
          <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
            <option value={24}>24 hours</option>
            <option value={72}>3 days</option>
            <option value={168}>7 days</option>
          </select>
        </label>
      </div>
      {!actions && <p className="muted small">Read-only. Start with <code>jobpilot dashboard --allow-actions</code> to accept suggestions and answer questions here.</p>}
      <div className="grid-2">
        {sections.slice(0, 1).map((s) => (
          <DigestCard key={s.key} title={s.title} items={s.items} empty={s.empty} tone="warn" />
        ))}
        {data.health && <HealthCard h={data.health} />}
      </div>
      <div className="grid-2">
        <QuestionsCard items={data.questions ?? []} actions={actions} onDone={reload} />
        <DraftsCard items={data.drafts ?? []} folder={data.gmail_drafts_link} />
      </div>
      <Card title={`Suggestions needing confirmation (${data.suggestions.length})`}>
        {data.suggestions.length ? (
          <ul className="plain">
            {data.suggestions.map((s) => (
              <SuggestionCard key={s.id} s={s} actions={actions} onDone={reload} />
            ))}
          </ul>
        ) : (
          <p className="muted">No pending suggestions.</p>
        )}
      </Card>
      {!!data.to_confirm.length && (
        <Card title="New applications to confirm">
          <ul className="plain">
            {data.to_confirm.map((a) => (
              <li key={a.id} className="row">
                <Link to={`/pipeline/${a.id}`}>
                  #{a.id} {a.company} / {a.role}
                </Link>{" "}
                <Pill>{a.status}</Pill> <span className="muted small">created automatically; nothing is drafted until you confirm</span>
                {actions && <ConfirmButton id={a.id} onDone={reload} />}
              </li>
            ))}
          </ul>
        </Card>
      )}
      <div className="grid-2">
        {sections.slice(1).map((s) => (
          <DigestCard key={s.key} title={s.title} items={s.items} empty={s.empty} />
        ))}
      </div>
    </div>
  );
}

function DigestCard({ title, items, empty, tone }: { title: string; items: { text: string; link: string | null }[]; empty: string; tone?: string }) {
  return (
    <Card title={<>{title} {items.length > 0 && <Pill tone={tone ?? "neutral"}>{items.length}</Pill>}</>}>
      {items.length ? (
        <ul className="digest">
          {items.map((it, i) => (
            <li key={i}>
              {it.text} <GmailLink href={it.link} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">{empty}</p>
      )}
    </Card>
  );
}
