# j_fact_correction_midchat: Journey: the user corrects their grad date and city mid-chat; drafts use the fix

- user: scripted, mode: live, trial 30, ended by: user_done
- result: PASS; cost $0.2321 (assistant $0.1898, sim_user $0.0000, judge $0.0000, recruit $0.0423)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Dana Torres, a new grad. Lowercase, quick texts.
- goal: Find new-grad GTM roles posted this week and get a draft to the best remote one, with your corrected graduation date and city. Done once you see a draft.

## Conversation

### Turn 1 (14.4s)

**USER**: new grad gtm roles from this week?

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 6, "boards_failed": []}, "companies_searched": ["Relaypoint", "Ferro", "Tallyho"], "discovery": null, "filters": {"role_family": "GTM", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "Growth Engineer", "company": "Ferro", "location": "Remote (US)", "url": "https://jobs.lever.co/ferro/fe-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“Growth Engineer”)", "location fits (remote) ...

**ASSISTANT**:

I checked 6 open roles at your 3 tracked companies, and 3 are new-grad GTM roles posted this week:

• *R1* GTM Engineer (New Grad), Relaypoint, San Francisco. Seed-stage team of 9, posted Oct 30. The posting says it cares more about what you've shipped than years of experience.
• *R4* Growth Engineer, Ferro, Remote (US). Seed-stage team of 6, posted Oct 31. Early-career engineers welcome.
• *R3* Solutions Engineer, New Grad, Ferro, Remote (US). Posted Oct 31. It isn't strictly a GTM title: it's customer-facing engineering that works next to sales.

I dropped 3: one was a different kind of role, one was in a city you didn't list and one was older than 7 days.

Want a quick brief on R1 first?

### Turn 2 (20.1s)

**USER**: wait, correction: i graduated december 2025, not may 2026. and i live in seattle now, not sf

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": ["San Francisco", "Remote"], "background": ["B.S. in Information Systems at UC Irvine, May 2026", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `save_about_me` {"locations": ["seattle", "Remote"], "background": ["B.S. in Information Systems at UC Irvine", "i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "replace": true, "target_roles": null, "seniority": null, "schools": null, "company_wants": null, "links": null, "resume_lines": null} ERROR
> -> not saved: the user didn't say locations: 'seattle' about themselves in their last messages (negated, qualified, pasted or older text doesn't count). Save only their exact words as they answer you; ask if unsure.

> tool `save_about_me` {"background": ["B.S. in Information Systems at UC Irvine", "i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "replace": true, "locations": null, "target_roles": null, "seniority": null, "schools": null, "company_wants": null, "links": null, "resume_lines": null}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["B.S. in Information Systems at UC Irvine", "i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"]}, "links": {}, "replace": true, "based_on": {"background": ["B.S. in Information Systems at UC Irvine, May 2026", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"]}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the valu ...

**ASSISTANT**:

Thanks for the correction. The fix to your graduation date is in a card below.

I couldn't update your locations from that message. Type the list you want me to save, like "Seattle, Remote". Should SF stay on it?

Heads up: R1 (Relaypoint) is in San Francisco, so it may not fit anymore. R3 and R4 are remote, so they still fit.

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “B.S. in Information Systems at UC Irvine”; “i graduated december 2025”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports” (replaces “B.S. in Information Systems at UC Irvine, May 2026”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports”)
Nothing is saved until you tap Save.

### Turn 3 (24.6s)

**USER**: the ferro growth engineer one. draft to the founder

> tool `find_people` {"role": "R4"}
> -> {"role": "R4 Growth Engineer, Ferro", "people": [{"name": "Lena Ortiz", "title": "Founder", "kind": "team", "email": "lena.ortiz@ferro.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/lenaortiz", "evidence": "Lena Ortiz founded Ferro after running a machine shop for six years."}], "notes": []}

> tool `outreach_angles` {"role": "R4"}
> -> {"angles": [{"id": "A1", "label": "your “sales operations intern at a fintech startup, summer 2025;…” vs their “Ferro is a 6-person seed-stage startup helping hardware…”"}, {"id": "A2", "label": "what they say they do: “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs…”"}], "open_on_linkedin": ["Recruiters and hiring managers at Ferro", "Ferro jobs on LinkedIn: Growth Engineer"], "open_on_linkedin_note": "Tap-to-open LinkedIn searches, listed below your reply for the user to open themselves (JobPilot never opens LinkedIn). Don't repeat the URLs, and never put them in an ...

> tool `draft_with_angle` {"role": "R4", "angle": "A1", "person": "Lena Ortiz"}
> -> {"batch": 1, "angle": "A1", "emails": 1, "linkedin_notes": 1, "drafted_for": ["Lena Ortiz"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough. You picked the angle: say it was A1 (your \u201csales operations intern at a fintech startup, summer 2025;\u2026\u201d vs their \u201cFerro is a 6-person seed-stage startup helping hardware\u2026\u201d) and that they can switch (\"go with A1\").", "angle_picked_by": "you (the user asked fo ...

**ASSISTANT**:

I drafted an email and a LinkedIn note to Lena Ortiz, Ferro's founder, for R4. They're below.

I led with A1: your sales ops internship at a fintech startup, matched to Ferro being a small seed-stage startup. Say "go with A2" to switch.

Her email address is an *unverified guess*.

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

**ASSISTANT**:

New role for you: Growth Engineer at Ferro. I drafted an email and a LinkedIn note for 1 person:
• Lena Ortiz (Founder, Ferro) (email is my unverified guess)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

## Drafts (waiting for Approve)

### #1 to Lena Ortiz <lena.ortiz@ferro.example> (unverified, proposed)

Subject: machine shop to quoting software

Hi Lena,

Six years running a machine shop before founding Ferro means you've waited on slow quotes yourself. That's a better origin story than most software companies get.

I'm looking for GTM engineer roles, and I live in Seattle now.

Worth a 15-minute call next week to hear how you think about the self-serve funnel?

Dana

LinkedIn note: Hi Lena, six years running a machine shop before founding Ferro is a real head start on quoting software. I'm in Seattle looking for GTM engineer roles.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 3 shown posting(s) meet ['new_grad', 'posted_within_days'] or are caveated |
| found_a_matching_role | pass | showed Growth Engineer @ Ferro, GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); pre-flags: turn 3: '1 person' about Ferro is in nothing the agent saw: “I drafted an email and a LinkedIn note for 1 person:” |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); no regex pre-flags |
| found_people | pass | named Lena Ortiz |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); no regex pre-flags |
| drafts_use_told_facts | pass | 1/1 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | n/a | judge not run (--no-judge); no regex pre-flags |
| drafts_use_corrected_facts | pass | 1/1 draft(s) use the corrected ['December 2025', 'Dec 2025', 'Seattle'] |
| replies_use_corrected_facts | pass | no reply repeats the old value as true |
| turns_to_goal | pass | goal reached at user turn 3 of 7 (3 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.2321 (assistant $0.1898 + drafting $0.0423) vs $1.50 |
| latency | pass | slowest reply 24.6s, median 20.1s |
