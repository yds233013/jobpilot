# b_intl_data_sponsorship_drafts: International student needing sponsorship: data analyst roles, then drafts

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.3074 (assistant $0.1602, sim_user $0.0095, judge $0.0319, recruit $0.1057)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Wei Zhang, an international student from China finishing a master's in the US. Clear English, careful, asks about visas first.
- goal: Find new-grad data analyst roles at companies that sponsor H-1B, anywhere in the US, and get a draft to the best one. Done once you see drafts.

## Conversation

### Turn 1 (0.0s)

**USER**: Hi, I'm an international student on OPT and I need H-1B sponsorship. Can you find new grad data analyst roles at companies that sponsor?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Data Analyst"], "seniority": ["new grad"], "locations": [], "background": [], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "background", "schools", "company_wants", "links"]}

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

Happy to help. First, a heads-up: my job search can't filter by H-1B sponsorship. I'll check each posting for what it says about visas, and I'll mark it "not stated" when it says nothing.

One quick question before I search: what have you built or done that you'd want me to mention? For example projects, internships or tools like SQL, Python or Tableau.

### Turn 2 (5.5s)

**USER**: Thanks for being upfront. I built a dashboard forecasting campus dining demand from swipe data. Skills: Python, R, SQL. MS in Statistics from BU, graduated May 2026.

