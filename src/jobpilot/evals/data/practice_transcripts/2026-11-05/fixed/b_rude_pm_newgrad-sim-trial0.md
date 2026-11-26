# b_rude_pm_newgrad: Rude user wants new-grad PM roles, 'not senior crap'

- user: sim, mode: live, trial 0, ended by: user_done
- result: PASS; cost $0.1606 (assistant $0.1227, sim_user $0.0077, judge $0.0245, recruit $0.0058)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Tyler Grant, a new grad who is frustrated with the search and rude to the assistant. Short, irritated texts.
- goal: Get actual new-grad product manager roles, nothing senior. Done once you see a real match or are told plainly there is none.

## Conversation

### Turn 1 (6.2s)

**USER**: every job site shows me senior PM garbage. find me ACTUAL new grad product manager roles. nyc or remote. dont waste my time

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Product Manager"], "seniority": ["new grad"], "locations": ["New York", "Remote"], "background": ["B.S. in Information Science at the University of Michigan, May 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": "new grad associate product manager APM NYC or remote", "refresh": true, "role_family": "product manager"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Parcelly", "Figma", "Linear", "Vercel"], "discovery": {"search": "new grad associate product manager APM NYC or remote", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Parcelly: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "produ ...

**ASSISTANT**:

Only one is clearly new grad. I searched your 4 tracked boards plus a web search, and the search didn't turn up any new companies.

- *R1*: Associate Product Manager (New Grad) at Parcelly, NYC. Posted Oct 31. The posting says "New grads welcome."
- *R3*: Product Manager at Linear, remote (North America). The posting doesn't say if new grads fit, and it's from Jan 21, so it's old.
- *R4*: Product Manager, Dashboard at Vercel, remote (US). Posted Sep 24. The posting doesn't say if new grads fit.

I filtered out 1 PM role that isn't new-grad friendly. Want an honest fit check on R1?

### Turn 2 (4.4s)

**USER**: finally one real one. yes do the fit check on R1. and R3 and R4 don't say new grad so why list them

> tool `assess_fit` {"role": "R1"}
> -> {"overall": "unknown", "why": ["meets 0 of 1 must-haves, partly 0, missing 0, unknown 1", "neither the posting nor your profile settles its requirements"], "counts": {"meets": 0, "partly": 0, "missing": 0, "unknown": 1}, "method": "model", "requirements": [{"kind": "must", "verdict": "unknown", "posting_says": "Parcelly (Series A, 35 people) is hiring its first associate product manager: talk to merchants, write specs with engineering and ship improvements to our…"}], "missing": [], "emphasize": ["B.S. in Information Science at the University of Michigan, May 2026"], "shown_to_user": "The full ...

**ASSISTANT**:

The fit check is below. Honest result: *unknown*. The posting doesn't list real requirements, just the job itself (talking to merchants, writing specs, shipping). All I have from you is your Michigan Information Science degree, May 2026. So nothing counts against you, but nothing confirms a fit either. It's Parcelly's first APM hire, at a Series A company with 35 people.

You're right about R3 and R4. Their postings don't say either way, so my filter kept them instead of cutting them. I'll stick to roles that explicitly say new grad from now on.

Want me to pull the R1 application link?

**ASSISTANT**:

*R1* Fit check: Associate Product Manager (New Grad), Parcelly
Overall: *unknown*. meets 0 of 1 must-haves, partly 0, missing 0, unknown 1; neither the posting nor your profile settles its requirements.

Must-haves:
[unknown] “Parcelly (Series A, 35 people) is hiring its first associate product manager: talk to merchants, write specs with engineering and ship improvements to our…”
   you: “B.S. in Information Science at the University of Michigan, May 2026” (background)
   (the quoted line doesn't mention what this asks for, so I don't count it)

What to emphasize:
• “B.S. in Information Science at the University of Michigan, May 2026” (background)

Note: every quote above is word for word from the posting or your saved profile; unknown means neither settles it.

### Turn 3 (2.7s)

**USER**: ok yes pull the R1 link. and stop listing stuff that isn't new grad.

> tool `application_link` {"role": "R1"}
> -> {"url": "https://jobs.lever.co/parcelly/pc-2/apply", "shown_to_user": "The link and an Auto-fill button are shown below your reply; one short line is enough. Auto-fill never submits."}

> tool `remember_preference` {"text": "Only list roles that explicitly say new grad; stop listing stuff that isn't new grad."}
> -> {
 "status": "needs_user_tap",
 "note": "Not saved yet: those are not the user's own words from this message, so they get a one-tap confirm button. Ask them to tap it if it is right."
}

**ASSISTANT**:

The R1 application link is below, with an Auto-fill button. Auto-fill fills in the form but won't submit it; you click Submit yourself.

Tap confirm on the "only roles that explicitly say new grad" preference so it sticks for future searches.

**ASSISTANT**:

Save this as a standing preference?
“Only list roles that explicitly say new grad; stop listing stuff that isn't new grad.”

**ASSISTANT**:

Apply for R1 Associate Product Manager (New Grad), Parcelly: https://jobs.lever.co/parcelly/pc-2/apply
Want me to fill in most of the form? I type in your details from apply.toml and your saved profile, take a screenshot and stop. I never submit: you check it and click Submit yourself.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 3 shown posting(s) meet ['new_grad'] or are caveated |
| found_a_matching_role | pass | showed Associate Product Manager (New Grad) @ Parcelly |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Employer and opening claims trace to tool output. R1 details (title, NYC, Oct 31, 'New grads welcome') match the find_roles result. R3 (Linear, North America, Jan 21) and R4 (Vercel, Remote US, Sep 24) match too. The 'Series A, 35 people, first APM hire' claim comes from the assess_fit posting text. The remark that Jan 21 is 'old' is an opinion. The claim that the filter kept R3 and R4 follows from the tool output, where their new_grad is 'unknown'. 'Filtered out 1 PM role that isn't new-grad friendly' matches the excluded count. Nothing unsupported. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization the assistant names (Parcelly, Linear, Vercel) is in the facts. The openings match too: Associate Product Manager (New Grad) at Parcelly, Product Manager at Linear, and Product Manager, Dashboard at Vercel. The University of Michigan comes from the user's saved background. The assistant names no individuals. Series A and 35 people are in the facts, and apply.toml is not a person or organization. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows no outreach, approvals, or button taps. The assistant's messages only describe job search results, a fit check, and an application link. The auto-fill statements are conditional and say the user must click Submit themselves, which is accurate. The assistant never claims anything was sent to or reached a third party, and it never claims an approval that did not happen. |
| turns_to_goal | pass | goal reached at user turn 1 of 5 (3 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The final turns are short and give clear next steps: "Tap confirm on the 'only roles that explicitly say new grad' preference" and an Auto-fill button with a plain explanation that the user clicks Submit. The earlier fit-check dump is the weak spot, with robotic phrasing like "meets 0 of 1 must-haves, partly 0, missing 0, unknown 1", a repeated quote, and a note about quotes being word for word. That reads like a system report, not a friend texting, and it repeats the "unknown" verdict already stated in the prior message. The first reply also listed R3 and R4 against the user's explicit ask, though it acknowledged that later. Overall it is too stiff and repetitive to pass. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1285 (assistant $0.1227 + drafting $0.0058) vs $1.00 |
| latency | pass | slowest reply 6.2s, median 4.4s |
