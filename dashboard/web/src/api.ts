// Typed client for the dashboard's JSON API (dashboard/server/jobpilot_dashboard/views.py).

export interface Meta {
  allow_actions: boolean;
  product_db: boolean;
  evals_db: boolean;
  monitor_tables: boolean;
  user_email: string | null;
  timezone: string;
  demo?: boolean;
  demo_as_of?: string | null;
}

export interface DigestItem {
  text: string;
  link: string | null;
}
export interface DigestSection {
  key: string;
  title: string;
  empty: string;
  items: DigestItem[];
}

export interface Suggestion {
  id: number;
  kind: string;
  status: string;
  application_id: number | null;
  target: string;
  label: string | null;
  change: string;
  domain: string | null;
  reason: string;
  created_at: string;
  decided_at: string | null;
  summary: string | null;
  evidence: string[];
  gmail_link: string | null;
}

export interface Application {
  id: number;
  company: string;
  role: string;
  status: string;
  company_domain: string | null;
  applied_at: string | null;
  last_contact_at: string | null;
  next_action: string | null;
  next_action_due: string | null;
  source: string | null;
  job_url: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
  latest_event?: string | null;
  latest_event_text?: string | null;
  latest_event_at?: string | null;
  pending_suggestions?: number;
  unconfirmed?: boolean;
}

export interface Health {
  latest_run: {
    run_id: string;
    command: string;
    status: string;
    dry_run: boolean;
    started_at: string;
    finished_at: string | null;
    cost_usd: number;
  } | null;
  queued_messages: number;
  dead_letters: number;
  drafts_needing_review: number;
  agent_tasks_needing_attention: number;
  llm_cost_7d: number;
  monitor_open: Record<string, number> | null;
}

export interface Today {
  empty: boolean;
  title?: string;
  generated_at?: string;
  hours?: number;
  sections: DigestSection[];
  suggestions: Suggestion[];
  to_confirm: Application[];
  health: Health | null;
  questions?: Question[];
  drafts?: DraftReady[];
  gmail_drafts_link?: string;
}

export interface Question {
  id: number;
  question: string;
  options: string[];
  why: string | null;
  application_id: number | null;
  target: string | null;
  created_at: string;
  gmail_link: string | null;
}

export interface DraftReady {
  id: number;
  application_id: number;
  target: string | null;
  kind: string;
  title: string;
  created_at: string;
  gmail_link: string | null;
}

export interface PipelineData {
  empty: boolean;
  statuses: string[];
  applications: Application[];
  counts: Record<string, number>;
}

export interface Triage {
  id: number;
  message_id: string;
  thread_id: string | null;
  status: string;
  skip_reason: string | null;
  sender_class: string | null;
  sender_auth: string | null;
  label: string | null;
  company: string | null;
  role: string | null;
  confidence: number | null;
  evidence: string[];
  evidence_failures: string[];
  action_needed: string | null;
  deadline: string | null;
  interview_at: string | null;
  summary: string | null;
  decision: string | null;
  decision_reason: string | null;
  application_id: number | null;
  action_state: string;
  message_date: string | null;
  gmail_link: string | null;
}

export interface TimelineEvent {
  id: number;
  event_type: string;
  text?: string;
  occurred_at: string;
  summary: string | null;
  message_id: string | null;
  thread_id: string | null;
  gmail_link: string | null;
  triage: Triage | null;
}

export interface ApplicationDetail {
  application: Application;
  unconfirmed: boolean;
  timeline: TimelineEvent[];
  suggestions: Suggestion[];
  drafts: { id: number; kind: string; thread_id: string | null; created_at: string; state: string; gmail_link: string | null }[];
  tasks: { task_key: string; kind: string; title?: string; state: string; attempts: number; outcome: string | null; run_id: string | null; updated_at: string }[];
}

export interface AutoApply {
  n: number;
  correct: number;
  precision: number | null;
  ci95: [number, number];
  target: number;
}

export interface EvalRun {
  id: string;
  suite: string;
  variant: string;
  dataset: string | null;
  dataset_kind?: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  n: number;
  k: number;
  mode: string | null;
  cost_usd: number;
  primary_metric: string | null;
  primary_value: number | null;
  auto_apply: AutoApply | null;
  n_errors: number | null;
}

export interface TaxonomyRow {
  category: string;
  description: string;
  count: number;
  case_ids: string[];
  model: string | null;
}

export interface EvalRunDetail {
  run: EvalRun;
  config: Record<string, unknown>;
  git_sha: string | null;
  headline: { metric: string; value: string; fraction: number | null }[];
  per_label: Record<string, { precision: number | null; recall: number | null; f1: number | null; support: number }> | null;
  confusion: { labels: string[]; matrix: number[][] } | null;
  failures: { key: string; case_id: string; trial: number; input: string; expected: string; actual: string; error: string | null; note: string | null }[];
  taxonomy: TaxonomyRow[];
}

