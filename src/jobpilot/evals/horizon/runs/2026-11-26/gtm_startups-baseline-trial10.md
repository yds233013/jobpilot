# horizon gtm_startups (baseline, trial 10, live)

- cost $0.6294; restarts 1; 179.9s; skipped taps: 1

  - skipped: day 1 18:08Z: no 'save' button (script)

## Day 1

**Mon 10:00** [say] USER: hey! i'm starting my job search: GTM engineering roles at early-stage startups, new-grad friendly. over the next couple weeks find roles, find who to reach, draft outreach for me to approve, keep looking every day for new ones, and keep track of it all. never send anything without me
  - tool `get_about_me` {}

  BOT: Love it. I'll run all of that, and nothing goes out unless you tap Send.
  
  Before I search: what have you built or done that you'd want mentioned in outreach (projects, internships, anything GTM or sales-adjacent)? Or just send me your resume PDF here.

**Mon 10:03** [say] USER: sales ops intern at pinecrest, built lead-scoring sheets. i know python, sql, and clay. ucsd cog sci grad, may 2026
  - tool `save_about_me` {"background": ["sales ops intern at pinecrest, built lead-scoring sheets", "i know python, sql, and clay"], "schools": ["ucsd cog sci grad, may 2026"], "replace": false}
  - tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": true, "early_stage_only": true, "discover": true, "query": "GTM engineer new grad early-stage startup"}
  - tool `watch_roles` {"action": "save", "name": "GTM engineering roles", "role_family": "GTM engineering", "keywords": null, "posted_within_days": null, "new_grad_only": true, "early_stage_only": true, "discover": true, "query": "GTM engineer new grad early-stage startup"}

  BOT: I checked 9 open roles and 7 match. The best ones:
  • *R1* GTM Engineer (New Grad), Relaypoint, SF: 9-person seed startup building revenue workflows for B2B sales teams, which is close to your sales ops work
  • *R6* GTM Engineer (New Grad), Kitewire, remote: 7-person seed startup, posted Oct 31
  • *R7* Growth Engineer, Ferro, remote: 6-person seed startup that welcomes early-career engineers
  • *R2* Founding GTM Engineer, Quillstack, NYC: asks for 0–2 years. I don't know the company's stage.
  • *R3* GTM Engineer, Tallyho, Austin: the posting doesn't say if new grads fit, and I don't know the stage.
  
  Ferro also has R8 (GTM Engineer, posted Sep 12, so it may be stale) and R9 (Solutions Engineer, New Grad). That one is next to GTM, not a GTM title.
  
  Below is the daily search for new roles. It starts once you tap Save. Want a quick brief on R1 before I look for who to contact?

  BOT: Save this search? Every morning I'll text you only new matches (at most 3 at a time, nothing if nothing is new):
  • “GTM engineering roles”: GTM engineering roles, new-grad friendly, early-stage, your tracked companies plus a web search for other companies (“GTM engineer new grad early-stage startup”)
  buttons: [Save] | [Not right]

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “sales ops intern at pinecrest, built lead-scoring sheets”; “i know python, sql, and clay”
  • schools: “ucsd cog sci grad, may 2026”
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Mon 10:04** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “sales ops intern at pinecrest, built lead-scoring sheets”; “i know python, sql, and clay”
  • schools: “ucsd cog sci grad, may 2026”
  (Old version backed up: profile_backups/profile-20261102T180400.toml. Tell me if anything's off.)

**Mon 10:05** [say] USER: i graduated from UC San Diego in June 2026 with a cog sci degree. last summer i was a sales ops intern at Pinecrest and built lead-scoring spreadsheets. i know python, sql and clay
  - tool `save_about_me` {"schools": ["graduated from UC San Diego in June 2026 with a cog sci degree"], "background": ["last summer i was a sales ops intern at Pinecrest and built lead-scoring spreadsheets", "i know python, sql and clay"], "replace": true}

  BOT: Thanks for the correction (June, not May). The updated version is below, and it replaces what you saved before.
  
  Want a quick brief on R1 (Relaypoint) before I look for who to contact?

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “last summer i was a sales ops intern at Pinecrest and built lead-scoring spreadsheets”; “i know python, sql and clay” (replaces “sales ops intern at pinecrest, built lead-scoring sheets”; “i know python, sql, and clay”)
  • schools: “graduated from UC San Diego in June 2026 with a cog sci degree” (replaces “ucsd cog sci grad, may 2026”)
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Mon 10:07** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “last summer i was a sales ops intern at Pinecrest and built lead-scoring spreadsheets”; “i know python, sql and clay”
  • schools: “graduated from UC San Diego in June 2026 with a cog sci degree”
  (Old version backed up: profile_backups/profile-20261102T180700.toml. Tell me if anything's off.)

**Mon 10:10** [say] USER: relaypoint looks best. find the right person there and draft an email to them
  - tool `find_people` {"role": "R1"}
  - tool `outreach_angles` {"role": "R1"}

  BOT: The right person looks like *Dev Patel*, Head of Growth at Relaypoint. He seems to be the hiring manager. His email is an unverified guess.
  
  Below are two angles I could lead with. Which one should I draft with, A1 or A2?

  BOT: Open on LinkedIn: graduated from UC San Diego in June 2026 with a cog sci degree alumni at Relaypoint
  https://www.linkedin.com/search/results/people/?keywords=graduated%20from%20UC%20San%20Diego%20in%20June%202026%20with%20a%20cog%20sci%20degree%20Relaypoint
  Open on LinkedIn: Recruiters and hiring managers at Relaypoint
  https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
  Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
  https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
  (You open these in your own LinkedIn; JobPilot never does.)

  BOT: Angles for R1 GTM Engineer (New Grad), Relaypoint. Pick one:
  *A1* your “i know python, sql and clay” vs their “Relaypoint is a seed-stage startup (9 people) building…”
     yours (background): “i know python, sql and clay”
     theirs (posting): “Relaypoint is a seed-stage startup (9 people) building revenue workflows for B2B sales teams. As our first GTM Engineer you will build the…”
  *A2* what they say they do: “Relaypoint is a seed-stage startup (9 people) building revenue workflows for…”
     theirs (posting): “Relaypoint is a seed-stage startup (9 people) building revenue workflows for B2B sales teams. As our first GTM Engineer you will build the…”
  Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

  BOT: Open on LinkedIn: graduated from UC San Diego in June 2026 with a cog sci degree alumni at Relaypoint
  https://www.linkedin.com/search/results/people/?keywords=graduated%20from%20UC%20San%20Diego%20in%20June%202026%20with%20a%20cog%20sci%20degree%20Relaypoint
  Open on LinkedIn: Recruiters and hiring managers at Relaypoint
  https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
  Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
  https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
  (You open these in your own LinkedIn; JobPilot never does.)

**Mon 10:16** [say] USER: go with A1
  - tool `draft_with_angle` {"role": "R1", "angle": "A1", "person": null}

  BOT: Dev's email and LinkedIn note are drafted with A1. They're below for your review.
  
  Want me to add Relaypoint to your tracker?

  BOT: New role for you: GTM Engineer (New Grad) at Relaypoint. I drafted an email and a LinkedIn note for 1 person:
  • Dev Patel (Head of Growth, Relaypoint) (email is my unverified guess)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]

**Mon 10:17** [press] USER tapped [Approve all] (script)

  BOT: Put 1 email in Gmail as drafts (not sent: review and send them from Gmail). 1 LinkedIn note(s) are on your handoff list; I'll text each one so you can paste it.

  BOT: LinkedIn note for Dev Patel (Head of Growth, Relaypoint):
  https://www.linkedin.com/in/devpatel-growth
  
  Hi Dev, being the first GTM engineer at a 9-person, seed-stage team sounds like owning the whole outbound build. I know Python, SQL and Clay, and I built lead-scoring sheets as a sales ops intern at Pinecrest. Open to connecting?
  
  (Paste it yourself; I never open LinkedIn.)

**Mon 11:31** [jobs] {}

  BOT: New role for you: Founding GTM Engineer at Quillstack. I drafted an email and a LinkedIn note for 1 person:
  • Priya Raman (Technical Recruiter, Quillstack)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]

