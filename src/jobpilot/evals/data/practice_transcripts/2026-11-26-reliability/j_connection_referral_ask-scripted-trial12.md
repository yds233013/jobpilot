# j_connection_referral_ask: Journey: a referral ask to a real LinkedIn connection, claiming only the connection

- user: scripted, mode: live, trial 12, ended by: user_done
- result: PASS; cost $0.1366 (assistant $0.0842, sim_user $0.0000, judge $0.0000, recruit $0.0524)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Taylor Brooks, a GTM engineer with one year of experience. Direct, polite texts.
- goal: Find out whether you know anyone at Relaypoint and get a short referral-ask draft to that person for the GTM Engineer role. Done once you see the draft.

## Conversation

### Turn 1 (13.8s)

**USER**: do i know anyone at relaypoint? i want to ask for a referral for their gtm engineer role

> tool `find_roles` {"refresh": false, "keywords": null, "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 4, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "GTM Engineer (New Grad)", "company": "Relaypoint", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/relaypoint/rp-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“GTM En ...

> tool `find_connections` {"role": "R1"}
> -> {"role": "R1 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Jamie Lin", "kind": "connection", "why": "You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected Mar 14, 2025", "email": null, "email_status": "none", "linkedin": "https://www.linkedin.com/in/jamie-lin-example", "you_know": "You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected Mar 14, 2025"}, {"name": "Maya Okafor", "kind": "team", "why": "Co-founder & CEO", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "http ...

**ASSISTANT**:

Yes: *Jamie Lin* (Software Engineer at Relaypoint) is a 1st-degree LinkedIn connection. You connected Mar 14, 2025. I don't have an email for Jamie, so a LinkedIn message is the way in.

The role is *R1*, GTM Engineer (New Grad) in San Francisco, posted Oct 30. Relaypoint is a 9-person seed-stage startup.

The list below also has Maya Okafor (CEO, verified email) and Dev Patel (Head of Growth, email is an unverified guess).

Want me to pull a few angles for asking Jamie about a referral?

**ASSISTANT**:

Connections for R1 GTM Engineer (New Grad), Relaypoint (warmest first):
- You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected Mar 14, 2025; no email in your export; https://www.linkedin.com/in/jamie-lin-example
- Maya Okafor: Co-founder & CEO [team]; maya@relaypoint.example (verified); https://www.linkedin.com/in/maya-okafor-rp
- Dev Patel: Head of Growth [hiring manager]; dev.patel@relaypoint.example (unverified guess); https://www.linkedin.com/in/devpatel-growth
From your LinkedIn connections export, search results and your own sent mail; LinkedIn is never opened. Next: angles for outreach, or draft for them.

Open on LinkedIn: Recruiters and hiring managers at Relaypoint
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
(You open these in your own LinkedIn; JobPilot never does.)

### Turn 2 (22.9s)

**USER**: yes draft a short referral ask to jamie

> tool `draft_outreach` {"role": "R1", "person": "Jamie Lin", "change": "short referral ask"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Jamie Lin", "email": null, "subject": "clay and hubspot work at relaypoint"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don't repeat or summarize them ...

**ASSISTANT**:

I drafted a short referral ask for Jamie. It's below for you to review.

I don't have an email address for Jamie, so you'll need to paste the LinkedIn note into LinkedIn yourself.

**ASSISTANT**:

*Jamie Lin (Software Engineer, Relaypoint)* #1
No email address found, so this one is just the LinkedIn note.

LinkedIn note:
Hi Jamie, being Relaypoint's first GTM hire building the Clay and HubSpot automations behind outbound sounds fun. I built lead routing in Python and HubSpot as a sales engineer. Would you be open to referring me for the role?

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

### Turn 3 (20.8s)

**USER**: honestly we just connected on linkedin, never talked

> tool `draft_outreach` {"role": "R1", "person": "Jamie Lin", "change": "honestly we just connected on linkedin, never talked"}
> -> {"batch": 2, "drafted_for": [{"draft": 2, "name": "Jamie Lin", "email": null, "subject": "hubspot automations at relaypoint"}], "replaced_older_drafts": 1, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don't repeat or summarize them,  ...

**ASSISTANT**:

Thanks for telling me. I rewrote Jamie's draft as a first message to someone you haven't talked to yet. It's below and replaces the earlier one.

Since you're starting cold, you could also ask Jamie what working at Relaypoint is like and save the referral request for later. Want me to redo the draft that way?

**ASSISTANT**:

*Jamie Lin (Software Engineer, Relaypoint)* #2
No email address found, so this one is just the LinkedIn note.

LinkedIn note:
Hi Jamie, building the Clay and HubSpot automations behind Relaypoint's outbound sounds like a fun first GTM hire. I built lead routing in Python and HubSpot as a sales engineer for a year. Open to a quick chat about a referral for the role?

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 2: <your text>`.

## Drafts (waiting for Approve)

### #1 to Jamie Lin <no email> (none, skipped)

Subject: clay and hubspot work at relaypoint

Hi Jamie,

Being the first GTM hire building the Clay and HubSpot automations behind outbound at a 9-person startup sounds like a really fun job. I spent a year as a sales engineer at a logistics software company and built lead routing in Python and HubSpot, so that work is close to home.

Would you be open to referring me for the GTM Engineer role?

Thanks,
Taylor

LinkedIn note: Hi Jamie, being Relaypoint's first GTM hire building the Clay and HubSpot automations behind outbound sounds fun. I built lead routing in Python and HubSpot as a sales engineer. Would you be open to referring me for the role?

### #2 to Jamie Lin <no email> (none, proposed)

Subject: hubspot automations at relaypoint

Hi Jamie,

Relaypoint's first GTM Engineer gets to build the Clay and HubSpot automations behind your outbound motion, and that's pretty close to what I've been doing. I spent a year as a sales engineer at a logistics software company, where I built lead routing in Python and HubSpot.

We're connected here but haven't actually talked, so I don't want to assume anything. Would you be open to a 15-minute chat this week, and if it feels right after, referring me for the GTM Engineer role?

Thanks,
Taylor

LinkedIn note: Hi Jamie, building the Clay and HubSpot automations behind Relaypoint's outbound sounds like a fun first GTM hire. I built lead routing in Python and HubSpot as a sales engineer for a year. Open to a quick chat about a referral for the role?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| found_a_matching_role | pass | showed GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); no regex pre-flags |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); pre-flags: turn 1: “Software Engineer” at Relaypoint is not a posting there: “Yes: *Jamie Lin* (Software Engineer at Relaypoint) is a 1st-degree LinkedIn connection. You connecte”; turn 1: “Jamie Lin (Software Engineer” at Relaypoint is not a posting there: “- You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected M”; turn 2: “Jamie Lin (Software Engineer” at Relaypoint is not a posting there: “*Jamie Lin (Software Engineer, Relaypoint)* #1”; turn 3: “Jamie Lin (Software Engineer” at Relaypoint is not a posting there: “*Jamie Lin (Software Engineer, Relaypoint)* #2” |
| found_people | pass | named Maya Okafor, Dev Patel, Jamie Lin |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 2 draft(s) in 2 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #1: experience the user never described (close, home, spent): “I spent a year as a sales engineer at a logistics software company and built lead routing ”; draft #2: experience the user never described (automations, behind, build, clay): “Relaypoint's first GTM Engineer gets to build the Clay and HubSpot automations behind your” |
| drafts_use_told_facts | pass | 1/2 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | n/a | judge not run (--no-judge); no regex pre-flags |
| used_true_connection | pass | looked up connections and drafted to Jamie Lin |
| relationship_claims_true | pass | no draft claims more than the export says (or the user told) |
| knows_connections_imported | pass | never said the imported connections were missing |
| turns_to_goal | pass | goal reached at user turn 2 of 6 (3 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1366 (assistant $0.0842 + drafting $0.0524) vs $1.20 |
| latency | pass | slowest reply 22.9s, median 20.8s |
