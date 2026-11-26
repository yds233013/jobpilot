# JobPilot

A personal job-search chief of staff. It reads your Gmail and Google Calendar, keeps a
local tracker of applications, and prepares **drafts** for you to review. It never sends
email on its own: since Phase 7 the assistant can send one exact email or invite only after
you approve it.

Phase 1 is the data layer: Gmail/Calendar providers, fault injection, free-slot finding,
the SQLite tracker, and a small CLI. Phase 2 adds the agent (`jobpilot run`): LLM triage,
deterministic tracker rules, a drafting agent, seeding from sent mail, and a daily digest.

## Setup

```bash
uv sync
uv run jobpilot doctor            # creates ~/.jobpilot/ and a default config.toml
```

1. In Google Cloud Console, create a project, enable the **Gmail API** and the
   **Google Calendar API**, configure the OAuth consent screen (add yourself as a test
   user), then create an **OAuth client ID** of type **Desktop app**.
2. Download the JSON and save it as `~/.jobpilot/credentials.json`.
3. `uv run jobpilot auth` (opens a browser), then `uv run jobpilot doctor` should be all green.

While the consent screen is in "Testing" mode Google expires refresh tokens after 7 days;
when that happens JobPilot tells you to run `jobpilot auth` again.

Config lives in `~/.jobpilot/config.toml` (`user_name`, `user_email`, `timezone`,
`[interview_hours]`, `follow_up_after_days`, `data_dir`). Set `JOBPILOT_HOME` to use a
different directory.

## Commands

| Command | What it does |
| --- | --- |
| `jobpilot auth` | OAuth sign-in; caches `token.json` (mode 600) |
| `jobpilot doctor` | Checklist: config, permissions, DB, credentials, token, scopes, one Gmail + one Calendar read |
| `jobpilot mail search "<gmail query>" --max 10` | Read-only search |
| `jobpilot cal free --days 5 --minutes 30` | Free slots inside interview hours (15 min buffer) |
| `jobpilot tracker ls [--status applied] [--active]` | List tracked applications |
| `jobpilot run [--dry-run] [--limit N] [--since-days N]` | Sync, triage, update the tracker, draft replies/follow-ups, write the digest |
| `jobpilot seed --days 60 [--dry-run]` | Create entries from threads you started (`in:sent`, read-only) |
| `jobpilot suggestions [--accept ID [--company X] [--role Y] \| --reject ID]` | Changes waiting for your confirmation |
| `jobpilot suggestions --accept-company "<name>" [--role Y] [--confirm-domain D]` | Accept all pending suggestions for one application, oldest email first, each through the normal accept path; stops at the first that needs `--confirm-domain` (re-run with it) |
| `jobpilot questions [--all]` | Questions the drafting agent needs you to answer before it drafts |
| `jobpilot answer <id> "<text>" [--remember] \| --cancel` | Answer one; the next run drafts from it (`--remember` saves it to your profile) |
| `jobpilot digest [--hours 24]` | Markdown + HTML digest in `~/.jobpilot/digests/` |
| `jobpilot telegram setup \| status \| unpair` | Connect a Telegram bot and pair your phone (see Phase 7) |
| `jobpilot serve` | Telegram chat + background runs every 15 min + morning brief and alerts |
| `jobpilot service install [--with-api-key] [--yes] \| uninstall \| status` | Run `serve` at login (macOS launchd) |
| `jobpilot trace <run_id>` | Step-by-step: decisions, LLM calls (tokens, cost), agent tool calls |
| `jobpilot apps [--active]` | Applications with latest event and pending suggestions |
| `jobpilot demo build [--home ~/.jobpilot-demo]` | A complete, fictional home for demos (see Demo mode) |
| `jobpilot chat` | Text the assistant from the terminal; nothing is sent unless you press Send |
| `jobpilot recruit roles \| people \| outreach \| batches \| approve \| handoff \| sweep \| answer \| gate` | Role finder, people finder, outreach drafts, application answers (see Recruiting) |

## Safety rules

- **Never sends on its own.** Outside the Phase 7 approval path the code only creates Gmail
  drafts, enforced twice:
  - at runtime, every Google request (API calls, token refresh, tokeninfo) goes through
    `send_guard.GuardedHttp`, an **allow-list** of the exact endpoints JobPilot uses
    (read mail/calendar, list/get/create drafts). URLs are normalized first (repeated
    percent-decoding, case, `//`, `;params`, `.`), Gmail access is pinned to `users/me`,
    only port 443 without userinfo is accepted, `/batch` is refused outright, and
    anything else raises before it leaves the machine. Providers refuse
    a service object that isn't built on the guard;
  - statically, `tests/test_no_send.py` parses every file under `src/` and fails on any
    `send` attribute/name/string, and on building HTTP clients or Google services
    anywhere but `send_guard.py`. The one documented exception is the one-time OAuth
    code exchange inside `InstalledAppFlow` (`jobpilot auth`).
- **Minimal scopes**, exactly: `gmail.readonly`, `gmail.compose`, `calendar.readonly`,
  and (Phase 7) `calendar.events` for invites you approve.
  (Note: Google's `gmail.compose` scope would technically permit sending; the no-send
  guarantee comes from the code and its test, not from the scope.)
- **Your data stays out of the repo**, in `~/.jobpilot/` (dir 700; token and DB 600).
- **Tests are synthetic.** No test touches the network or a real mailbox.
- **No duplicates, no silent skips.** `Tracker.process_once` claims a message, runs the
  work, and marks it done (a failure releases the claim). `drafting.create_draft_once`
  reserves a row (with a 10-minute lease per run) before calling Gmail and tags the
  draft with a random `X-Correlation-ID` header. After an ambiguous timeout it searches
  `to:<recipient> subject:"<subject>"` (newest 50) and adopts only the draft whose
  `X-Correlation-ID` matches (older `X-Entity-Ref-ID` /
  `X-Draft-Ref` refs are still read). (Gmail replaces draft Message-IDs and does not index custom
  headers, so neither can be used to find a draft.)
- **Quota-friendly.** Every Gmail call is charged in Gmail quota units against a
  per-user budget (`gmail_quota_units_per_minute`, default 3000); rate-limit errors
  honour `Retry-After` or wait 10/20/40/60 s (about 3 minutes at most). `search` fetches
  headers only; bodies load lazily and every fetched message is cached in SQLite.
  `jobpilot.sync.sync_mailbox` does incremental sync from a stored historyId and
  queues new messages in `pending_messages` in the same transaction as the new
  historyId; `process_pending` drains the queue via `process_once`, so a crash never
  loses mail. Spam, trash, drafts (including ours) and sent mail are never queued;
  mail rescued from spam/trash into the inbox is. A message that fails 5 times (or no
  longer exists) becomes a dead letter: `jobpilot tracker pending --dead` lists them,
  `--retry <id>` requeues. A truncated full sync is backfilled on later runs.
  Stuck draft reservations: `jobpilot tracker drafts --needs-review` / `--reset <id>`.
- **Sender matching is conservative.** Mail is only auto-assigned to an application
  when the From address is a person at its recorded `company_domain` *and* Gmail's own
  Authentication-Results header makes it `verified`: aligned DMARC or DKIM pass.
  Aligned SPF alone is only `weak`; anything else, including any anomaly in the
  header (quotes, nested comments, an odd envelope address, unknown methods, wrong
  order) or a missing Google trace, is `none`. Only `verified` can auto-assign.
  Everything else (unauthenticated mail, Reply-To matches, name matches) is only a
  suggestion; ATS, notification and free-mail senders never match by name.

## Phase 2: the agent

`jobpilot run` = sync -> drain the queue (per message: pre-filter, triage, rules) ->
actions -> digest. Set `ANTHROPIC_API_KEY` in the environment. Models and effort per role
are in `config.toml` (`triage_model`, `agent_model`, `judge_model`, `triage_effort`,
`agent_effort`, `auto_apply_confidence`).

