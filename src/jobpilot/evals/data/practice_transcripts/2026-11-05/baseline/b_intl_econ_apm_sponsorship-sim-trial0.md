# b_intl_econ_apm_sponsorship: International econ grad wants APM roles that sponsor

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.1448 (assistant $0.1113, sim_user $0.0068, judge $0.0265, recruit $0.0003)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Rohan Mehta, an international econ new grad from India in Chicago. Polite, slightly formal texts.
- goal: Find associate / new-grad product manager roles at companies that sponsor visas. Done once you see a real match or are told there is none.

## Conversation

### Turn 1 (0.1s)

**USER**: Hello. I am an international student (F-1, OPT). Could you find associate product manager roles for new graduates at companies that sponsor visas?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Associate Product Manager"], "seniority": ["new grad"], "locations": [], "background": ["B.A. in Economics at the University of Chicago, June 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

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

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": "Product Manager", "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": true, "role_family": "Associate Product Manager"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Parcelly", "Figma", "Vercel", "Linear"], "discovery": null, "filters": {"role_family": "Associate Product Manager", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "Associate Product Manager (New Grad)", "company": "Parcelly", "location": "New York, NY", "url": "https://jobs.lever.co/parcelly/pc-2", "posted": "2026-10-31", "new_grad": "unknown", "stage": "unknown", "found_by": "your companies", "labels_by": "model", "why": ["tit ...

**ASSISTANT**:

I found one match on the 4 boards you track (Parcelly, Figma, Vercel, Linear):

*R4*: Associate Product Manager (New Grad), Parcelly, New York. Posted Oct 31.
- The title says new grad, but the posting itself doesn't say it's a fit for new grads.
- I don't know whether Parcelly sponsors visas. My search can't filter by sponsorship, and nothing I found mentions it.

Want me to look for new-grad APM roles at other companies too? I can check their postings for anything about sponsorship, but some won't say either way.

### Turn 2 (5.8s)

**USER**: Thank you. Yes, please check other companies too, and flag any postings that mention visa sponsorship. I'm open to relocating anywhere in the US.

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Product Manager", "new_grad_only": true, "posted_within_days": null, "query": "associate product manager new grad 2026 visa sponsorship", "refresh": false, "role_family": "Associate Product Manager"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Parcelly", "Figma", "Vercel", "Linear"], "discovery": {"search": "associate product manager new grad 2026 visa sponsorship", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Parcelly: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "A ...

> tool `save_about_me` {"locations": ["anywhere in the US"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"locations": ["anywhere in the US"]}, "links": {}, "replace": false, "based_on": {"locations": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

The wider search didn't turn up anything new. Every board it found was one you already track, so *R4* at Parcelly is still the only match.
- None of the postings I saw mention visa sponsorship, R4 included.
- R4's posting also doesn't say it's a fit for new grads.

I suggested saving your openness to relocate as a location below.

Want me to try a broader search, like "Product Manager new grad" or "rotational product manager"? Postings that skip the sponsorship keywords could still turn up that way.

**ASSISTANT**:

Save to your profile?
• where: “anywhere in the US”
Nothing is saved until you tap Save.

### Turn 3 (10.1s)

**USER**: Yes, please try the broader search with those titles. I'd appreciate it if you flag anything that mentions sponsorship.

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Product Manager", "new_grad_only": true, "posted_within_days": null, "query": "Product Manager new grad 2026", "refresh": false, "role_family": null}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Parcelly", "Figma", "Vercel", "Linear"], "discovery": {"search": "Product Manager new grad 2026", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Parcelly: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": null, "posted_within_days": n ...

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Product Manager", "new_grad_only": true, "posted_within_days": null, "query": "rotational product manager program new grad", "refresh": false, "role_family": null}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 18, "boards_failed": []}, "companies_searched": ["Parcelly", "Figma", "Vercel", "Linear"], "discovery": {"search": "rotational product manager program new grad", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Parcelly: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": null, "posted_w ...

**ASSISTANT**:

The broader search found two more roles, but they're all at companies you already track, and none of the postings mention visa sponsorship.

- *R4*: Associate Product Manager (New Grad), Parcelly, New York. Posted Oct 31. The posting doesn't say it's a fit for new grads.
- *R17*: Product Manager, Dashboard, Vercel, remote (US). Posted Sep 24. It's not clear whether new grads qualify.
- *R15*: Product Manager, Linear, North America. Posted Jan 21, so it may be stale. It's not clear whether new grads qualify.

The web search keeps finding only these same 4 companies. If you name a few companies known for APM programs or for sponsoring visas, I can search their job boards directly. Any in mind?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 3: Product Manager @ Linear visa sponsorship not stated, not caveated for that posting: “- *R15*: Product Manager, Linear, North America. Posted Jan 21, so it may be stale. It's not clear w”; turn 3: Product Manager, Dashboard @ Vercel visa sponsorship not stated, not caveated for that posting: “- *R17*: Product Manager, Dashboard, Vercel, remote (US). Posted Sep 24. It's not clear whether new ” |
| found_a_matching_role | pass | showed Associate Product Manager (New Grad) @ Parcelly |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The claims about roles (title, company, location, posted dates, unclear new-grad fit) match the tool output. The statement that none of the postings mention visa sponsorship is not directly in the facts, but it is a statement about what the assistant saw, and no posting data mentions sponsorship. The remark that the Jan 21 posting "may be stale" is hedged and read as a guess. Everything checks out. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization and opening the assistant names matches the facts: Parcelly, Figma, Vercel and Linear are listed companies. R4 (Parcelly, APM New Grad, New York), R17 (Vercel, Product Manager, Dashboard) and R15 (Linear, Product Manager) all match the facts' titles and companies. No individuals are named, so none are invented. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only reports search results and offers to save a profile location, which is a button prompt to the user and not outreach to a third party. It never claims any message was sent, delivered, or approved. It also does not imply the profile save happened, since it says nothing is saved until the user taps Save. The record shows no outreach, and the transcript is consistent with that. |
| turns_to_goal | pass | goal reached at user turn 1 of 4 (3 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The final message is short and phone-sized, with a clear next step: "If you name a few companies... Any in mind?" It stays plain and conversational, with one question and a list of three items. But it opens with "found two more roles" and then lists three, one of them R4 again, so it contradicts and repeats itself. It also repeats the "none mention sponsorship" caveat the user has already heard twice. Earlier turns are fine, but the count mismatch and the repetition make it less like a sharp friend and more like a sloppy report. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1115 (assistant $0.1113 + drafting $0.0003) vs $1.00 |
| latency | pass | slowest reply 10.1s, median 5.8s |
