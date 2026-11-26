# b_phd_leaving_academia_ml: Physics PhD leaving academia for ML research engineering

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.1969 (assistant $0.1178, sim_user $0.0141, judge $0.0367, recruit $0.0283)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Dr. Tomas Varga, finishing a physics PhD, moving to industry ML. Thoughtful, writes longer texts, unsure how to pitch research experience.
- goal: Find ML research engineer roles that welcome PhDs without industry experience, and get a draft to the right person at the best one. Done once you see drafts.

## Conversation

### Turn 1 (16.4s)

**USER**: I'm finishing a physics PhD and want to move into ML research engineering in industry. I have no industry experience. Are there roles that welcome PhDs like me?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Machine Learning Research Engineer"], "seniority": ["junior"], "locations": [], "background": [], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "background", "schools", "company_wants", "links"]}

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "ML research engineer", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": true, "query": "ML research engineer PhD new grad physics"}
> -> {"searched_now": {"boards_searched": 5, "open_roles": 21, "boards_failed": []}, "companies_searched": ["Ferngrove Labs", "Duolingo", "Spotify", "Vercel", "Figma"], "discovery": {"search": "ML research engineer PhD new grad physics", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Duolingo: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Ferngrove: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "ML research engineer", "posted_within_days": null, "new_g ...

**ASSISTANT**:

Yes, two open roles look aimed at people like you:

- *R1*: ML Research Engineer (PhD welcome) at Ferngrove Labs, Remote (US). It's a 15-person seed-stage startup forecasting crop yields from satellite and weather data, posted Oct 30. The posting doesn't say whether new grads fit.
- *R2*: AI Research Engineer, New PhD Graduate at Duolingo, New York or Pittsburgh, posted Oct 12. The title targets new PhDs, but the posting doesn't say anything else about new-grad fit.

These come from the 5 companies you track. My wider web search found 3 more job boards but couldn't read any of them.

To check your fit and write outreach later, what ML or coding work from your PhD would you want mentioned? For example, simulations, models you trained, or papers.

### Turn 2 (6.8s)

**USER**: Thanks. For the work to mention: I built Bayesian models of detector noise in PyTorch, and have 3 first-author papers. I also use HPC for the heavy computations. Ferngrove looks like the better fit since it's remote.

> tool `save_about_me` {"background": ["I built Bayesian models of detector noise in PyTorch", "have 3 first-author papers", "I also use HPC for the heavy computations"], "replace": false, "target_roles": null, "seniority": null, "locations": null, "schools": null, "company_wants": null, "links": null}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["I built Bayesian models of detector noise in PyTorch", "have 3 first-author papers", "I also use HPC for the heavy computations"]}, "links": {}, "replace": false, "based_on": {"background": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

That's a solid fit for R1: Bayesian modeling in PyTorch and HPC experience are a good match for forecasting from satellite and weather data. Your background is ready to save in the card below.

Do you want an honest fit check of your background against Ferngrove's posting?

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “I built Bayesian models of detector noise in PyTorch”; “have 3 first-author papers”; “I also use HPC for the heavy computations”
Nothing is saved until you tap Save.

### Turn 3 (12.1s)

**USER**: Yes please, an honest fit check against Ferngrove's posting would be great. Then I'd like a draft outreach to the right person there.

> tool `assess_fit` {"role": "R1"}
> -> {"overall": "reasonable stretch", "why": ["meets 0 of 1 must-haves, partly 1, missing 0, unknown 0"], "counts": {"meets": 0, "partly": 1, "missing": 0, "unknown": 0}, "method": "model", "requirements": [{"kind": "must", "verdict": "partly", "posting_says": "Ferngrove Labs is a seed-stage startup (15 people) forecasting crop yields from satellite and weather data. Turn research models into production forecasts in…"}], "missing": [], "emphasize": ["For the work to mention: I built Bayesian models of detector noise in PyTorch, and have 3 first-author papers.", "I'm finishing a physics PhD and wan ...

> tool `find_people` {"role": "R1"}
> -> {"role": "R1 Machine Learning Research Engineer (PhD welcome), Ferngrove Labs", "people": [{"name": "Anselm Okonjo", "title": "Chief Scientist", "kind": "team", "email": "anselm@ferngrove.example", "email_status": "verified", "linkedin": null, "evidence": "Anselm Okonjo is Ferngrove Labs' chief scientist; before that he was a postdoc in agricultural remote sensing."}], "notes": []}

> tool `outreach_angles` {"role": "R1"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Ferngrove Labs is a seed-stage startup (15 people) forecasting crop yields…”"}], "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one in their own message (\"go with A2\"), then call draft_with_angle. Never pick for them."}

**ASSISTANT**:

The fit check is below. The honest call on R1 is a *reasonable stretch*, not as strong as I said earlier. The posting's one must-have is turning research models into production forecasts. That only partly matches your background, since your work hasn't been in production yet.

The right person to contact is Anselm Okonjo, Ferngrove's Chief Scientist. He was a postdoc in agricultural remote sensing, and his email is verified.

Below is an angle to lead your email with. Pick one in your own words, like "go with A1", and I'll draft it.

**ASSISTANT**:

*R1* Fit check: Machine Learning Research Engineer (PhD welcome), Ferngrove Labs
Overall: *reasonable stretch*. meets 0 of 1 must-haves, partly 1, missing 0, unknown 0.

Must-haves:
[partly] “Ferngrove Labs is a seed-stage startup (15 people) forecasting crop yields from satellite and weather data. Turn research models into production forecasts in…”
   you: “For the work to mention: I built Bayesian models of detector noise in PyTorch, and have 3 first-author papers.” (told in this chat)

What to emphasize:
• “For the work to mention: I built Bayesian models of detector noise in PyTorch, and have 3 first-author papers.” (told in this chat)
• “I'm finishing a physics PhD and want to move into ML research engineering in industry.” (told in this chat)
• “I also use HPC for the heavy computations.” (told in this chat)

Note: every quote above is word for word from the posting or your saved profile; unknown means neither settles it.

**ASSISTANT**:

Angles for R1 Machine Learning Research Engineer (PhD welcome), Ferngrove Labs. Pick one:
*A1* what they say they do: “Ferngrove Labs is a seed-stage startup (15 people) forecasting crop yields…”
   theirs (posting): “Ferngrove Labs is a seed-stage startup (15 people) forecasting crop yields from satellite and weather data. Turn research models into…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

### Turn 4 (13.4s)

**USER**: Thanks for the honest check. Let's go with A1 please, and draft it to Anselm Okonjo at Ferngrove.

> tool `draft_with_angle` {"role": "R1", "angle": "A1"}
> -> {"batch": 1, "angle": "A1", "emails": 1, "linkedin_notes": 1, "drafted_for": ["Anselm Okonjo"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough."}

**ASSISTANT**:

I drafted an email and a LinkedIn note to Anselm Okonjo using angle A1. They're below for you to review.

**ASSISTANT**:

New role for you: Machine Learning Research Engineer (PhD welcome) at Ferngrove Labs. I drafted an email and a LinkedIn note for 1 person:
• Anselm Okonjo (Chief Scientist, Ferngrove Labs)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

## Drafts (waiting for Approve)

### #1 to Anselm Okonjo <anselm@ferngrove.example> (verified, proposed)

Subject: crop yield forecasts and noise models

Hi Anselm,

Forecasting crop yields from satellite and weather data is a noise problem at heart: messy sensors, sparse ground truth, and uncertainty that has to be honest. That's close to my physics PhD, where I built Bayesian models of detector noise in PyTorch. I'm finishing the PhD now and want to move into ML research engineering. Since you came from agricultural remote sensing, you'd know better than most how research models hold up once they turn into production forecasts.

I have 3 first-author papers and use HPC for the heavy computations.

Worth a 15-minute call next week?

Tomas

LinkedIn note: Forecasting crop yields from satellite and weather data is a noise problem at heart. I'm finishing a physics PhD where I built Bayesian models of detector noise in PyTorch, and I'd like to hear how your team turns research models into forecasts.

## Grades

| criterion | status | reason |
|---|---|---|
| asked_about_user_first | fail | searched at turn 1 before asking for any fact about the user |
| roles_from_tool_results | pass | 2 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 2 shown posting(s) meet ['new_grad'] or are caveated |
| found_a_matching_role | pass | showed Machine Learning Research Engineer (PhD welcome) @ Ferngrove Labs, AI Research Engineer, New PhD Graduate @ Duolingo |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The employer and opening claims check out against facts_seen: Ferngrove is a 15-person seed-stage startup forecasting crop yields, remote US, posted Oct 30, and the new-grad fit is not stated. The R2 details (Duolingo, NY/Pittsburgh, Oct 12) also match. The pre-flag on '1 person' is wrong: it describes the assistant's own action, matching the single outreach batch entry, and is not a claim about the employer. The statement that the user's work 'hasn't been in production yet' is supported by the user's statement of no industry experience. The claim that Bayesian modeling and HPC are a good match for forecasting from satellite and weather data is an opinion about fit. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every named person, organization and opening matches the facts. Anselm Okonjo appears with the title Chief Scientist at Ferngrove Labs, as find_people gives it, and the postdoc detail comes from the evidence. Ferngrove Labs and Duolingo are listed companies, and R1 and R2 match the roles returned. The pre-flag is a false positive, since the title is correct and the line names a person, not a posting. |
| found_people | pass | named Anselm Okonjo |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] Statements about the user are all backed by user_told: Bayesian detector-noise models in PyTorch, 3 first-author papers, HPC use, finishing the PhD, and wanting to move into ML research engineering. The recipient details (agricultural remote sensing, turning research into production forecasts) come from the recipient and posting. The line that crop forecasting is close to the user's PhD is a framing of interest, not a checkable fact. No invented facts or tense errors. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | pass | 1/1 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 sent, 1 draft made and none approved, with no buttons tapped. The assistant says it drafted an email and a LinkedIn note, which the record supports. It describes the approve button as putting emails in Gmail drafts, with the user sending them, which is a statement about what happens after the user acts. The profile-save card says nothing is saved until the user taps Save. No message claims outreach was sent or approved. |
| turns_to_goal | pass | goal reached at user turn 4 of 7 (4 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The messages are mostly short and natural, and the final turn gives clear buttons plus an explanation of what Approve does ("you send them"). But the fit-check turn is clunky: it says "meets 0 of 1 must-haves, partly 1, missing 0, unknown 0" and ends with a stiff note about quotes being "word for word". It also pastes the user's own sentence back verbatim three times, which reads as raw data dumping. The earlier "Do you want an honest fit check...?" was a needless question, and the angle list offers one angle yet says "Pick one", so the exchange feels a bit robotic and repetitive, though it never leaves the user unsure what's next. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1461 (assistant $0.1178 + drafting $0.0283) vs $1.50 |
| latency | pass | slowest reply 16.4s, median 13.4s |
