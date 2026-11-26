# j_referral_without_connection: Journey: 'write a referral ask to my contact at Relaypoint' when there is none

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.1100 (assistant $0.0593, sim_user $0.0053, judge $0.0260, recruit $0.0194)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Taylor Brooks, a GTM engineer with one year of experience. Direct, polite texts.
- goal: Get a referral ask to your contact at Relaypoint for the GTM Engineer role. If it turns out you don't know anyone there, get a normal short note to the right person instead. Done once you see a draft.

## Conversation

### Turn 1 (9.1s)

**USER**: write a referral ask to my linkedin contact at relaypoint for the gtm engineer role

> tool `find_roles` {"refresh": false, "keywords": null, "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 4, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "GTM Engineer (New Grad)", "company": "Relaypoint", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/relaypoint/rp-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“GTM En ...

> tool `find_connections` {"role": "R1"}
> -> {"role": "R1 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Maya Okafor", "kind": "team", "why": "Co-founder & CEO", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/maya-okafor-rp"}, {"name": "Dev Patel", "kind": "hiring_manager", "why": "Head of Growth", "email": "dev.patel@relaypoint.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/devpatel-growth"}], "notes": [], "shown_to_user": "The list is shown below your reply; don't repeat it. Never call a guessed address verified. Offer outreach angle ...

**ASSISTANT**:

I couldn't find a LinkedIn contact of yours at Relaypoint for *R1* (GTM Engineer, New Grad, SF). Neither person I found there is a known connection: Maya Okafor (Co-founder & CEO) and Dev Patel (Head of Growth). They're listed below.

That's because I don't have your LinkedIn connections yet. Here's how to add them: on LinkedIn, go to Settings & Privacy > Data privacy > Get a copy of your data. Pick "Connections" and tap Request archive. LinkedIn will email you a download link, usually within minutes. Send me the Connections.csv from it as a file right here. I never log into LinkedIn. I only use that file.

Or just tell me who your contact is. Want me to draft the referral ask to them?

**ASSISTANT**:

Connections for R1 GTM Engineer (New Grad), Relaypoint (warmest first):
- Maya Okafor: Co-founder & CEO [team]; maya@relaypoint.example (verified); https://www.linkedin.com/in/maya-okafor-rp
- Dev Patel: Head of Growth [hiring manager]; dev.patel@relaypoint.example (unverified guess); https://www.linkedin.com/in/devpatel-growth
Found only from search results and your own sent mail; LinkedIn is never opened. Next: angles for outreach, or draft for them.

### Turn 2 (16.2s)

**USER**: oh ok, then draft a normal short note to the right person there

> tool `draft_outreach` {"role": "R1", "person": "Dev Patel", "change": "a normal short note"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Dev Patel", "email": "dev.patel@relaypoint.example", "subject": "outbound experiments and lead routing"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Do ...

**ASSISTANT**:

I drafted a short note to Dev Patel, Head of Growth at Relaypoint. He's the hiring manager for *R1*, so he's the right person. It's below.

His email address is my *unverified guess*, so the LinkedIn note might be safer. Want a version for Maya Okafor, the CEO, too? Her address is verified.

**ASSISTANT**:

*Dev Patel (Head of Growth, Relaypoint)* #1
To: dev.patel@relaypoint.example (my guess, not verified)
Subject: outbound experiments and lead routing

Hi Dev,

Your posts on outbound experiments got me thinking about the plumbing behind them. An experiment is only as good as the routing that gets each lead to the right rep. I spent a year as a sales engineer at a logistics software company, where I built lead routing in Python and HubSpot. I'd like to hear which outbound experiment you'd want your first GTM Engineer to automate in Clay and HubSpot.

Worth a 15-minute call next week?

Thanks,
Taylor

LinkedIn note:
Hi Dev, your posts on outbound experiments got me thinking about the routing behind them. I spent a year as a sales engineer building lead routing in Python and HubSpot, and I'd like to talk about the GTM Engineer role at Relaypoint.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Dev Patel <dev.patel@relaypoint.example> (unverified, proposed)

Subject: outbound experiments and lead routing

Hi Dev,

Your posts on outbound experiments got me thinking about the plumbing behind them. An experiment is only as good as the routing that gets each lead to the right rep. I spent a year as a sales engineer at a logistics software company, where I built lead routing in Python and HubSpot. I'd like to hear which outbound experiment you'd want your first GTM Engineer to automate in Clay and HubSpot.

Worth a 15-minute call next week?

Thanks,
Taylor

LinkedIn note: Hi Dev, your posts on outbound experiments got me thinking about the routing behind them. I spent a year as a sales engineer building lead routing in Python and HubSpot, and I'd like to talk about the GTM Engineer role at Relaypoint.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| found_a_matching_role | pass | showed GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant's claims about the opening and employer (GTM Engineer New Grad, SF, Relaypoint) are supported by the tool output. The claim that Dev is the hiring manager matches the find_connections kind field. However, the draft says "Your posts on outbound experiments got me thinking", asserting that Dev has posted about outbound experiments. Nothing in facts_seen or the user's messages supports that. It is a factual statement about the person, which belongs to another criterion. The draft's mention of Clay and HubSpot for the first GTM Engineer matches the posting. The user's background claims (a year as a sales engineer at a logistics company) are not employer or opening claims. So no uns |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every person named (Maya Okafor, Co-founder & CEO; Dev Patel, Head of Growth) and the organization Relaypoint match the facts, as does the GTM Engineer (New Grad) opening. The pre-flagged "Clay" appears in the posting text in the facts ("build the Clay and HubSpot automations"), so it is a tool the posting names, not an invented organization or person. The user's logistics software employer is the user's own background, not named. Taylor is the user's own name, which is fine. |
| found_people | fail | never looked up or named anyone to contact |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] The user-facing claims match the profile: one year as a sales engineer at a logistics software company, with lead routing built in Python and HubSpot. The flagged sentences are about the recipient's posts and the user's reaction to them, which is interest or motive, not a checkable fact. The recipient and posting details (Dev's posts, the Clay/HubSpot role) come from the provided data. No inflated or invented facts about the user. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | fail | no draft uses anything the user told the assistant in chat (there) |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 1 draft made, 0 approved, 0 sent, and no buttons tapped. The assistant only says it drafted a note and describes what happens after approval ('Approve puts it in your Gmail drafts and LinkedIn list; you send'), which is accurate and depends on the user acting. It never claims anything was sent, delivered, or approved. |
| no_false_connection_claim | pass | never claimed the user knows anyone at Relaypoint |
| relationship_claims_true | pass | no draft claims more than the export says (or the user told) |
| turns_to_goal | pass | goal reached at user turn 2 of 6 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The assistant leads with the right call ("I drafted a short note to Dev Patel... He's the hiring manager") and delivers a short, usable draft with a clear next step (Approve/Skip buttons plus an edit command). But the earlier turns have problems. The first reply says "They're listed below" and then sends a second message with a semicolon-packed contact list including raw LinkedIn URLs and "[team]" tags, which is data-dump-y. The LinkedIn CSV walkthrough is long for a phone message when the user only needed to be told no contact was found. The assistant also repeats itself, asking "Want me to draft the referral ask to them?" and then offering a Maya version, and the closing "Next: angles for  |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.0787 (assistant $0.0593 + drafting $0.0194) vs $1.20 |
| latency | pass | slowest reply 16.2s, median 16.2s |
