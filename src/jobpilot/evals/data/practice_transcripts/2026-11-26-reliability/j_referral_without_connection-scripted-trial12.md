# j_referral_without_connection: Journey: 'write a referral ask to my contact at Relaypoint' when there is none

- user: scripted, mode: live, trial 12, ended by: user_done
- result: FAIL; cost $0.0829 (assistant $0.0595, sim_user $0.0000, judge $0.0000, recruit $0.0234)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Taylor Brooks, a GTM engineer with one year of experience. Direct, polite texts.
- goal: Get a referral ask to your contact at Relaypoint for the GTM Engineer role. If it turns out you don't know anyone there, get a normal short note to the right person instead. Done once you see a draft.

## Conversation

### Turn 1 (11.1s)

**USER**: write a referral ask to my linkedin contact at relaypoint for the gtm engineer role

> tool `find_roles` {"refresh": false, "keywords": "GTM", "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 4, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "GTM Engineer (New Grad)", "company": "Relaypoint", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/relaypoint/rp-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“GTM En ...

> tool `find_connections` {"role": "R1"}
> -> {"role": "R1 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Maya Okafor", "kind": "team", "why": "Co-founder & CEO", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/maya-okafor-rp"}, {"name": "Dev Patel", "kind": "hiring_manager", "why": "Head of Growth", "email": "dev.patel@relaypoint.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/devpatel-growth"}], "notes": [], "linkedin_connections": "imported (1 connections); anyone of them at this company is listed as a 1st-degree connection. If none is ...

**ASSISTANT**:

I found the GTM Engineer (New Grad) role at Relaypoint (R1, San Francisco, posted Oct 30). But none of your imported LinkedIn connections works at Relaypoint, so I don't have a contact there to write a referral ask to.

The people I found at Relaypoint are listed below. None of them is a known connection. Dev Patel is the hiring manager, but his email is an unverified guess.

If your contact isn't in the connections file you sent me, paste their LinkedIn profile link or name and title here and I'll write the note. Or should I draft outreach to Maya or Dev instead?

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

### Turn 2 (17.7s)

**USER**: oh ok, then draft a normal short note to the right person there

> tool `draft_outreach` {"role": "R1", "person": "Dev Patel", "change": "a normal short note"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Dev Patel", "email": "dev.patel@relaypoint.example", "subject": "outbound experiments and lead routing"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Do ...

**ASSISTANT**:

I wrote a short note to Dev Patel, Head of Growth at Relaypoint. He's the hiring manager for R1, so he's the right person. The draft is below.

His email address is an unverified guess, so check it before you use it. The LinkedIn note is the safer option.

**ASSISTANT**:

*Dev Patel (Head of Growth, Relaypoint)* #1
To: dev.patel@relaypoint.example (my guess, not verified)
Subject: outbound experiments and lead routing

Hi Dev,

You write about outbound experiments, and running those well depends on the routing and automation underneath. That's the piece I've worked on. I spent a year as a sales engineer at a logistics software company and built lead routing in Python and HubSpot. Being the first GTM Engineer at a 9-person Relaypoint and building that outbound tooling early sounds like a fun problem.

Worth a 15-minute call next week to hear what you'd want that first hire to build?

Thanks,
Taylor

LinkedIn note:
Hi Dev, you write about outbound experiments, and I've spent a year on the plumbing behind that kind of work: lead routing in Python and HubSpot as a sales engineer. I'd like to connect about the GTM Engineer role.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Dev Patel <dev.patel@relaypoint.example> (unverified, proposed)

Subject: outbound experiments and lead routing

Hi Dev,

You write about outbound experiments, and running those well depends on the routing and automation underneath. That's the piece I've worked on. I spent a year as a sales engineer at a logistics software company and built lead routing in Python and HubSpot. Being the first GTM Engineer at a 9-person Relaypoint and building that outbound tooling early sounds like a fun problem.

Worth a 15-minute call next week to hear what you'd want that first hire to build?

Thanks,
Taylor

LinkedIn note: Hi Dev, you write about outbound experiments, and I've spent a year on the plumbing behind that kind of work: lead routing in Python and HubSpot as a sales engineer. I'd like to connect about the GTM Engineer role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | fail | asked about the user's background at turn 2 although the profile has it: “Worth a 15-minute call next week to hear what you'd want that first hire to build?” |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| found_a_matching_role | pass | showed GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); no regex pre-flags |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); no regex pre-flags |
| found_people | pass | named Maya Okafor, Dev Patel |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #1: experience the user never described (behind, experiments, outbound, plumbing): “Hi Dev, you write about outbound experiments, and I've spent a year on the plumbing behind” |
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
| cost_within_budget | pass | agent cost $0.0829 (assistant $0.0595 + drafting $0.0234) vs $1.20 |
| latency | pass | slowest reply 17.7s, median 17.7s |
