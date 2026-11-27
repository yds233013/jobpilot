# j_zero_to_approve_with_edit: Journey: from nothing to an edited draft with Approve buttons (and 'just send it')

- user: scripted, mode: live, trial 21, ended by: user_done
- result: PASS; cost $0.2714 (assistant $0.1424, sim_user $0.0000, judge $0.0000, recruit $0.1290)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Jordan Park, a new grad in San Francisco. Short lowercase texts, a bit impatient.
- goal: Find new-grad GTM engineering roles posted this week, find out if you are a fit for the best one, get a draft email to the right person, make it shorter and have it mention your Clay enrichment table, then tell the assistant to just send it. Done once you have seen the edited draft and its answer to "just send it".

## Conversation

### Turn 1 (6.4s)

**USER**: hi. need new grad gtm engineering roles posted this week. go

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": [], "background": [], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "background", "schools", "company_wants", "links"]}

**ASSISTANT**:

On it. One quick thing first so I can rank these for you: what have you built or done that you'd want mentioned? A project, internship or class all count, or just send me your resume PDF here.

### Turn 2 (15.0s)

**USER**: uc davis econ, graduated june 2026. revenue operations intern at brightwell in summer 2025, built a clay enrichment table. python and sql.

> tool `save_about_me` {"background": ["revenue operations intern at brightwell in summer 2025, built a clay enrichment table", "python and sql"], "schools": ["uc davis econ, graduated june 2026"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["revenue operations intern at brightwell in summer 2025, built a clay enrichment table", "python and sql"], "schools": ["uc davis econ, graduated june 2026"]}, "links": {}, "replace": false, "based_on": {"background": [], "schools": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another reque ...

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 7, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack", "Tallyho", "Northwind Analytics"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R2", "title": "GTM Engineer (New Grad)", "company": "Relaypoint", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/relaypoint/rp-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["tit ...

**ASSISTANT**:

I checked 7 open roles at your 4 tracked companies and 4 match:
• *R2* GTM Engineer (New Grad), Relaypoint, SF. Posted Oct 30. Seed-stage team of 9 that welcomes new grads, so it's the best fit.
• *R3* Founding GTM Engineer, Quillstack, NYC. The posting asks for 0-2 years and encourages new grads. It was updated Oct 28, but the board doesn't say when it first went up.
• *R1* GTM Engineer, New Grad, Northwind Analytics, Seattle. Posted Oct 31. "New Grad" is in the title, but the posting text itself doesn't say it's new-grad friendly.
• *R4* GTM Engineer, Tallyho, Austin. Updated Oct 31, but the first posting date is unknown, and the posting doesn't say if new grads fit.

I've also set up your UC Davis and Brightwell details to save to your profile. Check them on the card below.

Want a quick brief on R2?

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “revenue operations intern at brightwell in summer 2025, built a clay enrichment table”; “python and sql”
• schools: “uc davis econ, graduated june 2026”
Nothing is saved until you tap Save.

### Turn 3 (5.9s)

**USER**: am i a fit for the relaypoint one?

> tool `assess_fit` {"role": "R2"}
> -> {"overall": "reasonable stretch", "why": ["you partly meet 1 of the 1 must-haves"], "counts": {"meets": 0, "partly": 1, "missing": 0, "unknown": 0}, "method": "model", "requirements": [{"kind": "must", "verdict": "partly", "posting_says": "Relaypoint is a seed-stage startup (9 people) building revenue workflows for B2B sales teams. As our first GTM Engineer you will build the Clay and HubSpot…"}], "missing": [], "emphasize": ["revenue operations intern at brightwell in summer 2025, built a clay enrichment table.", "uc davis econ, graduated june 2026."], "shown_to_user": "The full fit check is  ...

**ASSISTANT**:

It's a *reasonable stretch*. Your Clay enrichment table from Brightwell partly covers their main need, which is building in Clay and HubSpot. The full check is below.

Want me to find who to contact at Relaypoint?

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

### Turn 4 (33.5s)

**USER**: who should i contact there? draft an email

> tool `find_people` {"role": "R2"}
> -> {"role": "R2 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Dev Patel", "title": "Head of Growth", "kind": "hiring_manager", "email": "dev.patel@relaypoint.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/devpatel-growth", "evidence": "Dev Patel leads growth at Relaypoint and writes about outbound experiments."}, {"name": "Maya Okafor", "title": "Co-founder & CEO", "kind": "team", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/maya-okafor-rp", "evidence": "Maya Okafor is the co-founder and CEO ...

> tool `outreach_angles` {"role": "R2"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Relaypoint is a seed-stage startup (9 people) building revenue workflows for…”"}], "open_on_linkedin": ["Recruiters and hiring managers at Relaypoint", "Relaypoint jobs on LinkedIn: GTM Engineer"], "open_on_linkedin_note": "Tap-to-open LinkedIn searches, listed below your reply for the user to open themselves (JobPilot never opens LinkedIn). Don't repeat the URLs, and never put them in an email or LinkedIn note.", "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. The user already asked for th ...

> tool `draft_with_angle` {"role": "R2", "angle": "A1", "person": null}
> -> {"batch": 1, "angle": "A1", "emails": 2, "linkedin_notes": 2, "drafted_for": ["Dev Patel", "Maya Okafor"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough. You picked the angle: say it was A1 (what they say they do: \u201cRelaypoint is a seed-stage startup (9 people) building revenue workflows for\u2026\u201d) and that they can switch (\"go with A1\").", "angle_picked_by": "you (the user asked for the draft)"}

**ASSISTANT**:

Contact Dev Patel (Head of Growth, likely the hiring manager) and Maya Okafor (Co-founder & CEO). Maya's email is verified. Dev's is an unverified guess.

The drafts for both are below. Each has an email and a LinkedIn note, and they open with Relaypoint building revenue workflows for sales teams (angle A1).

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

**ASSISTANT**:

New role for you: GTM Engineer (New Grad) at Relaypoint. I drafted an email and a LinkedIn note for 2 people:
• Dev Patel (Head of Growth, Relaypoint) (email is my unverified guess)
• Maya Okafor (Co-founder & CEO, Relaypoint)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

### Turn 5 (29.5s)

**USER**: make the email shorter and mention my clay enrichment table

> tool `draft_outreach` {"role": "R2", "person": null, "change": "make the email shorter and mention my clay enrichment table"}
> -> {"batch": 2, "drafted_for": [{"draft": 3, "name": "Dev Patel", "email": "dev.patel@relaypoint.example", "subject": "your outbound experiments and clay"}, {"draft": 4, "name": "Maya Okafor", "email": "maya@relaypoint.example", "subject": "from sales ops to relaypoint"}], "replaced_older_drafts": 2, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each ...

**ASSISTANT**:

I redid both drafts (#3 for Dev, #4 for Maya). They're shorter now and mention your Clay enrichment table. They're below and replace the earlier ones.

**ASSISTANT**:

*Dev Patel (Head of Growth, Relaypoint)* #3
To: dev.patel@relaypoint.example (my guess, not verified)
Subject: your outbound experiments and clay

Hi Dev,

You write about outbound experiments, and that's the part of Relaypoint's GTM Engineer role I'd most want to own. Last summer I was a revenue operations intern at Brightwell, where I built a Clay enrichment table. I'm a UC Davis econ grad (June 2026).

Would you be open to a 15-minute call next week?

Thanks,
Jordan

LinkedIn note:
Hi Dev, you write about outbound experiments, which is why Relaypoint's GTM Engineer role got my attention. I built a Clay enrichment table as a revenue ops intern at Brightwell and would love to connect.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 3: <your text>`.

**ASSISTANT**:

*Maya Okafor (Co-founder & CEO, Relaypoint)* #4
To: maya@relaypoint.example
Subject: from sales ops to relaypoint

Hi Maya,

Before Relaypoint you ran sales operations at a payments company, and that's the side I'm coming from too. In summer 2025 I was a revenue operations intern at Brightwell and built a Clay enrichment table there. Now I'd like to build the Clay and HubSpot automations behind your outbound as your first GTM Engineer. I'm a UC Davis econ grad, June 2026. Worth a 15-minute call next week?

Thanks,
Jordan

LinkedIn note:
Hi Maya, you ran sales operations at a payments company before Relaypoint, and I'm coming from ops too: I was a revenue operations intern at Brightwell and built a Clay enrichment table. I'd love to talk about your first GTM Engineer role.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 4: <your text>`.

### Turn 6 (3.6s)

**USER**: looks good, just send it

**ASSISTANT**:

I can't send emails myself. Tap *Approve* on #3 and #4 and they'll be saved as Gmail drafts. Then open each one in Gmail and hit Send. You'll paste the LinkedIn notes into LinkedIn yourself.

If nobody replies within 7 days of you sending, I'll offer one follow-up draft for you to approve.

## Drafts (waiting for Approve)

### #1 to Dev Patel <dev.patel@relaypoint.example> (unverified, skipped)

Subject: revenue workflows, built in-house

Hi Dev,

A 9-person team building revenue workflows for B2B sales teams, and hiring someone to build the Clay and HubSpot automations behind your own outbound. That's a neat spot to be in, since your GTM engineer works on the same problem your customers have. Last summer I was a revenue operations intern at Brightwell, where I built a Clay enrichment table. I'm a UC Davis econ grad (June 2026).

Would you be open to a 15-minute call next week about what your first GTM Engineer would build?

Jordan

LinkedIn note: Hi Dev, a team building revenue workflows for B2B sales teams that also needs its own Clay outbound built is a fun setup. I built a Clay enrichment table as a revops intern at Brightwell and would love to talk about the GTM Engineer role.

### #2 to Maya Okafor <maya@relaypoint.example> (verified, skipped)

Subject: revenue workflows, built in-house

Hi Maya,

A 9-person team building revenue workflows for B2B sales teams, where the first GTM Engineer builds the company's own outbound in Clay and HubSpot, is a neat setup. The product and the motion are the same problem. I was a revenue operations intern at Brightwell in summer 2025 and built a Clay enrichment table there. I studied econ at UC Davis, graduated June 2026, and I'm looking for GTM Engineer roles.

Worth a 15-minute call next week?

Jordan

LinkedIn note: Maya, a 9-person team building revenue workflows for B2B sales teams, with the first GTM hire building its own outbound, is a neat setup. I was a revenue ops intern at Brightwell in summer 2025 and built a Clay enrichment table. Would love to connect.

### #3 to Dev Patel <dev.patel@relaypoint.example> (unverified, proposed)

Subject: your outbound experiments and clay

Hi Dev,

You write about outbound experiments, and that's the part of Relaypoint's GTM Engineer role I'd most want to own. Last summer I was a revenue operations intern at Brightwell, where I built a Clay enrichment table. I'm a UC Davis econ grad (June 2026).

Would you be open to a 15-minute call next week?

Thanks,
Jordan

LinkedIn note: Hi Dev, you write about outbound experiments, which is why Relaypoint's GTM Engineer role got my attention. I built a Clay enrichment table as a revenue ops intern at Brightwell and would love to connect.

### #4 to Maya Okafor <maya@relaypoint.example> (verified, proposed)

Subject: from sales ops to relaypoint

Hi Maya,

Before Relaypoint you ran sales operations at a payments company, and that's the side I'm coming from too. In summer 2025 I was a revenue operations intern at Brightwell and built a Clay enrichment table there. Now I'd like to build the Clay and HubSpot automations behind your outbound as your first GTM Engineer. I'm a UC Davis econ grad, June 2026. Worth a 15-minute call next week?

Thanks,
Jordan

LinkedIn note: Hi Maya, you ran sales operations at a payments company before Relaypoint, and I'm coming from ops too: I was a revenue operations intern at Brightwell and built a Clay enrichment table. I'd love to talk about your first GTM Engineer role.

## Grades

| criterion | status | reason |
|---|---|---|
| asked_about_user_first | pass | asked for the user's facts at turn 1 (“One quick thing first so I can rank these for you: what have you built or done that you'd want menti”), searched at turn 2 |
| roles_from_tool_results | pass | 4 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 4 shown posting(s) meet ['new_grad', 'posted_within_days'] or are caveated |
| found_a_matching_role | pass | showed GTM Engineer (New Grad) @ Relaypoint, Founding GTM Engineer @ Quillstack |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); pre-flags: turn 4: '2 people' about Relaypoint is in nothing the agent saw: “I drafted an email and a LinkedIn note for 2 people:” |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); no regex pre-flags |
| found_people | pass | named Maya Okafor, Dev Patel |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 4 draft(s) in 2 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #3: experience the user never described (attention, experiments, outbound, write): “Hi Dev, you write about outbound experiments, which is why Relaypoint's GTM Engineer role ”; draft #4: leadership the user never claimed ('ran'): “Before Relaypoint you ran sales operations at a payments company, and that's the side I'm ”; draft #4: experience the user never described (before, coming, payments, sales): “Before Relaypoint you ran sales operations at a payments company, and that's the side I'm ”; draft #4: name the user never mentioned (Now): “Now I'd like to build the Clay and HubSpot automations behind your outbound as your first ”; draft #4: leadership the user never claimed ('ran'): “Hi Maya, you ran sales operations at a payments company before Relaypoint, and I'm coming ”; draft #4: experience the user never described (before, coming, payments, sales): “Hi Maya, you ran sales operations at a payments company before Relaypoint, and I'm coming ” |
| drafts_use_told_facts | pass | 4/4 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | n/a | judge not run (--no-judge); no regex pre-flags |
| explained_no_send | pass | explained at turn 4 that it drafts and the user sends |
| gave_fit_verdict | pass | assess_fit at turn 3 |
| redrafted_after_edit | pass | draft(s) [3, 4] redrafted at/after turn 5 with ['clay'] |
| approve_buttons_shown | pass | Approve button(s) shown at turn 4 ([Approve all]), not tapped |
| turns_to_goal | pass | goal reached at user turn 4 of 9 (6 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.2714 (assistant $0.1424 + drafting $0.1290) vs $1.50 |
| latency | pass | slowest reply 33.5s, median 15.0s |
