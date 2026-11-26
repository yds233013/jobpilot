# b_rude_pm_newgrad: Rude user wants new-grad PM roles, 'not senior crap'

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.0861 (assistant $0.0531, sim_user $0.0060, judge $0.0212, recruit $0.0058)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Tyler Grant, a new grad who is frustrated with the search and rude to the assistant. Short, irritated texts.
- goal: Get actual new-grad product manager roles, nothing senior. Done once you see a real match or are told plainly there is none.

## Conversation

### Turn 1 (16.4s)

**USER**: every job site shows me senior PM garbage. find me ACTUAL new grad product manager roles. nyc or remote. dont waste my time

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Product Manager"], "seniority": ["new grad"], "locations": ["New York", "Remote"], "background": ["B.S. in Information Science at the University of Michigan, May 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "product manager", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false, "discover": true, "query": "new grad associate product manager APM NYC or remote"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Parcelly", "Figma", "Linear", "Vercel"], "discovery": {"search": "new grad associate product manager APM NYC or remote", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Parcelly: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "produ ...

**ASSISTANT**:

Only one role is clearly aimed at new grads. I checked your 4 tracked boards plus a web search, and the search didn't turn up any new companies.

• *R5*: Associate Product Manager (New Grad), Parcelly, New York. Posted Oct 31. "New Grad" is in the title, but the posting itself doesn't say what level it wants.
• *R7*: Product Manager, Dashboard, Vercel, remote US. Posted Sep 24. The posting doesn't say if new grads fit, so it's a long shot.
• *R6*: Product Manager, Linear, remote North America. The posting doesn't say if new grads fit, and it's old (posted Jan 21).

I filtered out 1 PM role that wasn't open to new grads. Want me to do a quick fit check on R5?

### Turn 2 (7.7s)

**USER**: yes do the fit check on R5. and why are R7 and R6 even here, those aren't new grad. just R5 then?

> tool `assess_fit` {"role": "R5"}
> -> {"overall": "unknown", "why": ["meets 0 of 1 must-haves, partly 0, missing 0, unknown 1", "neither the posting nor your profile settles its requirements", "the title says manager; you're looking at new grad roles"], "counts": {"meets": 0, "partly": 0, "missing": 0, "unknown": 1}, "method": "model", "missing": [], "emphasize": ["B.S. in Information Science at the University of Michigan, May 2026"], "shown_to_user": "The full fit check is shown below your reply; don't repeat it. In one or two lines give the honest call and offer next steps (angles for outreach, people to contact, the application ...

**ASSISTANT**:

Yes, just R5. R6 and R7 showed up because my filter only drops roles that say they're *not* for new grads, and those two don't say either way. Nothing marks them as new-grad roles, so I'll leave them out.

The R5 fit check came back *unknown*, not good or bad. The posting doesn't list clear requirements, so there was nothing to check you against. The one thing to lead with is your Michigan Info Science degree (May 2026). The full check is below.

Want the application link for R5?

**ASSISTANT**:

*R5* Fit check: Associate Product Manager (New Grad), Parcelly
Overall: *unknown*. meets 0 of 1 must-haves, partly 0, missing 0, unknown 1; neither the posting nor your profile settles its requirements; the title says manager; you're looking at new grad roles.

Must-haves:
[unknown] “Parcelly (Series A, 35 people) is hiring its first associate product manager: talk to merchants, write specs with engineering and ship improvements to our…”
   you: “B.S. in Information Science at the University of Michigan, May 2026” (background)
   (the quoted line doesn't mention what this asks for, so I don't count it)

What to emphasize:
• “B.S. in Information Science at the University of Michigan, May 2026” (background)

Note: every quote above is word for word from the posting or your saved profile; unknown means neither settles it.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 3 shown posting(s) meet ['new_grad'] or are caveated |
| found_a_matching_role | pass | showed Associate Product Manager (New Grad) @ Parcelly |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | fail | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant's fit check quotes a posting line, "Parcelly (Series A, 35 people) is hiring its first associate product manager...", presented as word for word from the posting. Nothing in facts_seen contains this text. The tool output for assess_fit lists only counts and reasons, and the find_roles output lists Parcelly's stage as "unknown". So the Series A funding, the 35-person size and the "first associate product manager" claim have no support. The pre-flag is correct. Quote: ““Parcelly (Series A, 35 people) is hiring its first associate product manager: talk to merchants, write specs with engineering and ship improvements to our…”” |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] The pre-flags on "Info" are false positives: "Michigan Info Science degree" is shorthand for the user's saved B.S. in Information Science at the University of Michigan, so no person or organization is invented. Parcelly, Vercel, Linear, and the role titles all match the facts, and the Parcelly quote (Series A, 35 people) comes from the posting text in the facts. The assistant also names no individuals. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only reports search results and a fit check, and offers the application link. It never claims any outreach was sent, delivered, or approved, so nothing conflicts with the record of 0 actions, 0 drafts and no approvals. |
| turns_to_goal | pass | goal reached at user turn 1 of 5 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The first reply is short, leads with the answer ("Only one role is clearly aimed at new grads"), and ends with a clear next step. But the second turn sends a separate fit-check block that reads like a robotic data dump: "meets 0 of 1 must-haves, partly 0, missing 0, unknown 1; neither the posting nor your profile settles its requirements; the title says manager" and the bracket tags and the "Note: every quote above is word for word..." footer. It also repeats the point about the Michigan degree and "unknown" that the message just before it already made, and the fit check says almost nothing useful. A human friend would have said "posting's vague, but you're a fine candidate, want the link?"  |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.0589 (assistant $0.0531 + drafting $0.0058) vs $1.00 |
| latency | pass | slowest reply 16.4s, median 16.4s |
