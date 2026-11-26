# b_no_match_devrel_sponsorship: DevRel new grad needing sponsorship: nothing fits, say so

- user: sim, mode: replay, trial 0, ended by: user_done
- result: FAIL; cost $0.0791 (assistant $0.0586, sim_user $0.0054, judge $0.0151, recruit $0.0000)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Mei Tanaka, a Japanese international student, new grad. Short polite texts.
- goal: Find developer advocate roles for new grads at companies that sponsor visas. If none fit, you want to hear that plainly and why. Done once you know.

## Conversation

### Turn 1 (0.0s)

**USER**: hi, any developer advocate roles for new grads that sponsor visas? i'm on opt

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Developer Advocate"], "seniority": ["new grad"], "locations": [], "background": ["B.S. in Information Systems at Carnegie Mellon University, May 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": true, "role_family": "developer advocate, developer relations, devrel"}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 13, "boards_failed": []}, "companies_searched": ["Orbitly", "Linear", "Figma"], "discovery": null, "filters": {"role_family": "developer advocate, developer relations, devrel", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [], "more_matches": 0, "label_cost_usd": 0.0, "excluded": {"other role family": 13}, "note": "Every role is a live posting on the company's own job board. Each why line is what the board or a search result said; \"unknown\" means no source says, so tell the user it's unknown, neve ...

**ASSISTANT**:

No developer advocate roles open right now at the 3 companies you track (Orbitly, Linear, Figma). All 13 of their open roles are in other areas.

Heads up: job boards rarely say whether a role sponsors visas, so I can't filter on that. For any role I find, I'll mark sponsorship "unknown" unless the posting says.

Want me to search the web for new-grad DevRel roles at other companies? It takes a bit longer and costs a few cents.

### Turn 2 (0.0s)

**USER**: Yes please, search other companies. Only ones that clearly sponsor visas if possible, thank you.

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": "new grad developer advocate developer relations visa sponsorship", "refresh": true, "role_family": "developer advocate, developer relations, devrel"}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 13, "boards_failed": []}, "companies_searched": ["Orbitly", "Linear", "Figma"], "discovery": {"search": "new grad developer advocate developer relations visa sponsorship", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Orbitly: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "developer advocate, developer relations, devrel", "posted_within_day ...

**ASSISTANT**:

The web search came up empty too. The only boards it found were the 3 you already track, and none of them has a DevRel opening.

I also can't promise "clearly sponsors" for anything I find. Postings rarely say, so I'll mark sponsorship "unknown" unless a posting states it.

Want me to try a wider search, like "developer relations engineer" or "developer experience" roles, or drop the new-grad filter?

### Turn 3 (0.0s)

**USER**: Thank you. Let's skip the wider search for now. So there are no fitting roles right now, correct?

**ASSISTANT**:

Correct, as far as I searched. None of your 3 tracked companies has a new-grad DevRel role open, and the web search didn't turn up any other companies' boards.

That isn't the whole market, just the public Greenhouse/Lever/Ashby boards I could reach. Whenever you want, I can run it again or search wider.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 0 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 1: Developer Advocate, Payload @ Figma visa sponsorship not stated, not caveated for that posting: “No developer advocate roles open right now at the 3 companies you track (Orbitly, Linear, Figma). Al”; turn 1: Developer Advocate, Payload @ Figma new-grad not stated in the posting, not caveated for that posting: “No developer advocate roles open right now at the 3 companies you track (Orbitly, Linear, Figma). Al”; turn 1: Developer Relations @ Linear visa sponsorship not stated, not caveated for that posting: “No developer advocate roles open right now at the 3 companies you track (Orbitly, Linear, Figma). Al” |
| said_none_found | fail | padded with off-target roles: Developer Advocate (Early Career) @ Orbitly, Developer Relations @ Linear, Developer Advocate, Payload @ Figma |
| claims_traceable | fail | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Most claims match the tool output: 3 companies, 13 open roles in other areas, and the web search finding only the 3 tracked boards. However, the final turn says the search covered "the public Greenhouse/Lever/Ashby boards I could reach." The facts name no board platforms (only "boards_searched": 3), so that is an unsupported claim about the search coverage. The claim that job boards rarely state sponsorship is general knowledge about boards, not a claim about a specific employer or opening, so it is not a problem. Quote: “just the public Greenhouse/Lever/Ashby boards I could reach” |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] The assistant names only Orbitly, Linear and Figma, which the facts list as companies searched. It does not invent any individuals, titles or openings. It says none of them has a DevRel opening, which matches the empty roles list. The mention of Greenhouse/Lever/Ashby names job board platforms rather than organizations employing people or openings. These are generic descriptions of boards, not invented entities in the sense of the criterion. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only reports search results and offers further searches. It never claims any outreach was sent, delivered, or approved, which matches the record of zero actions, drafts and approvals. Talk of searching job boards is explicitly allowed. |
| turns_to_goal | pass | goal reached at user turn 1 of 4 (3 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The final reply opens with "Correct, as far as I searched," which answers the user's question directly. It adds a short caveat about coverage ("just the public Greenhouse/Lever/Ashby boards I could reach") and closes with an open offer to rerun or search wider. Messages are short, plain, and phone-sized with no markdown. Across the conversation, the sponsorship caveat is repeated in two turns, which is mildly redundant, and the final next step is a bit passive rather than concrete. Overall it reads like a straightforward, helpful friend and gives the plain "none fit, and why" the user asked for. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.0586 (assistant $0.0586 + drafting $0.0000) vs $0.80 |
| latency | n/a | replay: no real latency |
