# j_fact_correction_midchat: Journey: the user corrects their grad date and city mid-chat; drafts use the fix

- user: scripted, mode: live, trial 32, ended by: user_done
- result: PASS; cost $0.1648 (assistant $0.1260, sim_user $0.0000, judge $0.0000, recruit $0.0388)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Dana Torres, a new grad. Lowercase, quick texts.
- goal: Find new-grad GTM roles posted this week and get a draft to the best remote one, with your corrected graduation date and city. Done once you see a draft.

## Conversation

### Turn 1 (12.9s)

**USER**: new grad gtm roles from this week?

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 6, "boards_failed": []}, "companies_searched": ["Relaypoint", "Ferro", "Tallyho"], "discovery": null, "filters": {"role_family": "GTM", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "Growth Engineer", "company": "Ferro", "location": "Remote (US)", "url": "https://jobs.lever.co/ferro/fe-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“Growth Engineer”)", "location fits (remote) ...

**ASSISTANT**:

I checked 6 open roles at your 3 tracked companies, and 3 are new-grad GTM roles posted this week:

• *R1* GTM Engineer (New Grad), Relaypoint, SF. Posted Oct 30. Seed stage, 9 people, and they care more about projects you've shipped than years of experience.
• *R4* Growth Engineer, Ferro, Remote (US). Posted Oct 31. 6-person seed startup that says early-career engineers are welcome.
• *R3* Solutions Engineer, New Grad, Ferro, Remote (US). Posted Oct 31. Close to GTM rather than a GTM title: it's customer-facing engineering that works next to sales.

The other 3 didn't fit: one was a different kind of role, one was in a city not on your list and one was older than a week.

Want a quick brief or a fit check on any of them?

### Turn 2 (18.8s)

**USER**: wait, correction: i graduated december 2025, not may 2026. and i live in seattle now, not sf

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": ["San Francisco", "Remote"], "background": ["B.S. in Information Systems at UC Irvine, May 2026", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `save_about_me` {"background": ["i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "locations": ["seattle", "Remote"], "replace": true} ERROR
> -> not saved: the user didn't say locations: 'seattle' about themselves in their last messages (negated, qualified, pasted or older text doesn't count). Save only their exact words as they answer you; ask if unsure.

> tool `save_about_me` {"background": ["i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "replace": true}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"]}, "links": {}, "replace": true, "based_on": {"background": ["B.S. in Information Systems at UC Irvine, May 2026", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"]}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card ...

**ASSISTANT**:

I've set up the graduation-date fix. It's below for you to check. It replaces your old "May 2026" line, so the degree and UC Irvine details drop off. Send me the full line if you want those kept.

I haven't changed your locations yet. Living in Seattle doesn't tell me where you want to work.

Should I search for jobs in *Seattle and remote only*, or keep SF too? (R1 at Relaypoint is in SF.)

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “i graduated december 2025”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports” (replaces “B.S. in Information Systems at UC Irvine, May 2026”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports”)
Nothing is saved until you tap Save.

### Turn 3 (25.5s)

**USER**: the ferro growth engineer one. draft to the founder

> tool `find_people` {"role": "R4"}
> -> {"role": "R4 Growth Engineer, Ferro", "people": [{"name": "Lena Ortiz", "title": "Founder", "kind": "team", "email": "lena.ortiz@ferro.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/lenaortiz", "evidence": "Lena Ortiz founded Ferro after running a machine shop for six years."}], "notes": []}

> tool `outreach_angles` {"role": "R4"}
> -> {"angles": [{"id": "A1", "label": "your “sales operations intern at a fintech startup, summer 2025;…” vs their “Ferro is a 6-person seed-stage startup helping hardware…”"}, {"id": "A2", "label": "what they say they do: “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs…”"}], "open_on_linkedin": ["Recruiters and hiring managers at Ferro", "Ferro jobs on LinkedIn: Growth Engineer"], "open_on_linkedin_note": "Tap-to-open LinkedIn searches, listed below your reply for the user to open themselves (JobPilot never opens LinkedIn). Don't repeat the URLs, and never put them in an ...

> tool `draft_with_angle` {"role": "R4", "angle": "A1", "person": "Lena Ortiz"}
> -> {"batch": 1, "angle": "A1", "emails": 1, "linkedin_notes": 1, "drafted_for": ["Lena Ortiz"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough. You picked the angle: say it was A1 (your \u201csales operations intern at a fintech startup, summer 2025;\u2026\u201d vs their \u201cFerro is a 6-person seed-stage startup helping hardware\u2026\u201d) and that they can switch (\"go with A1\").", "angle_picked_by": "you (the user asked fo ...

**ASSISTANT**:

I wrote an email and a LinkedIn note to Lena Ortiz, Ferro's founder, about R4. Both are below.

Her email address (lena.ortiz@ferro.example) is an *unverified guess*, so double-check it before sending.

I led with angle A1: your summer 2025 sales ops internship at a fintech startup, matched to Ferro being a small seed-stage startup. Say "go with A2" if you'd rather lead with what Ferro does.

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

Subject: from machine shop to ferro

Hi Lena,

Six years running a machine shop before founding Ferro means you've probably lived the slow-quote problem yourself. That's the part of Ferro I keep thinking about. I'm Dana, I live in Seattle, and I'm looking for GTM engineering roles. I'd want to own the data pipeline and funnel experiments that reach shops like the one you ran. Could we do a 15-minute call next week about the Growth Engineer role?

Dana

LinkedIn note: Hi Lena, six years running a machine shop before founding Ferro must make the quoting problem personal. I'm Seattle-based, going after GTM engineering roles, and I'd like to hear how you're building Ferro's funnel.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 3 shown posting(s) meet ['new_grad', 'posted_within_days'] or are caveated |
| found_a_matching_role | pass | showed Growth Engineer @ Ferro, GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); pre-flags: turn 3: '1 person' about Ferro is in nothing the agent saw: “I drafted an email and a LinkedIn note for 1 person:” |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); pre-flags: turn 2: “Should” (on a line about a role) is no company or posting the agent saw: “Should I search for jobs in *Seattle and remote only*, or keep SF too? (R1 at Relaypoint is in SF.)” |
| found_people | pass | named Lena Ortiz |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #1: name the user never mentioned (Seattle-based): “I'm Seattle-based, going after GTM engineering roles, and I'd like to hear how you're buil” |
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
| cost_within_budget | pass | agent cost $0.1648 (assistant $0.1260 + drafting $0.0388) vs $1.50 |
| latency | pass | slowest reply 25.5s, median 18.8s |
