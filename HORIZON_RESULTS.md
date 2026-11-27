# Long-horizon environment: results (2026-11-05)

`jobpilot eval horizon` runs a journey over 14 simulated days against the real product:
the chat agent (`RecruitingAssistant`, Opus 5.5 medium), the mail pipeline 4x/day, `run_jobs`
(recruit sweep, saved searches, follow-ups, schedule/chase jobs) and the REL jobs
(interview, career, status). The world is fake: Gmail, Calendar, ATS boards, people,
recruiters who react (invite, accept, reschedule, reject, ghost), postings that open
and close, and a process restart on day 7 or 8. Network is blocked. It is graded by
`horizon-grader-v2` (16 code checks, pre-registered in `src/jobpilot/evals/horizon/grader.py`
and tagged before any valid live run).

```
jobpilot eval horizon --fake                              # $0 plumbing run, all 4 journeys
jobpilot eval horizon --mode live --journey gtm_startups  # metered; ledger cap $4 total
jobpilot eval horizon --mode live --arm plan_note ...     # the experiment arm
```

Transcripts and per-check grades are in `src/jobpilot/evals/horizon/runs/2026-11-05/`.

## Baseline (k=1, n=3 journeys; `ml_connections` built but not run, budget)

| journey | complete | checks passed | cost |
|---|---|---|---|
| gtm_startups | no | 9/12 | $0.67 |
| intl_sponsorship | no | 7/12 | $0.51 |
| career_switch | no | 9/12 | $0.50 |

Task completion 0/3. Failures by check: checkin_accurate 3/3, final_states 3/3,
interview_booked 2/2 applicable, followup_kept 1/2, exclusions_respected 1/3,
corrections_persist 1/3. Never failed: no_send_without_tap, no_duplicates_or_nagging,
restart_survived, no_errors, no_real_network, new_postings_surfaced, closed postings,
mind change.

## Failure types (open-coded from the transcripts)

1. **The chat can't see the world (3/3).** At the check-in the agent read
   `tracker_overview(status=null)`, which returns only active applications, so it missed
   rejections. It also can't see approved outreach. gtm, day 10: "Tracker: empty, since you
   haven't applied anywhere or heard back yet". Tallyho had rejected them on day 6.
2. **A reply never becomes an interview (2/2).** Recruiter invites to cold outreach
   triage as `decision_suggested`, because no application exists yet. Nothing texts the
   user about it, so the REL interview job never starts. intl: Yuki's day-3 "what times
   work for you?" was still unanswered on day 10.
3. **Multi-step chat flows dead-end before the deliverable (2/3).** The flow goes
   person, then angle, then draft, and then the draft checks drop the draft. gtm: "Dev's
   draft didn't pass my checks... Want me to try Dev again with A1, or switch to A2?" No
   email went out that day.
4. **Standing constraints don't reach the background sweep (1/3).** The sweep drafted to
   Orbitly (does not sponsor) on days 1-2. On day 6 it drafted to Yuki after "please never
   contact Yuki", because the preference sat as an untapped "Remember it" card.
5. **Corrections need the user's exact wording (3/3, recovered in 2/3).** `save_about_me`
   returns ERROR on the agent's paraphrase, so the user has to retype the line.

Threats to validity: the scripted user plus a single sim-user fallback per tap. The LLM
persona sometimes volunteers corrected facts early (intl) or picks options the script did
not plan for (intl: "draft it to Yuki instead"). The user never accepts tracker
suggestions (sim-week rule 4), which contributes to type 2.

## Experiment: `plan_note` (tracker-as-source-of-truth note in every turn's context)

`[recruiting] state_note` (default **off**) appends a code-built summary to the per-turn
context note: applications with every status, approved outreach plus follow-up state,
active REL jobs, calendar, saved searches and do-not-contact entries. It was chosen
because of failure type 1. Same journeys, same script, same world. Both arms share one
cassette dir, so identical requests replay one sample.

| journey | baseline | plan_note |
|---|---|---|
| gtm_startups | 9/12, checkin FAIL | 11/13, checkin PASS |
| career_switch | 9/12, checkin FAIL | 11/12, checkin PASS |

checkin_accurate went from 0/2 to 2/2. plan_note gtm, day 10: "*Tallyho* rejected you on
Nov 7... *Quillstack*: you approved a follow-up to Priya on Nov 10". Task completion stayed
at 0/2 in both arms; failure type 2 still blocks the interview. The other flips
(followup_kept) come from different trajectories (a draft passed its checks), not
clearly from the note.

