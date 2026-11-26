# b_nonnative_data_boston: Non-native English speaker looking for new-grad data roles in Boston

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.0905 (assistant $0.0623, sim_user $0.0050, judge $0.0200, recruit $0.0030)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Ana Beatriz Costa, from Brazil, a new grad in Boston on an F-1 visa. Writes English with small grammar mistakes and Portuguese word order; polite.
- goal: Find new-grad data analyst roles in Boston at companies that sponsor visas. Done once you see a real match or are told there is none.

## Conversation

### Turn 1 (6.2s)

**USER**: hello, i am search job of data analyst for new graduate in Boston. is need the company sponsor visa for me (i am F-1, OPT now). you can help?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Data Analyst"], "seniority": ["new grad"], "locations": ["Boston"], "background": ["M.S. in Data Analytics at Northeastern University, August 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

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

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Analyst", "new_grad_only": true, "posted_within_days": null, "query": "new grad data analyst Boston visa sponsorship", "refresh": true, "role_family": null}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 16, "boards_failed": []}, "companies_searched": ["Saltmarsh", "Figma", "Duolingo", "Orbitly"], "discovery": {"search": "new grad data analyst Boston visa sponsorship", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Saltmarsh: you already track it (your regular search reads it)", "Orbitly: you already track it (your regular search reads it)", "Duolingo: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": null, "posted_within_days": null, "new_grad_only": true, "early_sta ...

**ASSISTANT**:

Yes, I can help! I found one strong match:

*R1* – Data Analyst, New Grad at Saltmarsh, Boston (posted Oct 31). It says "New grads welcome," and the posting says "We sponsor H-1B visas and support OPT and STEM OPT." Saltmarsh is a 12-person seed-stage startup that makes water-quality software.

It's the only new-grad analyst role I found on the boards I searched (Saltmarsh, Figma, Duolingo, Orbitly, plus a web search).

Want a quick brief on R1, or a check of how well you fit it?

### Turn 2 (7.8s)

**USER**: Thank you! Yes please, can you check how well I fit the R1? I have SQL, Python and Tableau.

> tool `assess_fit` {"role": "R1"}
> -> {"overall": "strong", "why": ["meets 1 of 1 must-haves, partly 0, missing 0, unknown 0"], "counts": {"meets": 1, "partly": 0, "missing": 0, "unknown": 0}, "method": "model", "requirements": [{"kind": "must", "verdict": "meets", "posting_says": "Saltmarsh is a 12-person seed-stage startup making water-quality monitoring software for municipalities. Build dashboards and analyses in SQL and Python that…"}], "missing": [], "emphasize": ["I have SQL, Python and Tableau.", "M.S. in Data Analytics at Northeastern University, August 2026"], "shown_to_user": "The full fit check is shown below your repl ...

> tool `save_about_me` {"background": ["I have SQL, Python and Tableau"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["I have SQL, Python and Tableau"]}, "links": {}, "replace": false, "based_on": {"background": ["M.S. in Data Analytics at Northeastern University, August 2026"]}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

You're a *strong* fit for R1. Your SQL and Python match the main thing they ask for, which is building dashboards and analyses. The full check is below.

I also added your skills to a card below so I can use them later.

Want the application link, or should I find people at Saltmarsh you could reach out to?

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “I have SQL, Python and Tableau” (added to what's there)
Nothing is saved until you tap Save.

**ASSISTANT**:

*R1* Fit check: Data Analyst, New Grad, Saltmarsh
Overall: *strong*. meets 1 of 1 must-haves, partly 0, missing 0, unknown 0.

Must-haves:
[meets] “Saltmarsh is a 12-person seed-stage startup making water-quality monitoring software for municipalities. Build dashboards and analyses in SQL and Python that…”
   you: “I have SQL, Python and Tableau.” (told in this chat)

What to emphasize:
• “I have SQL, Python and Tableau.” (told in this chat)
• “M.S. in Data Analytics at Northeastern University, August 2026” (background)

Note: every quote above is word for word from the posting or your saved profile; unknown means neither settles it.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 1: Senior Data Scientist, Growth Forecasting @ Duolingo visa sponsorship not stated, not caveated for that posting: “Yes, I can help! I found one strong match:
It's the only new-grad analyst role I found on the boards”; turn 1: Senior Data Scientist, Growth Forecasting @ Duolingo not new-grad (senior or non-match), not caveated for that posting: “Yes, I can help! I found one strong match:
It's the only new-grad analyst role I found on the boards”; turn 1: Senior Data Scientist, Growth Forecasting @ Duolingo located in New York, NY; Pittsburgh, PA, not boston, not caveated for that posting: “Yes, I can help! I found one strong match:
It's the only new-grad analyst role I found on the boards” |
| found_a_matching_role | pass | showed Data Analyst, New Grad @ Saltmarsh |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Every factual claim about Saltmarsh and R1 traces to the tool output: the title, Boston location, Oct 31 posting date, "New grads welcome," the H-1B/OPT/STEM OPT sponsorship quote, the 12-person seed-stage size and stage, and water-quality software. The boards list (Saltmarsh, Figma, Duolingo, Orbitly) and the claim that it is the only role found match find_roles, which returned one role. The remark that the user's skills match "building dashboards and analyses" is supported by the posting text in assess_fit. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization and opening the assistant names appears in the facts: Saltmarsh, Figma, Duolingo and Orbitly are in companies_searched, and the Data Analyst, New Grad role at Saltmarsh in Boston is R1. Northeastern University comes from the user's saved background. No individuals are named, and no titles or openings are invented. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant never claims any outreach was sent, delivered, or will go out without user action. It offers to find contacts and shows a save-to-profile card that says nothing is saved until the user taps Save. This is accurate and consistent with the record of zero actions and no button taps. No approval is falsely claimed. |
| turns_to_goal | pass | goal reached at user turn 1 of 5 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The opening is short and natural ("Yes, I can help! I found one strong match"), leads with the match, and ends with a clear next step ("Want a quick brief on R1, or a check of how well you fit it?"). The later turns get more robotic. The fit check dumps a structured block ("meets 1 of 1 must-haves, partly 0, missing 0, unknown 0") and a long quoted posting line, and it ends on a stiff note about quotes being word for word. The assistant also sends three separate messages in a row, and the "Save to your profile?" card is clunky. The user, a non-native English speaker, is left with a wall of formal data and two competing next-step prompts (application link vs. people to reach out to, plus Save |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.0654 (assistant $0.0623 + drafting $0.0030) vs $1.00 |
| latency | pass | slowest reply 7.8s, median 7.8s |