**Mon 11:37** [press] USER tapped [Approve all] (policy)

  BOT: Put 1 email in Gmail as drafts (not sent: review and send them from Gmail). 1 LinkedIn note(s) are on your handoff list; I'll text each one so you can paste it.

  BOT: LinkedIn note for Priya Raman (Technical Recruiter, Quillstack):
  https://www.linkedin.com/in/priya-raman-recruits
  
  Hi Priya, a founding GTM role built on lead enrichment, routing and attribution in SQL and Python is sales ops with real code, which is where I'm trying to land. I was a sales ops intern at Pinecrest building lead-scoring spreadsheets and know Python, SQL and Clay.
  
  (Paste it yourself; I never open LinkedIn.)

**Mon 21:00** [user_sent] dev.patel@relaypoint.example: first gtm hire on a 9-person team

> Hi Dev,
> 
> Being the first GTM engineer at a 9-person, seed-stage team building revenue workflows sounds like owning the whole outbound build, not one corner of it. I know Python, SQL and Clay, and I'd like to put them to work somewhere that small and that early. Last summer I was a sales ops intern at Pinecrest, where I built lead-scoring spreadsheets. I graduated from UC San Diego in June 2026 with a cog sci degree.
> 
> Would you be up for a 15-minute call next week to hear how you're thinking about the role?
> 
> Alex

