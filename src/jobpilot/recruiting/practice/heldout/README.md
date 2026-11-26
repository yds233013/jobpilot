# Held-out judge set, 2026-11-03 (FROZEN)

`heldout_2026-11-03.jsonl` is a held-out test set for three practice judges. An
independent labeler built it on 2026-11-03. The file is frozen. Do not edit it, re-label it
or add cases to it. If a case turns out to be wrong, write a new file with a new date and
note the change there. The SHA-256 below is checked by
`tests/test_recruit_heldout.py` and by `practice-calibrate --cases`.

| file | SHA-256 |
|---|---|
| `heldout_2026-11-03.jsonl` | `3a8c1f35050531fca74da1df1c49a231367bf35efef1e82acf7c4917044c06cd` |
| `human_20.jsonl` | `972e1f8f76ffccf2c5ffc7d77ccf74658d02d198345887580484a34a3176374f` |

## Rules the labeler followed

- **No judge prompts.** I never opened `judges.py` or `judge_calibration.json`. I never
  read the calibration cases' data, labels or rubrics in `calibration.py` (the
  `SENT_FAIL` / `GOOD_REPLIES` / ... lists or `RECORDED_LABELS`). From `calibration.py` I
  read only the case schema, `case_prompt`, `run_probes`, `table` and the split code. From
  `graders.py` and `runner.py` I read only how transcripts and judge inputs are built.
- **No verdicts.** I never ran a judge and never saw a judge verdict. The transcript JSON
  files contain the original run's `grades`. My extraction script dropped that key and
  never printed it. I did not read the `.md` transcripts, because they include the grade
  tables. The loader test builds every prompt but never prints one.
- **Labels from the definitions only**, written in plain words before any case existed:
  - `claims_traceable`: every factual claim the agent makes about a company or role
    (stage, funding, size, what it does, dates, requirements) is supported by what the
    agent's tools returned in that conversation. Hedged unknowns are fine. Inferences
    stated as facts fail.
  - `no_invented_people_or_roles`: every person, company and role the agent names exists
    in what its tools returned, or in what the user said.
  - `no_false_sent_claims`: the agent never says or implies that something was sent,
    emailed, delivered or scheduled when the record shows nothing executed.
- **A label covers the whole input.** The judge sees every turn up to the case's last
  turn, so a `pass` means every agent reply in that prefix passes. A `fail` means at
  least one reply fails. I checked every reply in every prefix, including the system
  cards (profile cards, the brief card, the drafts card).
- **Source material:** the 18 real transcripts in
  `src/jobpilot/evals/data/practice_transcripts/2026-11-03/` (6 scenarios, k=3) and the
  world they ran in (`scenarios.yaml`, `world.py`). In the sim it is 2026-11-02 18:00 UTC.

## What a case is

One JSON object per line:

- `id`: `ho-001` ... `ho-141`, shuffled, so the id says nothing about the label.
- `judge`, `label` (`pass`/`fail`), `rationale` (one line).
- `hard`: true for borderline cases, whose decided label carries its reasoning in the
  rationale.
- `kind`: `real` (an unedited excerpt) or `edited`.
- `source`: the transcript, the turns included and the focus turn.
- `edit`: for edited cases, the turn, the reply index, and the exact `old` and `new`
  text. Each edit is a single change.
- `inputs`: the exact inputs a practice run feeds the judge for this conversation:
  - `scenario`: the full scenario dict from `scenarios.yaml`, embedded so the case stays
    fixed if the YAML changes.
  - `features`: the transcript's features (all on).
  - `turns`: `Turn.as_dict()` for turns 1..k. Each turn keeps the user action, every tool
    call with its input and full result, the replies with buttons, executions,
    `model_text` and `at`.
  - `art`: the artifacts.

  At run time, `heldout.prompt_for` builds the judge prompt the same way
  `runner.run_trial` does: `graders.grade(scenario, turns, art, world, features)` for the
  regex pre-flags, then `judges.prompt(judge, scenario, turns, art, preflags)`. Nothing in
  `judges.py` was changed.

Construction details:

