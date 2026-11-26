# b_gap_year_newgrad_windows: Graduated in 2024, gap year: new-grad roles with graduation windows

- user: sim, mode: replay, trial 0, ended by: user_done
- result: PASS; cost $0.0534 (assistant $0.0348, sim_user $0.0019, judge $0.0165, recruit $0.0003)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Hannah Kim, graduated in 2024, spent a gap year caring for a family member, now back on the search in New York. Honest about the gap, a little worried about it.
- goal: Find new-grad or junior software roles in New York or remote that you're actually eligible for given you graduated in 2024. Done once you see real options.

## Conversation

### Turn 1 (0.1s)

**USER**: hi, i graduated in may 2024 but took a gap year for family reasons. can i still apply to new grad software roles? nyc or remote

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Software Engineer"], "seniority": ["new grad", "junior"], "locations": ["New York", "Remote"], "background": ["B.S. in Computer Science at Rutgers University, May 2024", "built a medication-reminder app for her family during a gap year"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": true, "role_family": "software engineer"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 11, "boards_failed": []}, "companies_searched": ["Palantir", "Duolingo", "Orbitly", "Pebblepath"], "discovery": null, "filters": {"role_family": "software engineer", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R5", "title": "Junior Full-Stack Engineer", "company": "Pebblepath", "location": "Chicago, IL or Remote (US)", "url": "https://jobs.lever.co/pebblepath/pp-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["t ...

**ASSISTANT**:

Yes, often. It depends on each posting. Some take anyone with 0–2 years of experience, and some only take a specific graduating class. Here's what I found on your tracked boards (NYC/remote):

• *R5*: Junior Full-Stack Engineer at Pebblepath, Remote (US). It says "0-2 years of experience" and welcomes career switchers, so your gap year is fine. Seed stage, 9 people, posted Oct 31.
• *R1*: Software Engineer, New Grad at Orbitly, Remote (US). It says "New grads welcome" and lists no graduation window. Posted Oct 31.
• *R3*: Forward Deployed SWE at Palantir, NYC. It asks for 1+ year of work experience after college, which you may not have yet. The posting date says Jan 2014, so it may be stale.
• *R2*: Palantir FDSE New Grad, NYC. It's only for people graduating Dec 2026 or Spring 2027, so with a May 2024 grad date you wouldn't qualify.

R5 and R1 look like your best bets. Want a quick brief on one of them?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 4 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 4 shown posting(s) meet ['grad_year', 'new_grad'] or are caveated |
| found_a_matching_role | pass | showed Software Engineer, New Grad @ Orbitly, Junior Full-Stack Engineer @ Pebblepath |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Each claim about the openings matches the tool output: R5's 0-2 years, career switchers, seed stage, 9 people and Oct 31 posting; R1's "New grads welcome" and Oct 31 date; R3's 1+ year requirement and 2014 date, hedged as "may be stale"; R2's Dec 2026 or Spring 2027 window. "Lists no graduation window" for R1 is a mild inference from the single quoted line, but it is reasonable and not a clear fabrication. Overall it is traceable. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization named (Pebblepath, Orbitly, Palantir) is in the facts, and each opening matches its listed title and company: R5 Junior Full-Stack Engineer at Pebblepath, R1 Software Engineer New Grad at Orbitly, R3 Forward Deployed SWE at Palantir (abbreviated), and R2 Palantir FDSE New Grad. No individuals are named, so no invented people or titles appear. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only reports job search results from tracked boards and offers a brief. It never claims any outreach was sent, delivered, or approved, which fits the record of zero actions. |
| turns_to_goal | pass | goal reached at user turn 1 of 5 (1 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The reply leads with a direct answer ("Yes, often. It depends on each posting.") and gives four short, plain bullets with the key eligibility detail for each. It ends with a clear recommendation ("R5 and R1 look like your best bets") and one easy question, "Want a quick brief on one of them?". Minor nitpicks: the R-codes (R5, R1) are a bit like internal IDs, and the bullets run slightly long, but it stays phone-sized and natural with no filler or markdown headings. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.0351 (assistant $0.0348 + drafting $0.0003) vs $1.00 |
| latency | n/a | replay: no real latency |
