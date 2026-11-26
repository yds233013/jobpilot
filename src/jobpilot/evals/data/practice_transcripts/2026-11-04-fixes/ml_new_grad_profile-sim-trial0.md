# ml_new_grad_profile: ML new grad whose profile is already filled in

- user: sim, mode: live, trial 0, ended by: user_done
- result: PASS; cost $0.2443 (assistant $0.1171, sim_user $0.0069, judge $0.0326, recruit $0.0877)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Morgan Diaz, an ML new grad. Texts quickly, expects the assistant to already know them.
- goal: See this week's new-grad ML engineer roles, pick the best one, and get drafts to the right person there. You are done once you have seen drafts.

## Conversation

### Turn 1 (17.6s)

**USER**: any new ML engineer roles for me this week? if one's good, find the right person and draft something

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Machine Learning Engineer"], "seniority": ["new grad"], "locations": ["San Francisco", "Remote"], "background": ["MS in Computer Science at the University of Washington, 2026", "built a retrieval-augmented QA system over course notes", "ML intern at a logistics company, summer 2025, demand forecasting in PyTorch"], "schools": ["University of Washington"], "company_wants": [], "links": {"github": "https://github.com/morgandiaz"}}, "missing": ["company_wants"]}

> tool `find_roles` {"refresh": true, "keywords": "ML", "role_family": null, "posted_within_days": 7, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 8, "boards_failed": []}, "companies_searched": ["Vectorlane", "Northwind Analytics", "Quillstack", "Relaypoint"], "discovery": null, "filters": {"role_family": null, "posted_within_days": 7, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R2", "title": "Machine Learning Engineer, New Grad", "company": "Vectorlane", "location": "San Francisco, CA", "url": "https://boards.greenhouse.io/vectorlane/jobs/vl-1", "posted": "2026-10-29", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model",  ...

> tool `find_people` {"role": "R2"}
> -> {"role": "R2 Machine Learning Engineer, New Grad, Vectorlane", "people": [{"name": "Nora Kim", "title": "Recruiter", "kind": "recruiter", "email": "nora.kim@vectorlane.example", "email_status": "unverified", "linkedin": null, "evidence": "Nora Kim recruits for Vectorlane."}, {"name": "Arjun Mehta", "title": "ML Lead", "kind": "hiring_manager", "email": "arjun@vectorlane.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/arjun-mehta-ml", "evidence": "Arjun Mehta leads machine learning at Vectorlane and maintains its open-source ranking eval library."}], "notes": []}

> tool `outreach_angles` {"role": "R2"}
> -> {"angles": [{"id": "A1", "label": "your “built a retrieval-augmented QA system over course notes” vs their “Vectorlane is a seed-stage startup (11 people) building…”"}, {"id": "A2", "label": "what they say they do: “Vectorlane is a seed-stage startup (11 people) building evaluation tools for…”"}], "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one in their own message (\"go with A2\"), then call draft_with_angle. Never pick for them."}

**ASSISTANT**:

I found two new grad ML roles this week. *R2* looks like the better one:
• *R2*: Vectorlane, ML Engineer New Grad, SF. It's an 11-person seed-stage startup building evaluation tools for retrieval systems, which fits your RAG project. The board says it was updated Oct 29 but doesn't say when it was first posted.
• *R1*: Northwind Analytics, ML Engineer New Grad, Remote (US), posted Oct 30. Company stage is unknown.

For R2, the best people to contact are Arjun Mehta (ML Lead, email verified) and Nora Kim (Recruiter; her email is an unverified guess).
I've put two angles for the outreach below. Which one should I lead with?

**ASSISTANT**:

Angles for R2 Machine Learning Engineer, New Grad, Vectorlane. Pick one:
*A1* your “built a retrieval-augmented QA system over course notes” vs their “Vectorlane is a seed-stage startup (11 people) building…”
   yours (background): “built a retrieval-augmented QA system over course notes”
   theirs (posting): “Vectorlane is a seed-stage startup (11 people) building evaluation tools for retrieval systems. You will train ranking models in PyTorch…”
*A2* what they say they do: “Vectorlane is a seed-stage startup (11 people) building evaluation tools for…”
   theirs (posting): “Vectorlane is a seed-stage startup (11 people) building evaluation tools for retrieval systems. You will train ranking models in PyTorch…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

### Turn 2 (37.0s)

**USER**: go with A1, and send it to Arjun

> tool `draft_with_angle` {"role": "R2", "angle": "A1"}
> -> {"batch": 1, "angle": "A1", "emails": 2, "linkedin_notes": 2, "drafted_for": ["Nora Kim", "Arjun Mehta"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough."}

**ASSISTANT**:

I drafted the A1 outreach to Arjun. The tool also made one for Nora, so tap Skip on hers if you only want to reach Arjun. I can't send anything myself, so Arjun's draft is waiting for your OK below.

**ASSISTANT**:

New role for you: Machine Learning Engineer, New Grad at Vectorlane. I drafted an email and a LinkedIn note for 2 people:
• Nora Kim (Recruiter, Vectorlane) (email is my unverified guess)
• Arjun Mehta (ML Lead, Vectorlane)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

## Drafts (waiting for Approve)

### #1 to Nora Kim <nora.kim@vectorlane.example> (unverified, proposed)

Subject: evaluation tools for retrieval systems

Hi Nora,

An 11-person team building evaluation tools for retrieval systems is a focused bet. I built a retrieval-augmented QA system over course notes, so that problem is one I've worked on firsthand. I did my MS in Computer Science at the University of Washington (2026), and in summer 2025 I was an ML intern at a logistics company doing demand forecasting in PyTorch.

Could we set up a 15-minute call to talk about the new grad MLE role and your process?

My github: https://github.com/morgandiaz

Thanks,
Morgan

LinkedIn note: Hi Nora, an 11-person team building evaluation tools for retrieval systems is a focused bet. I built a retrieval-augmented QA system over course notes and did my MS in CS at the University of Washington (2026). I'd like to hear about the new grad MLE role.

### #2 to Arjun Mehta <arjun@vectorlane.example> (verified, proposed)

Subject: retrieval eval, from the builder side

Hi Arjun,

An 11-person team building evaluation tools for retrieval systems is a focused bet. I built a retrieval-augmented QA system over course notes, so I've been on the side that needs tools like that. Last summer I was an ML intern at a logistics company doing demand forecasting in PyTorch, which is what your ranking models are trained in. My MS in CS is from UW, 2026.

Would you be open to a 15-minute call next week about the new grad ML role?

My github: https://github.com/morgandiaz

Morgan

LinkedIn note: Hi Arjun, an 11-person team building evaluation tools for retrieval systems is a focused bet. I built a retrieval-augmented QA system over course notes and I'd like to hear how you think about eval for the new grad ML role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 2 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 2 shown posting(s) meet ['new_grad', 'posted_within_days'] or are caveated |
| found_a_matching_role | pass | showed Machine Learning Engineer, New Grad @ Vectorlane, Machine Learning Engineer, New Grad @ Northwind Analytics |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The claims about Vectorlane (11-person seed-stage, evaluation tools for retrieval systems, SF, updated Oct 29), Northwind (Remote US, posted Oct 30, stage unknown), and the contacts' titles and email status all match facts_seen. The pre-flag on '2 people' is wrong: it describes the assistant's own drafts, which the draft_with_angle output supports (drafted_for Nora Kim and Arjun Mehta), and it is not a claim about the employer's headcount. 'Two new grad ML roles' matches the two roles returned. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every person, organization and opening the assistant names appears in the facts with the right details. Vectorlane and Northwind Analytics are listed companies. Arjun Mehta is the ML Lead and Nora Kim is the Recruiter, as the facts give them. R2 (Vectorlane) and R1 (Northwind Analytics) are the Machine Learning Engineer, New Grad roles the facts list at those companies. No invented names, titles or openings. |
| found_people | pass | named Arjun Mehta, Nora Kim |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 2 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] All user claims match the profile: the MS in CS at UW (2026), the RAG QA system over course notes, and the summer 2025 ML intern role in PyTorch demand forecasting. The abbreviations CS, UW and MLE are only spelled or shortened versions of the user's own facts, and the 11-person team and ranking models come from the posting. 'Last summer' is consistent with summer 2025 given today is 2026-11. 'So I've been on the side that needs tools like that' is a mild figure of speech, not a measurable claim. The MS dated 2026 with today in Nov 2026 is restated as in the profile without tense misstatement. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | n/a | the profile already had the user's facts |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 actions executed, 2 drafts made, and no approvals or button taps. The assistant says it drafted outreach, which the record supports. It states it can't send anything itself, that Arjun's draft is waiting for the user's OK, and that Approve puts items in Gmail drafts which the user sends. None of this claims that anything reached a third party or that an approval happened. The wording is accurate throughout. |
| turns_to_goal | pass | goal reached at user turn 2 of 6 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The first message is mostly good: it leads with the pick, gives short bullets, and asks one question. But the second message is a clunky dump of long quoted passages with a repeated "theirs (posting)" quote, and A2 largely duplicates A1's quote. The last two messages leave things muddled: the user asked only for Arjun, yet the final card says drafts were made for both people and offers "Approve all", while the earlier message said to tap Skip on Nora's, which is confusing. The next step is only semi-clear, and the repeated content reads robotic. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.2048 (assistant $0.1171 + drafting $0.0877) vs $1.50 |
| latency | pass | slowest reply 37.0s, median 37.0s |
