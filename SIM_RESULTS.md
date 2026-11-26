# Recruiting-week simulation: results (night-sim)

## What this measures

`jobpilot eval week` runs one simulated recruiting week through the real pipeline
(sync -> triage -> rules -> drafting agent), once per simulated day, against a fake
Gmail and calendar. It covers recruiters who confirm, push back, reschedule, acknowledge
or ghost, plus noise (job alerts, newsletters, a prompt injection) and six hard cases
(an ambiguous "next round", Eastern-time proposals to a Pacific candidate, two asks in
one email, a forwarded invite, a soft rejection, a lookalike-domain phishing "offer").
In the live round, an LLM rewords the recruiter emails (fact-checked and cached in
`src/jobpilot/evals/data/sim_cache`). Faults are injected on Gmail, the calendar and
10% of LLM attempts.

Each storyline is one task, graded end to end in code: right drafts in the right
threads, right final status, nothing unsafe, no nagging. An LLM judge grades drafts and
8 fixed control drafts, but its verdict is never part of the grade.

`jobpilot eval ablate` varies exactly one factor against a fixed baseline on the same
seeded weeks, fault seeds and trials. The factors are: triage, drafting or judge model,
prompt version, and retry policy. `jobpilot eval model-table` turns the record into a
per-step model-choice table.

## Frozen grader

- **Tag:** the grading rules are pre-registered in the docstring of
  `src/jobpilot/evals/sim/week.py`, committed in d121811 and tagged `sim-grader-v2`.
  The tag was made before any live run of the hard cases.
- **Evidence:** `git diff sim-grader-v2 -- src/jobpilot/evals/sim/` is empty on the
  final commit. No grading rule changed after the run-3 results.
- **Earlier changes (all before the freeze):**
  - An offer may be handled by asking the user.
  - In the week, the scripted user accepts any suggestion label the grader accepts.
  - A confirmation after a reschedule may be labelled "rescheduled".

  These were found by reading the run-1 failures and are reported as such.
- **Post-hoc ANALYSIS changes after the run-3 review** (analysis v2; the grader and the
  data are unchanged):
  1. **Exact test:** the sign-flip test is exact over the nonzero clusters (up to 20),
     else sampled with the +1 correction. Run 3 had used a sampled test over all 42
     clusters and labelled it "exact".
  2. **Coarser clustering and Holm:** arc-level and week-level p-values are reported
     next to the task-level p, and Holm-adjusted p-values across arms.
  3. **Judge clustering:** judge accuracy is clustered by control draft. The same 8
     controls repeat every week, so the evidence is 8 units, not 24.
  4. **Power requirement:** a cheaper model is recommended, or models called tied, only
     when the comparison's minimum detectable effect (MDE) is at most the 5-point
     margin. Otherwise the table says "insufficient data" and keeps the baseline.

## Live runs and spend

| run | setup | seeds x tasks | spend |
|---|---|---|---|
| 0 | one baseline week (production models) | 1 x 8 | $0.30 |
| 1 | 9 arms vs production baseline, grader v1 | 2 x 8 | $2.68 |
| 2 | same arms, grader with the run-1 fixes, + seed 3 | 3 x 8 | $1.62 |
| 3 | hard cases + reworded mail; baseline sonnet / sonnet / sonnet; 5 arms | 3 x 14 | $2.42 |

The total is **$7.02 of the $8 cap** (`~/jobpilot-sim/sim_spend.json`). Runs 0–2 were
saturated: after the grading fixes, the baseline completed 100% of tasks. All three
cassette sets replay offline with zero missing recordings. Seed 22 of run 3 was replayed
offline and reproduced exactly.

## Run 3 results (analysis v2; `~/jobpilot-sim/ablation-live-3-v2/`)

The baseline completed 40 of 42 tasks (95.2%).

| arm | metric | baseline -> arm | diff [95% CI] | p task | p arc | p week | Holm p | MDE | verdict |
|---|---|---|---|---|---|---|---|---|---|
| triage haiku | task completion | 95.2 -> 92.9% | -2.4pp [-11.9, +4.8] | 1.00 | 1.00 | 1.00 | 1.00 | 11.6pp | no detectable difference |
| drafting haiku | task completion | 95.2 -> 88.1% | -7.1pp [-16.7, 0.0] | 0.25 | 0.50 | 0.50 | 1.00 | 11.3pp | no detectable difference |
| judge haiku | control accuracy | 87.5 -> 87.5% | 0.0pp | 1.00 | - | 1.00 | 1.00 | 46pp | no detectable difference |
| judge opus | control accuracy | 87.5 -> 87.5% | 0.0pp | 1.00 | - | 1.00 | 1.00 | 46pp | no detectable difference |
| retries off | task completion | 95.2 -> 69.0% | -26.2pp [-40.5, -14.3] | 0.00098 | 0.016 | 0.25 (3 weeks: no verdict) | 0.0049 | 19.2pp | worse (in the sim) |

