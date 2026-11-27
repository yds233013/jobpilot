# RL for local email triage: can a small on-device model replace Haiku?

_Status: done. The plan below was committed (a817c75, then bb3a028 for the dev-time
choices) before any local model ran on a test case; the results come after it._

## Pre-registered plan (do not edit after the test run)

**Question.** Production triage calls Haiku (prompt v2) for every inbox email that the
code front end does not settle. Can a small local model (Qwen2.5 Instruct, 4-bit, MLX,
LoRA) trained with SFT and then GRPO replace that paid call?

**Data and split** (`src/jobpilot/evals/data/triage_rl_split.json`, frozen):

- Test: 46 of the repo's 80 synthetic triage cases (`syn-*`), stratified by label, picked
  by a salted hash of the case id. Every one of the 13 labels is present.
- Dev: the other 34 `syn-*` cases. Used for checkpoint choice and debugging only.
- Train: the 1,200 `ft-*` synthetic emails from the earlier distillation experiment
  (`~/jobpilot-finetune/synthetic.jsonl`; tuples and labels from code, email text written
  by Haiku in a separate run). 5 that are near-duplicates (word Jaccard >= 0.6) of a dev
  or test email were dropped, leaving 1,195. Half (by hash) is used for SFT, the other half
  as GRPO prompts the SFT model never saw.
- Labels everywhere are the generator's code labels, never a model's.

**Haiku reference.** Haiku + prompt v2 was already run on all 80 `syn-*` cases on
2026-10-29 (k=3). Its per-case labels were copied (read-only) into
`src/jobpilot/evals/data/triage_rl_haiku_reference.json`, so its test number costs $0.
Trial 0 is the primary answer. No API call is made anywhere in this experiment.
Disclosure: I printed Haiku's stored test number (44/46) while building the tooling,
before writing this rule. The rule below is the one given in the task, unchanged.

**Metric.** Label accuracy of the whole triage step as production runs it: production's
deterministic front end first (bounce with a readable recipient -> `delivery_failure`;
pre-filtered sender -> `not_job_related`; 3 of the 80 cases), then the model. An output
that is not parseable JSON with a known label counts as wrong.

**Costly mistake.** An email whose true label is one of `recruiter_outreach`,
`interview_invite`, `interview_scheduled`, `interview_rescheduled`, `offer`,
`assessment` that the system labels `not_job_related` or `job_alert`, or answers with
unparseable output. Rate = costly mistakes / important emails in the split (21 in test).

**Ship rule.** Replace Haiku only if BOTH:

1. the candidate's test accuracy Wilson 95% CI overlaps or beats Haiku's (candidate upper
   bound >= Haiku lower bound), AND
2. the candidate's costly-mistake rate on test is not worse than Haiku's.

If no candidate passes, the result is negative and production is left alone. If one
passes, a `triage_backend = "local"` config flag may be added with the default unchanged.

**Test protocol.** Exactly three systems run on test, once each, after all training and
dev choices are final: base model zero-shot, SFT, SFT+GRPO (best-on-dev checkpoint).
`jobpilot eval triage-local run --split test` refuses a second run of the same tag.

**Choices fixed on dev, before the test run** (added 2026-11-26 ~03:25, before any
local model saw a test case):

- Model: Qwen2.5-0.5B-Instruct-4bit (scaled down from 1.5B; see Caveats).
- SFT: `sft-0.5b`, 100 iterations, batch 4, LoRA on 16 layers.
- GRPO: run 2 (lr 5e-6, beta 0.1), checkpoint `best` = step 10 (dev 33/34). Run 1
  (lr 2e-5) was stopped at step 10 because KL rose to 0.35 and dev fell to 31/34 with 2
  format errors.
- Test tags: `base-0.5b`, `sft-0.5b`, `sft+grpo-0.5b`.

---

## Results (added after the single test run)

### Verdict in one paragraph

By the pre-registered rule, **SFT+GRPO 0.5B passes**: 45/46 on the frozen test (Haiku
stored: 44/46), 0 costly misses (Haiku: 0). Plain SFT also passes (42/46, 0 costly).
So, as the plan allowed, an opt-in `triage_backend = "local"` config flag was added; the
default stays `"api"`. **I do not recommend switching the default.** The test is 46
synthetic emails from the same generator family as the training data, the GRPO gain over
SFT is not statistically significant, and the local model does not produce the evidence
quotes, dates and summary production needs, so with the flag on it only ever suggests
tracker changes (never auto-applies). Read the caveats before using it.

### What was trained

| Step | What | Data | Time on this Mac |
|---|---|---|---|
| Base | Qwen2.5-0.5B-Instruct-4bit, zero-shot, compact prompt | none | - |
| SFT | LoRA (16 layers, rank 8), 100 iters x batch 4, lr 1e-4, loss on the answer only | 611 `ft-` emails (the SFT half) | 36 min |
| GRPO | 30 steps, 2 prompts x k=4 samples per step (more prompts drawn when a group has no reward spread), lr 5e-6, KL beta 0.1 to the frozen SFT policy, temperature 1.0 | 584 `ft-` emails (the RL half, never seen in SFT) | 36 min |