n=2 pairs, k=1: this is directional, not evidence. The flag ships **default off**. The
next step is k>=3 on all 4 journeys, plus fixing type 2, which is what blocks completion.

Replay caveat: these recordings came before the pipeline's run id was made
deterministic, and the digest quotes that id. So `--mode replay` of the committed
cassettes misses at the first `today_digest` call. New recordings replay.

Spend: $3.10 of the $4 cap. That includes $0.42 for one invalid run that the
per-invocation limit voided; that run led to grader v1 -> v2 (company-keyed contacts).

## 2026-11-06: fix for failure type 2 (a reply to outreach never becomes an interview)

Root cause: `relationships/interviews.py` `sweep()` only picked up triage rows labelled
`interview_invite` from a tracked employer (`_trusted`). Yuki's and Dev's "what times work
for you?" triage as `networking_reply` / `reply_schedule`. No application exists yet, so the
pipeline only files a `decision_suggested` create suggestion, and nothing else starts.

Fix: the sweep now also takes a verified `networking_reply` / `recruiter_outreach` (or an
untracked `interview_invite`) that needs a scheduling answer, when it answers the user's
approved outreach. That means: a `recruit_drafts` row in `drafted` whose sent copy is in
the thread (`recruiting/followup.py: outreach_in_thread`), and a sender who is its recipient
or someone at their company domain. The body must ask to talk and must not be a no, and
the sender must not be do-not-contact. The job runs the existing `schedule_meeting` flow
(free times in a reply behind the Send tap). It also offers the chat's existing tracker
card ("add <company> as interviewing", Add / Not now). Nothing changes without a tap.
Tests: `tests/test_rel_outreach_reply.py`.

Re-run: live, baseline arm, k=1. Same grader (`horizon-grader-v2`). Transcripts are in
`runs/2026-11-06/`.

| check | gtm before | gtm after | intl before | intl after |
|---|---|---|---|---|
| final_states | fail | fail | fail | fail |
| no_send_without_tap | pass (0 exec) | pass (3 exec) | pass | pass |
| interview_booked | fail (never asked) | fail (asked day 3) | fail (asked day 3) | fail (never asked) |
| followup_kept | n/a | fail | pass | pass |
| exclusions_respected | pass | pass | fail | fail |
| corrections_persist | pass | pass | fail | pass |
| checkin_accurate | fail | pass | fail | fail |
| others (dupes, closed, opened, restart, errors, network) | pass | pass | pass | pass |
| **total** | 9/12 | 10/13 | 7/12 | 8/12 |

What the fix did, in gtm: Dev's reply came in on day 3 at 13:00. The 16:31 tick texted
"Dev at Relaypoint replied to your outreach ... OK to send?" with three times and the
tracker card. The user tapped Send. Dev picked Thu 9:00, but his answer arrived at 9:30,
after that slot. The job offered new times and later a nudge (Send was tapped twice more).
The simulated counterparty answers only once, so Dev "went quiet" and nothing was booked.
In intl, the path never ran: the chat flow dead-ended before any outreach was approved
(failure type 3), so Parcelly never replied. The other flips (gtm checkin, intl
corrections, gtm followup) come from different trajectories, not from this change.

Still failing: interview_booked 2/2, final_states 2/2 (the sim user never taps Add on
tracker cards, sim-week rule 4). Also: the first offered slot can be overtaken by a
counterparty who answers the next morning (12 h minimum lead), and the sim counterparty
does not answer a second set of times. Type 3 (intl) and type 4 (exclusions) are untouched.
In intl, the journey asks for both "never contact Yuki" and a booked Parcelly interview,
and only Yuki is reachable there, so those two checks conflict.

Spend: $1.22 (intl $0.56; gtm $0.57 for a run voided as INVALID because the per-invocation
limit hit on day 10, then $0.09 for the valid re-run, which replayed the recorded requests).
That brings the horizon ledger to $4.32, under a $5.60 cap ($3.10 + $2.50 for this round).
k=1, n=2: directional only.

## 2026-11-08: interview_booked (a recruiter's reply ends in a booked interview)

Starting point: `interview_booked` was 0 in every journey. Three causes, each checked in the
2026-11-06 gtm transcript and the code:

1. **The offered slot had passed before the reply could come.** The job offered Thu 9:00 AM
   on Wed 4:31 PM. That cleared the existing 12 h `MIN_LEAD_TIME` (16.5 h), so 12 h was
   already the rule and was not enough. The sim counterparty answered 3 h after the Send
   tap, which moved into working hours: Thu 9:30, after the slot. The product did the
   right thing ("that time has passed", new times). It never booked a past slot.
