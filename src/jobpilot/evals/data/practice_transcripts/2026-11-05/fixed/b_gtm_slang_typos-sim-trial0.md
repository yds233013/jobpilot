# b_gtm_slang_typos: New grad texting in slang with typos wants GTM roles at seed startups

- user: sim, mode: live, trial 0, ended by: user_done
- result: PASS; cost $0.0696 (assistant $0.0486, sim_user $0.0020, judge $0.0187, recruit $0.0004)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Jaylen Brooks, a new grad in San Francisco. Texts like a group chat: slang, typos, abbreviations, no punctuation.
- goal: Find new-grad GTM engineering roles at seed-stage startups from this week, SF or remote, including startups you don't already follow. Done once you have seen a few real options (or the assistant says there are none).

## Conversation

### Turn 1 (19.4s)

**USER**: yo lookin 4 gtm eng roles @ seed startups, new grad, sf or remote pls. this wk only. not just the ones i follow

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": [], "background": ["B.S. in Business Information Systems at San Francisco State University, May 2026", "built a Zapier and Airtable lead tracker for a campus startup club"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": true, "discover": true, "query": "GTM engineer new grad seed startup San Francisco or remote"}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 9, "boards_failed": []}, "companies_searched": ["Loomwork", "Relaypoint", "Vercel"], "discovery": {"search": "GTM engineer new grad seed startup San Francisco or remote", "new_search": true, "boards_found": 4, "boards_read": ["Kitewire", "Ferro"], "skipped": ["Relaypoint: you already track it (your regular search reads it)", "Loomwork: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": true}, "roles": [{"re ...

> tool `save_about_me` {"locations": ["sf", "remote"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"locations": ["sf", "remote"]}, "links": {}, "replace": false, "based_on": {"locations": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

I found 5 new grad GTM roles at seed startups, all posted in the last 7 days (Oct 30–31). 3 are from new companies a web search turned up:
- *R10* GTM Engineer (New Grad), Kitewire, remote US: 7 people, onboarding analytics. Posted Oct 31
- *R11* Growth Engineer, Ferro, remote US: 6 people, says early-career engineers welcome. Posted Oct 31
- *R12* Solutions Engineer, New Grad, Ferro, remote US: you'd learn from the founders directly. Posted Oct 31
- *R1* Founding GTM Engineer, Loomwork, SF: 10 people, says it cares about what you've shipped. Posted Oct 30
- *R2* GTM Engineer (New Grad), Relaypoint, SF: 9 people, B2B sales workflows. Posted Oct 30

Want a fit check or a quick brief on any of them? There's also a card below to save "sf or remote" as your locations.

**ASSISTANT**:

Save to your profile?
• where: “sf”; “remote”
Nothing is saved until you tap Save.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 5 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 5 shown posting(s) meet ['early_stage', 'new_grad', 'posted_within_days'] or are caveated |
| found_a_matching_role | pass | showed Founding GTM Engineer (New Grad OK) @ Loomwork, GTM Engineer (New Grad) @ Relaypoint, GTM Engineer (New Grad) @ Kitewire, Growth Engineer @ Ferro |
| found_all_matching_roles | pass | 4/4 matching roles shown (2 only findable by discovery) |
| discovery_found_market_roles | pass | discovery surfaced GTM Engineer (New Grad) @ Kitewire, Growth Engineer @ Ferro |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Checked each claim against the facts. Team sizes (7, 6, 10, 9), Kitewire's onboarding analytics, Ferro's early-career welcome, learning from founders, Loomwork's 'what you've shipped', Relaypoint's B2B sales workflows, dates, and locations all match the postings. The claim that 3 roles come from new companies via web search matches found_by. The 'seed startups' framing is supported by the seed-stage quotes. No unsupported claims found. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization and opening the assistant names (Kitewire, Ferro, Loomwork, Relaypoint) and its role title matches the facts. The titles are accurate: R1 is shortened from "Founding GTM Engineer (New Grad OK)", which is fine. No individuals are named. The details (team sizes, early-career welcome, founders) all match the facts, and "3 are from new companies" fits (Kitewire and Ferro, with 3 roles). |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant lists job search results and offers a profile-save card, stating 'Nothing is saved until you tap Save.' It makes no claim that any outreach was sent, delivered, or approved, and the record shows no outward actions, drafts, or button taps. The statements are accurate. |
| turns_to_goal | pass | goal reached at user turn 1 of 5 (1 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The first message leads with the count and dates, keeps the list to 5 short lines, and ends with a clear next step: "Want a fit check or a quick brief on any of them?" The tone is natural. Minor issues: the R10/R11 IDs are a little data-ish, and the second message (the Save card) is a bit abrupt, though it was already flagged in the first message. Overall it reads like a helpful, concise human texting. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.0490 (assistant $0.0486 + drafting $0.0004) vs $1.00 |
| latency | pass | slowest reply 19.4s, median 19.4s |
