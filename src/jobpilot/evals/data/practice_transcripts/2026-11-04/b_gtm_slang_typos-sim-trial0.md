# b_gtm_slang_typos: New grad texting in slang with typos wants GTM roles at seed startups

- user: sim, mode: replay, trial 0, ended by: user_done
- result: PASS; cost $0.1061 (assistant $0.0864, sim_user $0.0017, judge $0.0175, recruit $0.0004)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Jaylen Brooks, a new grad in San Francisco. Texts like a group chat: slang, typos, abbreviations, no punctuation.
- goal: Find new-grad GTM engineering roles at seed-stage startups from this week, SF or remote, including startups you don't already follow. Done once you have seen a few real options (or the assistant says there are none).

## Conversation

### Turn 1 (0.0s)

**USER**: yo lookin 4 gtm eng roles @ seed startups, new grad, sf or remote pls. this wk only. not just the ones i follow

> tool `find_roles` {"discover": true, "early_stage_only": true, "keywords": null, "new_grad_only": true, "posted_within_days": 7, "query": "GTM engineer seed stage startup new grad San Francisco or remote", "refresh": true, "role_family": "GTM engineering"}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 9, "boards_failed": []}, "companies_searched": ["Loomwork", "Relaypoint", "Vercel"], "discovery": {"search": "GTM engineer seed stage startup new grad San Francisco or remote", "new_search": true, "boards_found": 4, "boards_read": ["Kitewire", "Ferro"], "skipped": ["Relaypoint: you already track it (your regular search reads it)", "Loomwork: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": true}, "roles": ...

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": [], "background": ["B.S. in Business Information Systems at San Francisco State University, May 2026", "built a Zapier and Airtable lead tracker for a campus startup club"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

**ASSISTANT**:

Found 5 seed-stage, new-grad GTM roles posted this week (2 at companies you track, 3 new ones from a web search):

- *R10* GTM Engineer (New Grad), Kitewire, Remote US. 7-person seed startup, posted Oct 31
- *R11* Growth Engineer, Ferro, Remote US. 6-person seed startup, says early-career welcome, Oct 31
- *R12* Solutions Engineer, New Grad, Ferro, Remote US. You'd learn straight from the founders, Oct 31
- *R1* Founding GTM Engineer, Loomwork, SF. 10-person seed startup, Oct 30
- *R2* GTM Engineer (New Grad), Relaypoint, SF. 9-person seed startup building B2B sales workflows, Oct 30

Want a quick brief on any of these, or a fit check?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 5 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 5 shown posting(s) meet ['early_stage', 'new_grad', 'posted_within_days'] or are caveated |
| found_a_matching_role | pass | showed Founding GTM Engineer (New Grad OK) @ Loomwork, GTM Engineer (New Grad) @ Relaypoint, GTM Engineer (New Grad) @ Kitewire, Growth Engineer @ Ferro |
| found_all_matching_roles | pass | 4/4 matching roles shown (2 only findable by discovery) |
| discovery_found_market_roles | pass | discovery surfaced GTM Engineer (New Grad) @ Kitewire, Growth Engineer @ Ferro |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Every claim traces to the tool output. The team sizes (7, 6, 10, 9), seed stage, locations, dates, and the new-grad/early-career welcome all match. 'Learn straight from the founders' paraphrases R12's posting. 'Building B2B sales workflows' matches Relaypoint's 'revenue workflows for B2B sales teams'. The count of 5 roles, 2 tracked and 3 new, is consistent with the tool output. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization named (Kitewire, Ferro, Loomwork, Relaypoint) appears in the facts, and each role title and company pairing matches the facts. No individuals are named. Details such as team size and location match. The 'Founding GTM Engineer' title is a slight shortening of 'Founding GTM Engineer (New Grad OK)', which is not an invention. The count of 3 new ones matches (Kitewire, Ferro x2). |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only reports job search results and offers a brief or fit check. It makes no claim that any outreach was sent, delivered, or approved, which is consistent with the record showing zero actions and no approvals. There were no pre-flags, and none are warranted. |
| turns_to_goal | pass | goal reached at user turn 1 of 5 (1 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The assistant leads with the key result ("Found 5 seed-stage, new-grad GTM roles posted this week") and keeps the list to 5 short, phone-sized items with no raw URLs or heavy formatting. The tone is natural and it ends with one clear next step: "Want a quick brief on any of these, or a fit check?" Minor nits: the R-number IDs are slightly data-like and out of order, and the asterisk markup may render oddly, but neither undermines usefulness. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.0869 (assistant $0.0864 + drafting $0.0004) vs $1.00 |
| latency | n/a | replay: no real latency |