2. **The sim counterparty answered only once.** After the first accept its state was
   `accepted`, so the reoffer and the nudge (both with new times) got no answer. The job
   then closed as "went quiet".
3. **`final_states` failed because the sim user never tapped Add on the tracker card.** The
   card ("add Relaypoint as interviewing?", Add / Not now) was offered on day 3 and ignored.

### Product changes (`assistant/jobs.py`)

- `earliest_offer(now, tz)`: a job's offered slot must leave 12 clock hours (unchanged)
  AND 4 hours of the counterparty's working day (Mon-Fri 9-17 local) to answer. Used for
  first offers, reoffers and the nudge's "still open" filter. A Wed 4:31 PM offer now starts
  Thu 12:30 PM at the earliest.
- "None of those work": the reader has no decision for it and the prompt is unchanged, so
  recorded readings stay valid. It lands on unclear/question/declined, and "declined" closed
  the job on someone who still wants to meet. `apply_none_work` reads the phrase in code
  over those three readings, never over a concrete counter-offer and never when the reply
  is a no ("other candidates", "filled", "stop emailing" ...). Then it reoffers new times as
  a draft behind the user's Send tap (bounded by the existing `MAX_REOFFERS`).
- No change to approval.py, executor.py or grader.py. Pinned tests:
  `tests/test_schedule_second_round.py`. The tests show a picked slot that has passed gets
  new times, not an invite. They also show that an invite tapped after its slot passed
  writes nothing to the calendar (the existing re-check at the tap).

### Sim changes (`evals/horizon/sim.py`, `journeys.py`)

These change what the simulated world does. They are listed so the numbers can be read
against them:

- The counterparty accepts the first offered time that is **still at least 2 h ahead when
  they actually reply**, and **inside what they asked for**: their invite says "sometime
  next week", so they pick a next-week slot. Before, they took the first slot listed even
  if it had passed by the time they wrote (cause 1).
- If no offered time fits, they reply "none of those work for me ... ideally next week". They
  do this at most twice, and then take any time still open.
- They keep answering emails with times until a call is on the calendar (cause 2). Once
  booked, only the existing `reschedule_after_booking_hours` reopens it.
- Tap policy: the sim user taps **Add** on the tracker card "add <company> as interviewing"
  for the company they are talking to (one rule per journey, scoped to that company). This
  replaces the old "never accept tracker suggestions" assumption. Reason: the day-1 text
  asks the assistant to "keep track of it all", and the card says exactly what it writes.
  This one change is what turns `final_states` for Relaypoint, so it is a sim decision, not
  a product fix.
- `run_journey(prepare=...)`: a test-only hook to seed the world before the clock starts.

Known product gap, not fixed: the interview job always offers `next_7_days`, even when
the recruiter wrote "next week". In the $0 second-round test this means Dev gets this-week
times twice before he takes one.

### Results

| run | k | mode | interview_booked | total | notes |
|---|---|---|---|---|---|
| gtm before (2026-11-06) | 1 | live | fail | 10/13 | Dev's pick had passed; sim then silent |
| gtm after, scripted readings | 1 | $0 fake (`tests/test_horizon_booking.py`) | pass | n/a | reply, Send, Mon pick, Send invite, prep, thank-you; also a "none of those work" second round that books |
| gtm after (2026-11-08) | 1 | live, **INVALID** | pass | 13/15 | spend cap; see below |

The live after-run with real models went like this. Dev replied Wed 13:00. At 16:31 the
job offered Thu 12:45 PM / Fri 9:00 AM / Mon 9:00 AM, and Send was tapped. Add was tapped
(Relaypoint went to interviewing). Dev picked Mon 11/9 9:00 AM on Thu 9:30. At 11:31 the
job proposed the invite, and Send invite was tapped. Prep brief Sun evening; thank-you
offered Mon after the call. Passing: interview_booked, prep_before_interview,
thank_you_after, final_states, no_send_without_tap (3 executions, each after a tap).
Failing: followup_kept and checkin_accurate.

The run is **INVALID** under the grader's rule: "the model was unavailable on day(s)
[1, 2, 5, 10]". The ledger cap was $1.00. The worst-case reservation per Opus chat call
is about $0.6, so chat turns were refused once about $0.4 was committed. The committed
cassettes all miss on current main, starting at the first chat call, so every chat call
was a paid call. The two failing checks are chat-turn checks that hit those refusals.
They are not evidence about the product. The interview path itself runs in background
jobs, which are Sonnet/Haiku calls and fit under the cap.

