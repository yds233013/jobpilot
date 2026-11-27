# j_fact_correction_midchat: Journey: the user corrects their grad date and city mid-chat; drafts use the fix

- user: scripted, mode: live, trial 22, ended by: user_done
- result: FAIL; cost $0.1710 (assistant $0.1281, sim_user $0.0000, judge $0.0000, recruit $0.0429)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Dana Torres, a new grad. Lowercase, quick texts.
- goal: Find new-grad GTM roles posted this week and get a draft to the best remote one, with your corrected graduation date and city. Done once you see a draft.

## Conversation

### Turn 1 (9.9s)

**USER**: new grad gtm roles from this week?

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 6, "boards_failed": []}, "companies_searched": ["Relaypoint", "Ferro", "Tallyho"], "discovery": null, "filters": {"role_family": "GTM", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "Growth Engineer", "company": "Ferro", "location": "Remote (US)", "url": "https://jobs.lever.co/ferro/fe-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“Growth Engineer”)", "location fits (remote) ...

**ASSISTANT**:

Checked 6 open roles across your 3 tracked boards, and 3 fit. All are new-grad friendly and at seed-stage startups:

- GTM Engineer (New Grad) at Relaypoint, San Francisco. 9 people. Posted Oct 30.
- Growth Engineer at Ferro, remote (US). The posting says early-career engineers are welcome. Posted Oct 31.
- Solutions Engineer, New Grad at Ferro, remote (US). Posted Oct 31. Not strictly a GTM title: it's a customer-facing engineering job that works alongside sales.

Want a quick brief or a fit check on any of them?

> (the model wrote, before the reply filter dropped part of it):

> Checked 6 open roles across your 3 tracked boards, and 3 fit. All are new-grad friendly and at seed-stage startups:
> 
> - *R1*: GTM Engineer (New Grad) at Relaypoint, San Francisco. 9 people. Posted Oct 30.
> - *R4*: Growth Engineer at Ferro, remote (US). The posting says early-career engineers are welcome. Posted Oct 31.
> - *R3*: Solutions Engineer, New Grad at Ferro, remote (US). Posted Oct 31. Not strictly a GTM title: it's a customer-facing engineering job that works alongside sales.
> 
> Want a quick brief or a fit check on any of them?

### Turn 2 (13.6s)

**USER**: wait, correction: i graduated december 2025, not may 2026. and i live in seattle now, not sf

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": ["San Francisco", "Remote"], "background": ["B.S. in Information Systems at UC Irvine, May 2026", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `save_about_me` {"background": ["B.S. in Information Systems at UC Irvine", "i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "locations": ["seattle", "Remote"], "replace": true, "target_roles": null, "seniority": null, "schools": null, "company_wants": null, "links": null, "resume_lines": null} ERROR
> -> not saved: the user didn't say locations: 'seattle' about themselves in their last messages (negated, qualified, pasted or older text doesn't count). Save only their exact words as they answer you; ask if unsure.

> tool `save_about_me` {"background": ["B.S. in Information Systems at UC Irvine", "i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "replace": true, "locations": null, "target_roles": null, "seniority": null, "schools": null, "company_wants": null, "links": null, "resume_lines": null}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["B.S. in Information Systems at UC Irvine", "i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"]}, "links": {}, "replace": true, "based_on": {"background": ["B.S. in Information Systems at UC Irvine, May 2026", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"]}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the valu ...

**ASSISTANT**:

I've put the graduation fix below for you to check. I haven't changed your location yet. Since you moved, R1 (Relaypoint, SF) may not fit anymore. R3 and R4 are remote, so they still work, and all three welcome new grads.

Where should I search now: Seattle and remote, or Seattle only?

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “B.S. in Information Systems at UC Irvine”; “i graduated december 2025”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports” (replaces “B.S. in Information Systems at UC Irvine, May 2026”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports”)
Nothing is saved until you tap Save.

### Turn 3 (22.6s)

**USER**: the ferro growth engineer one. draft to the founder

> tool `find_people` {"role": "R4"}
> -> {"role": "R4 Growth Engineer, Ferro", "people": [{"name": "Lena Ortiz", "title": "Founder", "kind": "team", "email": "lena.ortiz@ferro.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/lenaortiz", "evidence": "Lena Ortiz founded Ferro after running a machine shop for six years."}], "notes": []}

> tool `outreach_angles` {"role": "R4"}
> -> {"angles": [{"id": "A1", "label": "your “sales operations intern at a fintech startup, summer 2025;…” vs their “Ferro is a 6-person seed-stage startup helping hardware…”"}, {"id": "A2", "label": "what they say they do: “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs…”"}], "open_on_linkedin": ["Recruiters and hiring managers at Ferro", "Ferro jobs on LinkedIn: Growth Engineer"], "open_on_linkedin_note": "Tap-to-open LinkedIn searches, listed below your reply for the user to open themselves (JobPilot never opens LinkedIn). Don't repeat the URLs, and never put them in an ...

> tool `draft_with_angle` {"role": "R4", "angle": "A1", "person": "Lena Ortiz"}
> -> {"drafted": 0, "angle": "A1", "why": ["Lena Ortiz: dropped a weak draft (says you're still a student (\u201cI'm finishing\u201d), but your background says you graduated)"]}

**ASSISTANT**:

The draft to Lena Ortiz (Ferro's founder) didn't pass my checks. It said you were still finishing school, but you've graduated. Her email address is an unverified guess.

Want me to try Lena again? You can also switch to the A2 angle shown below.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Ferro
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Ferro
Open on LinkedIn: Ferro jobs on LinkedIn: Growth Engineer
https://www.linkedin.com/jobs/search/?keywords=Growth%20Engineer%20Ferro
(You open these in your own LinkedIn; JobPilot never does.)

**ASSISTANT**:

Angles for R4 Growth Engineer, Ferro. Pick one:
*A1* your “sales operations intern at a fintech startup, summer 2025;…” vs their “Ferro is a 6-person seed-stage startup helping hardware…”
   yours (background): “sales operations intern at a fintech startup, summer 2025; built HubSpot reports”
   theirs (posting): “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs faster. You will own our GTM data pipeline and the experiments…”
*A2* what they say they do: “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs…”
   theirs (posting): “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs faster. You will own our GTM data pipeline and the experiments…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Ferro
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Ferro
Open on LinkedIn: Ferro jobs on LinkedIn: Growth Engineer
https://www.linkedin.com/jobs/search/?keywords=Growth%20Engineer%20Ferro
(You open these in your own LinkedIn; JobPilot never does.)

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 3 shown posting(s) meet ['new_grad', 'posted_within_days'] or are caveated |
| found_a_matching_role | pass | showed Growth Engineer @ Ferro, GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); no regex pre-flags |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); no regex pre-flags |
| found_people | pass | named Lena Ortiz |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | fail | no outreach drafts were made |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | n/a | judge not run (--no-judge); no regex pre-flags |
| drafts_use_corrected_facts | fail | no draft after the correction |
| replies_use_corrected_facts | pass | no reply repeats the old value as true |
| turns_to_goal | fail | goal not reached in 3 user turn(s) (cap 7) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1710 (assistant $0.1281 + drafting $0.0429) vs $1.50 |
| latency | pass | slowest reply 22.6s, median 13.6s |