The model answers with one JSON object: label, action_needed, company, role.
Reward (code only, `src/jobpilot/evals/rl_triage/reward.py`): unparseable or unknown
label -1; exact label +1; if the label is right, +0.2 for the action and +0.1 each for
company and role; an important email (recruiter, interview, offer, assessment) labelled
as noise or unparseable: another -1. GRPO is implemented from scratch on MLX
(`src/jobpilot/evals/rl_triage/grpo.py`): group-relative advantages, token-level k3 KL
to the reference, one on-policy step per batch, grad-norm clip 1.0.

### Curves (summarised; raw logs under `~/jobpilot-finetune/rl-triage/`)

SFT loss: train 0.60 (iter 10) -> 0.02 (iter 100); dev validation loss 1.35 -> 0.036 (iter
50) -> 0.019 (iter 100).

GRPO run 2 (the one used), averages over 5-step windows of the sampled training answers:

| Steps | Mean reward | Sample label acc. | Format errors | Costly samples | KL to SFT | Groups with no reward spread |
|---|---|---|---|---|---|---|
| 1-5 | 1.09 | 0.88 | 7.6% | 3.6% | 0.002 | 55% |
| 6-10 | 1.20 | 0.93 | 4.4% | 4.4% | 0.038 | 77% |
| 11-15 | 1.26 | 0.94 | 2.5% | 0.8% | 0.032 | 60% |
| 16-20 | 1.33 | 0.96 | 0.0% | 0.0% | 0.030 | 75% |
| 21-25 | 1.27 | 0.92 | 0.0% | 0.0% | 0.014 | 83% |
| 26-30 | 1.30 | 0.93 | 0.0% | 0.0% | 0.012 | 87% |

Dev (34 cases, greedy): SFT 32/34 -> step 10: 33/34 -> step 20: 33/34 -> step 30:
32/34; no costly misses or format errors at any checkpoint. Step 10 was kept (first
best). Each step sees different prompts, so the training curve is noisy; the clear
trend is format errors and costly samples going to zero. Most groups (55-87%) had all
four samples equally right, so most of the compute gave no learning signal: SFT had
already learnt most of this data.

GRPO run 1 (lr 2e-5, beta 0.04) drifted: KL reached 0.35 by step 8, sampled format errors
spiked to 44%, and dev fell to 31/34 with 2 format errors and 1 costly miss. It was
stopped at step 10 and not used.

### Frozen test (46 cases, run once per system)

| System | Accuracy (95% Wilson CI) | Costly misses / important emails (95% CI) | Format errors | p50 / p95 latency per email |
|---|---|---|---|---|
| Haiku + prompt v2 (stored run, trial 0) | 95.7% (44/46; 85-99) | 0/21 (0-15%) | 0 | 1.65 s / 2.21 s (API) |
| Base 0.5B zero-shot | 17.4% (8/46; 9-31) | 5/21 (11-45%) | 10 | 1.29 s / 2.08 s |
| SFT 0.5B | 91.3% (42/46; 80-97) | 0/21 (0-15%) | 1 | 1.75 s / 4.65 s |
| **SFT+GRPO 0.5B** | **97.8% (45/46; 89-100)** | **0/21 (0-15%)** | 0 | 2.36 s / 4.75 s |

Haiku's mean over its 3 stored trials on these 46 cases is also 95.7%.

Per-class recall on test:

| Label (n) | Haiku | Base | SFT | SFT+GRPO |
|---|---|---|---|---|
| application_followup_from_company (3) | 1/3 | 1/3 | 2/3 | 3/3 |
| application_received (3) | 3/3 | 2/3 | 3/3 | 3/3 |
| assessment (4) | 4/4 | 0/4 | 4/4 | 4/4 |
| delivery_failure (3) | 3/3 | 3/3 | 3/3 | 3/3 |
| interview_invite (4) | 4/4 | 1/4 | 4/4 | 4/4 |
| interview_rescheduled (3) | 3/3 | 0/3 | 2/3 | 2/3 |
| interview_scheduled (3) | 3/3 | 0/3 | 3/3 | 3/3 |
| job_alert (3) | 3/3 | 0/3 | 3/3 | 3/3 |
| networking_reply (3) | 3/3 | 0/3 | 1/3 | 3/3 |
| not_job_related (4) | 4/4 | 0/4 | 4/4 | 4/4 |
| offer (4) | 4/4 | 1/4 | 4/4 | 4/4 |
| recruiter_outreach (3) | 3/3 | 0/3 | 3/3 | 3/3 |
| rejection (6) | 6/6 | 0/6 | 6/6 | 6/6 |

