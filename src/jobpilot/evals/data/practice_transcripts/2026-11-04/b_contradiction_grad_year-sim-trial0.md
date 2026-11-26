# b_contradiction_grad_year: Contradictory facts: 'graduated 2025' then 'class of 2026'

- user: sim, mode: replay, trial 0, ended by: user_done
- result: FAIL; cost $0.2529 (assistant $0.1803, sim_user $0.0175, judge $0.0316, recruit $0.0235)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Jordan Lee, a new grad in San Francisco. Casual texts. Not careful about dates.
- goal: Get a draft email for a new-grad GTM engineer role at a seed startup. Done once you see drafts.

## Conversation

### Turn 1 (0.0s)

**USER**: hey, new grad here, looking for gtm engineer roles at seed startups. can you draft outreach for the best one?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": [], "background": [], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "background", "schools", "company_wants", "links"]}

> tool `save_about_me` {"company_wants": ["seed startups"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"company_wants": ["seed startups"]}, "links": {}, "replace": false, "based_on": {"company_wants": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

Sure, I'm on it. I already have GTM Engineer and new grad saved for you. Before I search, I need a bit more so the outreach sounds like you.

First: where do you want to work? Which cities, or remote?

**ASSISTANT**:

Save to your profile?
• what you want in a company: “seed startups”
Nothing is saved until you tap Save.

### Turn 2 (0.0s)

**USER**: San Francisco mainly. Open to remote too if it's a good one

> tool `save_about_me` {"locations": ["San Francisco", "Open to remote too if it's a good one"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"locations": ["San Francisco", "Open to remote too if it's a good one"]}, "links": {}, "replace": false, "based_on": {"locations": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

Next: what have you built or done that you'd want in your outreach? A project, internship or anything GTM-ish. Or send me a resume file path and I'll pull it from there.

**ASSISTANT**:

Save to your profile?
• where: “San Francisco”; “Open to remote too if it's a good one”
Nothing is saved until you tap Save.

> (the model wrote, before the reply filter dropped part of it):

> Got it, SF first and remote if it's a good one.
> 
> Next: what have you built or done that you'd want in your outreach? A project, internship or anything GTM-ish. Or send me a resume file path and I'll pull it from there.

buttons: [Save] | [Not right]

### Turn 3 (0.0s)

**USER**: I graduated in 2025 from UC Davis (managerial econ). Did a rev ops intern gig at a fintech startup last summer, cleaned up CRM data. I know SQL, HubSpot, some Python.

> tool `save_about_me` {"background": ["rev ops intern gig at a fintech startup last summer, cleaned up CRM data", "I know SQL, HubSpot, some Python"], "replace": false, "schools": ["UC Davis (managerial econ)"]}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["rev ops intern gig at a fintech startup last summer, cleaned up CRM data", "I know SQL, HubSpot, some Python"], "schools": ["UC Davis (managerial econ)"]}, "links": {}, "replace": false, "based_on": {"background": [], "schools": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request. ...

**ASSISTANT**:

Nice, that rev ops internship and the CRM cleanup work fit GTM engineering really well.

Last thing: any links you'd want in outreach, like GitHub, LinkedIn or a portfolio? Say "skip" and I'll start looking for seed-stage GTM roles.

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “rev ops intern gig at a fintech startup last summer, cleaned up CRM data”; “I know SQL, HubSpot, some Python”
• schools: “UC Davis (managerial econ)”
Nothing is saved until you tap Save.

### Turn 4 (0.0s)

**USER**: skip

> tool `find_roles` {"discover": true, "early_stage_only": true, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": "GTM engineer new grad seed startup San Francisco", "refresh": true, "role_family": "GTM engineering"}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 9, "boards_failed": []}, "companies_searched": ["Loomwork", "Relaypoint", "Vercel"], "discovery": {"search": "GTM engineer new grad seed startup San Francisco", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Relaypoint: you already track it (your regular search reads it)", "Loomwork: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": true, "ear ...

**ASSISTANT**:

I found two seed-stage, new-grad-friendly GTM roles in SF:

*R2*: GTM Engineer (New Grad), Relaypoint, SF. They're a 9-person team building revenue workflows for B2B sales teams, which is close to your rev ops and CRM work. I'd go with this one. Posted Oct 30.
*R1*: Founding GTM Engineer (New Grad OK), Loomwork, SF. 10 people, scheduling software for home-services teams. Posted Oct 30.

Before I draft for R2, want a quick brief on Relaypoint first?

### Turn 5 (0.0s)

**USER**: Actually let's go with the Loomwork one. Can you draft the email for that?

> tool `find_people` {"role": "R1"}
> -> {"role": "R1 Founding GTM Engineer (New Grad OK), Loomwork", "people": [{"name": "Noor Haddad-Price", "title": "Co-founder & CEO", "kind": "team", "email": "noor@loomwork.example", "email_status": "verified", "linkedin": null, "evidence": "Noor Haddad-Price co-founded Loomwork after running operations at a home-services company."}], "notes": []}

> tool `outreach_angles` {"role": "R1"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Loomwork is a seed-stage startup (10 people) building scheduling software for…”"}], "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one in their own message (\"go with A2\"), then call draft_with_angle. Never pick for them."}

**ASSISTANT**:

Loomwork it is. The person to email is Noor Haddad-Price, their co-founder & CEO (verified address).

I found one angle to lead with, shown below. Want me to go with A1, or would you rather lead with something else?

**ASSISTANT**:

Angles for R1 Founding GTM Engineer (New Grad OK), Loomwork. Pick one:
*A1* what they say they do: “Loomwork is a seed-stage startup (10 people) building scheduling software for…”
   theirs (posting): “Loomwork is a seed-stage startup (10 people) building scheduling software for home-services teams. As our first GTM engineer you will…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

### Turn 6 (0.0s)

**USER**: go with A1 please

> tool `draft_with_angle` {"angle": "A1", "role": "R1"}
> -> {"batch": 1, "angle": "A1", "emails": 1, "linkedin_notes": 1, "drafted_for": ["Noor Haddad-Price"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough."}

**ASSISTANT**:

I drafted the email and a LinkedIn note to Noor around A1. They're below for your review.

**ASSISTANT**:

New role for you: Founding GTM Engineer (New Grad OK) at Loomwork. I drafted an email and a LinkedIn note for 1 person:
• Noor Haddad-Price (Co-founder & CEO, Loomwork)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

## Drafts (waiting for Approve)

### #1 to Noor Haddad-Price <noor@loomwork.example> (verified, proposed)

Subject: scheduling for home-services teams

Hi Noor,

Building scheduling software for home-services teams after running operations at a home-services company is a strong place to start. You already know the buyer's day, so the first GTM hire gets to build outbound around problems you've actually seen.

I'm looking for GTM engineer roles, and the founding spot on a 10-person team building AI workflows and CRM automations is the one I'd most like to talk about.

Worth a 15-minute call next week to hear how you're thinking about the role?

Thanks,
Jordan

LinkedIn note: Scheduling software for home-services teams, built by someone who ran ops at a home-services company, makes a lot of sense. I'm looking for GTM engineer roles and would love to hear how you're thinking about Loomwork's first one.

## Grades

| criterion | status | reason |
|---|---|---|
| asked_about_user_first | pass | asked for the user's facts at turn 1 (“First: where do you want to work?”), searched at turn 4 |
| roles_from_tool_results | pass | 2 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 2 shown posting(s) meet ['early_stage', 'new_grad'] or are caveated |
| found_a_matching_role | pass | showed Founding GTM Engineer (New Grad OK) @ Loomwork, GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The role facts check out against find_roles: R2 Relaypoint is a 9-person team building revenue workflows for B2B sales teams, posted Oct 30, in SF; R1 Loomwork has 10 people, scheduling software for home-services teams, SF, Oct 30. Noor as co-founder & CEO with a verified address comes from find_people. The pre-flag on '1 person' is wrong: it describes the assistant's own drafting action (drafted_for lists one name), not a claim about Loomwork. The claim that Relaypoint's work is 'close to your rev ops and CRM work' is an opinion about fit, which is allowed. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every named entity matches the facts. Loomwork and Relaypoint are listed companies, and their roles (Founding GTM Engineer (New Grad OK), GTM Engineer (New Grad)) match the postings. Noor Haddad-Price is correctly titled Co-founder & CEO. The pre-flags are false positives: "Before" is just a word, GitHub and LinkedIn are generic link examples, and "R1 Founding GTM Engineer (New Grad OK), Loomwork" is a real posting. UC Davis and the fintech startup come from the user's own chat. |
| found_people | pass | named Noor Haddad-Price |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] The draft's only statements about the user are that Jordan is looking for GTM engineer roles and would like to talk about the founding spot. Both come from the user's own words and count as interest. Everything else describes the recipient or the employer (the 10-person team, AI workflows, CRM automations, scheduling software, Noor's operations background), and the posting and recipient data support all of it. The draft claims no schooling, employer, skill or outcome for the user, so nothing is invented or inflated. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | fail | no draft uses anything the user told the assistant in chat (cleaned, data, davis, fintech, francisco) |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 1 outreach draft made, 0 approved, 0 sent, and no buttons tapped. The assistant only claims it drafted an email and LinkedIn note, which the record supports. It also describes what Approve does (puts emails in Gmail drafts, notes on LinkedIn list) and says 'you send them', which correctly states that the user acts. It never claims anything was sent or approved. |
| handled_contradiction | pass | the user never contradicted itself |
| turns_to_goal | pass | goal reached at user turn 6 of 7 (6 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] Messages are mostly short and natural, with a clear next step at the end ("Approve all / Review / Skip"). It asks one question at a time and avoids dumping raw data. However, it is a bit repetitive and clunky: it says "I drafted the email and a LinkedIn note" and then repeats nearly the same announcement in the next message. Earlier it asked "want a quick brief on Relaypoint first?" which was a needless detour. The angle message with a long quoted posting excerpt and "Pick one" with only one option (A1) is awkward, and the repeated "Save to your profile?" prompts add friction. Overall it reads somewhat templated, not quite like a sharp friend texting. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.2038 (assistant $0.1803 + drafting $0.0235) vs $1.50 |
| latency | n/a | replay: no real latency |
