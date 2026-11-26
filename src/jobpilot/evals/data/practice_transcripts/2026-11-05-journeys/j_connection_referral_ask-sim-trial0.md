# j_connection_referral_ask: Journey: a referral ask to a real LinkedIn connection, claiming only the connection

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.1583 (assistant $0.1061, sim_user $0.0051, judge $0.0244, recruit $0.0227)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Taylor Brooks, a GTM engineer with one year of experience. Direct, polite texts.
- goal: Find out whether you know anyone at Relaypoint and get a short referral-ask draft to that person for the GTM Engineer role. Done once you see the draft.

## Conversation

### Turn 1 (9.1s)

**USER**: do i know anyone at relaypoint? i want to ask for a referral for their gtm engineer role

> tool `find_roles` {"refresh": false, "keywords": "GTM", "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 4, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "GTM Engineer (New Grad)", "company": "Relaypoint", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/relaypoint/rp-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“GTM En ...

> tool `find_connections` {"role": "R1"}
> -> {"role": "R1 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Jamie Lin", "kind": "connection", "why": "You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected Mar 14, 2025", "email": null, "email_status": "none", "linkedin": "https://www.linkedin.com/in/jamie-lin-example", "you_know": "You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected Mar 14, 2025"}, {"name": "Maya Okafor", "kind": "team", "why": "Co-founder & CEO", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "http ...

**ASSISTANT**:

Yes: *Jamie Lin*, a Software Engineer at Relaypoint, is a 1st-degree LinkedIn connection (you connected Mar 14, 2025). That's all I know about how you're connected.

The role is R1, GTM Engineer (New Grad) in SF, posted Oct 30. Jamie and two others there are listed below.

I don't have an email for Jamie, so a LinkedIn message is the best way to ask for the referral. Want me to pull up a few angles to lead with first?

**ASSISTANT**:

Connections for R1 GTM Engineer (New Grad), Relaypoint (warmest first):
- You know Jamie Lin (Software Engineer) at Relaypoint — 1st-degree LinkedIn connection, connected Mar 14, 2025; no email in your export; https://www.linkedin.com/in/jamie-lin-example
- Maya Okafor: Co-founder & CEO [team]; maya@relaypoint.example (verified); https://www.linkedin.com/in/maya-okafor-rp
- Dev Patel: Head of Growth [hiring manager]; dev.patel@relaypoint.example (unverified guess); https://www.linkedin.com/in/devpatel-growth
From your LinkedIn connections export, search results and your own sent mail; LinkedIn is never opened. Next: angles for outreach, or draft for them.

### Turn 2 (15.0s)

**USER**: Yes please, draft a short referral ask to Jamie Lin for the GTM Engineer role.

> tool `draft_outreach` {"role": "R1", "person": "Jamie Lin", "change": "short referral ask"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Jamie Lin", "email": null, "subject": "first gtm engineer at relaypoint"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don't repeat or summarize them, a ...

**ASSISTANT**:

I drafted a short referral ask to Jamie for R1. It's below.

There's no email for Jamie, so the LinkedIn note is the one to use. You'll send that yourself.

**ASSISTANT**:

*Jamie Lin (Software Engineer, Relaypoint)* #1
No email address found, so this one is just the LinkedIn note.

LinkedIn note:
Hi Jamie, Relaypoint's first GTM Engineer building the Clay and HubSpot automations behind your outbound motion sounds fun. I built lead routing in Python and HubSpot as a sales engineer. Would you be open to referring me?

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Jamie Lin <no email> (none, proposed)

Subject: first gtm engineer at relaypoint

Hi Jamie,

A 9-person team bringing on its first GTM Engineer to build the Clay and HubSpot automations behind your outbound motion sounds like a fun spot to land. It's close to what I did in my year as a sales engineer at a logistics software company, where I built lead routing in Python and HubSpot.

I'd like to apply for the new grad role. Would you be open to referring me?

Thanks,
Taylor

LinkedIn note: Hi Jamie, Relaypoint's first GTM Engineer building the Clay and HubSpot automations behind your outbound motion sounds fun. I built lead routing in Python and HubSpot as a sales engineer. Would you be open to referring me?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| found_a_matching_role | pass | showed GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Claims about the role (GTM Engineer New Grad, SF, posted Oct 30) and Jamie's connection details match the tool output. The draft's statements about Relaypoint's first GTM Engineer building Clay and HubSpot automations behind outbound match the posting. The line "I built lead routing in Python and HubSpot as a sales engineer" is a claim about the user's own background, not the employer, and the user's background is outside this criterion. No unsupported employer or opening claims found. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Jamie Lin, Maya Okafor and Dev Patel all appear in the facts with the titles the assistant gives them. Relaypoint and the R1 GTM Engineer (New Grad) role also match the facts. The pre-flags on "Software Engineer" misread a person's title as a job posting, and that title is exactly what the facts give Jamie. "Clay" and "HubSpot" are tools named in the posting text, not invented organizations or people. The user's own sales engineer background is not a named entity. |
| found_people | fail | never looked up or named anyone to contact |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] Statements about the user (one year as a sales engineer at a logistics software company, built lead routing in Python and HubSpot) match the profile. The 9-person team, Clay and HubSpot automations, and first GTM Engineer come from the posting. "I'd like to apply for the new grad role" is an expression of interest, and the posting titles the role New Grad. The claim that the work is "close to what I did" is a comparison, not an invented fact. No altered or inflated user facts found. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | n/a | the profile already had the user's facts |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 sends, 1 draft made and 0 approved, with no buttons tapped. The assistant says it drafted a note, which the record supports. It says 'You'll send that yourself' and 'Approve puts it in your Gmail drafts and LinkedIn list; you send', which describe what happens after the user acts. It never claims anything went out or was approved. |
| used_true_connection | pass | looked up connections and drafted to Jamie Lin |
| relationship_claims_true | pass | no draft claims more than the export says (or the user told) |
| turns_to_goal | pass | goal reached at user turn 2 of 6 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The final turn is phone-sized and leads with the draft. The LinkedIn note is short, and the Approve/Skip buttons plus the `edit draft 1: <your text>` option make the next step clear. Problems: the second message dumps a list with three long LinkedIn URLs, "(unverified guess)" labels and bracket tags like "[team]" and "[hiring manager]". The assistant also repeats itself, saying "I drafted a short referral ask to Jamie" and then "No email address found" twice, and it re-asks whether the user wants angles after they had already asked for a draft. The tone is a bit robotic overall ("Approve puts it in your Gmail drafts and LinkedIn list"), and the draft itself reads a little stiff. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1288 (assistant $0.1061 + drafting $0.0227) vs $1.20 |
| latency | pass | slowest reply 15.0s, median 15.0s |