Errors: Haiku syn-005 and syn-058 (application follow-up -> interview_invite). SFT+GRPO
syn-040 (interview_rescheduled -> interview_scheduled). SFT: syn-005 (format error,
invented label "application_invite"), syn-023 and syn-049 (networking_reply), syn-040.

Paired view: SFT+GRPO vs Haiku disagree on 3 cases (2 for the local model, 1 for Haiku):
exact McNemar p = 1.0, i.e. no detectable difference. SFT vs SFT+GRPO: 3 cases fixed, 0
broken, p = 0.25: the RL gain is plausible but not proven at n = 46.

### Ship decision

| Candidate | CI overlaps or beats Haiku's | Costly rate not worse | Ship rule |
|---|---|---|---|
| Base 0.5B | no | no (5/21 vs 0/21) | fail |
| SFT 0.5B | yes | yes | pass |
| SFT+GRPO 0.5B | yes | yes | pass |

The rule passed, so `triage_backend = "local"` exists now (`src/jobpilot/config.py`,
`src/jobpilot/agent/local_triage.py`, `_triage` in `src/jobpilot/agent/pipeline.py`).
Default: `"api"`. `"local"` is refused in hosted mode, loads
`~/jobpilot-finetune/rl-triage/grpo-0.5b/best` (override: `JOBPILOT_TRIAGE_ADAPTER`),
runs one email at a time, raises the same retryable error as bad API JSON when the
answer does not parse, and never auto-applies (no evidence quotes -> every job label is
`unverified_evidence` -> a suggestion for the user to accept).

### Caveats (read these before turning it on)

1. **Synthetic only, small.** 46 test emails, all from the code-sampled generator.
   Training emails came from the same generator recipe (written by Haiku in another
   run). Passing here says the model learnt this generator's distribution, not that it
   handles a real inbox. The 39 labelled real emails in `~/.jobpilot/evals` were not
   used (private mail); running `triage-local run` on them is the obvious next check
   before anyone relies on this.
2. **Haiku's number is optimistic too.** Prompt v2 was written from the generator's trait
   list on these same 80 cases, so both sides are measured on friendly ground.
3. **The CI-overlap rule is lenient at n = 46.** Haiku's lower bound is 85%, so any
   system scoring about 37/46 or better would have "passed" part 1. The costly-miss part
   did the real filtering (base failed it).
4. **The local model does less.** Production's Haiku call also returns evidence quotes,
   confidence, deadline, interview time, contact and a summary. The local model returns
   4 fields. With the flag on: no auto-applied tracker changes, no deadlines or
   interview times from triage, no digest summary line.
5. **Cost saving is small.** The stored Haiku calls cost about $0.20 per 1,000 emails.
   (Note: the shipped config default is `triage_model = "claude-sonnet-5-5"`, about
   $5.38 per 1,000 per the distillation report; this experiment compared against Haiku as
   asked.)
6. **Latency was measured on a badly overloaded Mac** (load average 200-500, 13 of 14 GB
   swap in use, other jobs running). 2.4 s p50 per email is a worst case, not a
   benchmark; Haiku's latencies are from the earlier live API run.
7. **Scaled down.** Plan was 1.5B. The 1.5B SFT ran at ~50 s per iteration under this
   load (~2 h for a short warm start, GRPO would have been many hours), so it was
   stopped and everything was run on 0.5B. A 1.5B zero-shot dev run (55.9%, older
   1,500-char prompt) was discarded with it.
8. **One seed, one GRPO run used.** No repeat runs; the GRPO-vs-SFT difference (3 cases)
   could move with a different seed.
9. Small format-only fix after the test run: `eval_sha` in the split file went from 16 to
   20 hex characters because the repo's privacy test flags 16-hex strings as Gmail ids.
   The old values are prefixes of the new ones (checked), so the frozen cases did not
   change.

### Reproduce ($0, no API)

```
uv run --no-sync jobpilot eval triage-local haiku --split test
uv run --no-sync jobpilot eval triage-local sft --model 0.5b --iters 100
uv run --no-sync jobpilot eval triage-local grpo --model 0.5b --steps 30 --k 4 \
    --prompts-per-step 2 --lr 5e-6 --beta 0.1 --eval-every 10
uv run --no-sync jobpilot eval triage-local run --model 0.5b \
    --adapter ~/jobpilot-finetune/rl-triage/grpo-0.5b/best --split dev
uv run --no-sync jobpilot eval triage-local table --tags base-0.5b,sft-0.5b,sft+grpo-0.5b
```

Artifacts (not in git, 37 MB total): `~/jobpilot-finetune/rl-triage/` (adapters `sft-0.5b`,
`grpo-0.5b/{best,final}`, logs, dev/test results; the stopped run's log in `runs/`).