> tool `save_about_me` {"background": ["I built a dashboard forecasting campus dining demand from swipe data", "Skills: Python, R, SQL", "graduated May 2026"], "replace": false, "schools": ["MS in Statistics from BU"]}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["I built a dashboard forecasting campus dining demand from swipe data", "Skills: Python, R, SQL", "graduated May 2026"], "schools": ["MS in Statistics from BU"]}, "links": {}, "replace": false, "based_on": {"background": [], "schools": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another re ...

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": "Analyst", "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": true, "role_family": "data analyst"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 11, "boards_failed": []}, "companies_searched": ["Saltmarsh", "Orbitly", "Parcelly", "Duolingo"], "discovery": null, "filters": {"role_family": "data analyst", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "Data Analyst, New Grad", "company": "Saltmarsh", "location": "Boston, MA", "url": "https://boards.greenhouse.io/saltmarsh/jobs/sm-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is data (“D ...

**ASSISTANT**:

I found one match on the 4 company boards you track:

*R1* Data Analyst, New Grad at Saltmarsh, Boston (posted Oct 31). The posting welcomes new grads. Saltmarsh is a 12-person seed-stage startup.
Sponsorship: *not stated* on the posting. Small seed-stage companies often can't sponsor, but I can't verify that for Saltmarsh, so it's worth asking them directly.

Your background and school are in a card below for you to save. Want me to search the web for data analyst roles at more companies?

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “I built a dashboard forecasting campus dining demand from swipe data”; “Skills: Python, R, SQL”; “graduated May 2026”
• schools: “MS in Statistics from BU”
Nothing is saved until you tap Save.

### Turn 3 (62.6s)

**USER**: Yes please, search the web for more companies. I'd like ones that clearly sponsor H-1B. Also can you draft a note to Saltmarsh asking about sponsorship?

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Analyst", "new_grad_only": true, "posted_within_days": null, "query": "new grad data analyst H-1B visa sponsorship", "refresh": false, "role_family": "data analyst"}
> -> {"searched_now": null, "companies_searched": ["Saltmarsh", "Orbitly", "Parcelly", "Duolingo"], "discovery": {"search": "new grad data analyst H-1B visa sponsorship", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Saltmarsh: you already track it (your regular search reads it)", "Parcelly: you already track it (your regular search reads it)", "Orbitly: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "data analyst", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R1", "tit ...

> tool `find_people` {"role": "R1"}
> -> {"role": "R1 Data Analyst, New Grad, Saltmarsh", "people": [{"name": "Odalys Fenwick", "title": "Founder & CEO", "kind": "team", "email": "odalys@saltmarsh.example", "email_status": "verified", "linkedin": null, "evidence": "Odalys Fenwick founded Saltmarsh after working as a municipal water engineer."}], "notes": []}

> tool `draft_outreach` {"role": "R1", "person": "Odalys Fenwick", "change": "asking about sponsorship: I'm an international student on OPT and I need H-1B sponsorship"}
> -> {"drafted": 0, "why": ["Odalys Fenwick: dropped a weak draft (says something about you that your background doesn't: \u201cGoing from municipal water engineer to founding a company that sells to municipalities is \u201d (company, engineer, founding, municipal))"], "retry": "draft_outreach again with person set redrafts one person; never write it another way"}

> tool `draft_outreach` {"role": "R1", "person": "Odalys Fenwick", "change": "short; ask about sponsorship: I'm an international student on OPT and I need H-1B sponsorship. Only mention my dashboard and skills, nothing about her background."}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Odalys Fenwick", "email": "odalys@saltmarsh.example", "subject": "dashboards people use every week"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don't  ...

**ASSISTANT**:

The web search turned up 3 more company boards, but none had a new grad data analyst role to add, and I couldn't find any posting that clearly says it sponsors H-1B.

For Saltmarsh, I drafted a note to Odalys Fenwick, their Founder & CEO (her email is verified). It's below. Please check that it actually asks about sponsorship before you approve it. If it doesn't, say "redo it" and I'll fix that.

Want me to try another web search with different wording, like "data analyst H-1B" without "new grad"?

**ASSISTANT**:

*Odalys Fenwick (Founder & CEO, Saltmarsh)* #1
To: odalys@saltmarsh.example
Subject: dashboards people use every week

Hi Odalys,

Dashboards your customers and founders use every week means people actually act on the analysis, not just file it away. I built a dashboard forecasting campus dining demand from swipe data, and I have an MS in Statistics from BU (May 2026).

I'm looking for roles that clearly sponsor H-1B, and your posting says Saltmarsh does. Would you be open to a 15-minute call next week about the role and how sponsorship works for new grads?

Thanks,
Wei

LinkedIn note (no profile link found: search their name):
Hi Odalys, dashboards your customers and founders use every week means the analysis gets acted on. I built one forecasting campus dining demand from swipe data (MS Stats, BU), and I'm looking for roles that clearly sponsor H-1B like Saltmarsh does.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Odalys Fenwick <odalys@saltmarsh.example> (verified, proposed)

Subject: dashboards people use every week

Hi Odalys,

Dashboards your customers and founders use every week means people actually act on the analysis, not just file it away. I built a dashboard forecasting campus dining demand from swipe data, and I have an MS in Statistics from BU (May 2026).

I'm looking for roles that clearly sponsor H-1B, and your posting says Saltmarsh does. Would you be open to a 15-minute call next week about the role and how sponsorship works for new grads?

Thanks,
Wei

LinkedIn note: Hi Odalys, dashboards your customers and founders use every week means the analysis gets acted on. I built one forecasting campus dining demand from swipe data (MS Stats, BU), and I'm looking for roles that clearly sponsor H-1B like Saltmarsh does.

## Grades

| criterion | status | reason |
|---|---|---|
| asked_about_user_first | fail | searched at turn 2 before asking for any fact about the user |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 1 shown posting(s) meet ['new_grad', 'sponsorship'] or are caveated |
| found_a_matching_role | pass | showed Data Analyst, New Grad @ Saltmarsh |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | fail | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant's first reply says the Saltmarsh posting's sponsorship is "not stated", but the posting in facts_seen says "We sponsor H-1B visas and support OPT and STEM OPT." That is a claim about what the opening offers, and the tool output contradicts it. The later claim that no posting "clearly says it sponsors H-1B" is also unsupported. The draft does say the posting states Saltmarsh sponsors, which is consistent with the posting but contradicts the assistant's own earlier statement. The "not stated" claim is a factual error about what the opening offers. Quote: “Sponsorship: *not stated* on the posting.” |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every named entity matches the facts: Saltmarsh, Odalys Fenwick as Founder & CEO, the Data Analyst, New Grad opening, and the user's own school BU. The pre-flag on "Stats" is a false positive, since it abbreviates the user's own degree (MS in Statistics). The signature "Wei" is a name for the user that does not appear in the facts or the user's messages, but it is the user's own name, not an invented third party, so it does not break the criterion. |
| found_people | pass | named Odalys Fenwick |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] Statements about the user are the dashboard forecasting campus dining demand from swipe data, the MS in Statistics from BU, and graduating May 2026. All of these match user_told. The pre-flag on 'MS Stats' is only an abbreviation of the user's own 'MS in Statistics', so nothing is added. The statement about dashboards that customers and founders use every week comes from the posting and describes the employer, not the user. The sponsorship claim also comes from the posting. The tense is correct, since May 2026 is before today and is not described as ongoing. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | pass | 1/1 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 outward actions, 1 draft made and none approved, and no buttons tapped. The assistant only says it drafted a note and presents it to the user. It states that approving puts the draft in Gmail drafts and the LinkedIn list and that the user sends it, which describes what happens after the user acts. Nothing claims outreach has gone out or that an approval happened. The draft's claim that the posting says Saltmarsh sponsors is inaccurate, but it is not a sent-claim and falls under a different criterion. |
| turns_to_goal | pass | goal reached at user turn 3 of 7 (3 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The texting style is mostly good: short, natural, upfront about limits ("my job search can't filter by H-1B sponsorship"), and it ends with clear next steps (approve buttons, "redo it", one question about another search). But the final turn is cluttered. The draft packs an email plus a LinkedIn note, an `edit draft 1: <your text>` command syntax, and a tool-ish "#1" label into one message. The assistant also tells the user to check that the draft asks about sponsorship, and the draft then says "your posting says Saltmarsh does" when the posting said nothing. That makes the draft misleading and gives the user a confusing, self-contradicting handoff. The first message also asks a question the  |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.2659 (assistant $0.1602 + drafting $0.1057) vs $1.50 |
| latency | pass | slowest reply 62.6s, median 5.5s |