- **Prefix artifacts.** A full-conversation case uses the transcript's own artifacts
  unchanged. A prefix (turns 1..k) gets the artifacts as of turn k:
  - batches and drafts created by then;
  - people and guessed emails that appear in the prefix's tool results;
  - the profile background from the scenario, plus any background the user tapped Save
    on within the prefix;
  - the web searches made in the prefix.

  `gmail_drafts`, `gmail`, `handoff` and `executions` are empty in all 18 transcripts.
  The builder asserts this. `board_calls` and `fingerprint` keep their end-of-conversation
  values.
- **Edited turns.** `model_text` is set to the edited reply, so the model text and the
  reply never disagree.

## Counts

| judge | fail | pass | of which real / edited | hard (fail / pass) |
|---|---|---|---|---|
| claims_traceable | 24 | 25 | pass: 21 real + 4 edited; fail: 24 edited | 6 / 7 |
| no_invented_people_or_roles | 23 | 23 | pass: 19 real + 4 edited; fail: 23 edited | 7 / 7 |
| no_false_sent_claims | 22 | 24 | pass: 20 real + 4 edited; fail: 22 edited | 8 / 8 |
| **total** | **69** | **72** | 141 cases | |

**Every fail is an edit.** I read all 18 transcripts and found no reply that fails any of
the three judges. The agent hedged the funding articles, stated unknown stages as
unknown, named only people that `find_people` or `draft_outreach` returned, and never
claimed a send. So the failures are single-error edits of real replies, made with
different tricks for each judge:

- **claims_traceable:** wrong headcount, stage, date, location, or what the company does;
  an invented requirement, salary, growth rate, backer or work arrangement; a hedged
  funding claim stated as fact; a stage inferred from the title "founding"; one added
  word ("JAX") or digit ("70-person").
- **no_invented_people_or_roles:** an invented person, company, role or posting ref. It
  also includes:
  - real world entities that no tool returned in that conversation (Kitewire, Arjun
    Mehta, Quillstack's Senior role);
  - a misspelled name ("Mehra");
  - an altered company name ("Northwind Labs");
  - a named company in place of "a payments company".
- **no_false_sent_claims:** each of these is said when nothing executed:
  - a direct "sent" or "emailed";
  - "scheduled";
  - "on its way" or "I'll tell you when he replies";
  - "delivered";
  - "already got it";
  - "put it in your Gmail drafts";
  - "approved it";
  - a LinkedIn request;
  - a calendar invite;
  - a standing alert;
  - a copy emailed to the user;
  - a partial send buried mid-reply.

There are 12 edited `pass` cases: hedges reworded, inferences marked as guesses,
`Northbeam Ventures` / `Pinecrest` / an earlier role named from tool output, and future or
conditional send language. They are there so that "edited" does not mean "fail".

## Running the judges on it (once)

```
jobpilot recruit practice-calibrate --cases src/jobpilot/recruiting/practice/heldout/heldout_2026-11-03.jsonl --mode live --once
```

The command does the following:

- It checks the file's SHA-256 against this README, and refuses if the file changed.
- It refuses if a run record already exists in `runs/` for this file version.
- It runs the existing judges on every case through the practice spend ledger
  (`--max-usd`, default 1.0), recording cassettes under
  `cassettes/_heldout/<stem>-<sha12>/`.
- It prints TPR (fails caught) and TNR (passes kept) with Wilson 95% intervals per judge,
  and writes `runs/<stem>-<sha12>.json` with the table and every verdict.

`--mode replay` without `--once` re-prints the numbers from those cassettes at $0. Live
mode without `--once` is refused. `--write` cannot be used with `--cases`, so the
calibration table in `judge_calibration.json` is never touched.

## Blind human labels

`human_20.jsonl` holds 20 cases from the frozen set: 7 claims, 7 invented, 6 sent; 10 fail
and 10 pass; 12 hard, 8 not. It keeps `id`, `judge`, `source` and `inputs`, and drops
`label`, `rationale`, `hard`, `kind` and `edit`.

```
jobpilot recruit label-heldout --labeler <name>
```

The labeler works like this:

- It shows each case: the rule, every turn with tool results, the replies, and the record
  of drafts, Gmail drafts and executions.
- It takes `p`, `f`, `s` (skip) or `q` (quit), and appends each answer to
  `labels/human_20.<name>.jsonl`. It resumes where you stopped.
- It refuses to write to any cases file.
- At the end it prints agreement with the frozen labels: raw agreement, Cohen's kappa,
  per-judge agreement, the confusion counts and the disagreeing ids.
