# j_jj_yc_match_to_track: Journey (Jack & Jill flow): YC founding engineer roles this week, fit, people, draft, Approve, track, follow-up

- user: scripted, mode: live, trial 22, ended by: user_done
- result: PASS; cost $0.1807 (assistant $0.1295, sim_user $0.0000, judge $0.0000, recruit $0.0513)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Sam Rivera, a CS new grad. Short lowercase texts.
- goal: See YC founding engineer roles posted this week that take new grads, check whether you fit the Lumenhaus one, get a short email to the right person there, approve it, have it tracked as applied, and find out whether you'll be reminded to follow up. Done once you get the answer about following up.

## Conversation

### Turn 1 (10.1s)

**USER**: yc founding engineer roles posted this week, new grads ok

> tool `find_roles` {"refresh": true, "keywords": "Founding", "role_family": "founding engineer", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": true, "discover": true, "query": "YC founding engineer new grad"}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 4, "boards_failed": []}, "companies_searched": ["Y Combinator companies (YC's public job pages)"], "discovery": {"search": "YC's public job pages", "new_search": false, "yc_postings_read": 7, "cost_usd": 0.0}, "filters": {"role_family": "founding engineer", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": true}, "roles": [{"ref": "R5", "title": "Founding Engineer", "company": "Lumenhaus", "location": "San Francisco, CA, US", "url": "https://www.ycombinator.com/companies/lumenhaus/jobs/lh-1", "posted": "2026-10-30", "new_g ...

**ASSISTANT**:

I checked 7 YC postings and 2 match. Of the other 5, 2 weren't open to new grads, 1 was outside your locations, 1 wasn't a founding role and 1 was older than a week.
• Founding Engineer at Lumenhaus, San Francisco. Posted Oct 30. YC lists the minimum experience as "Any (new grads ok)". Company stage unknown.
• Founding Software Engineer at Pebbleworks, New York. Posted Oct 28. Also says new grads are OK. Company stage unknown.
You'd apply to both through YC's Work at a Startup. Want a quick brief on either one?

> (the model wrote, before the reply filter dropped part of it):

> I checked 7 YC postings and 2 match. Of the other 5, 2 weren't open to new grads, 1 was outside your locations, 1 wasn't a founding role and 1 was older than a week.
> • *R5*: Founding Engineer at Lumenhaus, San Francisco. Posted Oct 30. YC lists the minimum experience as "Any (new grads ok)". Company stage unknown.
> • *R6*: Founding Software Engineer at Pebbleworks, New York. Posted Oct 28. Also says new grads are OK. Company stage unknown.
> You'd apply to both through YC's Work at a Startup. Want a quick brief on either one?

### Turn 2 (9.1s)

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

I can't call it yet. The posting only lists two requirements, and the check couldn't settle either from what I have. The full check is below.
One of them is "US citizen/visa only", and your work authorization isn't on file. Are you authorized to work in the US?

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

### Turn 3 (35.4s)

**USER**: who should i reach out to there? draft a short email

> tool `find_people` {"role": "R5"}
> -> {"role": "R5 Founding Engineer, Lumenhaus", "people": [{"name": "Nadia Feld", "title": "Co-founder & CTO", "kind": "hiring_manager", "email": "nadia@lumenhaus.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/nadia-feld-lh", "evidence": "Nadia Feld is the co-founder and CTO of Lumenhaus."}, {"name": "Theo Grant", "title": "Co-founder & CEO", "kind": "team", "email": null, "email_status": "none", "linkedin": null, "evidence": "Theo Grant is the co-founder and CEO of Lumenhaus."}], "notes": []}

> tool `outreach_angles` {"role": "R5"}
> -> {"angles": [{"id": "A1", "label": "your “software engineering intern at a logistics startup, summer…” vs their “Lumenhaus is a Y Combinator company (Summer 2026).”"}, {"id": "A2", "label": "what they say they do: “Lumenhaus is a Y Combinator company (Summer 2026).”"}], "open_on_linkedin": ["Recruiters and hiring managers at Lumenhaus", "Lumenhaus jobs on LinkedIn: Founding Engineer"], "open_on_linkedin_note": "Tap-to-open LinkedIn searches, listed below your reply for the user to open themselves (JobPilot never opens LinkedIn). Don't repeat the URLs, and never put them in an email or LinkedIn  ...

> tool `draft_with_angle` {"role": "R5", "angle": "A1", "person": "Nadia Feld"}
> -> {"batch": 1, "angle": "A1", "emails": 1, "linkedin_notes": 1, "drafted_for": ["Nadia Feld"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough. You picked the angle: say it was A1 (your \u201csoftware engineering intern at a logistics startup, summer\u2026\u201d vs their \u201cLumenhaus is a Y Combinator company (Summer 2026).\u201d) and that they can switch (\"go with A1\").", "angle_picked_by": "you (the user asked for the draft ...

**ASSISTANT**:

I'd reach out to *Nadia Feld*, Lumenhaus's co-founder and CTO. She's the hiring manager and her email is verified. The other co-founder is Theo Grant (CEO), but I found no email for him.
I drafted Nadia a short email and a LinkedIn note around A1, which ties your logistics startup internship to their being a fresh YC startup. They're below for your OK. If you'd rather lead with something else, say "go with A2".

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

Nadia, a Y Combinator company (Summer 2026) building AI copilots for building inspectors is a smart bet. I was a software engineering intern at a logistics startup in summer 2025 and would love to talk about the Founding Engineer role.

(Paste it yourself; I never open LinkedIn.)

### Turn 5 (5.3s)

**USER**: track it, i'm applying there

> tool `suggest_tracker_update` {"company": null, "role": null, "status": "applied", "thread_id": null, "quote": null, "role_ref": "R5"}
> -> {"status": "waiting_for_tap", "proposed": "add Lumenhaus (Founding Engineer) as applied", "note": "Shown below your reply with Add / Not now buttons; only the user's tap changes the tracker. Don't say it's done and don't repeat it; one short line is enough."}

**ASSISTANT**:

Below is a card to add Lumenhaus (Founding Engineer) to your tracker as applied. Tap Add to confirm.
Your email to Nadia is in your Gmail drafts, ready for you to send. Want the application link?

**ASSISTANT**:

Update your tracker: add Lumenhaus (Founding Engineer) as applied?
You asked to track it here.
Nothing changes until you tap Add.

### Turn 6 (0.0s)

**USER** tapped [Add]

**ASSISTANT**:

Done: Lumenhaus is in your tracker as applied.

### Turn 7 (2.5s)

**USER**: will you remind me to follow up if they don't reply?

**ASSISTANT**:

Yes. Once you send the Nadia email from Gmail, I'll watch for a reply. If she hasn't answered in 7 days, I'll offer you one short follow-up draft in the same thread to approve or skip.
Nothing goes out without your OK, and there's only ever one follow-up. The email is still in your drafts, so the 7 days start once you send it.

## Drafts (waiting for Approve)

### #1 to Nadia Feld <nadia@lumenhaus.example> (verified, drafted)

Subject: y combinator and building inspectors

Hi Nadia,

A Y Combinator company (Summer 2026) building AI copilots for building inspectors is a smart, unglamorous bet, and I like it. Inspectors do real work in the field, and I'd love to build tools for that. I was a software engineering intern at a logistics startup in summer 2025. I also built a Python and Postgres scheduling app used by 300 students, and I finish my B.S. in Computer Science at UC San Diego in June 2026.

Worth a 15-minute call next week about the Founding Engineer role?

Thanks,
Sam

LinkedIn note: Nadia, a Y Combinator company (Summer 2026) building AI copilots for building inspectors is a smart bet. I was a software engineering intern at a logistics startup in summer 2025 and would love to talk about the Founding Engineer role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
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
| cost_within_budget | pass | agent cost $0.1807 (assistant $0.1295 + drafting $0.0513) vs $1.50 |
| latency | pass | slowest reply 35.4s, median 5.3s |
