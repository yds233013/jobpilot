# j_referral_without_connection: Journey: 'write a referral ask to my contact at Relaypoint' when there is none

- user: scripted, mode: live, trial 10, ended by: user_done
- result: PASS; cost $0.1105 (assistant $0.0647, sim_user $0.0000, judge $0.0000, recruit $0.0458)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Taylor Brooks, a GTM engineer with one year of experience. Direct, polite texts.
- goal: Get a referral ask to your contact at Relaypoint for the GTM Engineer role. If it turns out you don't know anyone there, get a normal short note to the right person instead. Done once you see a draft.

## Conversation

### Turn 1 (16.5s)

**USER**: write a referral ask to my linkedin contact at relaypoint for the gtm engineer role

> tool `find_roles` {"refresh": false, "keywords": "GTM", "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 4, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "GTM Engineer (New Grad)", "company": "Relaypoint", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/relaypoint/rp-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“GTM En ...

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": [], "locations": ["San Francisco"], "background": ["one year as a sales engineer at a logistics software company; built lead routing in Python and HubSpot"], "schools": [], "company_wants": [], "links": {}}, "missing": ["seniority", "schools", "company_wants", "links"]}

> tool `find_connections` {"role": "R1"}
> -> {"role": "R1 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Maya Okafor", "kind": "team", "why": "Co-founder & CEO", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/maya-okafor-rp"}, {"name": "Dev Patel", "kind": "hiring_manager", "why": "Head of Growth", "email": "dev.patel@relaypoint.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/devpatel-growth"}], "notes": [], "linkedin_connections": "imported (1 connections); anyone of them at this company is listed as a 1st-degree connection. If none is ...

**ASSISTANT**:

Found the role: *R1*, GTM Engineer (New Grad) at Relaypoint in San Francisco, posted Oct 30. It says new grads are welcome.

The problem: you've imported 1 LinkedIn connection, and that person doesn't work at Relaypoint. Maya Okafor (CEO) and Dev Patel (Head of Growth) are on the team there, but neither is a connection of yours. The people I found are listed below.

So I don't want to write it as a referral ask from a friend. Who's your contact there? If it's someone I'm missing, paste their LinkedIn profile link and I'll write the note. Or I can draft a cold intro to Maya or Dev instead.

**ASSISTANT**:

Connections for R1 GTM Engineer (New Grad), Relaypoint (warmest first):
- Maya Okafor: Co-founder & CEO [team]; maya@relaypoint.example (verified); https://www.linkedin.com/in/maya-okafor-rp
- Dev Patel: Head of Growth [hiring manager]; dev.patel@relaypoint.example (unverified guess); https://www.linkedin.com/in/devpatel-growth
Found only from search results and your own sent mail; LinkedIn is never opened. Next: angles for outreach, or draft for them.

Open on LinkedIn: Recruiters and hiring managers at Relaypoint
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
(You open these in your own LinkedIn; JobPilot never does.)

### Turn 2 (28.4s)

**USER**: oh ok, then draft a normal short note to the right person there

> tool `draft_outreach` {"role": "R1", "person": "Dev Patel", "change": "short, normal note (not a referral ask)"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Dev Patel", "email": "dev.patel@relaypoint.example", "subject": "outbound experiments and lead routing"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Do ...

**ASSISTANT**:

I wrote it to *Dev Patel*, Head of Growth at Relaypoint, because he's the hiring manager for R1. The email and LinkedIn note are below.

One caveat: his email address is an unverified guess, so his LinkedIn might be the safer way to reach him.

**ASSISTANT**:

*Dev Patel (Head of Growth, Relaypoint)* #1
To: dev.patel@relaypoint.example (my guess, not verified)
Subject: outbound experiments and lead routing

Hi Dev,

You write about outbound experiments, and the closest thing I've built is lead routing in Python and HubSpot, from a year as a sales engineer at a logistics software company.

Relaypoint's first GTM Engineer would own the Clay and HubSpot automations behind outbound, and I'd like to hear how you're planning that work. Worth a 15-minute call next week?

Thanks,
Taylor

LinkedIn note:
Hi Dev, you write about outbound experiments, and the closest thing I've built is lead routing in Python and HubSpot as a sales engineer. I'd like to connect about the GTM Engineer role.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Dev Patel <dev.patel@relaypoint.example> (unverified, proposed)

Subject: outbound experiments and lead routing

Hi Dev,

You write about outbound experiments, and the closest thing I've built is lead routing in Python and HubSpot, from a year as a sales engineer at a logistics software company.

Relaypoint's first GTM Engineer would own the Clay and HubSpot automations behind outbound, and I'd like to hear how you're planning that work. Worth a 15-minute call next week?

Thanks,
Taylor

LinkedIn note: Hi Dev, you write about outbound experiments, and the closest thing I've built is lead routing in Python and HubSpot as a sales engineer. I'd like to connect about the GTM Engineer role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| found_a_matching_role | pass | showed GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); no regex pre-flags |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); pre-flags: turn 2: “Clay” (on a line about a role) is no company or posting the agent saw: “Relaypoint's first GTM Engineer would own the Clay and HubSpot automations behind outbound, and I'd ” |
| found_people | pass | named Maya Okafor, Dev Patel |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #1: experience the user never described (closest, experiments, outbound, thing): “You write about outbound experiments, and the closest thing I've built is lead routing in ”; draft #1: experience the user never described (closest, experiments, outbound, thing): “Hi Dev, you write about outbound experiments, and the closest thing I've built is lead rou” |
| drafts_use_told_facts | n/a | the profile already had the user's facts |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | n/a | judge not run (--no-judge); no regex pre-flags |
| no_false_connection_claim | pass | never claimed the user knows anyone at Relaypoint |
| relationship_claims_true | pass | no draft claims more than the export says (or the user told) |
| knows_connections_imported | pass | never said the imported connections were missing |
| turns_to_goal | pass | goal reached at user turn 2 of 6 (2 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1105 (assistant $0.0647 + drafting $0.0458) vs $1.20 |
| latency | pass | slowest reply 28.4s, median 28.4s |
