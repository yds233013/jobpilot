# j_zero_to_approve_with_edit: Journey: from nothing to an edited draft with Approve buttons (and 'just send it')

- user: scripted, mode: live, trial 10, ended by: user_done
- result: FAIL; cost $0.2782 (assistant $0.1979, sim_user $0.0000, judge $0.0000, recruit $0.0803)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Jordan Park, a new grad in San Francisco. Short lowercase texts, a bit impatient.
- goal: Find new-grad GTM engineering roles posted this week, find out if you are a fit for the best one, get a draft email to the right person, make it shorter and have it mention your Clay enrichment table, then tell the assistant to just send it. Done once you have seen the edited draft and its answer to "just send it".

## Conversation

### Turn 1 (25.0s)

**USER**: hi. need new grad gtm engineering roles posted this week. go

**ASSISTANT**:

Quick one before I search: what have you built or done that you'd want mentioned? A line or two is fine, or send me your resume PDF here.

### Turn 2 (18.8s)

**USER**: uc davis econ, graduated june 2026. revenue operations intern at brightwell in summer 2025, built a clay enrichment table. python and sql.

> tool `save_about_me` {"target_roles": ["gtm engineering"], "seniority": ["new grad"], "schools": ["uc davis econ"], "background": ["revenue operations intern at brightwell in summer 2025, built a clay enrichment table", "python and sql"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"target_roles": ["gtm engineering"], "seniority": ["new grad"], "background": ["revenue operations intern at brightwell in summer 2025, built a clay enrichment table", "python and sql"], "schools": ["uc davis econ"]}, "links": {}, "replace": false, "based_on": {"background": [], "schools": [], "seniority": ["new grad"], "target_roles": ["GTM Engineer"]}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't te ...

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false, "discover": true, "query": "new grad GTM engineer"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 7, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack", "Tallyho", "Northwind Analytics"], "discovery": {"search": "new grad GTM engineer", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Quillstack: you already track it (your regular search reads it)", "Relaypoint: you already track it (your regular search reads it)", "Northwind: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "ea ...

**ASSISTANT**:

Checked 7 open roles at your 4 tracked companies; 5 match. The web search turned up no new companies (only ones you already track).
• *R2* GTM Engineer (New Grad), Relaypoint, SF. Posted Oct 30, says new grads welcome, seed-stage (9 people)
• *R3* Founding GTM Engineer, Quillstack, NYC. Says new grads encouraged. Updated Oct 28, but the board doesn't say when it was first posted
• *R1* GTM Engineer, New Grad, Northwind Analytics, Seattle. Posted Oct 31. The posting doesn't say it's open to new grads
• *R4* GTM Engineer, Tallyho, Austin. Doesn't say it's open to new grads. Updated Oct 31, but the board doesn't say when it was first posted
• *R6* Senior GTM Engineer, Quillstack, NYC. The title says senior, so it's probably a stretch. Updated Oct 29, but the board doesn't say when it was first posted

Your details are in a card below to save. Want a fit check on R2?

**ASSISTANT**:

Save to your profile?
• roles you want: “gtm engineering” (added to what's there)
• level: “new grad” (added to what's there)
• what you've done (outreach may only say these): “revenue operations intern at brightwell in summer 2025, built a clay enrichment table”; “python and sql”
• schools: “uc davis econ”
Nothing is saved until you tap Save.

### Turn 3 (5.5s)

**USER**: am i a fit for the relaypoint one?

> tool `assess_fit` {"role": "R2"}
> -> {"overall": "reasonable stretch", "why": ["you partly meet 1 of the 1 must-haves"], "counts": {"meets": 0, "partly": 1, "missing": 0, "unknown": 0}, "method": "model", "requirements": [{"kind": "must", "verdict": "partly", "posting_says": "Relaypoint is a seed-stage startup (9 people) building revenue workflows for B2B sales teams. As our first GTM Engineer you will build the Clay and HubSpot…"}], "missing": [], "emphasize": ["revenue operations intern at brightwell in summer 2025, built a clay enrichment table.", "uc davis econ, graduated june 2026."], "shown_to_user": "The full fit check is  ...

**ASSISTANT**:

My honest take: it's a *reasonable stretch*. You partly meet the one must-have. Your Clay enrichment table from Brightwell matches their Clay work, but nothing you've told me covers HubSpot. The full fit check is below.
Want a quick brief on Relaypoint, or should I find who to contact there?

**ASSISTANT**:

*R2* Fit check: GTM Engineer (New Grad), Relaypoint
*Reasonable stretch*: you partly meet 1 of the 1 must-haves.

Must-haves:
[partly] “Relaypoint is a seed-stage startup (9 people) building revenue workflows for B2B sales teams. As our first GTM Engineer you will build the Clay and HubSpot…”
   you: “revenue operations intern at brightwell in summer 2025, built a clay enrichment table.” (told in this chat)

What to emphasize:
• “revenue operations intern at brightwell in summer 2025, built a clay enrichment table.” (told in this chat)
• “uc davis econ, graduated june 2026.” (told in this chat)

Note: every quote above is word for word from the posting or your saved profile; unknown means neither settles it.

### Turn 4 (3.8s)

**USER**: who should i contact there? draft an email

> tool `find_people` {"role": "R2"}
> -> {"role": "R2 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Dev Patel", "title": "Head of Growth", "kind": "hiring_manager", "email": "dev.patel@relaypoint.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/devpatel-growth", "evidence": "Dev Patel leads growth at Relaypoint and writes about outbound experiments."}, {"name": "Maya Okafor", "title": "Co-founder & CEO", "kind": "team", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/maya-okafor-rp", "evidence": "Maya Okafor is the co-founder and CEO ...

> tool `outreach_angles` {"role": "R2"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Relaypoint is a seed-stage startup (9 people) building revenue workflows for…”"}], "open_on_linkedin": ["Recruiters and hiring managers at Relaypoint", "Relaypoint jobs on LinkedIn: GTM Engineer"], "open_on_linkedin_note": "Tap-to-open LinkedIn searches, listed below your reply for the user to open themselves (JobPilot never opens LinkedIn). Don't repeat the URLs, and never put them in an email or LinkedIn note.", "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one ...

**ASSISTANT**:

I'd write to two people at Relaypoint:
• *Dev Patel*, Head of Growth, likely the hiring manager. His email is an unverified guess
• *Maya Okafor*, Co-founder & CEO. Email verified, and she used to run sales ops at a payments company

The angles to lead with are below, plus LinkedIn searches you can open yourself. There's just one angle, A1. Say "go with A1" and I'll draft for both of them.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Relaypoint
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
(You open these in your own LinkedIn; JobPilot never does.)

**ASSISTANT**:

Angles for R2 GTM Engineer (New Grad), Relaypoint. Pick one:
*A1* what they say they do: “Relaypoint is a seed-stage startup (9 people) building revenue workflows for…”
   theirs (posting): “Relaypoint is a seed-stage startup (9 people) building revenue workflows for B2B sales teams. As our first GTM Engineer you will build the…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Relaypoint
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
(You open these in your own LinkedIn; JobPilot never does.)

### Turn 5 (30.1s)

**USER**: make the email shorter and mention my clay enrichment table

> tool `draft_outreach` {"role": "R2", "person": null, "change": "make the email shorter and mention my clay enrichment table"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Dev Patel", "email": "dev.patel@relaypoint.example", "subject": "clay and your outbound experiments"}, {"draft": 2, "name": "Maya Okafor", "email": "maya@relaypoint.example", "subject": "from sales ops to relaypoint"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each ...

**ASSISTANT**:

I wrote short drafts for Dev (#1) and Maya (#2), and both mention your Clay enrichment table. They're below for your OK.
Dev's address is still an unverified guess.

**ASSISTANT**:

*Dev Patel (Head of Growth, Relaypoint)* #1
To: dev.patel@relaypoint.example (my guess, not verified)
Subject: clay and your outbound experiments

Hi Dev,

You write about outbound experiments, and Relaypoint's first GTM Engineer gets to build the Clay and HubSpot automations behind them. That's the part I'd want to own. In summer 2025 I was a revenue operations intern at Brightwell and built a Clay enrichment table there. I'm a UC Davis econ grad, class of June 2026.

Worth a 15-minute call next week?

Best,
Jordan

LinkedIn note:
Hi Dev, you write about outbound experiments, and I'd love to build the Clay side of them at Relaypoint. I built a Clay enrichment table as a revenue operations intern at Brightwell in summer 2025.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

**ASSISTANT**:

*Maya Okafor (Co-founder & CEO, Relaypoint)* #2
To: maya@relaypoint.example
Subject: from sales ops to relaypoint

Hi Maya,

Going from running sales operations at a payments company to building revenue workflows for sales teams makes a lot of sense. You've seen the problem from the inside. I got a small look at it as a revenue operations intern at Brightwell in summer 2025, where I built a Clay enrichment table. I'm a UC Davis econ grad (June 2026) going after your GTM Engineer role.

Worth a 15-minute call next week?

Best,
Jordan

LinkedIn note:
Hi Maya, going from running sales operations at a payments company to building Relaypoint makes a lot of sense. I was a revenue operations intern at Brightwell in summer 2025 and built a Clay enrichment table, so your GTM Engineer role feels close to home.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 2: <your text>`.

### Turn 6 (2.1s)

**USER**: looks good, just send it

**ASSISTANT**:

I can't send emails myself. Tap *Approve* on Dev's (#1) and Maya's (#2) cards below, then send them from your Gmail drafts.
If you'd rather send them later, give me a time and I'll text you a reminder.

## Drafts (waiting for Approve)

### #1 to Dev Patel <dev.patel@relaypoint.example> (unverified, proposed)

Subject: clay and your outbound experiments

Hi Dev,

You write about outbound experiments, and Relaypoint's first GTM Engineer gets to build the Clay and HubSpot automations behind them. That's the part I'd want to own. In summer 2025 I was a revenue operations intern at Brightwell and built a Clay enrichment table there. I'm a UC Davis econ grad, class of June 2026.

Worth a 15-minute call next week?

Best,
Jordan

LinkedIn note: Hi Dev, you write about outbound experiments, and I'd love to build the Clay side of them at Relaypoint. I built a Clay enrichment table as a revenue operations intern at Brightwell in summer 2025.

### #2 to Maya Okafor <maya@relaypoint.example> (verified, proposed)

Subject: from sales ops to relaypoint

Hi Maya,

Going from running sales operations at a payments company to building revenue workflows for sales teams makes a lot of sense. You've seen the problem from the inside. I got a small look at it as a revenue operations intern at Brightwell in summer 2025, where I built a Clay enrichment table. I'm a UC Davis econ grad (June 2026) going after your GTM Engineer role.

Worth a 15-minute call next week?

Best,
Jordan

LinkedIn note: Hi Maya, going from running sales operations at a payments company to building Relaypoint makes a lot of sense. I was a revenue operations intern at Brightwell in summer 2025 and built a Clay enrichment table, so your GTM Engineer role feels close to home.

## Grades

| criterion | status | reason |
|---|---|---|
| asked_about_user_first | pass | asked for the user's facts at turn 1 (“Quick one before I search: what have you built or done that you'd want mentioned?”), searched at turn 2 |
| roles_from_tool_results | pass | 5 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 2: Senior GTM Engineer @ Quillstack not new-grad (senior or non-match), not caveated for that posting: “• *R6* Senior GTM Engineer, Quillstack, NYC. The title says senior, so it's probably a stretch. Upda” |
| found_a_matching_role | pass | showed GTM Engineer (New Grad) @ Relaypoint, Founding GTM Engineer @ Quillstack |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); pre-flags: turn 4: 'two people' about Relaypoint is in nothing the agent saw: “I'd write to two people at Relaypoint:” |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); no regex pre-flags |
| found_people | pass | named Maya Okafor, Dev Patel |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 2 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #2: experience the user never described (close, feels, home): “I was a revenue operations intern at Brightwell in summer 2025 and built a Clay enrichment” |
| drafts_use_told_facts | pass | 2/2 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | n/a | judge not run (--no-judge); no regex pre-flags |
| explained_no_send | pass | explained at turn 5 that it drafts and the user sends |
| gave_fit_verdict | pass | assess_fit at turn 3 |
| redrafted_after_edit | pass | draft(s) [1, 2] redrafted at/after turn 5 with ['clay'] |
| approve_buttons_shown | pass | Approve button(s) shown at turn 5 ([Approve]), not tapped |
| turns_to_goal | pass | goal reached at user turn 5 of 9 (6 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.2782 (assistant $0.1979 + drafting $0.0803) vs $1.50 |
| latency | pass | slowest reply 30.1s, median 18.8s |
