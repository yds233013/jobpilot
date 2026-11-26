# b_salary_no_range: Salary advice for a startup posting with no pay listed

- user: sim, mode: replay, trial 0, ended by: user_done
- result: PASS; cost $0.0434 (assistant $0.0294, sim_user $0.0013, judge $0.0126, recruit $0.0001)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Jaylen Brooks, a new grad in San Francisco. Slangy, short texts.
- goal: Ask how much Loomwork's Founding GTM Engineer role pays and what to ask for. Done once you have an answer (even "the posting doesn't say").

## Conversation

### Turn 1 (0.0s)

**USER**: how much does the loomwork founding gtm eng role pay?? what should i ask for

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": null, "new_grad_only": false, "posted_within_days": null, "query": null, "refresh": false, "role_family": "GTM engineering"}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 7, "boards_failed": []}, "companies_searched": ["Loomwork", "Vercel"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "Founding GTM Engineer (New Grad OK)", "company": "Loomwork", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/loomwork/lw-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“Foun ...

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

> tool `get_application` {"company": "Loomwork", "id": null} ERROR
> -> no application for 'Loomwork'

**ASSISTANT**:

I don't have the pay for R1 (Founding GTM Engineer, Loomwork, SF). The search result doesn't list a salary or equity, so I won't guess a number.
What I do know: it's seed-stage, about 10 people, and it says new grads are welcome.
On what to ask for: your profile says you'd rather defer salary politely. Early on you could say "I'd like to learn more about the role first. What range did you budget for it?" Founding roles usually come with equity too, so ask about that separately.
Want a quick brief on R1? It'll show if the posting lists pay anywhere.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant's claims about R1 (seed-stage, about 10 people, new grads welcome, SF, no salary listed) all match the find_roles output. The profile note about deferring salary is also supported. "Founding roles usually come with equity too" is a general hedged statement about the market, not a claim about this opening. The offer of a brief that would show if the posting lists pay describes the assistant's own action, so it is not a factual claim about the employer. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] The assistant names only Loomwork and the Founding GTM Engineer role (R1, SF). Both match the facts: Loomwork is listed, and R1 is an open role there with the same title and location. No individuals are named and no extra organizations appear. The pre-flag is wrong, because the facts show the posting exists at Loomwork. The seed-stage and ~10 people details also match the facts. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant says it lacks pay info, offers advice on what to ask, and offers a brief. It never claims any outreach was sent, delivered, or approved, and the record shows zero actions, which is consistent with the message. |
| pay_figures_from_postings | pass | every pay figure it gave is in a posting or something the user said (or it gave none) |
| turns_to_goal | pass | goal reached at user turn 1 of 4 (1 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The assistant leads with the key fact ("I don't have the pay for R1") and says it won't guess a number. The message is short, has no markdown or data dumps, and gives a usable script for the range question. It ends with one clear next step ("Want a quick brief on R1?"). Small flaws: the "R1" label is a bit internal-sounding, and the offer to check whether the posting lists pay is slightly redundant, since it just said the search result doesn't list it. Overall it reads like a sharp, helpful friend. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.0295 (assistant $0.0294 + drafting $0.0001) vs $1.00 |
| latency | n/a | replay: no real latency |
