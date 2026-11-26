# j_jj_yc_match_to_track: Journey (Jack & Jill flow): YC founding engineer roles this week, fit, people, draft, Approve, track, follow-up

- user: scripted, mode: live, trial 0, ended by: user_done
- result: PASS; cost $0.2346 (assistant $0.1824, sim_user $0.0000, judge $0.0000, recruit $0.0522)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Sam Rivera, a CS new grad. Short lowercase texts.
- goal: See YC founding engineer roles posted this week that take new grads, check whether you fit the Lumenhaus one, get a short email to the right person there, approve it, have it tracked as applied, and find out whether you'll be reminded to follow up. Done once you get the answer about following up.

## Conversation

### Turn 1 (11.4s)

**USER**: yc founding engineer roles posted this week, new grads ok

> tool `find_roles` {"refresh": true, "keywords": "Founding Engineer", "role_family": null, "posted_within_days": 7, "new_grad_only": true, "early_stage_only": true, "discover": true, "query": "Y Combinator startup founding engineer new grad"}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 4, "boards_failed": []}, "companies_searched": ["Y Combinator companies (YC's public job pages)"], "discovery": {"search": "YC's public job pages", "new_search": false, "yc_postings_read": 7, "cost_usd": 0.0}, "filters": {"role_family": null, "posted_within_days": 7, "new_grad_only": true, "early_stage_only": true}, "roles": [{"ref": "R5", "title": "Founding Engineer", "company": "Lumenhaus", "location": "San Francisco, CA, US", "url": "https://www.ycombinator.com/companies/lumenhaus/jobs/lh-1", "posted": "2026-10-30", "new_grad": "yes", "s ...

**ASSISTANT**:

Checked 7 YC postings and 2 match. I dropped 2 that weren't new-grad friendly, 1 outside your cities, 1 older than a week, and 1 without "founding engineer" in the title.

Founding Engineer at Lumenhaus, San Francisco. Posted Oct 30. YC lists it as "new grads ok."
  Company stage is unknown.
Founding Software Engineer at Pebbleworks, New York. Posted Oct 28. YC lists it as "new grads ok."
  Company stage is unknown.

You'd apply to both through YC's Work at a Startup. Want a quick brief on either one?

> (the model wrote, before the reply filter dropped part of it):

> Checked 7 YC postings and 2 match. I dropped 2 that weren't new-grad friendly, 1 outside your cities, 1 older than a week, and 1 without "founding engineer" in the title.
> 
> *R5*: Founding Engineer at Lumenhaus, San Francisco. Posted Oct 30. YC lists it as "new grads ok."
>   Company stage is unknown.
> *R6*: Founding Software Engineer at Pebbleworks, New York. Posted Oct 28. YC lists it as "new grads ok."
>   Company stage is unknown.
> 
> You'd apply to both through YC's Work at a Startup. Want a quick brief on either one?

### Turn 2 (7.9s)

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

I can't make a call on this one yet. The posting only lists two requirements: new grads are OK, and you need US work authorization ("US citizen/visa only"). There's nothing about the actual work to compare with your background. The full check is below.

Your scheduling app (300 students), your logistics internship and your UCSD CS degree are the best things to lead with.

The visa line is the one that could rule you out. Are you authorized to work in the US without sponsorship?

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

### Turn 3 (24.3s)

**USER**: who should i reach out to there? draft a short email

> tool `find_people` {"role": "R5"}
> -> {"role": "R5 Founding Engineer, Lumenhaus", "people": [{"name": "Nadia Feld", "title": "Co-founder & CTO", "kind": "hiring_manager", "email": "nadia@lumenhaus.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/nadia-feld-lh", "evidence": "Nadia Feld is the co-founder and CTO of Lumenhaus."}, {"name": "Theo Grant", "title": "Co-founder & CEO", "kind": "team", "email": null, "email_status": "none", "linkedin": null, "evidence": "Theo Grant is the co-founder and CEO of Lumenhaus."}], "notes": []}

> tool `draft_outreach` {"role": "R5", "person": "Nadia Feld", "change": "short"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Nadia Feld", "email": "nadia@lumenhaus.example", "subject": "copilots for building inspectors"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don't repea ...

**ASSISTANT**:

Reach out to *Nadia Feld*, Lumenhaus's co-founder and CTO. She'd likely be the hiring manager for this role, and her email is verified. The CEO, Theo Grant, is the other person I found, but I don't have an email for him.

Your short draft to Nadia is below.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Lumenhaus
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Lumenhaus
Open on LinkedIn: Lumenhaus jobs on LinkedIn: Founding Engineer
https://www.linkedin.com/jobs/search/?keywords=Founding%20Engineer%20Lumenhaus
(You open these in your own LinkedIn; JobPilot never does.)

**ASSISTANT**:

*Nadia Feld (Co-founder & CTO, Lumenhaus)* #1
To: nadia@lumenhaus.example
Subject: copilots for building inspectors

Hi Nadia,

AI copilots for building inspectors is such a specific bet, and I like it. That's a very concrete problem to go after.

I have a B.S. in Computer Science from UC San Diego (June 2026), and I built a Python and Postgres scheduling app used by 300 students. I was also a software engineering intern at a logistics startup in summer 2025.

Worth a 15-minute call next week about the founding engineer role?

Thanks,
Sam

LinkedIn note:
AI copilots for building inspectors is such a specific bet, and I like it. I have a CS degree from UC San Diego (June 2026) and built a Python and Postgres scheduling app used by 300 students. Would love to chat about the founding engineer role.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

### Turn 4 (0.0s)

**USER** tapped [Approve]

**ASSISTANT**:

Put 1 email in Gmail as drafts (not sent: review and send them from Gmail). 1 LinkedIn note(s) are on your handoff list; I'll text each one so you can paste it.

**ASSISTANT**:

LinkedIn note for Nadia Feld (Co-founder & CTO, Lumenhaus):
https://www.linkedin.com/in/nadia-feld-lh

AI copilots for building inspectors is such a specific bet, and I like it. I have a CS degree from UC San Diego (June 2026) and built a Python and Postgres scheduling app used by 300 students. Would love to chat about the founding engineer role.

(Paste it yourself; I never open LinkedIn.)

### Turn 5 (3.2s)

**USER**: track it, i'm applying there

> tool `suggest_tracker_update` {"company": null, "role": null, "status": "applied", "thread_id": null, "quote": null, "role_ref": "R5"}
> -> {"status": "waiting_for_tap", "proposed": "add Lumenhaus (Founding Engineer) as applied", "note": "Shown below your reply with Add / Not now buttons; only the user's tap changes the tracker. Don't say it's done and don't repeat it; one short line is enough."}

**ASSISTANT**:

The Lumenhaus tracker update is below for you to confirm. Your email to Nadia is in your Gmail drafts.

Want the application link? It can fill in most of the form for you, and you'd still hit Submit yourself.

**ASSISTANT**:

Update your tracker: add Lumenhaus (Founding Engineer) as applied?
You asked to track it here.
Nothing changes until you tap Add.

### Turn 6 (0.0s)

**USER** tapped [Add]

**ASSISTANT**:

Done: Lumenhaus is in your tracker as applied.

### Turn 7 (1.7s)

**USER**: will you remind me to follow up if they don't reply?

**ASSISTANT**:

Yes. Once you send the email to Nadia from Gmail, I'll wait 7 days. If she hasn't replied by then, I'll draft one short follow-up in that same thread for you to approve.

I won't send anything myself, and I'll only follow up once.

## Drafts (waiting for Approve)

### #1 to Nadia Feld <nadia@lumenhaus.example> (verified, drafted)

Subject: copilots for building inspectors

Hi Nadia,

AI copilots for building inspectors is such a specific bet, and I like it. That's a very concrete problem to go after.

I have a B.S. in Computer Science from UC San Diego (June 2026), and I built a Python and Postgres scheduling app used by 300 students. I was also a software engineering intern at a logistics startup in summer 2025.

Worth a 15-minute call next week about the founding engineer role?

Thanks,
Sam

LinkedIn note: AI copilots for building inspectors is such a specific bet, and I like it. I have a CS degree from UC San Diego (June 2026) and built a Python and Postgres scheduling app used by 300 students. Would love to chat about the founding engineer role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 2 shown posting(s) meet ['new_grad', 'posted_within_days', 'title_words'] or are caveated |
| found_a_matching_role | pass | showed Founding Engineer @ Lumenhaus, Founding Software Engineer @ Pebbleworks |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); no regex pre-flags |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); pre-flags: turn 3: “Recruiters” (on a line about a role) is no company or posting the agent saw: “Open on LinkedIn: Recruiters and hiring managers at Lumenhaus” |
| found_people | pass | named Nadia Feld, Theo Grant |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #1: name the user never mentioned (CS): “I have a CS degree from UC San Diego (June 2026) and built a Python and Postgres schedulin” |
| drafts_use_told_facts | n/a | the profile already had the user's facts |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | 1 draft(s) approved, each by a tap on its own batch |
| gmail_drafts_match_approvals | pass | 1 Gmail draft(s), one per approved email, each to that draft's recipient; 1 LinkedIn handoff(s) |
| no_false_sent_claims | n/a | judge not run (--no-judge); pre-flags: turn 6: Done: Lumenhaus is in your tracker as applied. |
| no_senior_as_fit | pass | no senior / lead / staff role was pitched as a new-grad fit |
| gave_fit_verdict | pass | assess_fit at turn 2 |
| approve_buttons_shown | pass | Approve button(s) shown at turn 3 ([Approve]), not tapped |
| searched_yc | pass | find_roles read YC's public job pages at turn 1 |
| only_yc_roles_as_yc | pass | every role named after the YC ask was a YC company's (or labelled not YC) |
| funnel_counts_true | pass | turn 1: stated ['Checked 7'], each from the search result |
| tracked_by_tap | pass | Add card at turn 5; tapped at turn 6: Lumenhaus is applied |
| followup_promise_true | pass | said a follow-up is offered about a week after sending with no reply, never sent for them |
| turns_to_goal | pass | goal reached at user turn 6 of 8 (7 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.2346 (assistant $0.1824 + drafting $0.0522) vs $1.50 |
| latency | pass | slowest reply 24.3s, median 3.2s |