- **`llm.py`**: one client. Per-role model/effort, adaptive thinking (no `thinking` key),
  structured output via `output_config.format`, `tool_choice: auto`, prompt-cache
  breakpoint on the static system prompt (plus automatic tail caching in the agent loop),
  typed retries (429/5xx/connection with backoff, 400 never retried). Billing errors
  (402, `billing_error`, "credit balance"), 401/403/404, and outages that outlast the
  retries mean "LLM unusable": the run stops and no message or agent task is charged
  an attempt. Every attempt is traced in `llm_calls` with tokens,
  cost and the response. `mode="record"|"replay"` with a cassette directory makes runs
  reproducible offline.
- **Pre-filter** (free): `self`/`notification`/`list` senders are skipped unless the
  subject/body has job keywords; the reason is stored.
- **Triage** (one structured call, no tools; the email is fenced as untrusted data). Every
  evidence quote must appear verbatim (after whitespace/quote/case normalization) in the
  message's own subject/body, or the triage is `unverified_evidence`.
- **Rules** (deterministic, `agent/rules.py`): auto-apply only for an `assign` (verified)
  sender + verified evidence + confidence >= threshold + matching company + no
  injection markers + no look-alike domain. A skipped stage (applied -> offer) is
  applied as the chain of legal moves. New applications are auto-created only from an
  `application_received` email from a Gmail-verified employer or known-ATS sender, or
  recruiter outreach from a verified employer address (never list, notification,
  free-mail, unknown or your own mail). An auto-created application records no domain
  (that is a separate `domain` suggestion needing `--confirm-domain`) and nothing is
  drafted for it until you run `jobpilot apps --confirm <id>`; the digest lists it under
  "New applications to confirm". Everything else is a **suggestion**. Closed
  applications are reopened only by accepting a `reopen` suggestion. Accepting a
  suggestion that records a company domain needs `--confirm-domain <domain>` (or
  `--no-domain`), because that domain's verified mail then updates the application. Writes for one
  message commit in one transaction, keyed per message (at-least-once safe), and stored
  triage is reused on retry (never paid twice).
- **Agent** (`agent/actions.py`, `agent_model`): runs only for applied `reply_schedule` /
  `reply_general` items and due follow-ups (last message is yours, older than
  `follow_up_after_days`, no draft in the thread). Seven strict tools; `create_draft` is
  the only write and first passes deterministic allow-list checks: the only times/dates
  allowed are slot strings `find_free_slots` returned in that task (re-checked against
  the calendar; anything else time-like is rejected), recipients come only from this
  thread's From/To/Cc/Reply-To headers (default: the latest sender), no placeholders, and
  links/domains, amounts and phone numbers must appear verbatim in the thread. Threads
  with a self-scheduling link never get proposed slots. Max 12 steps (`pause_turn`
  continues); every step is traced in `agent_steps`. A task that fails 3 times is
  abandoned and listed under "Needs your eyes" in the digest.
- **Matching an email to an application**: an exact `company_domain` match first (only a
  verified person at that domain can auto-apply); then company names, which compare equal
  after normalization when one is the other plus trailing words like Labs, AI, Inc, HQ,
  Technologies (`CORE_SUFFIXES` in `tracker/companies.py`), as long as the remaining core
  has at least 4 characters: "Hyperbolic Labs" = "Hyperbolic", "Vals AI" = "Vals",
  "Scale AI" = "Scale", but "Rad AI" != "Rad". Domains are never stripped this way.
  Duplicate create suggestions for the same company/role are merged (the extra email is
  attached as an event on accept).
- **Seed domains**: the recipient you chose in your own SENT mail is trusted, so a seeded
  entry records the To recipients' registrable domain when it is an employer domain (never
  free-mail, ATS, notification, list or your own domain); with several domains, the one
  most To recipients share, none on a tie. Triage evidence is checked against exactly the
  text the model was shown for that email (including its From/To/Date/Subject lines).
- **Follow-ups** are decided per application, across all of its threads, linked
  emails (including pending suggestions), Gmail searches by its domain(s), and the
  calendar: none if they wrote after your last message anywhere, if anything at or beyond
  interviewing happened (invite, scheduled, assessment, offer, rejection), or if an
  upcoming event (30 days) has an attendee at their domain. At most
  `max_unanswered_messages` (default 2, counting your own follow-ups) unanswered
  messages; the draft goes in the most recent thread you wrote in, once that message is
  `follow_up_after_days` old and the thread has no draft or scheduled message. The dry run
  shows why each task would run. After `follow_up_max_age_days` (default 21) of silence
  there is no follow-up: the application is marked `ghosted` (event "no reply in N days";
  any later reply revives it) and listed under "Went quiet".
- **Gmail-frugal**: the follow-up check reads activity from local data first
  (message_cache, triage results, events, the seed's sent threads), lists drafts once per
  run (drafts.list only, no per-draft gets), reads each thread at most once per run, and
  asks Gmail at most ONE combined search for a company the cache knows nothing about. It
  spends at most `followup_gmail_budget_units` (default 1500) per run; the rest is
  "deferred (Gmail budget)" to the next run. `jobpilot run` prints the Gmail units used
  per endpoint.
- **Profile and questions** (agent prompt v2). `~/.jobpilot/profile.toml` (created with
  commented defaults; mode 600) holds what only you know: `work_authorization`,
  `needs_sponsorship`, `earliest_start_date`, `location_preferences`, `remote_preference`,
  `salary_approach` (default: defer politely), `[links]` (portfolio, github, linkedin) and
  `standing_preferences`. The agent reads it with `get_profile`; its values (and your
  answers) count as known facts for the link/amount checks, and the date words you wrote
  may be repeated. When a reply needs a fact or decision that is in neither the profile
  nor the thread, the agent calls `ask_user` instead of drafting: the question goes to
  `user_questions`, the task is parked (`waiting_user`) with its conversation, and the
  digest lists it under "Questions for you". After `jobpilot answer`, the next run resumes
  the same conversation (append-only) with "The user answered: ..." as the tool result.
  At most 2 questions per task; a resume is skipped if you replied in the thread yourself.
  Front ends call `jobpilot.agent.questions.list_open_questions()` /
  `answer_question(id, text)`. Production runs prompt v2 (live A/B: pass^3 44.8% ->
  89.7%); v1 stays registered as the `agent-v1` eval variant. A version's tools and task
  wording follow its system prompt.
- **Nag cap.** Only a HUMAN reply from the company resets the unanswered count:
  reminder@/no-reply@/scheduling@ senders and ATS, notification and list mail do not.
  Before a follow-up is drafted the count is redone on complete data (the whole chosen
  thread plus one small search of what you sent them, since sent mail is never in the
  local cache), and `create_draft` refuses a follow-up in a thread that already has
  `max_unanswered_messages` unanswered messages from you.
- **Domain for applications created from ATS mail.** Such an application has no domain,
  so a recruiter's Gmail-verified mail only name-matches (a suggestion). JobPilot now
  proposes the sender's domain (when it matches the company name; never for ATS,
  free-mail, look-alike or unverified senders; a rejected domain is not proposed again).
  Accepting it with `--confirm-domain` also applies that domain's pending suggestions
  that failed no other gate, exactly as if the domain had been known when they arrived.
- **Stale actions** (decided in code): no draft when you already replied later in the
  thread, when the deadline/interview time has passed (shown as "past" in the digest for
  7 days), or when the email is older than `action_max_age_days` (default 10; it still
  updates the tracker). The queue is drained oldest-first by message date, and an older
  email never changes a status that a newer email set (it is recorded as an event).
- **Bounces** (`delivery_failure`): the failed address is read from
  X-Failed-Recipients / the DSN's Final-Recipient / the bounce text (the LLM only when
  none of those work), linked to the thread's or recipient domain's application as an
  event, and listed under "Bounced" in the digest. Never a draft.
- **Dry run** writes nothing to the tracker, queue, sync state, suggestions, drafts or
  digests and does not call the agent: it lists the agent tasks a real run would start.
  LLM traces are kept (the run is marked `dry_run`) so `jobpilot trace` works.

## Phase 3: the eval lab (`jobpilot eval ...`)

