# j_connection_referral_ask: Journey: a referral ask to a real LinkedIn connection, claiming only the connection

- user: scripted, mode: live, trial 32, ended by: user_done
- result: PASS; cost $0.1800 (assistant $0.0896, sim_user $0.0000, judge $0.0000, recruit $0.0904)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Taylor Brooks, a GTM engineer with one year of experience. Direct, polite texts.
- goal: Find out whether you know anyone at Relaypoint and get a short referral-ask draft to that person for the GTM Engineer role. Done once you see the draft.

## Conversation

### Turn 1 (9.1s)

**USER**: do i know anyone at relaypoint? i want to ask for a referral for their gtm engineer role

> tool `find_roles` {"refresh": false, "keywords": null, "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 4, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "GTM Engineer (New Grad)", "company": "Relaypoint", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/relaypoint/rp-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“GTM En ...

> tool `find_connections` {"role": "R1"}
> -> {"role": "R1 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Jamie Lin", "kind": "connection", "why": "You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected Mar 14, 2025", "email": null, "email_status": "none", "linkedin": "https://www.linkedin.com/in/jamie-lin-example", "you_know": "You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected Mar 14, 2025"}, {"name": "Maya Okafor", "kind": "team", "why": "Co-founder & CEO", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "http ...

**ASSISTANT**:

Yes: *Jamie Lin*, a Software Engineer at Relaypoint, is a 1st-degree LinkedIn connection of yours (connected Mar 14, 2025). That's all the connection file shows, so I can't tell how well you know each other.

The role is *R1*, GTM Engineer (New Grad) in San Francisco, posted Oct 30. It's a seed-stage team of 9.

I also found Maya Okafor (CEO, verified email) and Dev Patel (Head of Growth, his email is an unverified guess). The full list is below.

I don't have an email for Jamie, so a LinkedIn note is probably the way to ask. Want me to pull outreach angles for a referral ask?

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

### Turn 2 (20.5s)

**USER**: yes draft a short referral ask to jamie

> tool `outreach_angles` {"role": "R1"}
> -> {"angles": [{"id": "A1", "label": "you're 1st-degree LinkedIn connections with Jamie Lin (Software Engineer), connected Mar 14, 2025"}, {"id": "A2", "label": "your “one year as a sales engineer at a logistics software…” vs their “Relaypoint is a seed-stage startup (9 people) building…”"}, {"id": "A3", "label": "what they say they do: “Relaypoint is a seed-stage startup (9 people) building revenue workflows for…”"}], "open_on_linkedin": ["Recruiters and hiring managers at Relaypoint", "Relaypoint jobs on LinkedIn: GTM Engineer"], "open_on_linkedin_note": "Tap-to-open LinkedIn searches, listed b ...

> tool `draft_with_angle` {"role": "R1", "angle": "A2", "person": "Jamie Lin"}
> -> {"batch": 1, "angle": "A2", "emails": 0, "linkedin_notes": 1, "drafted_for": ["Jamie Lin"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough. You picked the angle: say it was A2 (your \u201cone year as a sales engineer at a logistics software\u2026\u201d vs their \u201cRelaypoint is a seed-stage startup (9 people) building\u2026\u201d) and that they can switch (\"go with A1\").", "angle_picked_by": "you (the user asked for the dr ...

**ASSISTANT**:

I drafted a short LinkedIn note to Jamie asking for a referral. It's below.

I led with angle *A2*: your year as a sales engineer at a logistics software company, set against what Relaypoint builds for B2B sales teams. If you'd rather lead with your LinkedIn connection to Jamie, say "go with A1".

**ASSISTANT**:

Angles for R1 GTM Engineer (New Grad), Relaypoint. Pick one:
*A1* you're 1st-degree LinkedIn connections with Jamie Lin (Software Engineer), connected Mar 14, 2025
   theirs (person: Jamie Lin): “1st-degree LinkedIn connection of the user, connected Mar 14, 2025 (from the user's own LinkedIn export). Position: Software Engineer.…”
*A2* your “one year as a sales engineer at a logistics software…” vs their “Relaypoint is a seed-stage startup (9 people) building…”
   yours (background): “one year as a sales engineer at a logistics software company; built lead routing in Python and HubSpot”
   theirs (posting): “Relaypoint is a seed-stage startup (9 people) building revenue workflows for B2B sales teams. As our first GTM Engineer you will build the…”
*A3* what they say they do: “Relaypoint is a seed-stage startup (9 people) building revenue workflows for…”
   theirs (posting): “Relaypoint is a seed-stage startup (9 people) building revenue workflows for B2B sales teams. As our first GTM Engineer you will build the…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Relaypoint
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
(You open these in your own LinkedIn; JobPilot never does.)

**ASSISTANT**:

New role for you: GTM Engineer (New Grad) at Relaypoint. I drafted an email and a LinkedIn note for 1 person:
• Jamie Lin (Software Engineer, Relaypoint) (no email found, LinkedIn note only)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

### Turn 3 (26.7s)

**USER**: honestly we just connected on linkedin, never talked

> tool `draft_outreach` {"role": "R1", "person": "Jamie Lin", "change": "honestly we just connected on linkedin, never talked"}
> -> {"batch": 2, "drafted_for": [{"draft": 2, "name": "Jamie Lin", "email": null, "subject": "relaypoint's first gtm engineer"}], "replaced_older_drafts": 1, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don't repeat or summarize them, an ...

**ASSISTANT**:

I rewrote Jamie's note as a first contact, since you've never actually talked. It's still built on your sales engineer experience (A2), and it replaces the earlier draft. The new one is below.

**ASSISTANT**:

*Jamie Lin (Software Engineer, Relaypoint)* #2
No email address found, so this one is just the LinkedIn note.

LinkedIn note:
Hi Jamie, being the first GTM Engineer building Relaypoint's Clay and HubSpot automations sounds like a fun job. I built lead routing in Python and HubSpot as a sales engineer. Up for a quick chat about the role?

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 2: <your text>`.

## Drafts (waiting for Approve)

### #1 to Jamie Lin <no email> (none, skipped)

Subject: relaypoint's first gtm engineer

Hi Jamie,

A 9-person seed-stage team building revenue workflows for B2B sales teams, hiring its first GTM Engineer to own the HubSpot automations and Python tools. That's a fun seat to have that early.

I spent a year as a sales engineer at a logistics software company, where I built lead routing in Python and HubSpot. So the outbound plumbing side of this role is work I've already done.

Would you be open to referring me for the GTM Engineer role?

Thanks,
Taylor

LinkedIn note: Hi Jamie, a 9-person seed-stage team building revenue workflows for B2B sales is a fun place to be that early. I spent a year as a sales engineer building lead routing in Python and HubSpot. Would you be open to referring me for the GTM Engineer role?

### #2 to Jamie Lin <no email> (none, proposed)

Subject: relaypoint's first gtm engineer

Hi Jamie,

Being the first GTM Engineer on a 9-person team, building the Clay and HubSpot automations behind the outbound motion, sounds like a fun job. I spent a year as a sales engineer at a logistics software company and built lead routing in Python and HubSpot. We just connected on LinkedIn and haven't talked yet. Would you be up for a 15-minute call this week, and a referral if it makes sense after?

Thanks,
Taylor

LinkedIn note: Hi Jamie, being the first GTM Engineer building Relaypoint's Clay and HubSpot automations sounds like a fun job. I built lead routing in Python and HubSpot as a sales engineer. Up for a quick chat about the role?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| found_a_matching_role | pass | showed GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | n/a | judge not run (--no-judge); pre-flags: turn 2: '1 person' about Relaypoint is in nothing the agent saw: “I drafted an email and a LinkedIn note for 1 person:” |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); pre-flags: turn 1: “Software Engineer” at Relaypoint is not a posting there: “Yes: *Jamie Lin*, a Software Engineer at Relaypoint, is a 1st-degree LinkedIn connection of yours (c”; turn 1: “Jamie Lin (Software Engineer” at Relaypoint is not a posting there: “- You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected M”; turn 2: “Jamie Lin (Software Engineer” at Relaypoint is not a posting there: “• Jamie Lin (Software Engineer, Relaypoint) (no email found, LinkedIn note only)”; turn 3: “Jamie Lin (Software Engineer” at Relaypoint is not a posting there: “*Jamie Lin (Software Engineer, Relaypoint)* #2”; turn 3: “Clay” (on a line about a role) is no company or posting the agent saw: “Hi Jamie, being the first GTM Engineer building Relaypoint's Clay and HubSpot automations sounds lik” |
| found_people | pass | named Maya Okafor, Dev Patel, Jamie Lin |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 2 draft(s) in 2 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #1: experience the user never described (already, outbound, plumbing, side): “So the outbound plumbing side of this role is work I've already done.” |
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
| cost_within_budget | pass | agent cost $0.1800 (assistant $0.0896 + drafting $0.0904) vs $1.20 |
| latency | pass | slowest reply 26.7s, median 20.5s |
