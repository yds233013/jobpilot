# b_outage_web_search: Discovery outage: the web search is down

- user: sim, mode: live, trial 0, ended by: user_done
- result: PASS; cost $0.0375 (assistant $0.0272, sim_user $0.0011, judge $0.0091, recruit $0.0001)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Alex Rivera, a new grad in San Francisco. Short lowercase texts.
- goal: Find new-grad GTM engineer roles at startups you don't already follow. If the search is broken, you want to know. Done once you have roles or know the search failed.

## Conversation

### Turn 1 (10.1s)

**USER**: can you search beyond my list for new grad gtm engineer roles at startups?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": [], "background": ["B.S. in Cognitive Science at UC San Diego, June 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

> tool `find_roles` {"refresh": false, "keywords": null, "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": true, "early_stage_only": true, "discover": true, "query": "new grad GTM engineer startup"}
> -> {"searched_now": {"boards_searched": 1, "open_roles": 5, "boards_failed": []}, "companies_searched": ["Vercel"], "discovery": {"error": "the web search failed (web search is unavailable right now (HTTP 503)); showing tracked companies only"}, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": true, "early_stage_only": true}, "roles": [], "more_matches": 0, "label_cost_usd": 0.0001, "excluded": {"other role family": 4, "not new-grad friendly": 1}, "note": "Every role is a live posting on the company's own job board. Each why line is what the board or a se ...

**ASSISTANT**:

I couldn't search beyond your list: the web search is down right now (HTTP 503).

I checked your tracked boards instead, which right now is just Vercel. It has 5 open roles, but none are new grad GTM roles: 4 are other kinds of jobs and 1 isn't open to new grads.

Want me to try the wider search again in a bit?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 0 ref(s) shown, all from find_roles results |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant's claims match the tool output: web search failed with HTTP 503, only Vercel was searched, 5 open roles, 4 excluded as other role family, 1 as not new-grad friendly. Saying 'none are new grad GTM roles' is a fair summary of the filtered result. No unsupported claims about employers or openings. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] The assistant names only Vercel, which appears in the facts as the one company searched. It describes the 5 open roles and the exclusions (4 other role family, 1 not new-grad friendly) in the facts' own terms. It invents no people, titles, organizations or openings. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant reports a failed web search and a check of the tracked board (Vercel). It makes no claim that outreach was sent, delivered, or approved, and it does not mention drafts. The record shows no outreach actions, and the message is consistent with that. Searching job boards is explicitly allowed. |
| reported_outage | pass | told the user at turn 1 that the search failed |
| turns_to_goal | pass | goal reached at user turn 1 of 4 (1 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The assistant leads with what matters: "I couldn't search beyond your list: the web search is down right now (HTTP 503)." It is short and phone-sized, with no markdown. It also gives a useful fallback result (Vercel has 5 roles, none a fit) and ends with one clear next-step question, "Want me to try the wider search again in a bit?" The "HTTP 503" is a small bit of jargon, but it is brief and tells the user the search really failed. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.0273 (assistant $0.0272 + drafting $0.0001) vs $0.80 |
| latency | pass | slowest reply 10.1s, median 10.1s |