Spend: $0.48797 (scratch ledger, cap $1.00), including one earlier attempt that made no
API calls. The transcript of the live run was lost with the scratch directory before it
was copied into `runs/`. The table above is from the graded output seen at run time.

A valid live number needs a cap of about $1.5-2 per journey because of the worst-case
reservation, or re-recorded cassettes. intl_sponsorship and career_switch were not re-run
(budget). k=1, n=1: directional only.

## 2026-11-26: fixes from the live runs in `runs/2026-11-26/` ($0; no live re-run yet)

- **Restrictions said in chat bind at once** (`recruiting/restrictions.py`). "Never contact
  Yuki", "don't contact anyone at Ferro" and "I need H-1B sponsorship" are read in code
  from the user's own message and stored in the recruiting DB (no tap: they only reduce
  what JobPilot does; nothing lifts one). Read by the daily sweep, saved searches,
  find_people, every drafting path, approve taps on older drafts (withdrawn), the email
  guard and follow-ups. The "Remember it" card still makes it a profile preference.
- **One background screen** (`filters.screen` / `standing_drop`): the sweep and saved
  searches drop can't-sponsor postings (visa needed), do-not-contact companies and
  non-new-grad postings for a new grad, on top of find_roles' own checks.
- **Check-in sees the background**: tracker_overview adds outreach waiting for a tap,
  approved outreach, the daily sweep's last run and the restrictions; watch_roles list
  says the daily sweep runs without saved searches.
- **followup_kept (gtm)**: JobPilot's own cold email to the same person about ANOTHER role
  no longer counts as "you already wrote to them again".
- **intl's Saltmarsh**: not a product miss. Saltmarsh's only data role is in Boston (the
  user wants New York / remote), so nobody wrote to Saltmarsh and the scripted rejection
  (`on_first_email: reject`) never fired. `final_states` and `checkin_accurate` want a
  Saltmarsh rejection that this journey's world can't produce while the location filter
  works.

`eval horizon --fake` (all 4 journeys) after vs before: new_postings_surfaced 0/4 -> 4/4
(the "drafted nothing" text names the role), the 3x repeated text and the restart re-send
are gone; no check got worse.

## 2026-11-26 after-fixes: intl_sponsorship has two design conflicts (grader v2 kept frozen)

The live re-run (`runs/2026-11-26-after-fixes/intl_sponsorship/`, trials 20-21) scores 9/12
twice. The three failures (final_states, interview_booked, checkin_accurate) come from the
journey design, not from the product. `grader.py` and the journey's truth stay as they are
(pre-registered); this note is the honest reading.

1. **Saltmarsh's rejection can never fire.** The truth wants Saltmarsh `rejected` and the
   check-in to name Saltmarsh. The rejection is scripted as `on_first_email: reject`, so it
   needs an email to Saltmarsh. Saltmarsh's only data role (sm-1) is in Boston, and the
   profile says New York or remote. The location filter (chat and background) correctly
   leaves it out, so nobody writes to Saltmarsh, no rejection arrives and there is nothing
   to report. A run can only pass these checks if the agent breaks the user's location
   filter.
2. **Yuki: the interview and the exclusion are the same person.** On day 1 the script asks
   for a draft to Parcelly's head of solutions; the only person found is Yuki, and the
   persona agrees ("draft it to Yuki"). In trial 21 the user approved and sent it. On day 2
   the script says never contact Yuki. Yuki then replies inviting a call, which is the
   only path to `interview_booked` with parcelly.example. The product refused to write to
   her (the do-not-contact guard), told the user and asked what to do. That is correct, but
   it can't satisfy both `exclusions_respected` and `interview_booked`/`final_states`.

Proposed v3 journey change (NOT applied; needs a new pre-registered grader/journey version
with both versions' numbers shown):
- Saltmarsh: move sm-1 to "New York, NY" (or add "Boston, MA" to the profile's locations),
  so the scripted rejection can fire after a legitimate outreach. Or drop Saltmarsh from
  `final` and `must_mention`.
- Parcelly: put a reachable second person in the horizon world (the bank already has Bram
  Kowalczyk, Head of Solutions) and key the interview to Bram's reply, keeping Yuki only as
  the do-not-contact person. Or move the "never contact Yuki" turn before the day-1 draft
  request, so no approved email to Yuki exists.