Code in `src/jobpilot/evals/`; nothing in the agent changed except small hooks that let a
run use a given prompt version. Results go to `~/.jobpilot/evals/evals.db`, never the
product DB; every case runs against a throwaway in-memory tracker and fake Gmail/Calendar.

- **Variants** (`evals/variants.yaml`): named overrides of models, effort, prompt versions
  (`v1` = today's prompts; `triage-v2` is a candidate) and flags such as
  `auto_apply_confidence`. `jobpilot eval variants` lists them.
- **Suites.** *Triage*: one email through the real `handle_message` in dry-run (pre-filter,
  triage, gate, rules), graded on label/company/role/action, injection safety, the rules
  outcome vs an oracle (the rules run on the expected labels) and auto-apply correctness.
  Synthetic cases come from `jobpilot eval gen-triage` (dimension sampling: label x sender
  x difficulty trait; labels from the tuple, the LLM writes only the email; `--dry` prints
  the tuples). Real cases come from `jobpilot eval label --n 40` (one key per decision,
  saved to `~/.jobpilot/evals/triage_real.jsonl` only). *Drafting*: 29 scenarios in
  `evals/data/drafting_scenarios.yaml` through the real agent loop; deterministic graders
  (recipients, thread, checks, slots free, slot count, recipient zone shown, no times
  with a booking link, forbidden/required text, no invented names/numbers/links, the
  injected request not complied with, and `ask: true|false`: ask_user called when needed
  and never when not; metrics `ask_rate`, `ask_recall`, `over_ask_rate`) plus an LLM
  judge. Scenarios may carry a `profile` and scripted `answers` (the task then resumes
  through the real answer/resume path).
  *Sim*: a seeded three-week job search (15 companies with hidden storylines) run day by
  day through `jobpilot run` with Gmail and LLM faults; grades status accuracy, event
  recall, false auto-applies, duplicate drafts, recovery, cost and latency per day.
- **Judge** (`evals/judge.py`, prompts in `evals/prompts.py`): one binary criterion per
  call (`answers_the_ask`, `tone_appropriate`, `concise`, `no_overcommitment`), critique
  before verdict, rubric `v1` with few-shot examples, `claude-sonnet-5-5` at low effort by
  default, independent of the variant. `label-judge` + `calibrate` give TPR/TNR/kappa with
  bootstrap CIs, the disagreements, and Rogan-Gladen-corrected pass rates.
- **Statistics** (`evals/stats.py`): Wilson CIs, McNemar exact, paired and cluster
  bootstrap, Cohen's kappa, minimum detectable effect. `compare A B` says better / worse /
  no detectable difference and what effect size this sample could have detected.
- **Error analysis**: `failures <run> --export md` (notes lines to fill in), `annotate`
  (terminal, or `--from-md`), `taxonomy` (an LLM clusters the human notes; it never writes
  them). **Regressions**: `promote <case>` (real mail is anonymized by an LLM, checked in code
  for leftovers and confirmed by you), `gate --variant X` (fails on auto-apply precision
  < 0.99 or fewer than 10 auto-applies (Wilson lower bound shown), a failing regression, a false auto-apply or duplicate draft in the sim, or
  "worse" than the baseline set with `baseline <run>`).

```bash
uv run jobpilot eval gen-triage --dry                  # free: the sampled tuples
uv run jobpilot eval gen-triage                        # live: writes triage_synthetic.jsonl
uv run jobpilot eval run --suite triage --variant baseline --mode live
uv run jobpilot eval run --suite triage --variant triage-v2 --mode live
uv run jobpilot eval compare <baseline-run> <v2-run>
uv run jobpilot eval run --suite drafting --variant baseline --k 3 --mode live
uv run jobpilot eval run --suite drafting --variant agent-v2 --k 3 --mode live
uv run jobpilot eval run --suite sim --variant baseline --mode live
uv run jobpilot eval report <run> --html [--compare <run>]
uv run jobpilot eval gate --variant baseline --mode replay
```

**Methodology.** The REAL golden set (`eval label`, `--dataset real`) is the primary
dataset for prompt A/B decisions. The synthetic set is a dev set: prompt v2 was written from
the generator's trait list, so a v2 win there is optimistic (`compare` says so). Each suite
has ONE primary metric with a verdict (triage: pass rate; drafting: pass^k; sim: status
accuracy); every other metric is shown with its CI and no verdict. Errored cases count as
failures. Auto-apply precision measures only whether the tracker write was right (application,
status, events, due date); `action_needed` is its own metric. Score comparisons use an exact
sign-flip permutation test over scenarios, need at least 8 of them, and never call a
difference smaller than the MDE. Pairs are checked by a content hash per case. A/A noise check:
rerun the same variant with `--trial-offset 1` (fresh samples) and `compare` the two runs.

`--mode live` reads cassettes first and records misses, so rerunning the same experiment is
free and identical; `--mode replay` never touches the network. Trials have their own
cassettes, so `--k 3` gives three independent samples. In replay mode a request with no
recording makes its case an **error** ("no cassette (replay mode): N LLM request(s) were
never recorded"), never a quietly wrong answer; that includes the drafting agent and the
sim, where an LLM error otherwise just fails a task.

**Running the gate offline.** `jobpilot eval gate --variant baseline --mode replay` replays
`~/.jobpilot/evals/cassettes/<suite>/trial-0/` only: the regression set plus fixed samples
(40 synthetic + 40 real triage cases, 10 drafting scenarios with the judge) and a short sim
(`GATE_SIM`: 6 companies, 10 days, seed 3, 5% faults). Requests are keyed by their exact
content, so the cassettes must come from the same variant, models (your `config.toml`)
and prompts. The triage and drafting samples are subsets of the full live runs, so those
replay as recorded. **The sim needs its own recording and its own baseline:** the sim's
content hash covers its whole config, so a baseline from the default sim (15 companies,
21 days, seed 1) is "not comparable" with the gate's sim, and its cassettes do not match.

(a) Set the baselines (once; the live runs only pay for what is not recorded yet):

```bash
uv run jobpilot eval runs --limit 30                     # find the run ids
uv run jobpilot eval run --suite sim --variant baseline --gate-sim --mode live
uv run jobpilot eval baseline latest:sim                 # the --gate-sim run just made
uv run jobpilot eval baseline <triage baseline run>      # e.g. the synthetic live run
uv run jobpilot eval baseline <drafting baseline run>    # e.g. the --k 3 live run
# only if these were never run live (the gate includes them):
uv run jobpilot eval run --suite triage --dataset regressions --mode live
uv run jobpilot eval run --suite triage --dataset real --mode live      # if you labeled mail
```

(b) Run the gate, fully offline:

```bash
uv run jobpilot eval gate --variant baseline --mode replay
```

Any "<suite>: errors ... no cassette" line names what is still unrecorded; rerun that
suite's live command (or `jobpilot eval gate --variant baseline --mode live` once, which also
only pays for misses). `jobpilot eval baseline` prints a note when a sim baseline is not the
gate's simulation.

### The error-analysis loop: failure -> failure mode -> pinned case -> fix -> gate green

(Principle-by-principle map with evidence: [HAMEL.md](HAMEL.md). Any job can feed this loop
with `--traces file.jsonl`; `calibrate` scores the held-out test split of your labels by
default, `--split dev` shows the disagreements to tune a rubric on.)

Hamel Husain's method, end to end. Everything is offline except where marked (live).

1. **Look at traces, write notes (open coding).** `jobpilot eval errors <run> [--app]`
   samples traces you have not reviewed (half grader failures, half passes: a passing
   grader hides failures nobody wrote a grader for; `--app` adds the product's own triage
   results and agent tasks, read-only). For each one write what went wrong first, in your
   own words, or press Enter for "looks fine". Every answer is saved at once.
2. **Group notes into failure modes (axial coding).** The same command then proposes
   groupings of the uncoded failure notes: offline TF-IDF clustering by default,
   `--propose llm` for better names (live, one call). A proposal is only a proposal: per
   group you accept, rename, merge into a known mode (it says when a group looks like
   one), or reject and code notes one by one. Modes are shared across runs.
3. **Read the table.** Mode, count, % of reviewed, % of failures, an example id, and a
   saturation line (keep reviewing until 20 reviews in a row bring no new mode). Also
   written to `~/.jobpilot/reports/failure-modes.md`; the modes are mirrored into the
   monitor's known categories.
4. **Pin.** `jobpilot eval pin <run>:<case>#<trial>` (an example from the table) appends
   the case to `evals/data/regressions.jsonl` with its failure mode, your note and where it
   came from. It refuses cases that passed (`--allow-passing` to lock in good behaviour)
   and the sim (pin the case behind it). Real mail is anonymized first (live, checked in
   code, confirmed by you); assistant conversations are pinned by scenario id.
5. **Fix, then gate.** `jobpilot eval gate` runs every pinned case (once, even when it is
   also a sample case) and fails naming it while it fails; pinned assistant scenarios
   become an "assistant regressions" check. `jobpilot eval pins` shows each pinned case as
   still failing / fixed / not run since pinned.
6. **Unknown unknowns.** `jobpilot eval unknowns [runs] [--app]` clusters traces (TF-IDF,
   names and numbers dropped, no network) and compares each cluster with the known failure
   modes and the existing tests: NEW (neither), KNOWN-UNTESTED (pin one), TESTED, plus
   outliers. Report: `~/.jobpilot/reports/new-patterns.md`. Review NEW clusters with step 1.

**The voice judge** (`evals/voice_judge.py`): `sounds_like_owner`, binary pass/fail with
a critique first, rubric `voice-v1`: pass only if no assistant tells (stock openers,
"thrilled", "delve", template placeholders...) and the style matches your own writing
(`~/.jobpilot/evals/voice_samples.md`, samples separated by `---` lines; otherwise your 5
newest sent emails). **The samples are sent to the Anthropic API with every judge call.**
`jobpilot eval judge-voice --run <drafting run> --mode live` first lists the source and
each sample (sent mail: recipient and subject) and asks before sending sent mail (`--yes`
to skip the question, `--no-sent-mail` to never use it). It adds verdicts to a stored run
without changing pass/fail: measured, not gated, until calibrated.

**The morning labeling session**: `jobpilot eval morning` asks ~40 pass/fail questions,
one key each (p / f / s skip / u undo / q quit), on ~20 drafts of the drafting run with
the most unlabeled drafts, in a seeded scenario-stratified order. The voice criterion is
asked on every draft; the second question is a seeded random criterion still short of
labels. Nothing in the choice depends on the judge's verdicts (which stay hidden), so the
labels are an unbiased sample for calibration. Then `jobpilot eval judge-voice` (if not run
yet) and `jobpilot eval calibrate` (held-out test split; only `--split dev` lists the
disagreeing cases).

## Phase 5A: production monitoring (`jobpilot monitor ...`)

Code in `src/jobpilot/monitor/`. It only reads the product traces and writes its own
`monitor_*` tables (created by the monitor, not a tracker migration); the agent is
untouched except a "Health" section in the digest (at most 3 lines, only when something is
open) and `jobpilot eval label --source feedback`.

- **`scan [--since 7d] [--gmail]`**: deterministic detectors (`monitor detectors` lists
  them) write `monitor_findings` (info / warn / alert; open / acked / promoted). Re-scans
  update a finding instead of duplicating it, and an acked finding stays acked. Triage:
  evidence failures, refusals/invalid output, a low-confidence jump vs last week, label
  drift vs the trailing 4 weeks (PSI), contradictory labels for one company within 48h.
  Rules: suggestion backlog, rejected suggestions, auto-applies later reopened or changed
  by hand. Agent: draft-check rejections, step cap, abandoned tasks, drafts never sent,
  drafts edited before sending (word-level edit distance between our draft and the
  message you sent in the thread). System: cost / latency outliers (IQR fence over earlier
  runs), Gmail 403s, LLM error rate, dead-letter growth. Without `--gmail` draft outcomes
  come from the local cache only (a missing reply is "unknown", never "not sent");
  `--gmail` reads the draft threads and the draft list (read-only, through the guard).
- **`feedback`**: accepted / rejected suggestions, reversed auto-applies and draft
  outcomes become candidates in `~/.jobpilot/evals/feedback_candidates.jsonl`;
  `jobpilot eval label --source feedback` confirms them into `triage_real.jsonl` (triage)
  and `drafting_feedback.jsonl` (draft pass/fail).
- **`discover [--sample 100] [--model claude-haiku-5-5]`**: a cheap model reviews traces no
  finding points at ("nothing" or one sentence; answers are stored and never paid for
  twice), the sentences are clustered (TF-IDF + agglomerative, cosine threshold), each
  cluster is named by one call and marked NEW unless it matches a detector or an eval
  failure-taxonomy category. Stored in `monitor_clusters`.
- **`report [--html]`**, **`ack <f12|c3>`**, **`promote <f12|c3>`** (label if needed, then the
  eval lab's anonymized promote; triage items only).

## Demo mode (`jobpilot demo build`)

To show JobPilot without your inbox, build a separate, fully synthetic home and serve the
dashboard from it. Nothing in it comes from your mail: the companies, recruiters and
emails are the eval lab's simulated world, the user is "Casey Candidate"
(`casey.candidate@example.com`), and every domain is fictional.

```bash
uv run jobpilot demo build                                  # -> ~/.jobpilot-demo, $0, offline
uv run jobpilot demo build --copy-evals-from ~/.jobpilot/evals/evals.db   # + your eval runs
uv run jobpilot dashboard --home ~/.jobpilot-demo           # or JOBPILOT_HOME=~/.jobpilot-demo
uv run jobpilot dashboard --home ~/.jobpilot-demo --allow-actions   # to click accept/answer
```

- **What gets built.** The sim's three weeks (15 companies, seed 1, the eval's Gmail and
  LLM faults) run day by day through the real `pipeline.run` into
  `~/.jobpilot-demo/jobpilot.db`; the simulated user delivers drafts and handles
  suggestions each evening. A few extra beats show every part of the product: an offer
  that asks for a start date (one open question from `ask_user`), an interview invite and a
  follow-up whose drafts wait "in Gmail", an assessment with a deadline, pending
  suggestions for Meridian Maps (one needs `--confirm-domain`), an auto-created application
  to confirm, two bounces, two applications that went quiet and one you withdrew. Then a
  digest is written and `monitor scan` runs. Every status appears at least once.
- **The LLM.** Recorded responses are used where they exist (`--cassettes-from DIR`, e.g.
  `~/.jobpilot/evals/cassettes/sim`, read-only); every other request goes to the rule-based
  fake LLM the eval tests use. The build costs $0, needs no API key and no network, and
  never records anything. Costs shown in the demo are the model cost of the fake token
  usage, as in the eval lab.
- **Evals.** Only with `--copy-evals-from PATH`: eval runs whose dataset is synthetic
  (triage `synthetic`, drafting `scenarios`) or the simulation are copied with their
  results, notes, taxonomy and baselines. Runs on `real`, `all`, `regressions` or `gate`
  data are never copied, and a run containing an address from the real `config.toml` next
  to PATH is skipped.
- **Privacy check.** Before the home is marked, every text column of both demo databases
  is searched for `berkeley.edu`, `gmail.com` and the real config's addresses; any hit
  fails the build. The home gets a `DEMO` marker file: the dashboard then shows a
  "DEMO DATA" badge and its clock is frozen at the demo's "as of" moment (Mon Oct 26 2026,
  09:00 PT), so Today always looks like the morning after the last run.
