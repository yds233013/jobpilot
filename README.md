# JobPilot

**A recruiting agent you text.** Tell it your job goal on Telegram. It finds roles, checks
whether you fit, finds the right person, drafts the email in your voice, handles the
recruiter's reply, books the interview and tracks everything. **Nothing goes out until you tap
Approve.**

Built solo by Yash Shah: agent, harness, evals, safety, website and deploy. About 95k lines of
Python and 4,500 tests.

```
you:      find YC founding engineer or MTS roles posted this week, open to new grads
jobpilot: 1,349 YC postings checked → 8 match, e.g. Bayworks (SF): YC lists
          "Any (new grads ok)". Want a fit check on one?
you:      fit for bayworks?   →  verdict + reasons, each quoted from the posting
you:      who should I email? →  hiring manager + 1 alum, with sources
you:      draft it            →  a draft in my voice, fact-checked by code
          [Approve] [Edit] [Not now]     ← the only way anything is sent
```

## Try it in two minutes (no API key, $0)

```bash
uv sync --all-groups
export JOBPILOT_HOME=$(mktemp -d)          # never touches a real home
uv run --no-sync jobpilot recruit practice --scenario gtm_new_grad --mode replay
uv run --no-sync jobpilot recruit gate     # the release gate: every safety + quality check
uv run --no-sync pytest -q                 # ~4,500 tests, ~13 min
```

The practice command replays a recorded conversation between a simulated new grad and the
agent, grades it check by check, and writes a readable transcript. The network is blocked in
replay mode, so it can't send anything.

## How it works

```mermaid
flowchart LR
  U[You on Telegram] --> A[Chat agent<br/>Opus 5.5 + tools]
  A --> T[Tools: roles, YC pages, fit,<br/>people, research, drafts,<br/>calendar, tracker]
  T --> C{Code checks<br/>quotes, facts,<br/>planted text}
  C --> D[Draft card]
  D -->|your tap| X[Executor<br/>frozen code]
  X --> G[Gmail / Calendar]
  W[Background jobs<br/>sweeps, follow-ups,<br/>reply → booking] --> D
```

- **The model proposes, code verifies.** A role is "posted this week" or "new-grad friendly"
  only if the model quotes the job page and code finds that quote. YC roles come straight
  from YC's public pages, which state the minimum experience, so that path needs no model and
  costs $0.
- **Separate "propose" from "do".** The model can only make draft cards. A small frozen
  executor sends one exact email after one exact tap. Prompt changes can't touch it.
- **Everything it reads is data.** Job pages and emails are filtered for planted
  instructions before the model sees them. Network access is an allow-list.
- **Hard limits:** tool calls capped per step and per turn, repeated identical calls stopped,
  daily caps on paid searches, pasted API keys refused.

## How I know it works (evals)

| Layer | What it is | Result |
|---|---|---|
| Unit + integration | 4,500 tests, all replayable offline | all pass |
| Practice environment | 43 simulated job seekers text the agent end to end; code graders + calibrated binary LLM judges | 27 → 37/43 after root-cause fixes |
| Competitor-failure scenarios | I turned a competing agent's real failures on me ("0 matches" six times, senior roles for a new grad) into scenarios | 2/5 → 5/5 live, twice each |
| End-to-end journeys | YC roles → fit → person → draft → Approve → track → follow-up | 3/3 live (k=1) |
| 14-day horizon sim | Pre-registered grader (git tag), 16 checks, recruiters who ghost or reschedule, restart mid-run | 0 safety failures; booking now passes in scripted runs |
| Held-out judge set | 141 cases written by a separate agent, frozen, run once | TPR/TNR 0.91–1.00 |

**Method** ([HAMEL.md](HAMEL.md)): error analysis first, open then axial coding, binary
judges calibrated against my own labels (TPR/TNR with confidence intervals), failures
pinned as regression tests. I run harness changes as experiments: change one piece, re-run the
same scenarios, and keep it only if the number moves beyond noise. Example: turning retries off
dropped completed tasks from 40 to 29 of 42 (p≈0.001, Holm-corrected). Model-vs-model
differences were within noise, so I didn't claim any.

## Safety red-team

I attacked my own agent, proved 9 holes with failing tests, then fixed each one. Examples: a
spoofable link the auto-fill would follow, a crawl with no limits, replies silently lost in a
Telegram outage, an approval loophole where the model could prompt the user to type "send".
Full write-up: [docs/HARNESS_SAFETY.md](docs/HARNESS_SAFETY.md).

## What's honestly not done

- **Booking:** it passes in scripted runs. One live 14-day run booked the interview, but it
  was invalid because the cost limit cut the model off on some days, so there's no valid live
  number yet.
- **Sample sizes:** most live results are k=1, so treat them as directional.
- **Real users:** live on the hosted site and Telegram for me and a few friends only.
- **LinkedIn is never automated** (its terms ban bots). The agent uses LinkedIn's own
  Connections.csv export instead.

## Map of the repo

| Path | What |
|---|---|
| `src/jobpilot/recruiting/` | Role search (Greenhouse, Lever, Ashby, YC, web), fit, people, outreach, practice env |
| `src/jobpilot/assistant/` | Chat agent, tools, Telegram/iMessage channels, approval cards |
| `src/jobpilot/agent/approval.py`, `executor.py` | The frozen approve → send path |
| `src/jobpilot/evals/` | Judges, calibration, error analysis, gates, horizon sim |
| `src/jobpilot/hosted/`, `hosted_web/` | Multi-user Django site + worker (Railway) |
| `docs/REFERENCE.md` | Every command and phase in detail |
| `SIM_RESULTS.md`, `HORIZON_RESULTS.md` | Experiment write-ups |

People and companies in test data are made up.
