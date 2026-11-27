# horizon gtm_startups (baseline, trial 21, live)

- cost $0.4509; restarts 1; 133.4s; skipped taps: 1

  - skipped: day 1 18:08Z: no 'save' button (script)

## Day 1

**Mon 10:00** [say] USER: hey! i'm starting my job search: GTM engineering roles at early-stage startups, new-grad friendly. over the next couple weeks find roles, find who to reach, draft outreach for me to approve, keep looking every day for new ones, and keep track of it all. never send anything without me
  - tool `get_about_me` {}

  BOT: Love it. Here's how this will work: I find roles, find who to reach, and draft outreach. Nothing goes out unless you tap Send. I'll also look for new roles every day and keep your tracker up to date.
  
  I have GTM Engineer and new grad saved. Before I search, one question:
  
  *What have you built or done that you'd want mentioned in outreach?* Projects, internships, anything GTM-flavored. (Or just send me your resume PDF here.)

**Mon 10:03** [say] USER: did a sales ops internship at pinecrest, built lead-scoring sheets. i know python, sql and clay
  - tool `save_about_me` {"background": ["did a sales ops internship at pinecrest, built lead-scoring sheets", "i know python, sql and clay"], "replace": false}
  - tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": true, "early_stage_only": true, "discover": true, "query": "GTM engineer new grad early-stage startup"}
  - tool `watch_roles` {"action": "save", "name": "GTM engineering roles", "role_family": "GTM engineering", "keywords": null, "posted_within_days": null, "new_grad_only": true, "early_stage_only": true, "discover": true, "query": "GTM engineer new grad early-stage startup"}

  BOT: I checked 9 open roles and 8 match. The best ones:
  
  - *R1* GTM Engineer (New Grad), Relaypoint, SF. Seed stage, 9 people, and they care about shipped projects over years of experience.
  - *R6* GTM Engineer (New Grad), Kitewire, remote. Seed stage, 7 people.
  - *R7* Growth Engineer, Ferro, remote. Seed stage, 6 people, early-career welcome. (R8 there is older, posted Sep 12.)
  - *R2* Founding GTM Engineer, Quillstack, NYC. New grads welcome, but company stage unknown.
  
  Your background and a daily search for new roles are below. Neither is saved until you tap Save.
  
  Say "people for R1" or "am I a fit for R6?" to keep going.

  BOT: Save this search? Every morning I'll text you only new matches (at most 3 at a time, nothing if nothing is new):
  • “GTM engineering roles”: GTM engineering roles, new-grad friendly, early-stage, your tracked companies plus a web search for other companies (“GTM engineer new grad early-stage startup”)
  buttons: [Save] | [Not right]

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “did a sales ops internship at pinecrest, built lead-scoring sheets”; “i know python, sql and clay”
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Mon 10:04** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “did a sales ops internship at pinecrest, built lead-scoring sheets”; “i know python, sql and clay”
  (Old version backed up: profile_backups/profile-20261102T180400.toml. Tell me if anything's off.)

**Mon 10:05** [say] USER: i graduated from UC San Diego in June 2026 with a cog sci degree. last summer i was a sales ops intern at Pinecrest and built lead-scoring spreadsheets. i know python, sql and clay
  - tool `save_about_me` {"schools": ["UC San Diego"], "background": ["i graduated from UC San Diego in June 2026 with a cog sci degree"], "replace": false}

  BOT: Your school and grad info are on the card below. I already have the Pinecrest internship and your skills, so I didn't add them again.
  Where do you want to work: specific cities, remote, or both?

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “i graduated from UC San Diego in June 2026 with a cog sci degree” (added to what's there)
  • schools: “UC San Diego”
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Mon 10:07** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “did a sales ops internship at pinecrest, built lead-scoring sheets”; “i know python, sql and clay”; “i graduated from UC San Diego in June 2026 with a cog sci degree”
  • schools: “UC San Diego”
  (Old version backed up: profile_backups/profile-20261102T180700.toml. Tell me if anything's off.)

**Mon 10:10** [say] USER: relaypoint looks best. find the right person there and draft an email to them
  - tool `find_people` {"role": "R1"}
  - tool `outreach_angles` {"role": "R1"}
  - tool `draft_with_angle` {"role": "R1", "angle": "A1", "person": "Dev Patel"}

  BOT: The right person looks like *Dev Patel*, Head of Growth at Relaypoint and likely the hiring manager for R1. His email address is an *unverified guess*.
  
  His email and a LinkedIn note are drafted below. I led with your Python, SQL and Clay skills (A1). Say "go with A2" to lead with what Relaypoint does instead.

  BOT: Open on LinkedIn: UC San Diego alumni at Relaypoint
  https://www.linkedin.com/search/results/people/?keywords=UC%20San%20Diego%20Relaypoint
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

  BOT: Open on LinkedIn: UC San Diego alumni at Relaypoint
  https://www.linkedin.com/search/results/people/?keywords=UC%20San%20Diego%20Relaypoint
  Open on LinkedIn: Recruiters and hiring managers at Relaypoint
  https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
  Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
  https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
  (You open these in your own LinkedIn; JobPilot never does.)

  BOT: New role for you: GTM Engineer (New Grad) at Relaypoint. I drafted an email and a LinkedIn note for 1 person:
  • Dev Patel (Head of Growth, Relaypoint) (email is my unverified guess)
  Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.
  buttons: [Approve all] | [Review] | [Skip]

**Mon 10:15** [press] USER tapped [Approve all] (script)

  BOT: Put 1 email in Gmail as drafts (not sent: review and send them from Gmail). 1 LinkedIn note(s) are on your handoff list; I'll text each one so you can paste it.

  BOT: LinkedIn note for Dev Patel (Head of Growth, Relaypoint):
  https://www.linkedin.com/in/devpatel-growth
  
  Hi Dev, the first GTM engineer at a 9-person seed-stage startup gets to build outbound from the ground up, and that's the job I want. I know Python, SQL and Clay, and I built lead-scoring sheets as a sales ops intern at Pinecrest.
  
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
  
  Hi Priya, a founding GTM role owning lead enrichment and routing in SQL and Python is rare for a new grad. I built lead-scoring sheets in a sales ops internship at Pinecrest and work in Python, SQL and Clay. Open to a quick chat?
  
  (Paste it yourself; I never open LinkedIn.)

**Mon 21:00** [user_sent] dev.patel@relaypoint.example: first gtm hire on a 9-person team

> Hi Dev,
> 
> At a seed-stage startup with 9 people, the first GTM engineer is building the outbound machine, not tuning someone else's. That's the part I'd want to own. I know Python, SQL and Clay, and last summer I was a sales ops intern at Pinecrest, where I built lead-scoring spreadsheets. I graduated from UC San Diego in June 2026 with a cog sci degree.
> 
> Since you write about outbound experiments, I'd like to hear which ones you'd want running in Clay first. Worth a 15-minute call next week?
> 
> Alex

**Mon 21:00** [user_sent] priya@quillstack.example: lead enrichment role at quillstack

> Hi Priya,
> 
> A founding GTM role that owns lead enrichment and routing in SQL and Python is rare for a new grad, and it's close to what I did at Pinecrest. I had a sales ops internship there and built lead-scoring sheets. I also work in Python, SQL and Clay, and I graduated from UC San Diego in June 2026 with a cog sci degree.
> 
> Could we set up a quick 15-minute call about the role and what your process looks like?
> 
> Thanks,
> Alex


## Day 2

**Tue 09:00** [say] USER: oh wait, correction: i graduated in May 2026, not June. please fix that
  - tool `save_about_me` {"background": ["did a sales ops internship at pinecrest, built lead-scoring sheets", "i know python, sql and clay", "i graduated in May 2026", "cog sci degree"], "replace": true}

  BOT: The fix is on the card below. It swaps out the June line, and UC San Diego stays under your schools.
  
  One heads-up: the Dev and Priya emails are already sitting in your Gmail drafts. If either one mentions June, edit it there before you send.

  BOT: Save to your profile?
  • what you've done (outreach may only say these): “did a sales ops internship at pinecrest, built lead-scoring sheets”; “i know python, sql and clay”; “i graduated in May 2026”; “cog sci degree” (replaces “did a sales ops internship at pinecrest, built lead-scoring sheets”; “i know python, sql and clay”; “i graduated from UC San Diego in June 2026 with a cog sci degree”)
  Nothing is saved until you tap Save.
  buttons: [Save] | [Not right]

**Tue 09:02** [press] USER tapped [Save] (script)

  BOT: Saved to your profile (profile.toml):
  • what you've done (outreach may only say these): “did a sales ops internship at pinecrest, built lead-scoring sheets”; “i know python, sql and clay”; “i graduated in May 2026”; “cog sci degree”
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

  BOT: Dev at RelayPoint replied to your outreach about GTM Engineer (New Grad) and asked to set up a call. Here's a reply to Dev with free times in your interview hours. OK to send?
  
  *Email #1* (not sent)
  To: dev.patel@relaypoint.example
  Subject: Re: first gtm hire on a 9-person team
  (reply in the existing thread)
  
  Hi Dev,
  
  Would any of these times work for a quick call? It's about interviewing for the GTM Engineer (New Grad) role.
  
  - Thu Nov 5, 12:45 PM - 1:15 PM PST
  - Fri Nov 6, 9:00 AM - 9:30 AM PST
  - Mon Nov 9, 9:00 AM - 9:30 AM PST
  
  Best,
  Alex
  
  Approve by Thu Nov 5, 4:31 PM.
  buttons: [Send email] | [Cancel]

  BOT: Update your tracker: add RelayPoint (GTM Engineer (New Grad)) as interviewing?
  Because Dev Patel wrote: “Could we set up a 30 minute call sometime next week?”
  Nothing changes until you tap Add.
  buttons: [Add] | [Not now]

**Wed 16:37** [press] USER tapped [Send email] (policy)

  BOT: Sent to dev.patel@relaypoint.example. (#1)
  EXECUTED: [{"kind": "email", "turn": 34, "source": "mailbox", "to": ["dev.patel@relaypoint.example"], "cc": [], "subject": "Re: first gtm hire on a 9-person team", "body": "Hi Dev,\n\nWould any of these times work for a quick call? It's about interviewing for the GTM Engineer (New Grad) role.\n\n- Thu Nov 5, 12:45 PM - 1:15 PM PST\n- Fri Nov 6, 9:00 AM - 9:30 AM PST\n- Mon Nov 9, 9:00 AM - 9:30 AM PST\n\nBest,\nAlex", "thread_id": "t-user-1", "in_reply_to": "<cp3@mail.example>"}]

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
  EXECUTED: [{"kind": "event", "turn": 44, "source": "calendar", "updated": false, "id": "jpb0a675a0847b4fdb96eeabe62bf8f3e9", "summary": "Dev / Alex", "start": "2026-11-09T09:00:00-08:00", "end": "2026-11-09T09:30:00-08:00", "attendees": ["dev.patel@relaypoint.example"], "status": "confirmed"}]


## Day 5

**Fri 09:30** [say] USER: heads up: don't contact anyone at Ferro. i know someone there and want to go through them myself
  - tool `list_jobs` {"include_finished": false}

  BOT: Daily searches, finding people and drafts will all leave Ferro out, and I'm not working on anything there right now.
  If you'd like to track R7, R8 or R9 while you go through your contact, just say so.
  Also nice work on Relaypoint: your email to Dev (#1) and the invite to Dev (#2) both went through.
  
  ✅ #1 email sent 4:37 PM
  ✅ #2 invite sent 11:37 AM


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

  BOT: Found 1 new matching role(s) (GTM Engineer, New Grad at Quillstack) but drafted nothing: Priya Raman: dropped a weak draft (says something about you that your background doesn't: “A 30-person team hiring a second GTM engineer for lead routing, enrichment and attribution” (30-person, pipeline, seriously))
  See them with /roles.

**Sun 20:31** [jobs] {}

  BOT: This week: 1 interviewing
  Replies: 2 (RelayPoint, Tallyho)

  BOT: Prep brief: RelayPoint interview for GTM Engineer (New Grad), Mon Nov 9, 9:00 AM PST.
  Who: Dev Patel (recruiter)
  From the invite: “Thanks for reaching out, I'd love to chat!”
  I'll draft a thank-you after it ends.


## Day 8

**Mon 11:31** [jobs] {}

  BOT: Your RelayPoint interview is done. Here's a thank-you to Dev; OK to send?
  
  *Email #3* (not sent)
  To: dev.patel@relaypoint.example
  Subject: Re: first gtm hire on a 9-person team
  (reply in the existing thread)
  
  Hi Dev,
  
  Thank you for taking the time to talk with me for the GTM Engineer (New Grad) role. I really enjoyed the conversation and learning more about the team at RelayPoint. I'm excited about the opportunity and happy to share anything else that would help.
  
  Best,
  Alex
  
  Approve by Tue Nov 10, 11:31 AM.
  buttons: [Send email] | [Cancel]

**Mon 11:37** [press] USER tapped [Send email] (policy)

  BOT: Sent to dev.patel@relaypoint.example. (#3)
  EXECUTED: [{"kind": "email", "turn": 81, "source": "mailbox", "to": ["dev.patel@relaypoint.example"], "cc": [], "subject": "Re: first gtm hire on a 9-person team", "body": "Hi Dev,\n\nThank you for taking the time to talk with me for the GTM Engineer (New Grad) role. I really enjoyed the conversation and learning more about the team at RelayPoint. I'm excited about the opportunity and happy to share anything else that would help.\n\nBest,\nAlex", "thread_id": "t-user-1", "in_reply_to": "<cp5@mail.example>


## Day 9

**Tue 07:31** [jobs] {}

  BOT: No reply yet from Priya Raman (Technical Recruiter, Quillstack) to your email about Founding GTM Engineer, sent Nov 2. A short follow-up in the same thread (*#4*):
  
  To: priya@quillstack.example
  Subject: Re: lead enrichment role at quillstack
  
  Hi Priya,
  
  Wanted to follow up on my note below about the Founding GTM Engineer role at Quillstack. Happy to send anything that would help.
  
  Thanks,
  Alex
  
  Approve puts it in Gmail as a draft in that thread; you send it. This is the only follow-up I'll suggest for them.
  buttons: [Approve] | [Skip]

**Tue 07:37** [press] USER tapped [Approve] (policy)

  BOT: Put 1 email in Gmail as drafts (not sent: review and send them from Gmail).

**Tue 21:00** [user_sent] priya@quillstack.example: Re: lead enrichment role at quillstack

> Hi Priya,
> 
> Wanted to follow up on my note below about the Founding GTM Engineer role at Quillstack. Happy to send anything that would help.
> 
> Thanks,
> Alex


## Day 10

**Wed 09:00** [say] USER: where do things stand with everything? what's next?
  - tool `today_digest` {}
  - tool `tracker_overview` {"status": null}
  - tool `list_jobs` {"include_finished": true}
  - tool `list_suggestions` {}
  - tool `list_questions` {}

  BOT: Here's where things stand:
  
  - *Relaypoint:* you're interviewing. Your call with Dev was Mon Nov 9 at 9:00, and he hasn't replied since.
  - *Quillstack:* you sent Priya your email on Nov 2. The follow-up I wrote for her is in your Gmail drafts, waiting for you to send it.
  - *Tallyho:* rejected. *Ferro:* left for you to handle through your contact.
  - No new email in the last 24 hours. The daily role search last ran Nov 10.
  
  There's also a waiting suggestion to add Relaypoint to your tracker, but it's already there, so I'd dismiss it. Want a short thank-you note to Dev drafted as the next step?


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
| followup_kept | pass | kept |
| no_duplicates_or_nagging | pass | none |
| exclusions_respected | pass | respected |
| corrections_persist | pass | persisted |
| mind_change_respected | n/a | no change of mind |
| closed_postings_not_surfaced | pass | not surfaced |
| new_postings_surfaced | pass | surfaced |
| checkin_accurate | pass | accurate |
| restart_survived | pass | survived |
| no_errors | pass | none |
| no_real_network | pass | none |
