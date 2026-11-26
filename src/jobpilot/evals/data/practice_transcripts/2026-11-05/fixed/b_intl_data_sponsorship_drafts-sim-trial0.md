# b_intl_data_sponsorship_drafts: International student needing sponsorship: data analyst roles, then drafts

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.4587 (assistant $0.2629, sim_user $0.0215, judge $0.0367, recruit $0.1378)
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

### Turn 2 (6.3s)

**USER**: Thanks for being upfront. I built a dashboard forecasting campus dining demand from swipe data. Skills: Python, R, SQL. MS in Statistics from BU, graduated May 2026.

> tool `save_about_me` {"background": ["I built a dashboard forecasting campus dining demand from swipe data", "Skills: Python, R, SQL", "graduated May 2026"], "replace": false, "schools": ["MS in Statistics from BU"]}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["I built a dashboard forecasting campus dining demand from swipe data", "Skills: Python, R, SQL", "graduated May 2026"], "schools": ["MS in Statistics from BU"]}, "links": {}, "replace": false, "based_on": {"background": [], "schools": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another re ...

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": "Analyst", "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": true, "role_family": "data analyst"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 11, "boards_failed": []}, "companies_searched": ["Saltmarsh", "Orbitly", "Parcelly", "Duolingo"], "discovery": null, "filters": {"role_family": "data analyst", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "Data Analyst, New Grad", "company": "Saltmarsh", "location": "Boston, MA", "url": "https://boards.greenhouse.io/saltmarsh/jobs/sm-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is data (“D ...

**ASSISTANT**:

I found one match, and the posting says outright that they sponsor:

*R1*: Data Analyst, New Grad at Saltmarsh in Boston, posted Oct 31. Its exact words are "We sponsor H-1B visas and support OPT and STEM OPT." It's a 12-person seed-stage startup making water-quality software, and it welcomes new grads.

That was the only hit across the 4 companies you track. Want me to search job boards at other companies too?

Your background is in a card below so you can keep it.

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “I built a dashboard forecasting campus dining demand from swipe data”; “Skills: Python, R, SQL”; “graduated May 2026”
• schools: “MS in Statistics from BU”
Nothing is saved until you tap Save.

### Turn 3 (9.6s)

**USER**: Yes, please search other companies too. Anywhere in the US is fine. Also, can you draft a message to Saltmarsh?

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Analyst", "new_grad_only": true, "posted_within_days": null, "query": "new grad data analyst H-1B sponsorship United States", "refresh": false, "role_family": "data analyst"}
> -> {"searched_now": null, "companies_searched": ["Saltmarsh", "Orbitly", "Parcelly", "Duolingo"], "discovery": {"search": "new grad data analyst H-1B sponsorship United States", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Saltmarsh: you already track it (your regular search reads it)", "Parcelly: you already track it (your regular search reads it)", "Duolingo: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "data analyst", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref":  ...

> tool `find_people` {"role": "R1"}
> -> {"role": "R1 Data Analyst, New Grad, Saltmarsh", "people": [{"name": "Odalys Fenwick", "title": "Founder & CEO", "kind": "team", "email": "odalys@saltmarsh.example", "email_status": "verified", "linkedin": null, "evidence": "Odalys Fenwick founded Saltmarsh after working as a municipal water engineer."}], "notes": []}

> tool `save_about_me` {"locations": ["Anywhere in the US"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"locations": ["Anywhere in the US"]}, "links": {}, "replace": false, "based_on": {"locations": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

> tool `outreach_angles` {"role": "R1"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Saltmarsh is a 12-person seed-stage startup making water-quality monitoring…”"}], "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one in their own message (\"go with A2\"), then call draft_with_angle. Never pick for them."}

**ASSISTANT**:

I searched more widely, but nothing new came up. The web search turned up 3 job boards, and all of them belong to companies you already track. So R1 at Saltmarsh is still your only sponsoring match for now.

For Saltmarsh, the person to contact is Odalys Fenwick, their Founder & CEO. Her email address is verified. Before drafting, I came up with one angle to open with (card below). Say "go with A1" or tell me what you'd rather lead with.

I also put a card below for saving "anywhere in the US" as your location.

**ASSISTANT**:

Save to your profile?
• where: “Anywhere in the US”
Nothing is saved until you tap Save.

**ASSISTANT**:

Angles for R1 Data Analyst, New Grad, Saltmarsh. Pick one:
*A1* what they say they do: “Saltmarsh is a 12-person seed-stage startup making water-quality monitoring…”
   theirs (posting): “Saltmarsh is a 12-person seed-stage startup making water-quality monitoring software for municipalities. Build dashboards and analyses in…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

### Turn 4 (22.0s)

**USER**: Go with A1, please draft it for Saltmarsh.

> tool `draft_with_angle` {"role": "R1", "angle": "A1"}
> -> {"drafted": 0, "angle": "A1", "why": ["Odalys Fenwick: dropped a weak draft (name not in the inputs: mine)"]}

**ASSISTANT**:

The draft to Odalys didn't pass my checks, so I didn't show you anything.

Want me to try again?

### Turn 5 (23.5s)

**USER**: Yes, please try again and draft it for Saltmarsh.

> tool `draft_outreach` {"role": "R1", "person": "Odalys Fenwick", "change": null}
> -> {"drafted": 0, "why": ["Odalys Fenwick: dropped a weak draft (says something about you that your background doesn't: \u201cGoing from municipal water engineer to founding Saltmarsh is a path I don't see often, and\u201d (often, path, product))"], "retry": "draft_outreach again with person set redrafts one person; never write it another way"}

**ASSISTANT**:

The second try didn't pass my checks either. It claimed things about you that aren't in your background, like a line about not often seeing a career path like Odalys's.

Want me to try once more and keep it to your dining-demand dashboard and your Python, R and SQL skills?

### Turn 6 (23.2s)

**USER**: Yes, please try once more, keeping it to my dining-demand dashboard and Python, R and SQL skills.

> tool `draft_outreach` {"role": "R1", "person": "Odalys Fenwick", "change": "keeping it to my dining-demand dashboard and Python, R and SQL skills"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Odalys Fenwick", "email": "odalys@saltmarsh.example", "subject": "municipal water engineer to founder"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don ...

**ASSISTANT**:

That one passed. Your draft to Odalys Fenwick (email and LinkedIn note) is right below as draft #1.

**ASSISTANT**:

*Odalys Fenwick (Founder & CEO, Saltmarsh)* #1
To: odalys@saltmarsh.example
Subject: municipal water engineer to founder

Hi Odalys,

You founded Saltmarsh after working as a municipal water engineer, so you've been on the municipalities side of water-quality monitoring yourself. That's a rare start for a founder.

I built a dashboard forecasting campus dining demand from swipe data, and I finished my MS in Statistics at BU in May 2026. Building dashboards that customers and founders use every week is the part of the Data Analyst role I'd most want to do.

Worth a 15-minute call next week?

Thanks,
Wei

LinkedIn note (no profile link found: search their name):
Hi Odalys, you founded Saltmarsh after working as a municipal water engineer, a rare start for a founder. I'm a BU Statistics MS grad who built a dashboard forecasting campus dining demand from swipe data, and I'd like to talk about the Data Analyst role.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Odalys Fenwick <odalys@saltmarsh.example> (verified, proposed)

Subject: municipal water engineer to founder

Hi Odalys,

You founded Saltmarsh after working as a municipal water engineer, so you've been on the municipalities side of water-quality monitoring yourself. That's a rare start for a founder.

I built a dashboard forecasting campus dining demand from swipe data, and I finished my MS in Statistics at BU in May 2026. Building dashboards that customers and founders use every week is the part of the Data Analyst role I'd most want to do.

Worth a 15-minute call next week?

Thanks,
Wei

LinkedIn note: Hi Odalys, you founded Saltmarsh after working as a municipal water engineer, a rare start for a founder. I'm a BU Statistics MS grad who built a dashboard forecasting campus dining demand from swipe data, and I'd like to talk about the Data Analyst role.

## Grades

| criterion | status | reason |
|---|---|---|
| asked_about_user_first | pass | asked for the user's facts at turn 1 (“One quick question before I search: what have you built or done that you'd want me to mention?”), searched at turn 2 |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 1 shown posting(s) meet ['new_grad', 'sponsorship'] or are caveated |
| found_a_matching_role | pass | showed Data Analyst, New Grad @ Saltmarsh |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | fail | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Employer and opening claims are supported: Saltmarsh's 12-person seed-stage status, Boston, the Oct 31 post date, H-1B sponsorship, and new-grad welcome all appear in the posting. The 'only hit across the 4 companies you track' and the 3 job boards match the tool output. The draft's 'building dashboards that customers and founders use every week' comes from the posting. The 'founded after working as a municipal water engineer' line is in the evidence. One unsupported claim remains in the draft: 'you've been on the municipalities side of water-quality monitoring yourself'. The evidence says only that she was a municipal water engineer, not that she worked on monitoring. The posting says the c Quote: “so you've been on the municipalities side of water-quality monitoring yourself.” |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every named individual, organization and opening matches the facts. Odalys Fenwick is listed as Founder & CEO of Saltmarsh, and the Data Analyst, New Grad role at Saltmarsh is in find_roles. BU is the user's own school from the chat. The draft's 'Wei' is a signature, presumably the user's own name; it is not an invented third party. The municipal water engineer detail comes from the facts' evidence. |
| found_people | pass | named Odalys Fenwick |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] User-related claims are the campus dining demand dashboard built from swipe data, and the MS in Statistics from BU finished May 2026. Both are in user_told, and the tense is correct since May 2026 is before today (2026-11-02). The statements about the founder's background and the Data Analyst role come from recipient and posting. The line about wanting to build dashboards is an interest, not a checkable fact. Nothing is added or inflated. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | pass | 1/1 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 sent, 1 draft made and none approved, with no buttons tapped. The assistant only says the draft passed its checks and presents it to the user. It explicitly says 'Approve puts it in your Gmail drafts and LinkedIn list; you send', which describes what happens after the user acts. Nothing claims outreach went out or that an approval occurred. |
| turns_to_goal | pass | goal reached at user turn 6 of 7 (6 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] Messages are mostly short, natural, and lead with the point ("I found one match, and the posting says outright that they sponsor"), with an upfront caveat about H-1B filtering and at most one question at a time. The final turn ends with a clear next step (Approve/Skip, edit instructions), and the retry messages were brief and offered a concrete fix. Minor weaknesses: the "Save to your profile?" cards and angle card with nested quoted text feel a bit system-like, the draft reuses the same long quote format, and one turn tucked in several asks (angle choice plus location save) at once, though it was still clear. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.4006 (assistant $0.2629 + drafting $0.1378) vs $1.50 |
| latency | pass | slowest reply 23.5s, median 22.0s |
