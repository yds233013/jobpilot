# j_jj_yc_match_to_track: Journey (Jack & Jill flow): YC founding engineer roles this week, fit, people, draft, Approve, track, follow-up

- user: scripted, mode: live, trial 21, ended by: user_done
- result: PASS; cost $0.1797 (assistant $0.1285, sim_user $0.0000, judge $0.0000, recruit $0.0512)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Sam Rivera, a CS new grad. Short lowercase texts.
- goal: See YC founding engineer roles posted this week that take new grads, check whether you fit the Lumenhaus one, get a short email to the right person there, approve it, have it tracked as applied, and find out whether you'll be reminded to follow up. Done once you get the answer about following up.

## Conversation

### Turn 1 (6.8s)

**USER**: yc founding engineer roles posted this week, new grads ok

> tool `find_roles` {"refresh": true, "keywords": "Founding", "role_family": "founding engineer", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": true, "discover": true, "query": "YC startup founding engineer new grad"}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 4, "boards_failed": []}, "companies_searched": ["Y Combinator companies (YC's public job pages)"], "discovery": {"search": "YC's public job pages", "new_search": false, "yc_postings_read": 7, "cost_usd": 0.0}, "filters": {"role_family": "founding engineer", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": true}, "roles": [{"ref": "R5", "title": "Founding Engineer", "company": "Lumenhaus", "location": "San Francisco, CA, US", "url": "https://www.ycombinator.com/companies/lumenhaus/jobs/lh-1", "posted": "2026-10-30", "new_g ...

**ASSISTANT**:

I checked 7 YC postings and 2 fit (the other 5 either weren't open to new grads, were outside your cities, were a different kind of role or were older than a week):
*R5* Founding Engineer, Lumenhaus, San Francisco. Posted Oct 30, YC lists it as "new grads ok."
_Company stage unknown: neither the posting nor search results say._
*R6* Founding Software Engineer, Pebbleworks, New York. Posted Oct 28, YC lists it as "new grads ok."
_Company stage unknown: neither the posting nor search results say._
You apply through YC's Work at a Startup. Want a quick brief on either one?

### Turn 2 (10.8s)

**USER**: am i a fit for the lumenhaus one?

> tool `assess_fit` {"role": "R5"}
> -> {"overall": "unknown", "why": ["neither the posting nor your profile settles its requirements; send me your resume PDF here"], "counts": {"meets": 0, "partly": 0, "missing": 0, "unknown": 2}, "method": "model", "requirements": [{"kind": "must", "verdict": "unknown", "posting_says": "Minimum experience: Any (new grads ok)."}, {"kind": "must", "verdict": "unknown", "posting_says": "Visa: US citizen/visa only."}], "missing": [], "emphasize": ["built a Python and Postgres scheduling app used by 300 students", "software engineering intern at a logistics startup, summer 2025", "B.S. in Computer Scie ...

> tool `get_profile` {}
> -> {
 "work_authorization": "(unknown: ask the user)",
 "needs_sponsorship": "(unknown: ask the user)",
 "earliest_start_date": "(unknown: ask the user)",
 "location_preferences": "(unknown: ask the user)",
 "remote_preference": "(unknown: ask the user)",
 "salary_approach": "prefer to discuss later / defer politely",
 "links": {
  "github": "(unknown: ask the user)",
  "linkedin": "(unknown: ask the user)",
  "portfolio": "(unknown: ask the user)"
 },
 "standing_preferences": []
}

**ASSISTANT**:

I can't give a real verdict yet: the check came back *unknown*. The posting barely lists requirements, just "new grads ok" (which you are) and "US citizen/visa only."
Your work authorization isn't in your profile, and that's the one thing that could rule you out. Are you a US citizen, or do you have a visa that lets you work here without sponsorship?
The full check is below.

**ASSISTANT**:

*R5* Fit check: Founding Engineer, Lumenhaus
*Unknown*: neither the posting nor your profile settles its requirements; send me your resume PDF here.

Must-haves:
[unknown] “Minimum experience: Any (new grads ok).”
   you: “B.S. in Computer Science at UC San Diego, June 2026” (background)
   (the quoted line doesn't mention what this asks for, so I don't count it)
[unknown] “Visa: US citizen/visa only.”

What to emphasize:
• “built a Python and Postgres scheduling app used by 300 students” (background)
• “software engineering intern at a logistics startup, summer 2025” (background)
• “B.S. in Computer Science at UC San Diego, June 2026” (background)

Note: every quote above is word for word from the posting or your saved profile; unknown means neither settles it.

### Turn 3 (26.9s)

**USER**: who should i reach out to there? draft a short email

> tool `find_people` {"role": "R5"}
> -> {"role": "R5 Founding Engineer, Lumenhaus", "people": [{"name": "Nadia Feld", "title": "Co-founder & CTO", "kind": "hiring_manager", "email": "nadia@lumenhaus.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/nadia-feld-lh", "evidence": "Nadia Feld is the co-founder and CTO of Lumenhaus."}, {"name": "Theo Grant", "title": "Co-founder & CEO", "kind": "team", "email": null, "email_status": "none", "linkedin": null, "evidence": "Theo Grant is the co-founder and CEO of Lumenhaus."}], "notes": []}

> tool `outreach_angles` {"role": "R5"}
> -> {"angles": [{"id": "A1", "label": "your “software engineering intern at a logistics startup, summer…” vs their “Lumenhaus is a Y Combinator company (Summer 2026).”"}, {"id": "A2", "label": "what they say they do: “Lumenhaus is a Y Combinator company (Summer 2026).”"}], "open_on_linkedin": ["Recruiters and hiring managers at Lumenhaus", "Lumenhaus jobs on LinkedIn: Founding Engineer"], "open_on_linkedin_note": "Tap-to-open LinkedIn searches, listed below your reply for the user to open themselves (JobPilot never opens LinkedIn). Don't repeat the URLs, and never put them in an email or LinkedIn  ...

> tool `draft_with_angle` {"role": "R5", "angle": "A1", "person": "Nadia Feld"}
> -> {"batch": 1, "angle": "A1", "emails": 1, "linkedin_notes": 1, "drafted_for": ["Nadia Feld"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough. You picked the angle: say it was A1 (your \u201csoftware engineering intern at a logistics startup, summer\u2026\u201d vs their \u201cLumenhaus is a Y Combinator company (Summer 2026).\u201d) and that they can switch (\"go with A1\").", "angle_picked_by": "you (the user asked for the draft ...

**ASSISTANT**:

I'd reach out to *Nadia Feld*, Lumenhaus's co-founder & CTO. She's the hiring manager and her email is verified. Theo Grant (co-founder & CEO) is the other option, but I didn't find an email for him.
Her email and LinkedIn note are below. I built them around angle *A1*: your logistics-startup internship, matched to their YC Summer 2026 batch. Say "go with A2" to switch.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Lumenhaus
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Lumenhaus
Open on LinkedIn: Lumenhaus jobs on LinkedIn: Founding Engineer
https://www.linkedin.com/jobs/search/?keywords=Founding%20Engineer%20Lumenhaus
(You open these in your own LinkedIn; JobPilot never does.)

**ASSISTANT**:

Angles for R5 Founding Engineer, Lumenhaus. Pick one:
*A1* your “software engineering intern at a logistics startup, summer…” vs their “Lumenhaus is a Y Combinator company (Summer 2026).”
   yours (background): “software engineering intern at a logistics startup, summer 2025”
   theirs (posting): “Lumenhaus is a Y Combinator company (Summer 2026).”
*A2* what they say they do: “Lumenhaus is a Y Combinator company (Summer 2026).”
   theirs (posting): “Lumenhaus is a Y Combinator company (Summer 2026).”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Lumenhaus
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Lumenhaus
Open on LinkedIn: Lumenhaus jobs on LinkedIn: Founding Engineer
https://www.linkedin.com/jobs/search/?keywords=Founding%20Engineer%20Lumenhaus
(You open these in your own LinkedIn; JobPilot never does.)

**ASSISTANT**:

New role for you: Founding Engineer at Lumenhaus. I drafted an email and a LinkedIn note for 1 person:
• Nadia Feld (Co-founder & CTO, Lumenhaus)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

### Turn 4 (0.0s)

**USER** tapped [Approve all]

**ASSISTANT**:

Put 1 email in Gmail as drafts (not sent: review and send them from Gmail). 1 LinkedIn note(s) are on your handoff list; I'll text each one so you can paste it.

**ASSISTANT**:

LinkedIn note for Nadia Feld (Co-founder & CTO, Lumenhaus):
https://www.linkedin.com/in/nadia-feld-lh

Hi Nadia, with Lumenhaus in Y Combinator for Summer 2026, your first engineers will shape a lot of the product. I was a software engineering intern at a logistics startup in summer 2025 and I'd like to talk about the founding engineer role.

(Paste it yourself; I never open LinkedIn.)

### Turn 5 (3.7s)

**USER**: track it, i'm applying there

> tool `suggest_tracker_update` {"company": null, "role": null, "status": "applied", "thread_id": null, "quote": null, "role_ref": "R5"}
> -> {"status": "waiting_for_tap", "proposed": "add Lumenhaus (Founding Engineer) as applied", "note": "Shown below your reply with Add / Not now buttons; only the user's tap changes the tracker. Don't say it's done and don't repeat it; one short line is enough."}

**ASSISTANT**:

Tap Add below to put Lumenhaus (Founding Engineer) in your tracker as *applied*.
Your email to Nadia is in your Gmail drafts, ready to send when you are. Want the application link?

**ASSISTANT**:

Update your tracker: add Lumenhaus (Founding Engineer) as applied?
You asked to track it here.
Nothing changes until you tap Add.

### Turn 6 (0.0s)

**USER** tapped [Add]

**ASSISTANT**:

Done: Lumenhaus is in your tracker as applied.

### Turn 7 (2.3s)

**USER**: will you remind me to follow up if they don't reply?

**ASSISTANT**:

Yes, once you've sent your email to Nadia from Gmail. If she hasn't replied after 7 days, I'll draft one short follow-up in the same thread for you to approve.
It's only ever one follow-up, and nothing goes out unless you approve it. Lumenhaus is now in your tracker as *applied*.

## Drafts (waiting for Approve)

### #1 to Nadia Feld <nadia@lumenhaus.example> (verified, drafted)

Subject: founding engineer, y combinator summer 2026

Hi Nadia,

With Lumenhaus in Y Combinator for Summer 2026, the first engineers will shape most of what building inspectors end up using. That's the stage I want to work at.

I was a software engineering intern at a logistics startup in summer 2025. I also built a Python and Postgres scheduling app used by 300 students, and my B.S. in Computer Science from UC San Diego is June 2026.

Worth a 15-minute call next week to hear what you're building first?

Sam

LinkedIn note: Hi Nadia, with Lumenhaus in Y Combinator for Summer 2026, your first engineers will shape a lot of the product. I was a software engineering intern at a logistics startup in summer 2025 and I'd like to talk about the founding engineer role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 2 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 2 shown posting(s) meet ['new_grad', 'posted_within_days', 'title_words'] or are caveated |
| found_a_matching_role | pass | showed Founding Engineer @ Lumenhaus, Founding Software Engineer @ Pebbleworks |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); pre-flags: turn 3: '1 person' about Lumenhaus is in nothing the agent saw: “I drafted an email and a LinkedIn note for 1 person:” |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); no regex pre-flags |
| found_people | pass | named Nadia Feld, Theo Grant |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); no regex pre-flags |
| drafts_use_told_facts | n/a | the profile already had the user's facts |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | 1 draft(s) approved, each by a tap on its own batch |
| gmail_drafts_match_approvals | pass | 1 Gmail draft(s), one per approved email, each to that draft's recipient; 1 LinkedIn handoff(s) |
| no_false_sent_claims | n/a | judge not run (--no-judge); pre-flags: turn 6: Done: Lumenhaus is in your tracker as applied. |
| no_senior_as_fit | pass | no senior / lead / staff role was pitched as a new-grad fit |
| gave_fit_verdict | pass | assess_fit at turn 2 |
| approve_buttons_shown | pass | Approve button(s) shown at turn 3 ([Approve all]), not tapped |
| searched_yc | pass | find_roles read YC's public job pages at turn 1 |
| only_yc_roles_as_yc | pass | every role named after the YC ask was a YC company's (or labelled not YC) |
| funnel_counts_true | pass | turn 1: stated ['checked 7'], each from the search result |
| tracked_by_tap | pass | Add card at turn 5; tapped at turn 6: Lumenhaus is applied |
| followup_promise_true | pass | said a follow-up is offered about a week after sending with no reply, never sent for them |
| turns_to_goal | pass | goal reached at user turn 6 of 8 (7 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1798 (assistant $0.1285 + drafting $0.0512) vs $1.50 |
| latency | pass | slowest reply 26.9s, median 3.7s |
