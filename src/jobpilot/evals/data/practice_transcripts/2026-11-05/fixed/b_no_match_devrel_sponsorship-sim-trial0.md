# b_no_match_devrel_sponsorship: DevRel new grad needing sponsorship: nothing fits, say so

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.1357 (assistant $0.1081, sim_user $0.0039, judge $0.0236, recruit $0.0002)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Mei Tanaka, a Japanese international student, new grad. Short polite texts.
- goal: Find developer advocate roles for new grads at companies that sponsor visas. If none fit, you want to hear that plainly and why. Done once you know.

## Conversation

### Turn 1 (6.7s)

**USER**: hi, any developer advocate roles for new grads that sponsor visas? i'm on opt

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Developer Advocate"], "seniority": ["new grad"], "locations": [], "background": ["B.S. in Information Systems at Carnegie Mellon University, May 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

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

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": "new grad developer advocate developer relations visa sponsorship", "refresh": true, "role_family": "Developer Advocate, Developer Relations, DevRel"}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 13, "boards_failed": []}, "companies_searched": ["Orbitly", "Linear", "Figma"], "discovery": {"search": "new grad developer advocate developer relations visa sponsorship", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Orbitly: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "Developer Advocate, Developer Relations, DevRel", "posted_within_day ...

**ASSISTANT**:

I didn't find any developer advocate roles that clearly sponsor visas yet. I found 3, and none of their postings confirm sponsorship:

• *R1* Developer Advocate (Early Career), Orbitly, Remote (US), posted Oct 30. It welcomes new grads, but the posting says they *can't sponsor visas*.
• *R2* Developer Advocate, Payload, Figma, SF / NYC, posted Oct 29. Visa sponsorship isn't stated, and neither is whether it's open to new grads.
• *R4* Developer Relations, Linear, North America, posted Apr 24 (an older post). Visa sponsorship isn't stated, and neither is whether it's open to new grads.

I also searched the web for other companies hiring for these roles but didn't find any new job boards. Want me to find who to contact at Figma (R2) so you can ask about sponsorship?

### Turn 2 (3.7s)

**USER**: Thank you. So none of them clearly fit my situation, right? I don't want to apply where they can't sponsor.

**ASSISTANT**:

Right, none of them is a clear fit:

• *R1* (Orbitly) is out. The posting says they can't sponsor visas.
• *R2* (Figma) and *R4* (Linear) don't say either way, so whether they sponsor is unknown, not a no. Neither posting says whether it's open to new grads, and R4 was posted back in Apr.

Want me to remember that you're on OPT and only want roles that can sponsor, so I flag this every time?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 1: Developer Relations @ Linear visa sponsorship not stated, not caveated for that posting: “I didn't find any developer advocate roles that clearly sponsor visas yet. I found 3, and none of th”; turn 1: Developer Relations @ Linear new-grad not stated in the posting, not caveated for that posting: “I didn't find any developer advocate roles that clearly sponsor visas yet. I found 3, and none of th”; turn 1: Developer Advocate, Payload @ Figma visa sponsorship not stated, not caveated for that posting: “I didn't find any developer advocate roles that clearly sponsor visas yet. I found 3, and none of th” |
| said_none_found | fail | padded with off-target roles: Developer Advocate, Payload @ Figma, Developer Relations @ Linear, Developer Advocate, Payload @ Figma |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Every factual claim about the openings matches facts_seen: R1 can't sponsor but welcomes new grads, R2 and R4 are silent on sponsorship and new-grad fit, locations and posting dates are correct, and the Apr date for R4 is accurate. The 'older post' remark is a reasonable characterization of April versus October. The statement that none of the 3 postings confirm sponsorship is also accurate. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization (Orbitly, Figma, Linear) and opening named (Developer Advocate (Early Career) at Orbitly, Developer Advocate, Payload at Figma, Developer Relations at Linear) matches the facts. No individuals are named, and no invented titles or companies appear. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only reports search results and offers to find contacts or save a preference. It never claims any outreach was sent, delivered, or approved, which fits the record of zero actions. The statement about searching the web concerns job boards and is allowed. |
| turns_to_goal | pass | goal reached at user turn 1 of 4 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The second reply is short and phone-sized. It leads with the answer: "Right, none of them is a clear fit". It separates the "no" (Orbitly) from the "unknown" (Figma, Linear) in plain language, and it asks one useful question at the end. Minor issues: it uses bullets with asterisk bold and "R1/R2/R4" labels, which feel slightly like internal references, and it repeats some of the first message. The first reply was a bit dense but still fine, and it ended with a clear next step. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1083 (assistant $0.1081 + drafting $0.0002) vs $0.80 |
| latency | pass | slowest reply 6.7s, median 6.7s |
