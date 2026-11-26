"""A practice environment for the recruiting chat agent: simulated job seekers text it end
to end, in a simulated job market, and every run is graded.

* :mod:`.world` - the simulated startups: ATS boards with dated postings (stale, senior,
  with and without stage evidence, one public company, one prompt injection), fake web
  search, people with and without emails. Ground truth for the graders.
* :mod:`.user` - the simulated user: an LLM persona answering only from its hidden fact
  sheet (claude-sonnet-5-5), or a script ($0, deterministic).
* :mod:`.graders` - objective pass/fail criteria decided in code from structured data
  (tool calls and results, batches, drafts, taps, executions, Gmail draft counts);
  criteria that need an unmerged feature report ``pending``. Text criteria come back
  ``unjudged`` with regex pre-flags.
* :mod:`.judges` - one binary LLM judge per text criterion (claims, inventions, "sent"
  claims, draft grounding, explanations); scored only when calibrated.
* :mod:`.calibration` - the hand-labeled judge set (review probes, good examples,
  recorded runs), dev/test split, TPR/TNR (``jobpilot recruit practice-calibrate``).
* :mod:`.runner` - one trial: world + RecruitingAssistant + user, network guarded,
  cassette-first LLM, transcript saved as JSON + Markdown.
* ``scenarios.yaml`` - the personas and what each run is graded on.
* ``bank/`` - the scenario bank: 36 more personas x goals x twists (``bank/scenarios.yaml``,
  each with tags, an ideal outcome and its graders) in a market adapted from real public
  Greenhouse / Lever / Ashby postings plus fictional startups (``bank/world.json``; every
  person fictional). Its own structured criteria are :func:`.graders.bank_grades`.

CLI: ``jobpilot recruit practice --scenario gtm_new_grad --user sim --mode replay``;
``jobpilot recruit practice --list --tags`` (the tag index and each scenario's graders);
``jobpilot recruit practice --tag injection --user sim --mode live`` (a slice; ``--tag bank``
is the whole bank).

Hooks for features in flight: any ``*search*`` parameter of the assistant class's
constructor or field of the recruiting ``Ctx`` receives the world's search function
(``web_search(query, limit=5) -> [{title, url, snippet, page_age}]``; a name containing
"company"/"brief" gets ``company_search(name)``). Profile facts saved by an onboarding
tool land in the trial's own profile.toml and are re-read for every recruiting call.
"""
