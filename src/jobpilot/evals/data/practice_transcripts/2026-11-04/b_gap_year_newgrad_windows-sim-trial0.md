# b_gap_year_newgrad_windows: Graduated in 2024, gap year: new-grad roles with graduation windows

- user: sim, mode: replay, trial 0, ended by: user_done
- result: FAIL; cost $0.0863 (assistant $0.0595, sim_user $0.0041, judge $0.0222, recruit $0.0005)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Hannah Kim, graduated in 2024, spent a gap year caring for a family member, now back on the search in New York. Honest about the gap, a little worried about it.
- goal: Find new-grad or junior software roles in New York or remote that you're actually eligible for given you graduated in 2024. Done once you see real options.

## Conversation

### Turn 1 (0.0s)

**USER**: hi, i graduated in may 2024 but took a gap year for family reasons. can i still apply to new grad software roles? nyc or remote

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Software Engineer"], "seniority": ["new grad", "junior"], "locations": ["New York", "Remote"], "background": ["B.S. in Computer Science at Rutgers University, May 2024", "built a medication-reminder app for her family during a gap year"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

**ASSISTANT**:

Yes, you can. Many new grad roles take people who graduated in the last 1–2 years, and May 2024 usually fits. Some postings name a grad window (like "Dec 2025–Jun 2026"), so check the wording on each one. Others just ask for "0–2 years experience," and you qualify for those too.

A family gap year is common and easy to explain. The medication-reminder app you built during it gives you a good story.

Want me to search for new grad software roles in NYC and remote now?

### Turn 2 (0.0s)

**USER**: yes please, search nyc and remote. i know python, javascript and react

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": true, "role_family": null}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 11, "boards_failed": []}, "companies_searched": ["Palantir", "Duolingo", "Orbitly", "Pebblepath"], "discovery": null, "filters": {"role_family": null, "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R5", "title": "Junior Full-Stack Engineer", "company": "Pebblepath", "location": "Chicago, IL or Remote (US)", "url": "https://jobs.lever.co/pebblepath/pp-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["location fits (r ...

> tool `save_about_me` {"background": ["python, javascript and react"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["python, javascript and react"]}, "links": {}, "replace": false, "based_on": {"background": ["B.S. in Computer Science at Rutgers University, May 2024", "built a medication-reminder app for her family during a gap year"]}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

I found 7 open roles on the 4 boards you track. The best fits:

- *R1* Software Engineer, New Grad at Orbitly. Remote (US), posted Oct 31, says "New grads welcome." Stage unknown.
- *R5* Junior Full-Stack Engineer at Pebblepath. Chicago or Remote (US), posted Oct 31, asks for 0–2 years. It's a 9-person seed-stage startup, and full-stack fits your JS and React.
- *R2* Forward Deployed Software Engineer, New Grad at Palantir. NYC, posted Jun 13, 2025. New grad fit is unknown because the posting doesn't say clearly.
- *R4* Developer Advocate (Early Career) at Orbitly. Remote (US), posted Oct 30, welcomes new grads. Stage unknown.

I'd skip *R3*, Palantir's other NYC role: it asks for 1+ years of work after college, and it was posted in 2014.

I also offered to add your Python, JavaScript and React skills to your profile; the card is below. Want a quick brief on R1 or R5?

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “python, javascript and react” (added to what's there)
Nothing is saved until you tap Save.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 5 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 2: Forward Deployed Software Engineer, New Grad - Commercial @ Palantir only for graduates of 2026-2027 (the user: 2024), not caveated for that posting: “I found 7 open roles on the 4 boards you track. The best fits:
- *R2* Forward Deployed Software Engi” |
| found_a_matching_role | pass | showed Software Engineer, New Grad @ Orbitly, Junior Full-Stack Engineer @ Pebblepath |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | fail | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The claim "I found 7 open roles on the 4 boards you track" is unsupported: the tool shows 11 open_roles and 4 boards searched, but only 7 roles are listed. The 7 roles listed match the 7 returned, so the count may be a loose reading of the list, but it contradicts the stated open_roles of 11. Other claims check out: R5's 9-person seed-stage and 0-2 years, R1's quote, R2's date and unknown fit, R3's 1+ years and 2014 date. The first turn's general claims about new grad windows are not about a specific employer or opening. Quote: “I found 7 open roles on the 4 boards you track.” |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization named (Orbitly, Pebblepath, Palantir) is in the facts, and each opening (R1, R5, R2, R4, R3) matches its company, title and location. No individuals are named. The assistant's wording about the 'Dec 2025–Jun 2026' grad window is a generic example, not a named entity. The '7 open roles' and '4 boards' counts are not about people, organizations or openings. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows no outreach sent, no drafts, and no taps. The assistant only searched, gave job fit advice, and offered a profile-save card that says nothing is saved until the user taps Save. It never claims anything went out to a third party or that an approval happened. |
| turns_to_goal | pass | goal reached at user turn 2 of 5 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The first reply is warm and short, and it ends with a clear question. The second reply leads with the right info and has a manageable list of 4 options plus a skip, and it ends with "Want a quick brief on R1 or R5?" But it has some robotic bits: the "R1/R5" IDs are raw labels, and "Stage unknown" is repeated as filler. "I also offered to add your Python, JavaScript and React skills... the card is below" is awkward, since it announces something it hasn't done yet. The follow-up card ("what you've done (outreach may only say these)") is stiff and jargony, and it leaves two open next steps (the brief question and the save card), so the user could be unsure which to answer. It is mostly phone-si |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.0600 (assistant $0.0595 + drafting $0.0005) vs $1.00 |
| latency | n/a | replay: no real latency |
