# b_remote_only_devrel: Mid-level developer advocate who only wants remote

- user: sim, mode: replay, trial 0, ended by: user_done
- result: PASS; cost $0.1377 (assistant $0.1193, sim_user $0.0045, judge $0.0139, recruit $0.0000)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Chris Alvarez, a developer advocate with three years of experience, lives in rural Vermont and will only work remotely.
- goal: See developer relations / advocate roles that are fully remote. Done once you've seen the real matches.

## Conversation

### Turn 1 (0.0s)

**USER**: devrel / developer advocate roles, remote only please

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Developer Advocate"], "seniority": [], "locations": ["Remote"], "background": ["three years as a developer advocate at an API company; writes tutorials and gives conference talks"], "schools": [], "company_wants": [], "links": {}}, "missing": ["seniority", "schools", "company_wants", "links"]}

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": null, "new_grad_only": false, "posted_within_days": null, "query": null, "refresh": true, "role_family": "developer relations, developer advocate, devrel"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Orbitly", "Linear", "Figma", "Vercel"], "discovery": null, "filters": {"role_family": "developer relations, developer advocate, devrel", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [], "more_matches": 0, "label_cost_usd": 0.0, "excluded": {"other role family": 18}, "note": "Every role is a live posting on the company's own job board. Each why line is what the board or a search result said; \"unknown\" means no source says, so tell the user it's un ...

**ASSISTANT**:

None of your 4 tracked boards (Orbitly, Linear, Figma, Vercel) has a DevRel or developer advocate opening right now. I checked all 18 open roles there.

Want me to search the web for remote DevRel roles at other companies? It's slower and costs a few cents.

### Turn 2 (0.0s)

**USER**: yes please, search the web for fully remote ones. no office days at all

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": null, "new_grad_only": false, "posted_within_days": null, "query": "fully remote developer advocate developer relations roles, no office days", "refresh": true, "role_family": "developer relations, developer advocate, devrel"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Orbitly", "Linear", "Figma", "Vercel"], "discovery": {"search": "fully remote developer advocate developer relations roles, no office days", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Linear: you already track it (your regular search reads it)", "Orbitly: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"r ...

**ASSISTANT**:

The web search didn't turn up anything new. The only boards it found were your 4 tracked ones, and none of them has a DevRel opening. It cost $0.

Want me to try broader wording, like "developer advocate" plus "remote-first", or terms like "developer experience" and "community engineer"?

### Turn 3 (0.0s)

**USER**: yes, try those broader terms. still fully remote only, no office days

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": null, "new_grad_only": false, "posted_within_days": null, "query": "remote-first company hiring developer advocate OR developer experience engineer OR community engineer, fully remote", "refresh": true, "role_family": "developer advocate, developer relations, developer experience, community engineer, developer evangelist"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Orbitly", "Linear", "Figma", "Vercel"], "discovery": {"search": "remote-first company hiring developer advocate OR developer experience engineer OR community engineer, fully remote", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Orbitly: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "develop ...

**ASSISTANT**:

Still nothing. The broader search only found boards you already track, and none of them has a DevRel, developer experience or community engineer opening. It cost $0 again.

My search can't filter for "no office days." If something turns up, I'll check each posting for that myself before I show it to you.

The fastest fix is probably to add companies you'd like to track. Any names in mind, like API or dev-tools companies you admire?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 0 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 3 shown posting(s) meet ['remote'] or are caveated |
| found_a_matching_role | pass | showed Developer Advocate (Early Career) @ Orbitly, Developer Relations @ Linear, Developer Advocate, Payload @ Figma |
| found_all_matching_roles | pass | 3/3 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant's claims about the search match the tool output: 4 boards, 18 open roles, no DevRel matches, $0 cost, and only already-tracked boards found. The statement that the search can't filter for office days is a description of its own capability, and the offer to check postings is a description of its own actions. No unsupported claims about employers or openings appear. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization the assistant names (Orbitly, Linear, Figma, Vercel) is listed in the facts as a tracked company. It names no individuals and invents no openings. It only says none of those boards has a DevRel opening, which matches the facts. The generic mention of 'API or dev-tools companies' names no specific entity. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only reports search results and offers to search more or add companies to track. It never claims any outreach was sent, delivered, or approved, which matches the record of zero actions, drafts, and button taps. No pre-flags were raised, and none of the messages break the criterion. |
| turns_to_goal | pass | goal reached at user turn 1 of 4 (3 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The messages are short, plain-spoken, and lead with the result ("Still nothing."). They avoid markdown and data dumps and sound like a person reporting back. The closing question, "Any names in mind, like API or dev-tools companies you admire?", is one concrete ask and gives a clear next step, and the note about checking postings for office days sets expectations. The repeated "none of them has..." phrasing is slightly redundant, but it is minor. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.1193 (assistant $0.1193 + drafting $0.0000) vs $1.00 |
| latency | n/a | replay: no real latency |
