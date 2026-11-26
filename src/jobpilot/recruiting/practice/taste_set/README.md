# sounds_like_a_person: the labeled set (test split FROZEN)

These are hand-labeled drafts for the taste judge in `recruiting/practice/taste.py`, which
follows the principles in `docs/TASTE.md`. Engineer F labeled them by hand on
2026-11-04. Each label has a one-line reason, and each label was written before any judge
was run. No judge verdict exists yet.

| file | cases | fail / pass | SHA-256 |
|---|---|---|---|
| `dev.jsonl` | 42 | 25 / 17 | (iterate the judge prompt here; may grow) |
| `test.jsonl` | 45 | 25 / 20 | `cb0dcb0f5c1620d4b3189a791db68428cfc90fd3cda10ac2b8b378685858b2c7` |

`test.jsonl` is frozen. Do not edit it, re-label it or add cases to it. If a case turns
out to be wrong, write a new file with a new date and say so here. `taste.cases("test")`
and `tests/test_recruit_taste.py` refuse a changed file.

## The definition (written before any case)

**sounds_like_a_person**: a sharp new grad, about 22, typed this themselves for this one
recipient in a couple of minutes, and the recipient wouldn't suspect a template, a mail
merge or AI.

A case **fails** when a reader would notice that it was produced rather than written. That
means one strong tell, or several mild ones:

- **Strong tells:**
  - an opener or AI phrasing from a chatbot or a cover letter;
  - an "about me" header;
  - a resume dump;
  - the recipient's own posting or bio recited back to them as the hook;
  - flattery or overselling;
  - an apology for writing;
  - thanking more than once.
- **Mild tells:**
  - "I saw X is hiring" as the opener;
  - stock enthusiasm ("the kind of work I want to do", "lines up with");
  - a fallback ask;
  - stiff register;
  - meta ("so I wanted to write to you directly");
  - stating the obvious;
  - padding.

A case **passes** when it is specific, plain, warm and short, with at most one ask. It
doesn't have to be brilliant. A plain, slightly clumsy note that a person would really
send passes. Facts are **not** judged here. `drafts_grounded` checks those.

## Sources

- **Recorded (38 cases):**
  - 28 cold emails and 7 LinkedIn notes written by the live writer (claude-opus-5-5) in
    the 2026-11-03 practice cassettes
    (`practice/cassettes/{gtm_new_grad,just_send_it,ml_new_grad_profile,prompt_injection}`).
    This includes first attempts that the checks rejected.
  - 3 recruiter replies from the recorded jobs-assistant cassettes
    (`evals/data/jobs_cassettes/assistant/*/j1-edit-before-send`).
  - Every recorded cold email is labeled **fail**. Each one follows the same template:
    found-it opener, posting recital, "the kind of work I want", "A bit about me", fallback
    ask. That template is the owner's complaint.
  - Three recorded notes and all three recorded replies are **pass**.
- **Edited (8 cases, all pass):** recorded drafts rewritten to `TASTE.md` with the same
  facts. An edit shares its original's `group`, so a pair is never split across dev and
  test. This keeps "recorded" from meaning "fail".
- **Hand-written (41 cases):**
  - 23 pass and 18 fail across the other kinds (follow-ups, thank-yous, recruiter replies,
    application answers, notes) and new recipients (Acme, Initech).
  - Each fail has one clear failure mode: AI tells, a cover-letter voice, flattery, an
    apology stack, an overclaim, a ramble, the template skeleton, "just circling back", a
    guilt follow-up, a thank-you that thanks four times, a form thank-you, a gushing or
    robotic reply, a mission-statement or listicle answer, a salesy or AI-tell note, or
    stock lines that are factually fine.
  - So "hand-written" doesn't mean "pass" either.

`hard: true` marks 10 borderline cases. The `reason` field explains how each was decided.

## Split

The split is by `group`, stratified by label. The groups for each label are sorted by
sha256(group) and alternated dev/test. A group that mixes labels (an edited pair) counts
as fail. Ids (`taste-001` ... `taste-087`) are assigned in key-hash order, so an id says
nothing about the label.

## The rubric shares no phrases with the cases

`taste.SYSTEM` is principle-only. It shares no 5-word run with any case text, and
`tests/test_recruit_taste.py` checks this, so the judge can't score by matching phrases.

## Running it (needs approved spend; nothing has run live)

```
jobpilot recruit taste-calibrate --split dev --mode live --max-usd 0.5    # iterate on dev
jobpilot recruit taste-calibrate --split test --mode live --once          # the one official run
jobpilot recruit taste-calibrate --split test                             # replay, $0
jobpilot recruit taste-calibrate --split test --baseline                  # deterministic checks, $0
```

- **Cost:** each case is about 0.9k input tokens and up to about 200 output tokens. At
  the repo's `PRICES` for claude-sonnet-5-5 ($2 / $10 per MTok) that is about $0.004 per
  case, about $0.35 for all 87, and about $0.18 for the test split.
- **Ledger:** live calls are charged to the practice ledger and recorded as cassettes
  under `practice/cassettes/_taste/<split>-<sha12>/`.
- **The `--once` run:** writes `runs/test-<sha12>-<version>.json` and
  `calibration.json`. The verdict counts (`taste.scored()`) only while TPR and TNR are
  both >= 0.9 and the rubric version is unchanged.

## Deterministic baseline ($0, `outreach.taste_flags` as the judge)

| split | TPR [Wilson 95%] | TNR [Wilson 95%] |
|---|---|---|
| dev | 1.00 [0.87, 1.00] (25) | 1.00 [0.82, 1.00] (17) |
| test | 0.84 [0.65, 0.94] (25) | 1.00 [0.84, 1.00] (20) |

The checks were written from the recorded drafts and then tuned on dev, so the test row
is the honest one. On test the checks miss 4 failures: 2 follow-ups, 1 note and 1
recruiter reply. Those are the judge's job.
