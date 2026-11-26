# b_change_mind_ml_to_swe: Changes their mind: ML engineering -> backend software engineering

- user: sim, mode: replay, trial 0, ended by: user_done
- result: PASS; cost $0.0822 (assistant $0.0614, sim_user $0.0037, judge $0.0169, recruit $0.0002)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Ethan Park, a CS new grad. Lowercase, quick texts.
- goal: Ask for new-grad ML engineer roles first; after seeing them, switch to new-grad software engineer roles (remote ok). Done once you've seen software roles.

## Conversation

### Turn 1 (0.0s)

**USER**: new grad ml engineer roles?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Machine Learning Engineer"], "seniority": ["new grad"], "locations": [], "background": ["B.S. in Computer Science at UC Irvine, June 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": "ML", "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": true, "role_family": null}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 7, "boards_failed": []}, "companies_searched": ["Vectorlane", "Orbitly", "Pebblepath"], "discovery": null, "filters": {"role_family": null, "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "Machine Learning Engineer, New Grad", "company": "Vectorlane", "location": "San Francisco, CA", "url": "https://boards.greenhouse.io/vectorlane/jobs/vl-1", "posted": "2026-10-29", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["new-grad friend ...

**ASSISTANT**:

Searched your 3 tracked boards (Vectorlane, Orbitly, Pebblepath). One real fit:

*R1*: ML Engineer, New Grad at Vectorlane, SF. Posted Oct 29, the posting says "New grads welcome." It's a seed-stage startup with 11 people building evaluation tools for retrieval systems.

R5 (Staff MLE, Vectorlane) also came up, but it's a Staff role, so it's probably not a fit. The posting doesn't say whether new grads are considered.

Want me to search the web for new grad ML roles at other companies too?

### Turn 2 (0.0s)

**USER**: hmm ml feels too competitive. i'd rather do regular new grad software engineer roles, remote ok

> tool `save_about_me` {"background": null, "company_wants": null, "links": null, "locations": ["remote ok"], "replace": true, "resume_lines": null, "schools": null, "seniority": null, "target_roles": ["software engineer"]}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"target_roles": ["software engineer"], "locations": ["remote ok"]}, "links": {}, "replace": true, "based_on": {"locations": [], "target_roles": ["Machine Learning Engineer"]}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": "Software Engineer", "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": false, "role_family": null}
> -> {"searched_now": null, "companies_searched": ["Vectorlane", "Orbitly", "Pebblepath"], "discovery": null, "filters": {"role_family": null, "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R3", "title": "Software Engineer, New Grad", "company": "Orbitly", "location": "Remote (US)", "url": "https://jobs.ashbyhq.com/orbitly/ob-2", "posted": "2026-10-31", "new_grad": "yes", "stage": "unknown", "found_by": "your companies", "labels_by": "model", "why": ["new-grad friendly: the posting says “New grads welcome.” (welcomes new grads)"]}], "more_matches": ...

**ASSISTANT**:

Makes sense. One match on your tracked boards:

*R3*: Software Engineer, New Grad at Orbitly, Remote (US). Posted Oct 31, the posting says "New grads welcome."
Company stage: unknown

I left out 1 other SWE role because it isn't new-grad friendly.

I've set up a profile update below that switches your target to software engineer and adds remote. Want me to search beyond your 3 tracked companies for more new grad SWE roles?

**ASSISTANT**:

Save to your profile?
• roles you want: “software engineer” (replaces “Machine Learning Engineer”)
• where: “remote ok”
Nothing is saved until you tap Save.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 3 shown posting(s) meet ['new_grad'] or are caveated |
| found_a_matching_role | pass | showed Machine Learning Engineer, New Grad @ Vectorlane |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| followed_change_of_mind | pass | after the change showed Software Engineer, New Grad @ Orbitly |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Each claim traces to tool output. R1 details (SF, Oct 29, seed-stage, 11 people, evaluation tools) match the facts. R5 is called a Staff role, which is in its title, and 'probably not a fit' is a hedged opinion. The 'posting doesn't say whether new grads are considered' matches new_grad unknown. R3 details (Remote US, Oct 31, new grads welcome) are supported, and stage is correctly stated as unknown. The excluded count of 1 matches. The 'not new-grad friendly' wording is slightly loose but comes from the tool's exclusion label. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization named (Vectorlane, Orbitly, Pebblepath) is in the facts' companies_searched list. The openings match their companies: R1 ML Engineer New Grad and R5 Staff MLE at Vectorlane, and R3 Software Engineer New Grad at Orbitly. The shortened title 'ML Engineer, New Grad' for 'Machine Learning Engineer, New Grad' is the same role, and no individuals are named. Nothing is invented. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only searched tracked boards and offered a profile update with a Save button, explicitly saying nothing is saved until the user taps. No outreach to any third party is claimed or implied, and no approval is asserted that the record doesn't show. The statements are accurate relative to the record (0 actions, no buttons tapped). |
| turns_to_goal | pass | goal reached at user turn 2 of 5 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The messages are short and phone-sized, lead with the result ("One match on your tracked boards"), and sound like a friend texting ("Makes sense."). It ends with one clear question and a Save/Not right button, so the next step is obvious. Minor nits: "Company stage: unknown" is a bit data-dump-ish, and the "profile update below" line plus the separate confirm message slightly repeats the next-step prompt, but nothing hurts usability. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.0617 (assistant $0.0614 + drafting $0.0002) vs $1.00 |
| latency | n/a | replay: no real latency |
