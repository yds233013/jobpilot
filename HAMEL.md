# JobPilot evals, mapped to Hamel Husain's method

One line per principle: the command that does it, and where the evidence is (code / test).
All commands are `jobpilot eval ...`; all of it runs offline in tests (`fake_llm`).

| Principle | Command | Evidence |
|---|---|---|
| **Look at the data first.** Error analysis before metrics. | `errors <run> [--app] [--traces f.jsonl]`, `trace <run> <case>`, `failures --export md` | `evals/errors.py`; `test_errors_cli_end_to_end` |
| **Open coding**: a free-text note per trace, first thing that went wrong; passes are sampled too (half by default). | `errors` (Enter = looks fine; every review stored) | `error_reviews` table; `test_open_then_axial_coding_and_the_failure_table` |
| **Axial coding**: group notes into failure modes. An LLM may propose; the human decides. | `errors --propose tfidf` (offline) or `--propose llm`; accept / rename / merge / reject | `failure_modes` table; `test_llm_proposals_are_only_proposals` (nothing is a mode until accepted) |
| **Count the modes**: mode, count, %, example. | table printed by `errors`, also `~/.jobpilot/reports/failure-modes.md`; shares are of the reviewed sample (failures oversampled), not production prevalence | `failure_table`, `table_markdown` |
| **Theoretical saturation**: keep reviewing until no new mode appears. | the saturation line: never "saturated" while any failure note is uncoded; otherwise 20 reviews in a row with no new mode; reviewed / failing / uncoded counts shown | `test_saturation_counts_reviews_since_the_last_new_mode`, `test_saturation_needs_every_failure_coded` |
| **One benevolent dictator**: the owner is the single domain expert; their labels are ground truth. | `morning`, `label`, `label-judge`, `errors` (only the owner labels; no other annotators, no majority vote) | `judge_labels`, `error_reviews`; calibrate scores the judge against them |
| **Binary pass/fail with a critique, no Likert.** | every judge: drafting (`judge.py`, 4 criteria), assistant (`assistant_judge.py`, 3), voice (`voice_judge.py`, `sounds_like_owner`) | `JUDGE_SCHEMA` = {critique, verdict: pass/fail}; `test_voice_judge_is_binary_with_a_reason` |
| **One judge per failure mode**, specific to the product, code checks first. | one LLM call per criterion; deterministic graders (`graders.py`, `assistant_graders.py`) for anything code can check | `drafting_suite.py` |
| **Align the judge with the expert; report TPR/TNR on held-out labels.** | `calibrate` (test split by default; disagreeing cases listed only for `--split dev`, counts otherwise); bootstrap CIs resample whole scenarios | `label_split`: fixed per scenario hash, trials never straddle; `test_calibration_split_is_per_scenario_and_held_out`, `test_calibrate_cli_scores_the_voice_judge`. Caveat: drafting rubric `v2` was written before the split existed, so its "test" numbers are held out only for labels made after it |
| **Correct the measured rate for judge error.** | `calibrate --apply-to <run>` (Rogan-Gladen), bootstrap CIs | `judge.py`, `stats.py` |
| **Make labeling cheap**: a custom tool, one key per decision. | `morning`: ~40 decisions on ~20 drafts, p/f/s/u/q, verdict hidden; voice question on every draft, second question a seeded random criterion; draft and question choice never read a verdict (unbiased calibration sample) | `evals/morning.py`; `test_morning_plan_never_reads_judge_verdicts` |
| **Fixes that stay fixed**: failures become regression tests in CI. | `pin <run>:<case>#<trial>` -> fix -> `gate` -> `pins` (fixed / still failing) | `evals/pin.py`, `gate.py`; `test_pinned_drafting_case_is_a_gate_check`, `test_pin_assistant_scenario_and_gate_requires_it` |
| **Find the unknown unknowns** in production, not only known patterns. | `unknowns [runs] [--app] [--traces]` (offline TF-IDF clusters: NEW / KNOWN-UNTESTED / TESTED / outliers); `monitor discover` (LLM-reviewed) | `evals/novelty.py`; `test_novelty_statuses_and_outliers` |
| **Synthetic data from dimensions**, not free-form prompting. | `gen-triage` (label x sender x trait tuples; `--dry` shows them) | `gen_triage.py` |
| **Every job's traces, one workflow.** | `--traces f.jsonl` on `errors` and `unknowns`: `{"id", "text", "failed", "source"}` per line, so the recruiting / relationships / apply jobs plug in by writing a file | `file_items`; `test_generic_trace_file_feeds_errors_and_unknowns` |

## Privacy

The voice judge sends its owner writing samples to the Anthropic API with every call:
the curated `~/.jobpilot/evals/voice_samples.md`, else the 5 newest sent emails.
`judge-voice` lists them (recipient + subject) and asks before sending sent mail;
`--no-sent-mail` never uses it.

## Honest gaps

- No owner labels exist yet for `sounds_like_owner`: its TPR/TNR is unknown until the
  morning session. A live smoke on 12 hand-built drafts (labels by construction, not the
  owner's) agreed 12/12 for $0.03; that is a prompt sanity check, not a calibration.
- The dev/test split halves the labels: with ~40 labels per criterion the test-split CIs
  are wide. Label more before trusting a TNR. The morning sample is unbiased but does not
  oversample judge failures, so a criterion with few failures needs more labels to pin
  down TNR.
- Pinning a `--traces` or agent-task trace is not supported (no path from those to a
  replayable case yet); production triage traces pin via the anonymizing promote.
- `unknowns` "TESTED" is lexical similarity to a test case, a coverage hint, not proof.