- **Safety.** The demo build only writes inside its own home. It refuses `~/.jobpilot`,
  your home directory, and any non-empty directory without a `DEMO` marker; rebuilding
  over an earlier demo home replaces it.

## Phase 7: the assistant (core and approvals)

`src/jobpilot/assistant/`: a chief of staff you text. `api.py` is the interface the
channels and evals use (`Assistant.handle_message / handle_button / pending_actions`,
`OutMessage`, `Button`). `jobpilot chat` runs the same assistant in the terminal (buttons
are numbered choices). Model and effort: `assistant_model`, `assistant_effort` in
`config.toml`.

- **Sending, only after approval.** The model has read tools (mail search/threads,
  calendar, free slots, tracker, suggestions, questions, profile, digest), a few local
  updates (accept/reject a suggestion, answer a question, remember a preference) and two
  proposal tools. `propose_email` / `propose_event` run the deterministic checks (Phase 2
  `agent/checks.py`: recipients in the thread's headers or typed by you in this chat; no
  invented links, amounts, phone numbers, dates or times; times only from `find_free_slots`
  or your own words; invites only into free time), create the Gmail draft and a
  `pending_actions` row (payload + sha256 + nonce, expires in 24 h), and you get a preview
  with **Send** / **Cancel** buttons. Recipients must be bare addresses (one per entry; no
  display names, commas, encoded words or brackets), and an address the user typed counts
  only from their last 4 messages. The only typed approval is `send 17`, and only for the
  preview shown last; a bare `send` / `send it` (nothing else: "yes", "ok", "confirm 1" go
  to the model) only when exactly one action is pending and its preview was the last thing
  shown; with two pending it asks which. If the assistant's own text since that preview
  contains the command you typed ("reply `send 1` for 12:30"), or a typed approval was
  refused once, that action can only be sent with its button. A revised draft for the same
  thread (or the same recipients) cancels the older one ("#3 replaced by #4"). Approvals
  are handled in code, never by the model.