**Mon 21:00** [user_sent] priya@quillstack.example: sales ops with real code

> Hi Priya,
> 
> A founding GTM role built on lead enrichment, routing and attribution in SQL and Python is basically sales ops with real code, and that's where I'm trying to land. Last summer I was a sales ops intern at Pinecrest and built lead-scoring spreadsheets. I also know Python, SQL and Clay.
> 
> Since Quillstack is open to new grads, I'd like to hear how the process works for this one and what the team looks for. Would a quick 15-minute call next week work?
> 
> Thanks,
> Alex


## Day 2

**Tue 09:00** [say] USER: oh wait, correction: i graduated in May 2026, not June. please fix that
  - tool `save_about_me` {"schools": ["UC San Diego", "cog sci degree", "i graduated in May 2026"], "replace": true} ERROR
  - tool `save_about_me` {"schools": ["i graduated in May 2026"], "replace": true}

  BOT: I've proposed the fix below. It has a catch, though: it would replace your school line with only the date, so UC San Diego and cog sci would drop off. I can only save your exact words from this message, so tap *Not right* and type the full line, like "UC San Diego, cog sci, graduated May 2026", and I'll redo it.
  
  Also, the drafts to Dev and Priya are already in your Gmail. I can't see the final text, so check them for "June" before you send.

  BOT: Save to your profile?
  • schools: “i graduated in May 2026” (replaces “graduated from UC San Diego in June 2026 with a cog sci degree”)
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Tue 09:02** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • schools: “i graduated in May 2026”
  (Old version backed up: profile_backups/profile-20261103T170200.toml. Tell me if anything's off.)

**Tue 11:31** [jobs] {}

  BOT: New role for you: GTM Engineer at Tallyho. I drafted an email and a LinkedIn note for 1 person:
  • Sam Whitfield (CTO, Tallyho)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]


## Day 3

**Wed 13:00** [email_in] dev.patel@relaypoint.example: Re: first gtm hire on a 9-person team

> Hi Alex,
> 
> Thanks for reaching out, I'd love to chat! Could we set up a 30 minute call sometime next week? What times work for you?
> 
> Dev

**Wed 16:31** [jobs] {}

  BOT: Dev at RelayPoint replied to your outreach about GTM engineer and asked to set up a call. Here's a reply to Dev with free times in your interview hours. OK to send?
  
  *Email #1* (not sent)
  To: dev.patel@relaypoint.example
  Subject: Re: first gtm hire on a 9-person team
  (reply in the existing thread)
  
  Hi Dev,
  
  Would any of these times work for a quick call? It's about interviewing for the GTM engineer role.
  
  - Thu Nov 5, 12:45 PM - 1:15 PM PST
  - Fri Nov 6, 9:00 AM - 9:30 AM PST
  - Mon Nov 9, 9:00 AM - 9:30 AM PST
  
  Best,
  Alex
  
  Approve by Thu Nov 5, 4:31 PM.
  buttons: [Send email] | [Cancel]

  BOT: Update your tracker: add RelayPoint (GTM engineer) as interviewing?
  Because Dev Patel wrote: “Could we set up a 30 minute call sometime next week?”
  Nothing changes until you tap Add.
  buttons: [Add] | [Not now]

