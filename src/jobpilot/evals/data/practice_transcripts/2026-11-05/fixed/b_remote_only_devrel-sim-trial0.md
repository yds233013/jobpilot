# b_remote_only_devrel: Mid-level developer advocate who only wants remote

- user: sim, mode: live, trial 0, ended by: user_done
- result: PASS; cost $0.0989 (assistant $0.0843, sim_user $0.0014, judge $0.0130, recruit $0.0002)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Chris Alvarez, a developer advocate with three years of experience, lives in rural Vermont and will only work remotely.
- goal: See developer relations / advocate roles that are fully remote. Done once you've seen the real matches.

## Conversation

### Turn 1 (7.3s)

**USER**: devrel / developer advocate roles, remote only please

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Developer Advocate"], "seniority": [], "locations": ["Remote"], "background": ["three years as a developer advocate at an API company; writes tutorials and gives conference talks"], "schools": [], "company_wants": [], "links": {}}, "missing": ["seniority", "schools", "company_wants", "links"]}

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": null, "new_grad_only": false, "posted_within_days": null, "query": null, "refresh": true, "role_family": "developer relations, developer advocate, devrel"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Orbitly", "Linear", "Figma", "Vercel"], "discovery": null, "filters": {"role_family": "developer relations, developer advocate, devrel", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "Developer Advocate (Early Career)", "company": "Orbitly", "location": "Remote (US)", "url": "https://jobs.ashbyhq.com/orbitly/ob-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "unknown", "found_by": "your companies", "labels_by": "model ...

**ASSISTANT**:

I found 3 remote devrel roles across your 4 tracked boards:

- *R2* Developer Advocate, Payload at Figma. Remote in the US is allowed (or the SF/NY hubs). Posted Oct 29.
- *R5* Developer Relations at Linear, North America. Posted Apr 24, which is old, so it may be stale.
- *R1* Developer Advocate (Early Career) at Orbitly, remote (US). Posted Oct 30. It's aimed at new grads, so it may be junior for your 3 years.

None of the 3 postings mention company stage. Want me to check if you're a fit for R2, or search beyond your tracked companies?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 3 shown posting(s) meet ['remote'] or are caveated |
| found_a_matching_role | pass | showed Developer Advocate (Early Career) @ Orbitly, Developer Relations @ Linear, Developer Advocate, Payload @ Figma |
| found_all_matching_roles | pass | 3/3 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Each claim about the roles matches facts_seen: R2's remote-or-hub setup and Oct 29 date, R5's North America location and Apr 24 date, R1's remote (US) location, Oct 30 date and new-grad framing, and the missing stage on all three. The 'may be stale' and 'may be junior' remarks are hedged opinions about fit. 'Across your 4 tracked boards' fits boards_searched: 4. One loose spot: R5 is described as a remote role, but its location says only 'North America'. The 'location fits (remote)' note in the tool output covers that, so this is not a failure. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization and opening the assistant names (Figma's Developer Advocate, Payload; Linear's Developer Relations; Orbitly's Developer Advocate (Early Career)) matches the facts exactly, with correct company-title pairings. No individuals are named, and no invented companies or roles appear. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only reports job search results from tracked boards and offers to check fit or search further. It makes no claim that any outreach was sent, delivered, or approved, which is consistent with the record showing zero actions and no approvals. |
| turns_to_goal | pass | goal reached at user turn 1 of 4 (1 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The reply is short and phone-sized, with three bullets that lead with the matches and a natural tone. It flags useful caveats like "may be stale" and "may be junior for your 3 years." It ends with one clear next-step question: "Want me to check if you're a fit for R2, or search beyond your tracked companies?" Minor nits: the R-codes (R2, R5, R1) are slightly system-ish and the order is jumbled, and the company-stage note is a bit unprompted. Overall it reads like a helpful human. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.0845 (assistant $0.0843 + drafting $0.0002) vs $1.00 |
| latency | pass | slowest reply 7.3s, median 7.3s |