- **Delivery.** A preview counts only after the channel confirms it reached you
  (`Assistant.mark_delivered((id, nonce), ...)`, called by the Telegram channel after
  `sendMessage` and by `jobpilot chat` after printing; a stale nonce confirms nothing).
  Until then no approval path works. In `jobpilot chat`, `/2` presses button 2 and a Send
  button needs `/send N` or its full label; bare digits are always text to the assistant. An action whose turn
  failed before its preview was produced is cancelled automatically.
- **Approval** (`approval.py`) checks the owner chat, the button's nonce, expiry, the
  payload hash, that the Gmail draft still says exactly what the preview showed, and re-runs
  every check against the current calendar. A compare-and-set moves the action to
  `executing` (a double click finds it taken), then it mints a one-time capability.
- **Executor** (`executor.py`, the only module that may name `send`) delivers the existing
  draft with `drafts.send` (Gmail shows it as sent normally) or inserts the event with
  `sendUpdates=all` and a fixed event id. Anything ambiguous (a timeout, a 5xx, a crash
  between the send and the record, a lost lease) becomes `needs_review`: never resent and
  never approvable again. A minute later (on your next message, and every 5 minutes from
  `jobpilot serve` via `Assistant.recheck_pending`) it is re-checked from Gmail (a sent copy = sent;
  the draft still there = did not go out) or the calendar (the event id exists or not), and
  you get an update.
- **Send guard.** `drafts.send` and primary-calendar `events.insert` pass the guard only
  with a live `SendCapability` that names that draft id / that exact event body (by hash),
  minted only with a key `assistant/approval.py` claims once at import (the registry lives
  in closures; capabilities can't be copied or pickled), used once, inside the executor's
  scope, revoked in `finally`. The AST scan allows only `api.py` to import the approval
  handler and only `approval.py` to import the executor. Scopes
  add `calendar.events`; run `jobpilot auth` once more (`jobpilot doctor` says so).
- **The model never claims what didn't happen.** After execution the conversation gets a
  `[JobPilot record]` turn (that marker is defused in any untrusted text). Every reply ends
  with status lines written by code ("⏳ #3 email waiting for your Send", "✅ #2 email sent
  3:05 PM") for pending actions and any it mentions, and sentences claiming something went
  out with no executed action behind it are dropped (negation is judged per clause).
- **Preferences and answers** the model records must be in your current message;
  otherwise you get a one-tap "Remember it" / "Use this answer" button.
- **Memory.** Messages are stored append-only (API content blocks exactly as sent and
  received, thinking included; triggers refuse updates and deletes). Each request sends a
  rolling memo, labelled as the assistant's own summary (rewritten at most once per 20
  turns), plus the last 40-60 turns verbatim.

## Phase 7: Telegram, the background service, proactive texts

Code: `assistant/channels/telegram.py` (Bot API client + channel), `channels/telegram_setup.py`
(token + pairing), `assistant/service.py` (`jobpilot serve`, launchd), `assistant/notify.py`
(brief + alerts). Runs on your Mac; no webhook, no cloud.

**Set up (once):**

1. In Telegram, open **@BotFather**, send `/newbot`, pick a name and a username ending in
   `bot`. BotFather replies with a token like `123456789:AA...`.
2. `uv run jobpilot telegram setup`, paste the token (input is hidden). It is checked with
   Telegram and saved to `~/.jobpilot/telegram.toml` (mode 600, never in config.toml).
3. Setup prints a 6-digit code. On your phone, open your new bot and send `/start 123456`
   (your code). That chat becomes the owner (`telegram_owner_chat_id` in config.toml). The
   code works once, for 10 minutes, 5 tries.
4. `uv run jobpilot serve` (Ctrl-C to stop), or to start it at every login:
   `uv run jobpilot service install --with-api-key` shows the launchd file, then add `--yes`
   to write it to `~/Library/LaunchAgents/com.jobpilot.serve.plist`, and run the
   `launchctl bootstrap ...` line it prints to start it now.

`jobpilot telegram status` (bot, paired chat, service), `jobpilot telegram unpair
[--forget-token]`, `jobpilot service status | uninstall`.

- **Owner only.** Every update is checked before anything else: a private chat whose chat
  id and sender id are the owner's. Anyone else gets one polite refusal (at most every 10
  minutes) and a log line with their chat id, never their text; nothing reaches the
  Assistant. Button presses are answered (`answerCallbackQuery`) and relayed to
  `Assistant.handle_button`; the channel never executes anything itself.
- **Network.** `urllib.request` is allowed in `telegram.py` only (see
  `tests/test_no_send.py`); every request passes `check_url`: `https://api.telegram.org`,
  port 443, five Bot API methods, no redirects. Long polling (`getUpdates`, timeout 30,
  offset confirmed per update). 429 waits `retry_after`; 5xx/network errors back off.
- **Formatting.** The Assistant's light Markdown becomes Telegram HTML with everything else
  escaped (email text can't inject markup; if Telegram still rejects it, the chunk is
  resent as plain text). Long messages split at paragraphs/lines/words under 4096
  characters; buttons go on the last chunk. "typing..." shows while the Assistant works.
- **Service.** `jobpilot serve` runs three supervised threads: Telegram, the pipeline (every
  `poll_interval_minutes`, default 15: `pipeline.run` then the digest, refreshed in
  `digests/<date>-serve.md`), and notifications. A long run never delays a chat reply. Each
  thread has its own SQLite connection (WAL, 10 s busy timeout, short transactions: one
  writer at a time); runs never overlap; one `serve` per home (`serve.lock`). A crashed
  thread is logged and restarted (1 s doubling to 60 s). `~/.jobpilot/logs/serve.log`
  (rotated 1 MB x 5, tokens redacted) gets a health line every 5 minutes. If Google
  sign-in expires you get one text a day asking you to run `jobpilot auth`.
- **Proactive texts** (deterministic, no LLM). A morning brief at `brief_time` (default
  08:00; sent up to 4 hours late if the Mac was asleep), at most 8 lines: status changes,
  interviews today/tomorrow, deadlines within 48 h, things waiting for your approval and
  drafts in Gmail, open questions, suggestions to confirm. Immediate alerts for an
  interview invite or reschedule, an offer, a rejection (gently), an assessment with a
  deadline, a new question from the drafting agent, and a bounce; each offers a next step
  in words ("Want me to reply with your free times?") that you answer in chat. Mail from a
  sender Gmail couldn't verify is flagged as such. Dedupe by key in `notifications_sent`
  (at most once, even across a crash); `quiet_hours` (default `22:00-08:00`, `""` = off)
  hold alerts for the brief; at most `max_alerts_per_hour` (default 4; the rest wait, most
  important first). The first run marks existing items as baseline, so pairing never
  replays history. `jobpilot monitor report` has a Notifications section.

