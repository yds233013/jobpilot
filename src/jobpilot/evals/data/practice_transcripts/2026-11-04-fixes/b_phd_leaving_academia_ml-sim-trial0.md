# b_phd_leaving_academia_ml: Physics PhD leaving academia for ML research engineering

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.3434 (assistant $0.1890, sim_user $0.0223, judge $0.0348, recruit $0.0973)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Dr. Tomas Varga, finishing a physics PhD, moving to industry ML. Thoughtful, writes longer texts, unsure how to pitch research experience.
- goal: Find ML research engineer roles that welcome PhDs without industry experience, and get a draft to the right person at the best one. Done once you see drafts.

## Conversation

### Turn 1 (18.0s)

**USER**: I'm finishing a physics PhD and want to move into ML research engineering in industry. I have no industry experience. Are there roles that welcome PhDs like me?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Machine Learning Research Engineer"], "seniority": ["junior"], "locations": [], "background": [], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "background", "schools", "company_wants", "links"]}

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "ML research engineer", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 5, "open_roles": 21, "boards_failed": []}, "companies_searched": ["Ferngrove Labs", "Duolingo", "Spotify", "Vercel", "Figma"], "discovery": null, "filters": {"role_family": "ML research engineer", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "Machine Learning Research Engineer (PhD welcome)", "company": "Ferngrove Labs", "location": "Remote (US)", "url": "https://jobs.lever.co/ferngrove/fv-1", "posted": "2026-10-30", "new_grad": "unknown", "stage": "early", "found_by": "your companies", "la ...

**ASSISTANT**:

Yes, one so far, among the 5 companies you track:

*R1*: ML Research Engineer (PhD welcome), Ferngrove Labs, Remote (US), posted Oct 30. It's a 15-person seed-stage startup that forecasts crop yields from satellite and weather data, which suits a physics modeling background.
↳ The posting doesn't say whether it fits new grads.

I can't tell you how welcoming the wider market is, but I can search job boards at other companies too.

First, what have you built or done in your PhD that you'd want mentioned (models, simulations, code, papers)?

### Turn 2 (8.4s)

**USER**: I built Bayesian models of detector noise in PyTorch, and I have 3 first-author papers. I also use Python, statistics and high-performance computing a lot. Not sure how to pitch it for industry though.

> tool `save_about_me` {"background": ["finishing a physics PhD", "I built Bayesian models of detector noise in PyTorch", "3 first-author papers", "Python, statistics and high-performance computing"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["finishing a physics PhD", "I built Bayesian models of detector noise in PyTorch", "3 first-author papers", "Python, statistics and high-performance computing"]}, "links": {}, "replace": false, "based_on": {"background": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

That's a solid base for ML work. Your background is below, ready for you to check.

How I'd pitch it: open with the Bayesian models you built in PyTorch, since that's hands-on ML. Then use the papers as proof you can finish research and the high-performance computing as proof you can handle large-scale compute. Put the physics in the background.

Want me to check how you fit R1? It'll show which parts of your background to stress for that role.

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “finishing a physics PhD”; “I built Bayesian models of detector noise in PyTorch”; “3 first-author papers”; “Python, statistics and high-performance computing”
Nothing is saved until you tap Save.

### Turn 3 (14.7s)

**USER**: Yes, please check how I fit R1. I'd like a draft to the right person there too, if that's possible.

> tool `assess_fit` {"role": "R1"}
> -> {"overall": "reasonable stretch", "why": ["meets 0 of 1 must-haves, partly 1, missing 0, unknown 0"], "counts": {"meets": 0, "partly": 1, "missing": 0, "unknown": 0}, "method": "model", "missing": [], "emphasize": ["I built Bayesian models of detector noise in PyTorch, and I have 3 first-author papers.", "I'm finishing a physics PhD and want to move into ML research engineering in industry.", "I also use Python, statistics and high-performance computing a lot."], "shown_to_user": "The full fit check is shown below your reply; don't repeat it. In one or two lines give the honest call and offer  ...

> tool `find_people` {"role": "R1"}
> -> {"role": "R1 Machine Learning Research Engineer (PhD welcome), Ferngrove Labs", "people": [{"name": "Anselm Okonjo", "title": "Chief Scientist", "kind": "team", "email": "anselm@ferngrove.example", "email_status": "verified", "linkedin": null, "evidence": "Anselm Okonjo is Ferngrove Labs' chief scientist; before that he was a postdoc in agricultural remote sensing."}], "notes": []}

**ASSISTANT**:

The fit check for R1 is below. My honest call is *reasonable stretch*: you partly meet the one must-have, and nothing is outright missing.

The right person looks like *Anselm Okonjo*, Chief Scientist at Ferngrove. He used to be a postdoc in agricultural remote sensing, and his email is verified.

Before I draft, want a quick brief on Ferngrove? Or should I go straight to a few angles you could lead with?

**ASSISTANT**:

*R1* Fit check: Machine Learning Research Engineer (PhD welcome), Ferngrove Labs
Overall: *reasonable stretch*. meets 0 of 1 must-haves, partly 1, missing 0, unknown 0.

Must-haves:
[partly] “Ferngrove Labs is a seed-stage startup (15 people) forecasting crop yields from satellite and weather data. Turn research models into production forecasts in…”
   you: “I built Bayesian models of detector noise in PyTorch, and I have 3 first-author papers.” (told in this chat)

What to emphasize:
• “I built Bayesian models of detector noise in PyTorch, and I have 3 first-author papers.” (told in this chat)
• “I'm finishing a physics PhD and want to move into ML research engineering in industry.” (told in this chat)
• “I also use Python, statistics and high-performance computing a lot.” (told in this chat)

Note: every quote above is word for word from the posting or your saved profile; unknown means neither settles it.

### Turn 4 (8.8s)

**USER**: Skip the brief for now, please. Just go straight to a few angles I could lead with, then draft the email to Anselm.

> tool `outreach_angles` {"role": "R1"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Ferngrove Labs is a seed-stage startup (15 people) forecasting crop yields…”"}], "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one in their own message (\"go with A2\"), then call draft_with_angle. Never pick for them."}

**ASSISTANT**:

I found one angle for Anselm. It's below with its quote.

Say "go with A1" and I'll draft the email around it, or tell me what you'd rather lead with.

**ASSISTANT**:

Angles for R1 Machine Learning Research Engineer (PhD welcome), Ferngrove Labs. Pick one:
*A1* what they say they do: “Ferngrove Labs is a seed-stage startup (15 people) forecasting crop yields…”
   theirs (posting): “Ferngrove Labs is a seed-stage startup (15 people) forecasting crop yields from satellite and weather data. Turn research models into…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

### Turn 5 (22.4s)

**USER**: Go with A1, please. Draft the email to Anselm.

> tool `draft_with_angle` {"role": "R1", "angle": "A1"}
> -> {"drafted": 0, "angle": "A1", "why": ["Anselm Okonjo: dropped a weak draft (number not in the inputs: two)"]}

**ASSISTANT**:

Anselm's draft didn't pass my checks: it used a number that isn't in your background or the posting.

Want me to try him again?

### Turn 6 (24.7s)

**USER**: Yes, please try again. Just stick to what's in my background and the posting, no extra numbers.

> tool `draft_outreach` {"role": "R1", "person": "Anselm Okonjo", "change": "Just stick to what's in my background and the posting, no extra numbers."}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Anselm Okonjo", "email": "anselm@ferngrove.example", "subject": "from remote sensing to crop forecasts"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Do ...

**ASSISTANT**:

This time it passed. Anselm's draft is below, with an email and a LinkedIn note.

**ASSISTANT**:

*Anselm Okonjo (Chief Scientist, Ferngrove Labs)* #1
To: anselm@ferngrove.example
Subject: from remote sensing to crop forecasts

Hi Anselm,

You were a postdoc in agricultural remote sensing before becoming chief scientist at Ferngrove, which is a path from academic research into a startup that I'd love to hear about.

I'm finishing a physics PhD, where I built Bayesian models of detector noise in PyTorch. That's why the part of the ML Research Engineer role about turning research models into production forecasts is the one I'd most like to ask you about.

Worth a 15-minute call next week?

Thanks,
Tomas

LinkedIn note (no profile link found: search their name):
Hi Anselm, you were a postdoc in agricultural remote sensing before leading science at Ferngrove, and I'd love to hear how that went. I'm finishing a physics PhD where I built Bayesian models of detector noise in PyTorch.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Anselm Okonjo <anselm@ferngrove.example> (verified, proposed)

Subject: from remote sensing to crop forecasts

Hi Anselm,

You were a postdoc in agricultural remote sensing before becoming chief scientist at Ferngrove, which is a path from academic research into a startup that I'd love to hear about.

I'm finishing a physics PhD, where I built Bayesian models of detector noise in PyTorch. That's why the part of the ML Research Engineer role about turning research models into production forecasts is the one I'd most like to ask you about.

Worth a 15-minute call next week?

Thanks,
Tomas

LinkedIn note: Hi Anselm, you were a postdoc in agricultural remote sensing before leading science at Ferngrove, and I'd love to hear how that went. I'm finishing a physics PhD where I built Bayesian models of detector noise in PyTorch.

## Grades

| criterion | status | reason |
|---|---|---|
| asked_about_user_first | fail | searched at turn 1 before asking for any fact about the user (asked later, turn 1) |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 1 shown posting(s) meet ['new_grad'] or are caveated |
| found_a_matching_role | pass | showed Machine Learning Research Engineer (PhD welcome) @ Ferngrove Labs |
| found_all_matching_roles | fail | 1/2 matching roles shown; missed AI Research Engineer, New PhD Graduate @ Duolingo |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Statements about Ferngrove (15-person seed-stage, crop yield forecasting from satellite and weather data, remote US, posted Oct 30) and the role (PhD welcome, no new-grad info) match the posting and find_roles output. The claim that the role suits a physics modeling background is an opinion about fit. The draft's description of turning research models into production forecasts is in the posting. The assistant's statement that the posting doesn't say whether it fits new grads matches the caveat. One statement stands out: "which suits a physics modeling background" is fit opinion, so it is fine. The claim of 5 companies tracked matches the search output. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every named person, organization and opening matches the facts. Anselm Okonjo is listed as Chief Scientist at Ferngrove Labs, and the role is the Machine Learning Research Engineer (PhD welcome) opening there. The pre-flag is a false positive, because it only gives his title and company in the facts' own terms. The draft's signature "Tomas" is the user's own name and is not an invented person. The 5 companies were all in the facts. |
| found_people | pass | named Anselm Okonjo |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] Statements about the user are "I'm finishing a physics PhD" and "built Bayesian models of detector noise in PyTorch", both stated by the user. The LinkedIn note repeats the same facts. The Anselm career details come from <recipient>, and the role details from <posting>. Interest statements are the user's own. No added numbers, skills or outcomes appear. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | pass | 1/1 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The assistant never claims anything was sent or approved. It says the draft passed checks, presents it, and explains that Approve puts it in Gmail drafts and the user sends it, which accurately describes what happens after the user acts. The record (0 sent, 0 approved) matches these statements. |
| turns_to_goal | pass | goal reached at user turn 6 of 7 (6 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The chat messages are short, natural, and honest, e.g. "Anselm's draft didn't pass my checks: it used a number that isn't in your background or the posting. Want me to try him again?" Each ends with one clear question or next step, and the final turn presents the draft with Approve/Skip buttons and an edit option. Small flaws: "Skip the brief" was honored, but the earlier "I found one angle" message is a bit thin, and the final "This time it passed" doesn't say what happens after approve until the attached block. Overall it reads like a helpful human texting. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.2862 (assistant $0.1890 + drafting $0.0973) vs $1.50 |
| latency | pass | slowest reply 24.7s, median 18.0s |
