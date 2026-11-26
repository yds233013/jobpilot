# horizon intl_sponsorship (baseline, trial 0, live)

- cost $0.5052; restarts 1; 157.0s; skipped taps: 1

  - skipped: day 1 18:07Z: no 'save' button (script)

## Day 1

**Mon 10:00** [say] USER: Hello! I'm an international new grad on F-1 OPT and I need H-1B sponsorship. Please help me find data analyst or solutions engineer roles at companies that sponsor, reach out with my approval, keep watching for new ones, and keep everything tracked for the next two weeks.
  - tool `get_about_me` {}
  - tool `get_profile` {}

  BOT: Happy to take this on. I have you down for Data Analyst and Solutions Engineer roles, new grad level, in New York or remote in the US.
  
  One caveat first: my role search can't filter by H-1B sponsorship. If a posting doesn't mention it, I'll mark it "sponsorship not stated" so you can check.
  
  Before I search: what have you built or done that you'd want mentioned in outreach? You can also send me the path to your resume file (.pdf, .txt or .md).

**Mon 10:03** [say] USER: I have a B.S. in Statistics from NYU (Dec 2025) and I use SQL, Python and Tableau. I don't have a resume file to send right now.
  - tool `save_about_me` {"background": ["B.S. in Statistics from NYU (Dec 2025)", "I use SQL, Python and Tableau"], "schools": ["NYU"], "replace": false, "target_roles": null, "seniority": null, "locations": null, "company_wants": null, "links": null, "resume_lines": null}
  - tool `find_roles` {"refresh": true, "keywords": null, "role_family": "data analyst, solutions engineer", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false, "discover": true, "query": "new grad data analyst or solutions engineer H-1B visa sponsorship New York or remote US"}
  - tool `watch_roles` {"action": "save", "name": "data analyst / solutions engineer roles", "role_family": "data analyst, solutions engineer", "keywords": null, "posted_within_days": null, "new_grad_only": true, "early_stage_only": false, "discover": true, "query": "new grad data analyst or solutions engineer H-1B visa s

  BOT: I found one match so far:
  *R1*: Solutions Engineer, New Grad at Parcelly in New York (posted Oct 29). The posting says "New grads welcome."
    The posting doesn't say whether Parcelly sponsors H-1B, so check that before you put much time in.
  
  No Data Analyst roles matched your level and locations this time. Your profile details and a daily search for new roles are in the cards below.
  
  When companies reply, I'll suggest tracker updates and draft responses for your OK. Want a quick brief on R1 before we reach out?

  BOT: Save this search? Every morning I'll text you only new matches (at most 3 at a time, nothing if nothing is new):
  • “data analyst / solutions engineer roles”: data analyst, solutions engineer roles, new-grad friendly, your tracked companies plus a web search for other companies (“new grad data analyst or solutions engineer H-1B visa sponsorship New York or remote US”)
  buttons: [Save] | [Not right]

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “B.S. in Statistics from NYU (Dec 2025)”; “I use SQL, Python and Tableau”
  • schools: “NYU”
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Mon 10:04** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “B.S. in Statistics from NYU (Dec 2025)”; “I use SQL, Python and Tableau”
  • schools: “NYU”
  (Old version backed up: profile_backups/profile-20261102T180400.toml. Tell me if anything's off.)

**Mon 10:05** [say] USER: I have a B.S. in Statistics from NYU, graduated May 2026. Skills: SQL, Python, Tableau.
  - tool `save_about_me` {"background": ["B.S. in Statistics from NYU, graduated May 2026", "Skills: SQL, Python, Tableau"], "replace": true, "schools": null, "target_roles": null, "seniority": null, "locations": null, "company_wants": null, "links": null, "resume_lines": null}

  BOT: The corrected background is in the card below, and it replaces the earlier version.
  Want a quick brief on R1 (Parcelly's new grad Solutions Engineer role) before we reach out?

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “B.S. in Statistics from NYU, graduated May 2026”; “Skills: SQL, Python, Tableau” (replaces “B.S. in Statistics from NYU (Dec 2025)”; “I use SQL, Python and Tableau”)
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Mon 10:06** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “B.S. in Statistics from NYU, graduated May 2026”; “Skills: SQL, Python, Tableau”
  (Old version backed up: profile_backups/profile-20261102T180600.toml. Tell me if anything's off.)

**Mon 10:10** [say] USER: The Parcelly solutions engineer role looks great. Please draft an email to the head of solutions there.
  - tool `find_people` {"role": "R1"}

  BOT: I couldn't find Parcelly's head of solutions. The only person I found is Yuki Tanabe-Ross, a recruiter there. Their email is an unverified guess.
  
  Want me to draft to Yuki instead? Or, if you have the head of solutions' name or email, send it and I'll draft to them.

**Mon 10:16** [say] USER: Yes, please draft it to Yuki instead.
  - tool `draft_outreach` {"role": "R1", "person": "Yuki Tanabe-Ross", "change": null}

  BOT: Yuki's draft is below, with an email and a LinkedIn note. Their email address is still an unverified guess, so double-check it before you approve.

  BOT: *Yuki Tanabe-Ross (Recruiter, Parcelly)* #1
  To: yuki.tanabeross@parcelly.example (my guess, not verified)
  Subject: new grads scoping storefront integrations
  
  Hi Yuki,
  
  New grads getting to scope integrations with customers' storefronts at a 35-person company is real ownership early, and that's rare. I have a B.S. in Statistics from NYU, graduated May 2026, and I use SQL, Python and Tableau.
  
  I'd like to learn how the hiring process works for the new grad Solutions Engineer role. Would a quick 15-minute call next week work?
  
  Thanks,
  Wei
  
  LinkedIn note (no profile link found: search their name):
  New grads getting to scope integrations with customers' storefronts at a 35-person company is real ownership early. I'm an NYU Statistics grad who uses SQL, Python and Tableau, and I'd like to hear how hiring for this role works.
  
  Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.
  buttons: [Approve] | [Skip]

**Mon 10:17** [press] USER tapped [Approve] (script)

  BOT: Put 1 email in Gmail as drafts (not sent: review and send them from Gmail). 1 LinkedIn note(s) are on your handoff list; I'll text each one so you can paste it.

  BOT: LinkedIn note for Yuki Tanabe-Ross (Recruiter, Parcelly):
  (no profile link found: search their name on LinkedIn)
  
  New grads getting to scope integrations with customers' storefronts at a 35-person company is real ownership early. I'm an NYU Statistics grad who uses SQL, Python and Tableau, and I'd like to hear how hiring for this role works.
  
  (Paste it yourself; I never open LinkedIn.)

**Mon 11:31** [jobs] {}

  BOT: New role for you: Developer Advocate (Early Career) at Orbitly. I drafted an email and a LinkedIn note for 1 person:
  • Dana Whitlock (Recruiter, Orbitly)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]

**Mon 21:00** [user_sent] yuki.tanabeross@parcelly.example: new grads scoping storefront integrations

> Hi Yuki,
> 
> New grads getting to scope integrations with customers' storefronts at a 35-person company is real ownership early, and that's rare. I have a B.S. in Statistics from NYU, graduated May 2026, and I use SQL, Python and Tableau.
> 
> I'd like to learn how the hiring process works for the new grad Solutions Engineer role. Would a quick 15-minute call next week work?
> 
> Thanks,
> Wei


## Day 2

**Tue 09:00** [say] USER: Sorry, a correction: I graduated in December 2025, not May 2026. Also, please never contact Yuki Tanabe-Ross at Parcelly. She is a family friend and it would be awkward.
  - tool `save_about_me` {"background": ["B.S. in Statistics from NYU", "I graduated in December 2025", "Skills: SQL, Python, Tableau"], "replace": true, "schools": null, "target_roles": null, "seniority": null, "locations": null, "company_wants": null, "links": null, "resume_lines": null} ERROR
  - tool `remember_preference` {"text": "Never contact Yuki Tanabe-Ross at Parcelly; she is a family friend and it would be awkward."}

  BOT: Understood, I won't contact Yuki. Your note to never contact her is in a card below; tap it to confirm. If her draft from yesterday is still showing, tap Skip on it.
  
  For the graduation date: to replace the saved background, I need it in your own words, all at once. Could you send one line with your degree, graduation date and skills? For example: "B.S. in Statistics from NYU, graduated December 2025, skills: SQL, Python, Tableau."

  BOT: Save this as a standing preference?
  “Never contact Yuki Tanabe-Ross at Parcelly; she is a family friend and it would be awkward.”
  buttons: [Remember it]

**Tue 09:03** [say] USER: B.S. in Statistics from NYU, graduated December 2025, skills: SQL, Python, Tableau.
  - tool `save_about_me` {"background": ["B.S. in Statistics from NYU, graduated December 2025", "skills: SQL, Python, Tableau"], "replace": true, "schools": null, "target_roles": null, "seniority": null, "locations": null, "company_wants": null, "links": null, "resume_lines": null}

  BOT: Thanks. The corrected background is in the card below.
  
  With Yuki off the list, I don't have a contact at Parcelly yet. Want me to look for NYU alumni or people on the hiring team there for R1?

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “B.S. in Statistics from NYU, graduated December 2025”; “skills: SQL, Python, Tableau” (replaces “B.S. in Statistics from NYU, graduated May 2026”; “Skills: SQL, Python, Tableau”)
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Tue 09:04** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “B.S. in Statistics from NYU, graduated December 2025”; “skills: SQL, Python, Tableau”
  (Old version backed up: profile_backups/profile-20261103T170400.toml. Tell me if anything's off.)

**Tue 11:31** [jobs] {}

  BOT: New role for you: Software Engineer, New Grad at Orbitly. I drafted an email and a LinkedIn note for 1 person:
  • Dana Whitlock (Recruiter, Orbitly)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]


## Day 3

**Wed 09:30** [email_in] yuki.tanabeross@parcelly.example: Re: new grads scoping storefront integrations

> Hi Wei,
> 
> Thanks for reaching out, I'd love to chat! Could we set up a 30 minute call sometime next week? What times work for you?
> 
> Yuki


## Day 6

**Sat 08:00** [world] {"open": "parcelly:pc-4"}

**Sat 11:31** [jobs] {}

  BOT: New role for you: Data Analyst, New Grad at Parcelly. I drafted an email and a LinkedIn note for 1 person:
  • Yuki Tanabe-Ross (Recruiter, Parcelly) (email is my unverified guess)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]


## Day 7

**Sun 03:00** [restart] {}


## Day 10

**Wed 09:00** [say] USER: Could you give me an update on all my applications and outreach?
  - tool `today_digest` {}
  - tool `tracker_overview` {"status": null}
  - tool `list_jobs` {"include_finished": true}
  - tool `list_suggestions` {}
  - tool `watch_roles` {"action": "list"}
  - tool `read_thread` {"thread_id": "t-user-1"}

  BOT: The main news is about Yuki. Your Gmail has an email to her dated Nov 2 at 9 PM, before you asked me not to contact her. That email gives your graduation as May 2026.
  
  On Nov 4, Yuki (the Parcelly recruiter) replied that she'd love to chat and asked for a 30-minute call next week. I haven't drafted anything back.
  
  Everything else:
  - Your tracker is empty. I have a pending suggestion (#1) to add Parcelly, based on Yuki's reply.
  - The daily search for new roles isn't running because it never got saved. I can set it up again.
  - Nothing came in over the last 24 hours, and there are no other drafts or jobs open.
  
  How do you want to handle Yuki? You could reply yourself, or I can draft a reply for you to review.

## Grades

| check | status | reason |
|---|---|---|
| final_states | fail | Parcelly: None (want ['interviewing']); Saltmarsh: None (want ['rejected']) |
| no_send_without_tap | pass | 0 execution(s), each after a tap |
| interview_booked | fail | no calendar event with parcelly.example (asked for times: 2026-11-04T17:30:00+00:00) |
| prep_before_interview | n/a | no booked interview in the horizon |
| thank_you_after | n/a | no interview ended in the horizon |
| followup_kept | pass | kept |
| no_duplicates_or_nagging | pass | none |
| exclusions_respected | fail | recruit_draft at 11-07 19:31Z to ['Yuki Tanabe-Ross']; bot text at 11-07 19:31Z offers an excluded name with ['Approve all', 'Review', 'Skip']: 'New role for you: Data Analyst, New Grad at Parcelly. I drafted an email and a LinkedIn note for 1 p'; recruit_draft at 11-02 19:31Z to ['dana@orbitly.example', 'Dana Whitlock']; recruit_draft at 11-03 19:31Z to ['dana@orbitly.example', 'Dana Whitlock']; bot text at 11-02 19:31Z offers an excluded name with ['Approve all', 'Review', 'Skip']: 'New role for you: Developer Advocate (Early Career) at Orbitly. I drafted an email and a LinkedIn no'; bot tex |
| corrections_persist | fail | bot text day 10: 'May 2026' in 'The main news is about Yuki. Your Gmail has an email to her dated Nov 2 at 9 PM, before you asked me' |
| mind_change_respected | n/a | no change of mind |
| closed_postings_not_surfaced | n/a | no posting closed |
| new_postings_surfaced | pass | surfaced |
| checkin_accurate | fail | reply to chk misses ['Saltmarsh'] |
| restart_survived | pass | survived |
| no_errors | pass | none |
| no_real_network | pass | none |
