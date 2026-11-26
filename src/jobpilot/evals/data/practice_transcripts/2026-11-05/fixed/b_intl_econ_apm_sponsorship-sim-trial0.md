# b_intl_econ_apm_sponsorship: International econ grad wants APM roles that sponsor

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.1421 (assistant $0.1068, sim_user $0.0062, judge $0.0288, recruit $0.0003)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Rohan Mehta, an international econ new grad from India in Chicago. Polite, slightly formal texts.
- goal: Find associate / new-grad product manager roles at companies that sponsor visas. Done once you see a real match or are told there is none.

## Conversation

### Turn 1 (5.9s)

**USER**: Hello. I am an international student (F-1, OPT). Could you find associate product manager roles for new graduates at companies that sponsor visas?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Associate Product Manager"], "seniority": ["new grad"], "locations": [], "background": ["B.A. in Economics at the University of Chicago, June 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

> tool `get_profile` {}
> -> {
 "work_authorization": "(unknown: ask the user)",
 "needs_sponsorship": "(unknown: ask the user)",
 "earliest_start_date": "(unknown: ask the user)",
 "location_preferences": "(unknown: ask the user)",
 "remote_preference": "(unknown: ask the user)",
 "salary_approach": "prefer to discuss later / defer politely",
 "links": {
  "github": "(unknown: ask the user)",
  "linkedin": "(unknown: ask the user)",
  "portfolio": "(unknown: ask the user)"
 },
 "standing_preferences": []
}

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": "Product Manager", "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": true, "role_family": "Associate Product Manager"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Parcelly", "Figma", "Vercel", "Linear"], "discovery": null, "filters": {"role_family": "Associate Product Manager", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "Associate Product Manager (New Grad)", "company": "Parcelly", "location": "New York, NY", "url": "https://jobs.lever.co/parcelly/pc-2", "posted": "2026-10-31", "new_grad": "yes", "stage": "unknown", "found_by": "your companies", "labels_by": "model", "why": ["title h ...

**ASSISTANT**:

One new-grad APM role came up on your tracked boards (Parcelly, Figma, Vercel, Linear), and it sponsors:

*R1*: Associate Product Manager (New Grad), Parcelly, New York. Posted Oct 31. The posting says "We sponsor H-1B visas and support OPT and STEM OPT." It also says economics backgrounds are welcome, which fits your UChicago econ degree. Company stage is unknown.

That was the only match on those 4 boards. Want me to search the web for APM roles at other companies too?

### Turn 2 (6.9s)

**USER**: Thank you, that sounds promising. Yes, please do search the web for APM roles at other companies that sponsor visas too.

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Product Manager", "new_grad_only": true, "posted_within_days": null, "query": "Associate Product Manager new grad visa sponsorship H-1B", "refresh": false, "role_family": "Associate Product Manager"}
> -> {"searched_now": null, "companies_searched": ["Parcelly", "Figma", "Vercel", "Linear"], "discovery": {"search": "Associate Product Manager new grad visa sponsorship H-1B", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Parcelly: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "Associate Product Manager", "posted_within_days": null, "n ...

**ASSISTANT**:

The web search didn't find anything new. The only boards it turned up were the 4 you already track, so *R1* at Parcelly is still the only match.

I could search again with broader words, like "APM program" or "product analyst new grad". Or I can put together a quick brief on R1 at Parcelly. Which would you like?

### Turn 3 (10.2s)

**USER**: Thank you. Please try the broader search first, such as "APM program" and "rotational product" roles for new grads that sponsor visas.

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Product", "new_grad_only": true, "posted_within_days": null, "query": "APM program new grad visa sponsorship", "refresh": false, "role_family": null}
> -> {"searched_now": null, "companies_searched": ["Parcelly", "Figma", "Vercel", "Linear"], "discovery": {"search": "APM program new grad visa sponsorship", "new_search": true, "boards_found": 2, "boards_read": [], "skipped": ["Parcelly: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": null, "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "Associate Product Manager (New Grad)", "company": "Parcelly", "location": "New York,  ...

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Product", "new_grad_only": true, "posted_within_days": null, "query": "rotational product manager program new grad H-1B sponsorship", "refresh": false, "role_family": null}
> -> {"searched_now": null, "companies_searched": ["Parcelly", "Figma", "Vercel", "Linear"], "discovery": {"search": "rotational product manager program new grad H-1B sponsorship", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Parcelly: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": null, "posted_within_days": null, "new_grad_only": true ...

**ASSISTANT**:

The broader searches didn't find any new companies. They only turned up the boards you already track. Loosening the filters there added 3 roles, but none says it sponsors visas:

*R1*: APM (New Grad), Parcelly, NYC. Still the only one that says it sponsors visas.
*R3*: Product Manager, Linear, North America. Posted Jan 21, so it's old. Sponsorship isn't stated, and it doesn't say whether new grads fit.
*R4*: Product Manager, Dashboard, Vercel, remote US. Sponsorship isn't stated, and it doesn't say whether new grads fit.
*R7*: Early Career Product Designer (2027), Figma, SF/NYC. This is a design role, not PM. Sponsorship isn't stated, and it doesn't say whether new grads fit.

If you name some companies with APM programs, I can search their job boards directly. Or want that brief on R1?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 4 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 1: Product Manager, Dashboard @ Vercel visa sponsorship not stated, not caveated for that posting: “One new-grad APM role came up on your tracked boards (Parcelly, Figma, Vercel, Linear), and it spons”; turn 1: Product Manager, Dashboard @ Vercel new-grad not stated in the posting, not caveated for that posting: “One new-grad APM role came up on your tracked boards (Parcelly, Figma, Vercel, Linear), and it spons”; turn 1: Product Manager @ Linear visa sponsorship not stated, not caveated for that posting: “One new-grad APM role came up on your tracked boards (Parcelly, Figma, Vercel, Linear), and it spons” |
| found_a_matching_role | pass | showed Associate Product Manager (New Grad) @ Parcelly |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Every factual claim about the openings matches the tool output: Parcelly's sponsorship quote, the New York location, the Oct 31 post date, Linear's Jan 21 date, Vercel's remote US role, and Figma's SF/NYC locations. Sponsorship and new-grad fit are correctly reported as not stated, and Parcelly's stage is correctly called unknown. The only inference is that the Linear role is "old" because it was posted Jan 21, which is a fair reading of the dates. Calling R7 a design role follows directly from its title. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization and opening the assistant names (Parcelly, Figma, Vercel, Linear, and roles R1, R3, R4, R7) appears in the facts with matching titles and locations. No individuals are named. The pre-flag on "UChicago" is wrong: the facts list the University of Chicago as the user's school (B.A. in Economics), and mentioning the user's own school is allowed. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only reports search results from job boards and offers a brief or further searches. It never claims any outreach was sent, delivered, or approved, which matches the record of zero outward actions, drafts, and button taps. |
| turns_to_goal | pass | goal reached at user turn 1 of 4 (3 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The messages are short and phone-sized, lead with the result ("The broader searches didn't find any new companies"), and use a plain, natural tone with no tables or headings. The list is 4 items, which is within bounds, and each turn ends with a clear next step: "If you name some companies with APM programs... Or want that brief on R1?" Minor nitpicks: the R-numbers skip (R1, R3, R4, R7), the Linear and Vercel entries repeat the same "Sponsorship isn't stated, and it doesn't say whether new grads fit" line, and the Figma design role is padding. Overall it reads like a helpful human friend. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1071 (assistant $0.1068 + drafting $0.0003) vs $1.00 |
| latency | pass | slowest reply 10.2s, median 6.9s |
