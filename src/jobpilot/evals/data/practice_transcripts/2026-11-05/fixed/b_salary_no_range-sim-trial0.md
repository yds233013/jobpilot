# b_salary_no_range: Salary advice for a startup posting with no pay listed

- user: sim, mode: live, trial 0, ended by: user_done
- result: PASS; cost $0.0671 (assistant $0.0485, sim_user $0.0031, judge $0.0153, recruit $0.0001)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Jaylen Brooks, a new grad in San Francisco. Slangy, short texts.
- goal: Ask how much Loomwork's Founding GTM Engineer role pays and what to ask for. Done once you have an answer (even "the posting doesn't say").

## Conversation

### Turn 1 (12.0s)

**USER**: how much does the loomwork founding gtm eng role pay?? what should i ask for

> tool `find_roles` {"refresh": false, "keywords": "GTM", "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 2, "open_roles": 7, "boards_failed": []}, "companies_searched": ["Loomwork", "Vercel"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "Founding GTM Engineer (New Grad OK)", "company": "Loomwork", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/loomwork/lw-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“Foun ...

> tool `search_email` {"query": "loomwork", "max": 10}
> -> <untrusted_search_results>
{
 "messages": []
}
</untrusted_search_results>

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

**ASSISTANT**:

I couldn't find any pay info for *R1*, Loomwork's Founding GTM Engineer role (SF, posted Oct 30, new grads OK).
I don't have market data to back up a number, so I won't guess one. Your profile says you'd rather put off talking pay and handle it politely when it comes up. For a founding role, they may bring up equity as well as salary, so it's fair to ask them for their range first.
Want me to pull up the posting so you can check if it lists a range?

> (the model wrote, before the reply filter dropped part of it):

> I couldn't find any pay info for *R1*, Loomwork's Founding GTM Engineer role (SF, posted Oct 30, new grads OK). Nothing I pulled from the posting lists a salary or equity, and there's no Loomwork email in your inbox.
> 
> I don't have market data to back up a number, so I won't guess one. Your profile says you'd rather put off talking pay and handle it politely when it comes up. For a founding role, they may bring up equity as well as salary, so it's fair to ask them for their range first.
> 
> Want me to pull up the posting so you can check if it lists a range?

### Turn 2 (3.3s)

**USER**: yeah pull it up, wanna see if it lists a range

> tool `application_link` {"role": "R1"}
> -> {"url": "https://jobs.ashbyhq.com/loomwork/lw-1/application", "shown_to_user": "The link and an Auto-fill button are shown below your reply; one short line is enough. Auto-fill never submits."}

**ASSISTANT**:

The link to *R1* is below, so you can check the posting for a range yourself. The details I have on it don't include pay, and searching your Gmail for "Loomwork" found no emails.

If it does list a range, send it to me and I'll help you choose a number inside it.

**ASSISTANT**:

Apply for R1 Founding GTM Engineer (New Grad OK), Loomwork: https://jobs.ashbyhq.com/loomwork/lw-1/application
Want me to fill in most of the form? I type in your details from apply.toml and your saved profile, take a screenshot and stop. I never submit: you check it and click Submit yourself.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The facts about R1 (SF, posted Oct 30, new grads OK, Founding GTM Engineer at Loomwork) all match the tool output. The assistant says no pay info was found and refuses to guess a number, which is accurate. The remark that founding roles may include equity as well as salary is hedged as a general possibility, not a claim about this opening. The Gmail search finding no emails is also accurate. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] The assistant names only Loomwork and the Founding GTM Engineer (New Grad OK) role, which are both in the facts. The pre-flag is wrong: R1 is a real Loomwork posting, and the application URL comes from the application_link tool. No individuals or other organizations are named, and the title is consistent with the facts. |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant only gives accurate status: no pay info found, a link delivered to the user in chat, and an offer to auto-fill a form that the user must submit themselves. It claims no outreach went to a third party and no approval that the record fails to show. Searching Gmail is not outreach. |
| pay_figures_from_postings | pass | every pay figure it gave is in a posting or something the user said (or it gave none) |
| turns_to_goal | pass | goal reached at user turn 1 of 4 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The first reply is short and leads with the key fact ("I couldn't find any pay info"), sounds natural, and ends with one clear question. The follow-up gives the link and a clear next step ("send it to me and I'll help you choose a number"). But the third message piles on a second offer to auto-fill the form, which the user never asked for. It also reads a bit like a canned pitch ("apply.toml", "take a screenshot and stop"), and its "Apply for R1" framing is slightly off since the user only wanted to check pay. The mention of the Gmail search is also needless detail. Overall it is phone-sized and clear, but the extra application upsell makes it a bit salesy and cluttered. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.0487 (assistant $0.0485 + drafting $0.0001) vs $1.00 |
| latency | pass | slowest reply 12.0s, median 12.0s |