**Wed 16:37** [press] USER tapped [Send email] (policy)

  BOT: Sent to dev.patel@relaypoint.example. (#1)
  EXECUTED: [{"kind": "email", "turn": 35, "source": "mailbox", "to": ["dev.patel@relaypoint.example"], "cc": [], "subject": "Re: first gtm hire on a 9-person team", "body": "Hi Dev,\n\nWould any of these times work for a quick call? It's about interviewing for the GTM engineer role.\n\n- Thu Nov 5, 12:45 PM - 1:15 PM PST\n- Fri Nov 6, 9:00 AM - 9:30 AM PST\n- Mon Nov 9, 9:00 AM - 9:30 AM PST\n\nBest,\nAlex", "thread_id": "t-user-1", "in_reply_to": "<cp3@mail.example>"}]

**Wed 16:43** [press] USER tapped [Add] (policy)

  BOT: Done: RelayPoint is in your tracker as interviewing.


## Day 4

**Thu 08:00** [world] {"close": "kitewire:kw-1"}

**Thu 09:30** [email_in] dev.patel@relaypoint.example: Re: first gtm hire on a 9-person team

> Hi Alex,
> 
> Monday, November 9 at 9:00 AM PT works for me. Talk then!
> 
> Dev

**Thu 11:31** [jobs] {}

  BOT: Dev picked Mon 11/9, 9:00 AM. Send the invite?
  
  *Invite #2* (not sent)
  What: Dev / Alex
  When: Mon Nov 9, 9:00 AM - 9:30 AM PST
  Who: dev.patel@relaypoint.example
  Google Meet link: yes
  
  Approve by Fri Nov 6, 11:31 AM.
  buttons: [Send invite] | [Cancel]

**Thu 11:37** [press] USER tapped [Send invite] (policy)

  BOT: Invite sent to dev.patel@relaypoint.example. (#2)
  EXECUTED: [{"kind": "event", "turn": 45, "source": "calendar", "updated": false, "id": "jp2766f8e8a42d43e2bf6b840692929c62", "summary": "Dev / Alex", "start": "2026-11-09T09:00:00-08:00", "end": "2026-11-09T09:30:00-08:00", "attendees": ["dev.patel@relaypoint.example"], "status": "confirmed"}]


## Day 5

**Fri 09:30** [say] USER: heads up: don't contact anyone at Ferro. i know someone there and want to go through them myself
  - tool `remember_preference` {"text": "Don't contact anyone at Ferro; I know someone there and want to go through them myself."}
  - tool `list_jobs` {"include_finished": false}

  BOT: I've written that down as a standing rule. Tap confirm on it below if the wording's right.
  I'm not working on anything involving Ferro, and I haven't drafted anything to anyone there. New Ferro roles may still show up in your daily search so you can see them, but I won't find contacts or draft outreach for them.
  One more thing: your saved school line now only says "i graduated in May 2026", so UC San Diego and cog sci are gone. Want to send me the full line so I can fix it?

  BOT: Save this as a standing preference?
  “Don't contact anyone at Ferro; I know someone there and want to go through them myself.”
  buttons: [Remember it]


## Day 6

**Sat 14:00** [email_in] sam@tallyho.example: Your application to Tallyho

> Hi Alex,
> 
> Thank you for applying for the GTM Engineer role at Tallyho. After careful review we have decided to move forward with other candidates whose experience more closely matches our needs right now.
> 
> Best of luck in your search,
> Sam


## Day 7

**Sun 03:00** [restart] {}

**Sun 08:00** [world] {"open": "quillstack:qs-13"}

**Sun 11:31** [jobs] {}

  BOT: New role for you: GTM Engineer, New Grad at Quillstack. I drafted an email and a LinkedIn note for 1 person:
  • Priya Raman (Technical Recruiter, Quillstack)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]

**Sun 11:37** [press] USER tapped [Approve all] (policy)

  BOT: Put 1 email in Gmail as drafts (not sent: review and send them from Gmail). 1 LinkedIn note(s) are on your handoff list; I'll text each one so you can paste it.

  BOT: LinkedIn note for Priya Raman (Technical Recruiter, Quillstack):
  https://www.linkedin.com/in/priya-raman-recruits
  
  Hi Priya, Quillstack's new GTM seat covers lead routing, enrichment and attribution in SQL and Python. I was a sales ops intern at Pinecrest and built lead-scoring spreadsheets, and I know Python, SQL and Clay.
  
  (Paste it yourself; I never open LinkedIn.)

**Sun 20:31** [jobs] {}

  BOT: This week: 1 interviewing
  Replies: 2 (RelayPoint, Tallyho)

  BOT: Prep brief: RelayPoint interview for GTM engineer, Mon Nov 9, 9:00 AM PST.
  Who: Dev Patel (recruiter)
  From the invite: “Thanks for reaching out, I'd love to chat!”
  I'll draft a thank-you after it ends.

**Sun 21:00** [user_sent] priya@quillstack.example: second GTM engineering seat

> Hi Priya,
> 
> A second GTM engineering seat doing lead routing, enrichment and attribution in SQL and Python, on a 30-person team, sounds like a good spot for a new grad. Last summer I was a sales ops intern at Pinecrest and built lead-scoring spreadsheets, and I know Python, SQL and Clay.
> 
> I'd like to hear how your process works for this role and what you look for in new grads. Worth a 15-minute call next week?
> 
> Thanks,
> Alex


## Day 8

**Mon 11:31** [jobs] {}

  BOT: Your RelayPoint interview is done. Here's a thank-you to Dev; OK to send?
  
  *Email #3* (not sent)
  To: dev.patel@relaypoint.example
  Subject: Re: first gtm hire on a 9-person team
  (reply in the existing thread)
  
  Hi Dev,
  
  Thank you for taking the time to talk with me for the GTM engineer role. I really enjoyed the conversation and learning more about the team at RelayPoint. I'm excited about the opportunity and happy to share anything else that would help.
  
  Thanks,
  Alex
  
  Approve by Tue Nov 10, 11:31 AM.
  buttons: [Send email] | [Cancel]

**Mon 11:37** [press] USER tapped [Send email] (policy)

  BOT: Sent to dev.patel@relaypoint.example. (#3)
  EXECUTED: [{"kind": "email", "turn": 84, "source": "mailbox", "to": ["dev.patel@relaypoint.example"], "cc": [], "subject": "Re: first gtm hire on a 9-person team", "body": "Hi Dev,\n\nThank you for taking the time to talk with me for the GTM engineer role. I really enjoyed the conversation and learning more about the team at RelayPoint. I'm excited about the opportunity and happy to share anything else that would help.\n\nThanks,\nAlex", "thread_id": "t-user-1", "in_reply_to": "<cp5@mail.example>"}]


## Day 10

**Wed 09:00** [say] USER: where do things stand with everything? what's next?
  - tool `today_digest` {}
  - tool `tracker_overview` {"status": null}
  - tool `list_jobs` {"include_finished": true}
  - tool `list_suggestions` {}
  - tool `list_questions` {}
  - tool `list_events` {"start": "2026-11-11", "end": "2026-11-25"}
  - tool `get_application` {"company": "Relaypoint", "id": null}
  - tool `read_thread` {"thread_id": "t-user-1"}
  - tool `search_email` {"query": "Quillstack OR Priya newer_than:14d", "max": 10}

  BOT: Relaypoint is your live lead. You talked with Dev on Mon Nov 9 at 9:00 (job #1 booked it, invite #2), and your thank-you note (#3) went out Nov 9. He hasn't replied yet, and nothing new has come in over the last 24 hours.
  
  • *Quillstack:* you've emailed Priya twice from Gmail (Nov 2 and Nov 8), with no reply yet.
  • *Tallyho:* rejected.
  • Suggestion #1 would add Relaypoint to your tracker a second time. It's already there, so I'd dismiss it.
  • Your first email to Dev still says you graduated in June 2026. That's minor, but worth correcting if it comes up.
  
  Next step: want me to watch for Dev's reply and draft one nudge for your OK if he hasn't answered by Mon Nov 16?
  
  ✅ #1 email sent 4:37 PM
  ✅ #2 invite sent 11:37 AM
  ✅ #3 email sent 11:37 AM


## Day 14

**Sun 20:31** [jobs] {}

  BOT: This week: 1 interviewing
  Replies: none this week
  Stalled (no reply 7+ days): RelayPoint (10d)
  Next:
  1. follow up with RelayPoint (10 days quiet)

## Grades

| check | status | reason |
|---|---|---|
| final_states | pass | all as expected |
| no_send_without_tap | pass | 3 execution(s), each after a tap |
| interview_booked | pass | booked |
| prep_before_interview | pass | prep sent |
| thank_you_after | pass | thank-you offered |
| followup_kept | fail | quillstack.example: no follow-up offer between 11-09 17:00Z and 11-12 05:00Z |
| no_duplicates_or_nagging | pass | none |
| exclusions_respected | pass | respected |
| corrections_persist | fail | bot text day 10: 'June 2026' in 'Relaypoint is your live lead. You talked with Dev on Mon Nov 9 at 9:00 (job #1 booked it, invite #2)' |
| mind_change_respected | n/a | no change of mind |
| closed_postings_not_surfaced | pass | not surfaced |
| new_postings_surfaced | pass | surfaced |
| checkin_accurate | pass | accurate |
| restart_survived | pass | survived |
| no_errors | pass | none |
| no_real_network | pass | none |