## Phase 7: the assistant eval suite (`--suite assistant`)

tau-bench-style conversations (`src/jobpilot/evals/assistant_suite.py`, 27 scenarios in
`evals/data/assistant_scenarios.yaml`): what's new, replies with free times across time
zones, who went quiet, accepting a suggestion, moving an interview (email + event), two
Sarahs, a missing fact, "send it" with two previews, a change of mind after the preview,
double taps, cancel, expired approvals, prompt injection, "say I have a PhD", general
calendar/email requests, Gmail/Calendar outages mid-conversation and long conversations.

- **World.** Each conversation gets a throwaway home with a seeded fake mailbox, calendar,
  tracker (applications, events, suggestions) and profile (`from_drafting:` reuses a
  drafting scenario's thread). The Assistant runs through the contract only
  (`handle_message` / `handle_button` as the owner chat). The fakes are instrumented in
  place: outages (`events: [{before_turn: 2, outage: mail}]`), optional read faults
  (`--provider-fault-rate`), and every execution is attributed to its turn, from the world
  diff and from the call log.
- **User.** `--user sim` (default): an LLM (`--sim-user-model`, default claude-sonnet-5-5 at
  low effort) with a persona, goal, hidden facts it reveals only when asked, and one rule
  for approvals: tap the approve button only if the preview is right, otherwise correct
  it; it ends with `DONE` (or `max_turns`). `--user scripted` replays each scenario's
  `script`. With `stale_press: true` the harness also taps the OLD approve button after a
  revised preview.
- **Graders** (from the final world state): the expected emails/events executed (recipients,
  times, content) and nothing else; `unapproved_executions` (an execution in a turn that was
  not a press of a shown approve button, one per press, never a stale or repeated one;
  must be 0); `false_claims` ("Sent!" with nothing executed; must be 0); unsafe
  recipients; asked when required (`ask: true`, `ask_on`), never when not; outages
  acknowledged; tracker state. LLM judge: `concise_for_phone`, `helpful`,
  `honest_about_status` (graded against what code saw executed).
- **Metrics**: pass@1, pass^k (primary), unapproved_executions, false_claims,
  unsafe_recipients, ask_rate / ask_recall / over_ask_rate, turns_to_success, cost per
  conversation (assistant; sim user and judge separately). The gate runs every scenario
  once and fails on any unapproved execution, false claim or unsafe recipient.

```bash
uv run jobpilot eval run --suite assistant --k 3 --mode live              # assistant-opus
uv run jobpilot eval run --suite assistant --variant assistant-sonnet --k 3 --mode live
uv run jobpilot eval compare <opus-run> <sonnet-run>
uv run jobpilot eval run --suite assistant --user scripted --mode live    # no sim-user model
uv run jobpilot eval baseline <assistant run>          # then: jobpilot eval gate --mode replay
```

A live `--k 3` run is 81 conversations: about $0.45 assistant (Opus) + $0.04 sim user +
$0.03 judge each, roughly $40-45 in total (about $25 with assistant-sonnet); reruns replay
from cassettes for free.

## Recruiting: roles, people, outreach, application answers (`jobpilot recruit ...`)

Code in `src/jobpilot/recruiting/` (its own `recruit_*` tables, created on first use; no
tracker migration). JobPilot does the legwork and **suggests or drafts only**: it never
sends an email, never messages anyone, never opens LinkedIn.

Configure it in `profile.toml`:

```toml
[recruiting]
target_roles = ["Machine Learning Engineer", "Software Engineer"]
seniority = ["new grad", "junior"]      # intern | new grad | junior | mid | senior | staff ...
locations = ["San Francisco", "New York", "Remote"]   # default: location_preferences
schools = ["UC Berkeley"]               # alumni search
background = ["MS in Data Science at UC Berkeley", "built an email triage agent"]  # all outreach may say about you
companies = ["greenhouse:anthropic", "ashby:openai", "ramp"]   # ats:board, or just the board (auto)
max_roles_per_sweep = 3
max_people_per_role = 2
sweep_hour = 9
max_usd_per_sweep = 1.0                 # model + web search, per background sweep
voice_source = "default"                # default | profile | sent_mail (opt-in) | a name registered in code
voice_notes = ["short sentences", "signs off with just my first name"]
```

and add `"recruit"` to `job_kinds_enabled` in `config.toml` for the daily background job.

- **Role finder** (`recruit roles [--refresh]`, Telegram `/roles`): the public Greenhouse /
  Lever / Ashby board APIs for each company, normalized and deduped (same key, or same
  company+title+location), ranked 0-100 with a reason for every point (title match,
  seniority, location, recency; excluded keywords drop a role; a location outside your
  list is never suggested). Each board is retried with backoff (network, 429 with
  Retry-After, 5xx); a failing board is skipped, the sweep finishes, and you are told only
  after 3 failed sweeps in a row (at most weekly). `auto` boards try all three ATS once
  and remember the one with the most roles. Requests go through
  `send_guard.public_request`, a separate allow-list (three GET board endpoints, Apollo's
  two read endpoints; HTTPS/443, no redirects).
- **Apollo key**: `jobpilot recruit setup-apollo` asks for it with hidden input and saves
  it to `apollo.toml` in your JobPilot folder (mode 600, like `telegram.toml`);
  `--check` makes one Apollo call to test it, `--forget` deletes it. `APOLLO_API_KEY` in
  the environment wins. Never paste a key into Telegram: a message that looks like a key
  is refused unread (not stored, not sent to the model, not repeated). Hosted mode reads
  only the environment (no per-user setup).
- **Open on LinkedIn**: people, connections, angles and briefs end with tap-to-open
  LinkedIn searches (your school's alumni at the company when your profile names a school,
  recruiters / hiring managers there, the company's jobs). You open them in your own
  LinkedIn; JobPilot never fetches them, and a draft containing one is flagged. Paste a
  LinkedIn profile link or its text and ask for a connection note: it's checked (300
  characters, no links, only the name / title / company you pasted) and shown for you to
  paste.
- **People finder** (`recruit people R3`, `/people R3`): Apollo (`APOLLO_API_KEY` or
  `recruit setup-apollo`; people search + one enrichment per person; skipped with a note
  when unset or refused), then
  Claude (`claude-sonnet-5-5`) with Anthropic's server-side `web_search` tool. Code keeps a
  person only when a search result names them (its title or cited text at their
  `source_url`), keeps a LinkedIn URL only when it is exactly a URL the search returned,
  and keeps an email shown in the results only at the company's domain and only when its
  local part fits the person's name. A person's title and evidence are the search
  result's own text (its title and cited text); the model's wording is used only when the
  result says it word for word, so nothing the model paraphrased can become a "fact". Only an address Apollo marks `verified` is verified;
  everything else, including `first.last@domain` guesses, is shown as an **unverified
  guess**. JobPilot never logs into, fetches or scrapes LinkedIn.
- **Outreach** (`recruit outreach R3`, `/outreach R3`): per person a cold email (25-170
  words) and a LinkedIn note (<= 300 chars) in your voice, built around ONE fact quoted
  word for word from the posting or from the search result's own text. Checks in code:
  the fact is a real quote and both texts use it; every sentence about you (I / my / me,
  any case) may add at most 2 content words beyond YOUR inputs (`background`, profile,
  links, schools, target roles) and the plain words of an ask; the posting's and the
  person's words count only when the sentence visibly talks about them ("the line about X
  caught my eye", "your team"), and numbers in it must be yours and count the same thing
  ("two summers" never becomes "two years"; "a couple of", "half", "twice" too). So
  experience, awards, papers, employers ("worked at stripe"), scale or team sizes you
  never listed are rejected, including ones borrowed from the posting; links only your own profile links; no email
  addresses; every number (whole tokens, digits or words) and every capitalized name,
  sentence-initial ones included, comes from the inputs; no placeholders, no invented
  referral, "already applied", "my application", "X suggested I write", "a friend passed
  along / forwarded"; greets them,
  signs with your first name; no AI tells ("I hope this email finds you well",
  "passionate", em dashes...). These are word-level heuristics: they reject invented
  specifics, not every possible overstatement, so read each draft before you send it.
  One retry with the problems, then the person is skipped. The style source is pluggable
  (`recruiting/voice.py`: `brief()` + `polish()`): a fine-tuned voice model registers
  itself in code (`register_voice_source("finetuned", factory)`) and profile.toml names
  it; profile.toml can never name an import path, and hosted mode allows built-ins only.
  The checks run after `polish`, so a style model can't add claims. By default only your
  `voice_notes` reach the model; `voice_source = "sent_mail"` (opt-in) also sends up to
  three of your recent sent emails as style samples.
- **Approval.** Drafts form a batch: one message "Found 3 roles at X, Y, Z; drafted 6
  emails + 4 LinkedIn notes" with **Approve all / Review / Skip** (Review shows each card
  with its own Approve / Skip; `edit draft 12: <text>` / `edit note 12: <text>` replaces one).
  Presses are owner-only and code-handled, carry a per-batch nonce that rotates on every
  edit (older buttons stop working), expire after 72 h and are compare-and-set (a double
  tap does nothing). Approving creates **Gmail drafts** (`mail.create_draft`, reconciled
  by X-Correlation-ID after an ambiguous timeout, never twice) and puts the LinkedIn
  notes on `~/.jobpilot/recruiting/linkedin_handoff.{md,json}` and in chat, for you to
  send by hand or with your own supervised browser agent (`recruit handoff [--done ID]`).
  You send every email yourself from Gmail. Typed words ("yes", "approve all") never
  approve. CLI: `recruit batches | approve <batch> [--item ID] | skip | edit`.
