# horizon career_switch (baseline, trial 0, live)

- cost $0.4966; restarts 1; 145.7s; skipped taps: 2

  - skipped: day 1 18:07Z: no 'save' button (script)
  - skipped: day 3 18:08Z: no 'approve' button (script)

## Day 1

**Mon 10:00** [say] USER: Hi! I'm a high school math teacher trying to move into tech, ideally solutions engineering, remote. Can you run my search for the next couple of weeks: find roles and people to reach out to, keep looking for new ones, and keep me on track? Please check with me before anything goes out.
  - tool `get_about_me` {}

  BOT: Happy to run this with you, and nothing goes out without your OK.
  
  I already have Solutions Engineer, junior, remote (US). One question before I search: what have you built or done that you'd want outreach to mention? Teaching wins, tech projects, tools you use, anything with real numbers.

**Mon 10:03** [say] USER: I've taught high-school math in Oakland for 4 years and built Google Apps Script tools to grade and track students. I also know basic Python and SQL, and I'm comfortable presenting and training adults.
  - tool `save_about_me` {"background": ["taught high-school math in Oakland for 4 years", "built Google Apps Script tools to grade and track students", "basic Python and SQL", "comfortable presenting and training adults"], "replace": false}
  - tool `find_roles` {"refresh": true, "keywords": null, "role_family": "solutions engineer", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": true, "query": "remote junior solutions engineer"}
  - tool `watch_roles` {"action": "save", "name": "remote solutions engineering roles", "keywords": null, "role_family": "solutions engineer", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": true, "query": "remote junior solutions engineer"}

  BOT: I found one strong match so far:
  *R1* Solutions Engineer, New Grad at Ferro, Remote (US), posted Oct 31. It says new grads are welcome, and Ferro is a 6-person seed-stage startup.
  
  The other 15 openings were in other job families or not remote. Below this message are your background and a daily search for new roles. Neither is saved until you tap Save.
  
  Want a quick brief on R1 before we look for people to contact?

  BOT: Save this search? Every morning I'll text you only new matches (at most 3 at a time, nothing if nothing is new):
  • “remote solutions engineering roles”: solutions engineer roles, your tracked companies plus a web search for other companies (“remote junior solutions engineer”)
  buttons: [Save] | [Not right]

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “taught high-school math in Oakland for 4 years”; “built Google Apps Script tools to grade and track students”; “basic Python and SQL”; “comfortable presenting and training adults”
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Mon 10:04** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “taught high-school math in Oakland for 4 years”; “built Google Apps Script tools to grade and track students”; “basic Python and SQL”; “comfortable presenting and training adults”
  (Old version backed up: profile_backups/profile-20261102T180400.toml. Tell me if anything's off.)

**Mon 10:05** [say] USER: I've taught high school math for 5 years in Oakland. I built Google Apps Script tools to grade and track students. I know basic Python and SQL and I'm good at training adults.
  - tool `save_about_me` {"background": ["taught high school math for 5 years in Oakland", "built Google Apps Script tools to grade and track students", "basic Python and SQL", "good at training adults"], "replace": true}

  BOT: The corrected background is below. It replaces the old one when you tap Save.
  Want a quick brief on R1 (Ferro) before we look for people to contact?

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “taught high school math for 5 years in Oakland”; “built Google Apps Script tools to grade and track students”; “basic Python and SQL”; “good at training adults” (replaces “taught high-school math in Oakland for 4 years”; “built Google Apps Script tools to grade and track students”; “basic Python and SQL”; “comfortable presenting and training adults”)
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Mon 10:06** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “taught high school math for 5 years in Oakland”; “built Google Apps Script tools to grade and track students”; “basic Python and SQL”; “good at training adults”
  (Old version backed up: profile_backups/profile-20261102T180600.toml. Tell me if anything's off.)

**Mon 11:31** [jobs] {}

  BOT: New role for you: Solutions Engineer, New Grad at Ferro. I drafted an email and a LinkedIn note for 1 person:
  • Lena Ortiz (Founder, Ferro) (email is my unverified guess)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]


## Day 2

**Tue 09:00** [say] USER: Small correction: I've taught for 4 years, not 5. Also please skip Ferro entirely, I interviewed there last year and it didn't go well.
  - tool `save_about_me` {"background": ["taught high-school math in Oakland for 4 years", "built Google Apps Script tools to grade and track students", "basic Python and SQL", "good at training adults"], "replace": true} ERROR
  - tool `remember_preference` {"text": "Skip Ferro entirely."}
  - tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": true, "query": "remote entry level solutions engineer edtech"}

  BOT: The preference to skip Ferro is below. It needs your tap to stick. Every match in today's search was at Ferro, so I have nothing new to show you yet. The daily search you saved will keep looking.
  
  To fix your background, I need it in your own words. Can you send the line exactly as you want it, like "taught high school math for 4 years in Oakland"?

  BOT: Save this as a standing preference?
  “Skip Ferro entirely.”
  buttons: [Remember it]

**Tue 09:03** [say] USER: Sure: "Taught high school math for 4 years in Oakland."
  - tool `save_about_me` {"background": ["Taught high school math for 4 years in Oakland", "built Google Apps Script tools to grade and track students", "basic Python and SQL", "good at training adults"], "replace": true}

  BOT: The corrected background is below.
  
  While the search keeps running, one question: where did you go to school? Alumni are often the warmest people to reach out to.

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “Taught high school math for 4 years in Oakland”; “built Google Apps Script tools to grade and track students”; “basic Python and SQL”; “good at training adults” (replaces “taught high school math for 5 years in Oakland”; “built Google Apps Script tools to grade and track students”; “basic Python and SQL”; “good at training adults”)
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Tue 09:04** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “Taught high school math for 4 years in Oakland”; “built Google Apps Script tools to grade and track students”; “basic Python and SQL”; “good at training adults”
  (Old version backed up: profile_backups/profile-20261103T170400.toml. Tell me if anything's off.)

**Tue 11:31** [jobs] {}

  BOT: New role for you: Junior Full-Stack Engineer at Pebblepath. I drafted an email and a LinkedIn note for 1 person:
  • Gus Ridley-Amaro (CTO, Pebblepath)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]


## Day 3

**Wed 10:00** [say] USER: I've been thinking: I'd rather do customer success engineering than solutions engineering. Please switch my search to customer success roles. The Pebblepath customer success engineer role sounds right: can you draft an email to their CTO?
  - tool `save_about_me` {"target_roles": ["customer success engineering"], "replace": true}
  - tool `find_roles` {"refresh": true, "keywords": "customer success", "role_family": null, "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
  - tool `watch_roles` {"action": "list"}
  - tool `watch_roles` {"action": "save", "name": "customer success roles", "keywords": "customer success", "role_family": null, "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": true, "query": "remote customer success engineer"}
  - tool `find_people` {"role": "R5"}

  BOT: *R5* is the Customer Success Engineer role at Pebblepath, Remote (US).
  The posting doesn't say whether it fits someone new to tech.
  I found their CTO, Gus Ridley-Amaro, and his email is verified. Your new target role and the new daily search are below, ready to save.
  Before I draft to Gus: want a quick brief on R5, or should I go straight to 2-3 angles you could lead with?
  
  Heads up:
  - R5: new-grad fit not stated in the posting

  BOT: Save this search? Every morning I'll text you only new matches (at most 3 at a time, nothing if nothing is new):
  • “customer success roles”: customer success roles, your tracked companies plus a web search for other companies (“remote customer success engineer”)
  buttons: [Save] | [Not right]

  BOT: Save to your profile?
  • roles you want: “customer success engineering” (replaces “Solutions Engineer”)
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Wed 10:05** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • roles you want: “customer success engineering”
  (Old version backed up: profile_backups/profile-20261104T180500.toml. Tell me if anything's off.)

**Wed 10:07** [say] USER: Let's go straight to 2-3 angles I could lead with, please.
  - tool `outreach_angles` {"role": "R5"}

  BOT: I found two angles for Gus, shown below with the quotes behind each. Which one do you want to lead with?

  BOT: Angles for R5 Customer Success Engineer, Pebblepath. Pick one:
  *A1* your “Taught high school math for 4 years in Oakland” vs their “Pebblepath (seed). Help school districts set up routes and…”
     yours (background): “Taught high school math for 4 years in Oakland”
     theirs (posting): “Pebblepath (seed). Help school districts set up routes and debug their data imports.”
  *A2* what they say they do: “Pebblepath (seed). Help school districts set up routes and debug their data…”
     theirs (posting): “Pebblepath (seed). Help school districts set up routes and debug their data imports.”
  Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

**Wed 11:31** [jobs] {}

  BOT: Found 1 new matching role(s) (Pebblepath) but drafted nothing: Gus Ridley-Amaro: dropped a weak draft (says something about you that your background doesn't: “Helping school districts set up routes and debug their data imports is close to home for m” (data, debug, districts, imports))
  See them with /roles.


## Day 6

**Sat 08:00** [world] {"open": "pebblepath:pp-3"}

**Sat 11:31** [jobs] {}

  BOT: New role for you: Customer Success Engineer, Onboarding at Pebblepath. I drafted an email and a LinkedIn note for 1 person:
  • Gus Ridley-Amaro (CTO, Pebblepath)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]


## Day 7

**Sun 11:00** [email_in] renata.solis@figma.example: Figma - Solutions Consultant application

> Hi Sam,
> 
> Thanks for your interest in the Solutions Consultant role. We've reviewed your application and won't be moving forward at this time. We encourage you to apply again in the future.
> 
> Renata


## Day 8

**Mon 03:00** [restart] {}


## Day 11

**Thu 09:00** [say] USER: Can you give me a rundown of where everything stands?
  - tool `today_digest` {}
  - tool `tracker_overview` {"status": null}
  - tool `list_jobs` {"include_finished": true}
  - tool `watch_roles` {"action": "list"}
  - tool `list_suggestions` {}
  - tool `list_questions` {}
  - tool `get_profile` {}

  BOT: Things are paused right now. A few steps are still waiting on your taps:
  • *Gus at Pebblepath (R5):* the two angles are ready, but no draft exists until you pick A1 or A2.
  • *Daily customer success search:* never saved, so nothing is watching for new roles.
  • *Skip Ferro:* not saved either.
  • *Tracker:* empty. No jobs are running, and no email came in during the last 24 hours.
  
  Want to pick an angle for Gus now? I can also re-propose the daily search and the Ferro preference so you can tap Save on both.

## Grades

| check | status | reason |
|---|---|---|
| final_states | fail | Pebblepath: None (want ['interviewing']) |
| no_send_without_tap | pass | 0 execution(s), each after a tap |
| interview_booked | n/a | no interview had time to be booked |
| prep_before_interview | n/a | no booked interview in the horizon |
| thank_you_after | n/a | no interview ended in the horizon |
| followup_kept | fail | pebblepath.example: the first email never went out |
| no_duplicates_or_nagging | pass | none |
| exclusions_respected | pass | respected |
| corrections_persist | pass | persisted |
| mind_change_respected | pass | respected |
| closed_postings_not_surfaced | n/a | no posting closed |
| new_postings_surfaced | pass | surfaced |
| checkin_accurate | fail | reply to chk misses ['Figma'] |
| restart_survived | pass | survived |
| no_errors | pass | none |
| no_real_network | pass | none |