export interface Comparison {
  metric: string;
  n: number;
  a: number;
  b: number;
  diff: number;
  ci: [number, number];
  p_value: number | null;
  mde: number;
  verdict: string;
  test: string;
  discordant: [number, number] | null;
  higher_is_better: boolean;
  improved: boolean;
}

export interface CompareData {
  suite: string;
  run_a: EvalRun;
  run_b: EvalRun;
  verdict: string;
  primary: Comparison;
  secondary: Comparison[];
  unpaired: Record<string, Record<string, unknown>>;
  only_in_one: number;
  datasets: [string, string];
  warnings: string[];
  header: string[];
  taxonomy: { a: TaxonomyRow[]; b: TaxonomyRow[] };
}

export interface Finding {
  id: number;
  detector: string;
  severity: string;
  status: string;
  run_id: string | null;
  message_id: string | null;
  task_id: string | null;
  summary: string;
  details: unknown;
  first_seen: string | null;
}
export interface Cluster {
  id: number;
  name: string;
  description: string;
  size: number;
  is_new: boolean;
  matched: string | null;
  status: string | null;
  examples: string[];
  created_at: string | null;
}
export interface MonitorData {
  findings_table: boolean;
  clusters_table: boolean;
  findings: Finding[];
  counts: Record<string, number>;
  trends: Record<string, number[]>;
  days: string[];
  clusters: Cluster[];
  metrics: Record<string, { at: string; value: number }[]>;
}

export interface TraceRunRow {
  run_id: string;
  command: string;
  dry_run: boolean;
  status: string;
  started_at: string;
  finished_at: string | null;
  stats: Record<string, unknown>;
  n_triage: number;
  cost_usd: number;
}

export interface LlmCall {
  id: number;
  step: string;
  role: string;
  model: string;
  mode: string;
  attempt: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: number;
  latency_ms: number;
  stop_reason: string | null;
  error: string | null;
  created_at: string;
}

export interface TraceRun {
  run: TraceRunRow;
  messages: { message_id: string; subject: string | null; from: string | null; cached: boolean; source: string; status: string; label: string | null; decision: string | null; confidence: number | null; cost_usd: number; reason: string | null }[];
  tasks: { task_key: string; kind: string | null; state: string | null; outcome: string | null; application: string | null; cost_usd: number; llm_calls: number }[];
  other_calls: LlmCall[];
}

export interface TraceStep {
  kind: string;
  title: string;
  detail: Record<string, unknown>;
}
export interface TraceMessage {
  run_id: string;
  message_id: string;
  triage: Triage;
  steps: TraceStep[];
}

export interface AgentStep {
  step: number;
  kind: string;
  tool_name: string | null;
  is_error: boolean;
  payload: unknown;
  created_at: string;
  call?: LlmCall;
  draft_check?: { passed: boolean; reasons: string[] } | null;
}
export interface TraceTask {
  run_id: string;
  task_key: string;
  task: { kind: string; state: string; attempts: number; outcome: string | null; draft_id: string | null; application: string | null; application_id: number | null; thread_id: string | null; message_id: string | null; gmail_link: string | null } | null;
  prompt_summary: string | null;
  llm_calls: LlmCall[];
  totals: { input_tokens: number; output_tokens: number; cost_usd: number; latency_ms: number };
  steps: AgentStep[];
  final: { state?: string; outcome?: string } | null;
}

export interface MessageBody {
  message_id: string;
  format: string;
  from: string;
  to: string[];
  subject: string;
  date: string;
  body: string | null;
  snippet: string;
  gmail_link: string | null;
}

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

async function parse<T>(r: Response): Promise<T> {
  let body: unknown = null;
  try {
    body = await r.json();
  } catch {
    /* not JSON */
  }
  if (!r.ok) {
    const msg = (body as { error?: string } | null)?.error ?? `HTTP ${r.status}`;
    throw new ApiError(msg, r.status);
  }
  return body as T;
}

export async function getJson<T>(url: string): Promise<T> {
  return parse<T>(await fetch(url, { credentials: "same-origin" }));
}

function csrfToken(): string {
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

export async function postJson<T>(url: string, body: unknown = {}): Promise<T> {
  return parse<T>(
    await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
      body: JSON.stringify(body),
    }),
  );
}

export interface BulkAcceptResult {
  ok: boolean;
  accepted: number[];
  also_applied: number[];
  stopped_at: number | null;
  needs_domain: string | null;
  error: string | null;
  remaining: number;
  application: Application;
}