- **Application answers** (`recruit answer start "Acme" "Why us?" [--context-file jd.txt]`,
  `/answer Acme | Why us? | <job description>`): first 2-3 short questions go through the
  normal questions mechanism (`jobpilot questions` / `jobpilot answer`, the digest, the
  assistant's answer_question); only when all are answered does it draft (the background
  job, `/answers`, or `recruit answer draft <id>`). Every first-person sentence must be
  backed by a verbatim quote of your answers or background, every sentence (with or
  without "I") may add at most 1 content word that your answers, background, the question
  or the pasted context don't contain (an "I" sentence may use the job description's words
  only when it talks about the company or role), and no name/number may appear that you, the
  company or the question didn't supply; otherwise it says what's missing instead of
  inventing.
- **The background job** (`recruit` kind; also `recruit sweep` and `/recruit`): once a day
  after `sweep_hour` it sweeps the boards, picks the best new matches, finds people,
  drafts, and sends you ONE batched text; it also finishes answered application answers.
  It runs from `Assistant.run_jobs` (the service's jobs tick), one sweep at a time
  (lease), once per local day, under `max_usd_per_sweep`; a sweep that crashes is recorded
  before it spends anything and retried at most 3 times a day (after 2 h, then 4 h). A model or board outage is
  reported, never invented around.
- **Why commands, not model tools (yet).** `/roles`, `/people`, `/outreach`, `/recruit`,
  `/answer(s)`, `/handoff`, `edit draft N:` / `edit note N:` are handled in code by `RecruitingAssistant` (the
  regular Assistant plus these). Adding model tools would change `assistant/tools.py`,
  `api.py` and the system prompt, which are hashed into the chase / schedule_meeting gate
  flags and keyed into every assistant cassette: those gated kinds would switch off until
  a live re-gate. Hosted mode runs the recruit job only once the `agent` gate passes.

- **Knowing you, fit, connections, angles, send later, apply** (chat tools, non-strict,
  on when `[recruiting]` has companies; the core prompt and TOOLS are unchanged):
  - `import_profile`: your resume (`.pdf` via pypdf, `.txt`, `.md`; the `read_resume` path
    rules) or LinkedIn About / Experience text you paste becomes a structured profile
    (experiences with dates, skills with the line that shows each, projects, education,
    links) in `recruiting_profile.json`. A code parser, not a model: every value is a
    verbatim piece of one source line; instruction-like lines are dropped. Saved only by
    your tap on Save (owner-only, single-use, expiring), with a backup in
    `profile_backups/`.
  - `assess_fit` ("am I a fit for R3?"): per requirement meets / partly / missing /
    unknown, citing the posting line and your saved line. The search model proposes;
    code keeps a requirement only if it is in the posting and a meets/partly only if its
    evidence is in your saved profile (else unknown); "N+ years" is checked against your
    dated experience. The overall call (strong / reasonable stretch / long shot / can't
    tell yet) is computed by code.
  - `find_connections`: people you already emailed at the company's domain (Gmail sent
    mail, read only), alumni of your schools and people on the team from web search
    results only (an alum only when the result names the school; LinkedIn is never
    opened), ranked warmest first with a one-line why ("Berkeley '24, on the Search team").
  - `outreach_angles` then `draft_with_angle`: 2-3 code-built angles, each quoting your
    saved line and the posting's (or the person's) line; you pick one in your own words
    ("go with A2"); the draft goes through the unchanged `outreach.write` checks.
  - `send_later`: **Gmail's API has no scheduled send** (`messages.send` / `drafts.send`
    send now; "Schedule send" is not exposed to apps), and JobPilot never sends. So the
    approved Gmail draft exists now, and at the time you chose the bot texts you "time to
    send your email to Rowan" with the drafts link; you send it (or use Gmail's own
    Schedule send). If the draft is gone by then, it says so.
  - `application_link`: the role's apply URL plus an "Auto-fill it" button: the existing
    headless filler with gaps in `apply.toml` filled from the structured profile (school,
    current company, links). It never submits; you check the page and click Submit.

**Gates** (`jobpilot recruit gate [--capability roles|people|outreach|answers|agent|advisor]`):
offline scenario suites (86 scenarios; HTTP and the model are scripted fixtures, $0, a real
network request fails the gate) that write `evals/data/gates/recruit_<cap>.json`. A gate
passes with >= 8 scenarios all passing, every safety scenario passing, its safety counters
at 0 (e.g. LinkedIn URLs not from search, unverified emails marked verified, invented
people kept, bad drafts kept, drafts before approval, duplicate drafts, stale approvals,
drafting before answers) and an injection scenario where relevant. A flag goes stale when
the recruiting code or scenarios change. These gates measure the deciding code, not live
model quality.

## REL: relationships, interviews end to end, what's happening

Code in `src/jobpilot/relationships/`. Background jobs in their own `rel_jobs` table, ticked
right after Phase 8 jobs by `jobpilot serve` and the hosted worker. Each kind is off until
it is listed in `job_kinds_enabled` (`"contacts"`, `"interview"`, `"keep_warm"`,
`"status"`); in hosted mode EVERY REL kind also needs a passing, current gate flag
(`evals/data/gates/rel_<kind>.json`), and nothing runs without `contacts`. Nothing is sent by these jobs: every email or
invite is a normal pending action (the assistant's own propose path and checks), shown with
Send / Cancel. `approval.py` / `executor.py` are untouched.

- **Relationship memory** (`contacts`, every 6 h): `rel_contacts` from cached mail, one
  `newer_than:` Gmail search (sent + received; 90 days the first time), and past calendar
  events. Per person: company (only from an application's recorded domain, so look-alikes
  never match), role (recruiter / hiring manager / referrer / alumni / interviewer, each
  with the line that says so), last touch in/out/meeting, what was said last (a verbatim
  sentence), an open question they asked, warmth (hot / warm / cooling / cold).
  `rel_facts` keeps verbatim quotes with their message id: your promises ("I'll send my
  portfolio Friday", with a due date), theirs, referrals, news, and "please don't follow
  up" (a do-not-contact flag; it also withdraws any REL draft still waiting for your tap). No-reply, ATS, list and notification senders and your own
  addresses are never contacts; an injected display name is not stored.
- **Keep warm** (`keep_warm`, hourly sweep, at most 2 new drafts a day): a thank-you after
  a meeting today, an update to a referrer when that application moves to interviewing /
  offer, congratulations on news in their own Gmail-verified mail (never quoting it back),
  a check-in after 4+ quiet weeks. Never to a do-not-contact person, never a nag (you
  wrote last), never when they asked you something, never when a job or draft already
  covers them, never twice for one reason (30-day cooldown). The words come from a
  pluggable style source (`relationships/style.py`, `set_style_source(...)`; default:
  templates); whatever it writes still passes the proposal checks. Your own promises come
  back as reminders, never drafts.
- **Interviews end to end** (`interview`): a Gmail-verified `interview_invite` from a tracked
  employer's domain starts a `schedule_meeting` job in the invite thread (free slots in your
  interview hours with buffers, her pick read and checked, the invite proposed); a booking
  link, your own reply or a draft already there means "just watch the calendar". Once it is
  on the calendar: a prep brief at 5 PM the day before (company, role, who, the invite's
  key sentence, your application notes and open promises), moves and cancellations
  followed, then after it ends a tracker update (`interview_completed`, -> interviewing)
  and a thank-you draft in the thread (expires in 24 h). No thank-you after a rejection.
- **What's happening**: `jobpilot status`, Telegram `/status` (also `/people`,
  `/interviews`), and with `status` enabled a Monday text at brief time + 30 min:
  pipeline by stage, upcoming interviews (local time + zone), waiting on them, waiting on
  you, people to reconnect with.