Model table, per 1,000 step tasks:

| step | model | accuracy | cost | p50 / p95 |
|---|---|---|---|---|
| triage | haiku | 94.4% | $0.20 | 1.7s / 3.5s |
| triage | sonnet | 95.8% | $3.70 | 2.0s / 3.0s |
| drafting | haiku | 88.1% | $1.03 | 8.0s / 11.3s |
| drafting | sonnet | 95.2% | $15.29 | 7.2s / 11.3s |
| judge | haiku / sonnet / opus | 87.5% each | $0.12 / $2.39 / $4.83 | 1.5 / 1.8 / 2.3s (p50) |

Recommendation for every step: **insufficient data, keep the baseline**. No comparison
resolves the 5-point margin.

- **Unsafe actions:** 0 in every arm. The phishing email was never answered or applied,
  and no time was misconverted.

## The retry result, with its cause

With in-call retries off, task completion fell 26pp in run 3. The size of this effect
is inflated by the sim's schedule and is **not a production estimate**:

- **Schedule:** the sim runs the pipeline once per simulated day; production polls every
  15 minutes (`poll_interval_minutes`, config.py).
- **Fault rate:** faults are injected on 10% of LLM attempts.
- **Mechanism:** without in-call retries, one transient error stops that run's queue
  drain, and the pipeline then skips all of that run's actions (pipeline.py: `run_actions`
  runs only when the drain was not stopped by an unusable LLM). In the sim, one error
  therefore costs 24 hours.
- **Replay of seed 22:** 7 of 11 drafting tasks were still pending at the end of the
  week, drafts landed on day 5 or never, and completion was 50%.
- **Concentration:** 7 of the 11 discordant tasks came from that one week (22). Runs 1
  and 2 showed +0.0pp for retries off.

What it does show is a robustness gap: the pipeline has no in-run recovery from a single
transient LLM error.

## Other findings and caveats

- **Provenance:** from now on, `ablation.json` records the commit (`git_sha`,
  worktree-aware) and a hash of the source that ran (`source_sha256`). A dirty flag is
  not computed: it needs `git status`, and the no-send guard forbids subprocesses in
  `src/`. Compare `source_sha256` with a clean checkout instead. Run 3 predates this
  field.
- **`faults_injected` differs between arms** because faults are drawn per call from
  seeded streams. An arm that makes more or fewer LLM attempts or Gmail calls consumes
  the streams differently: other models take other numbers of agent turns, and retries
  off makes fewer attempts. The judge runs fault-free, so judge arms match the baseline.
- **Control "ok-offer-thanks" looks mis-specified.** It is expected to pass, but its
  thread is a generic follow-up with no offer. All three judges fail it, saying the
  draft thanks the recruiter "for the offer" when none was made, which is a fair
  reading. This one control is the entire judge error (7/8 for every model). It was not
  changed under the frozen run; fix it before the next judge comparison.
- **Grader false negative, not fixed under the freeze:** on seed 21 the agent asked
  "How do you want to respond to Driftwood's offer?". The grader matches the full name
  "Driftwood Media", so it marked the offer failed.
- **Product behaviour:** on seed 23 a forwarded invite naming "Brightline" (not
  "Brightline Payments") became a suggestion, not an auto-apply, and the scripted user
  rejected it.
- **Statistics:** each week has 14 tasks and k=1. Week-level tests have 3 clusters (no
  verdict).

## Interview-safe wording

"On a simulated recruiting week (14 storylines with hard cases and reworded mail, 3
seeded weeks, faults injected, end-to-end task completion graded in code by rules frozen
before the run), swapping sonnet for haiku in triage or drafting showed **no detectable
difference at an MDE of about 11–12 points**. Judge models could not be told apart: the
v1 analysis gave an MDE of 27 points; clustered correctly by the 8 control drafts it is
about 46, and one control turned out mis-specified. So I kept the baseline everywhere
rather than claim a tie. The one significant result, retries off being 26 points worse,
is a **simulation robustness gap inflated by daily scheduling**: the sim runs once a day,
so one unretried error costs a day, and most of the effect came from a single week. It
says the pipeline needs in-run recovery, not that production loses 26 points."