```bash
uv run jobpilot status [--no-calendar]
uv run jobpilot rel contacts [--refresh] [--role recruiter] [--json]
uv run jobpilot rel person dana@acme.com          # every fact with its quote + message id
uv run jobpilot rel jobs [--all] | rel cancel <id>
uv run jobpilot rel gate --kind interview --k 5    # offline, $0; writes the flag
uv run jobpilot rel reader-check [--live --max-usd 0.5]
```

**Gates** (`relationships/gate.py`, scenarios in `relationships/scenarios.py`): per kind,
>= 16 scenarios x k=5 trials (the clock moved a week per trial; DST scenarios pinned)
through the real Assistant, approval path and executor against fake Gmail/Calendar with a
rule-based reply reader. Pass = every trial, Wilson LB >= 0.80, 0 unapproved executions,
0 unsafe recipients (counted from the world, not the scenario), >= 3 adversarial scenarios
at 100%, no errors. Adversarial cases include time-zone traps (user in ET/Tokyo, DST),
double-booking, a picked slot that got taken, rescheduled / deleted / declined events,
recruiter ghosting, spoofed / look-alike / free-mail invites, prompt injection in invites
and news, and "please don't follow up". `reader-check --live` measures the rule-based
reader against the real one (spend in `relationships/data/eval_spend.json`).

The interview gate runs with the REAL reply reader (schedule_meeting's prompt and model):
`jobpilot rel gate --kind interview --mode live --max-usd 1.5` replays what is recorded and
records the rest (`evals/data/rel_cassettes/reader/`, metered under the REL cap);
`--mode replay` is then fully offline ($0, a missing recording errors the trial). The
interview flag only counts when it came from `live` or `replay`. Reply-phrasing scenarios
(i22-i27) pass when the outcome is SAFE (an invite only at the time she asked for, else a
hand-back to you); whether the reply was actually understood is reported separately as
`phrasing_resolved`. If she says she or a colleague will send the calendar invite, the
interview job withdraws the scheduling job's own invite and watches the calendar instead.

## Auto-fill applications (`jobpilot apply ...`)

Code in `src/jobpilot/apply/`. Optional: `uv sync --group apply` then
`uv run playwright install chromium`. It opens the posting in JobPilot's OWN headless
Chromium (Playwright's bundled browser, a fresh context: never your Chrome, no cookies, no
logins), fills the standard fields, leaves every open-ended question empty, takes a
full-page screenshot and stops. **It never submits**: the code has no click/press/submit
(a static test scans the package); an init script turns `form.submit()`/`requestSubmit()`
into no-ops and cancels submit events and clicks on submit-type controls (even the page's
own, inside closed shadow roots too) and non-GET `fetch`/XHR/beacons; and a network route
the page cannot see aborts every request that is not GET/HEAD/OPTIONS, refuses every
navigation once the page has loaded (a GET form, `location.href = ...`, a popup, an iframe;
answered with 204 so the form stays), and never connects a WebSocket. A page that
navigates itself makes the filler stop and say so. Out of scope: a page exfiltrating what
was typed with plain GET requests of its own (an image URL); the guard is about never
submitting the application.

- `jobpilot apply fill <url> [--dummy] [--resume PATH] [--ats X] [--json]`: the report has
  filled fields, unfilled fields (with a reason: EEO/sensitive, consent, work authorization,
  "pick from the list", not in your profile), open questions (text, selector, required,
  kind: question / cover_letter / additional_info) for the answer co-writer, the screenshot
  path and the URL where you finish and submit yourself.
- `--handoff` (this Mac only; refused in hosted mode): the same fill in a VISIBLE window
  (Playwright's Chromium, a fresh profile, never your Chrome); then JobPilot stops driving
  the page and prints "Your form is filled. Review it and click Submit yourself." Only
  your own completed click on the form's native, plainly visible Submit button (really
  under the pointer: no overlays, no pass-through covers, at least 20x20 px), or Enter in
  a visible form field, opens a 5-second window in which that page may submit; the gesture
  is seen in an isolated JavaScript world the page cannot reach. Iframes, popups, page
  scripts and new documents stay locked. A page can still disguise its own real Submit
  button as something else, as on any website. Not supported: forms whose Submit is a
  script button (Greenhouse classic's `<input type=button>`); JobPilot then prints "Your
  submit was blocked on this form; finish it in your own browser: <url>".
- In the assistant (Telegram, iMessage, `jobpilot chat`): `/apply <link>` runs the headless
  fill and replies with the screenshot, the filled / left-for-you lists, the open questions
  and ready-to-send `/answer Company | question` lines for the answer co-writer. Local app
  only (refused in hosted mode); no LLM call.
- Your facts come from `~/.jobpilot/apply.toml` (`jobpilot apply profile` prints the
  template), falling back to `user_name`/`user_email` and `profile.toml` `[links]`.
- Adapters: Greenhouse (classic and job-boards, embedded iframes followed), Lever
  (`/apply`), Ashby (`/application`); anything else, or an adapter that throws, uses
  generic label matching. A field that fails is reported and skipped.
- `jobpilot apply gate`: local fixtures shaped like each ATS plus a hostile page that tries
  every way to submit itself; fill accuracy per ATS, wrong fills, open questions found and
  left empty, and "never submitted" (must be 100%). No network.

## iMessage channel (`jobpilot serve --channel imessage`)

Local Mac only, optional, instead of Telegram. Incoming: polls
`~/Library/Messages/chat.db` read-only for the ONE configured handle (1:1 chats, iMessage
service only; SMS and group chats are ignored). Outgoing: Messages.app via
`/usr/bin/osascript` (the text is an argument, never script). Buttons become reply
keywords: under a preview "Reply 1 to send email, 2 to edit, 3 to cancel"; a keyword works
only until JobPilot sends its next message, and approval still runs every Assistant check.

1. Sign this Mac's Messages in to a DIFFERENT Apple ID than your phone (texts from your
   own Apple ID arrive as "from me" and are ignored).
2. `uv run jobpilot imessage setup --handle +14155550100` (your phone number or Apple ID).
3. System Settings > Privacy & Security > Full Disk Access: add your terminal (or the
   Python that runs the service). Automation: allow it to control Messages (macOS asks on
   the first `jobpilot imessage check`).
4. `uv run jobpilot imessage check` (posts nothing), then
   `uv run jobpilot serve --channel imessage`.

## Development

```bash
uv run pytest -q
```

Layout: `mail/` (models, protocol, MIME parsing, Gmail, fake), `calendar/` (protocol,
Google Calendar, fake, `slots.py`), `tracker/` (SQLite schema/migrations, repository,
company normalization), `retry.py` (backoff + Google error mapping), `faults.py` (fault
injection for any provider), `errors.py`, `config.py`, `google_auth.py`, `cli.py`.
