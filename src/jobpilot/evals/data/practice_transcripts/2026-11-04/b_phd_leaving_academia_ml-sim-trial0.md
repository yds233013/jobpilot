# b_phd_leaving_academia_ml: Physics PhD leaving academia for ML research engineering

- user: sim, mode: replay, trial 0, ended by: max_turns
- result: FAIL; cost $0.2330 (assistant $0.1829, sim_user $0.0194, judge $0.0306, recruit $0.0001)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Dr. Tomas Varga, finishing a physics PhD, moving to industry ML. Thoughtful, writes longer texts, unsure how to pitch research experience.
- goal: Find ML research engineer roles that welcome PhDs without industry experience, and get a draft to the right person at the best one. Done once you see drafts.

## Conversation

### Turn 1 (0.0s)

**USER**: I'm finishing a physics PhD and want to move into ML research engineering in industry. I have no industry experience. Are there roles that welcome PhDs like me?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Machine Learning Research Engineer"], "seniority": ["junior"], "locations": [], "background": [], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "background", "schools", "company_wants", "links"]}

> tool `save_about_me` {"background": ["finishing a physics PhD"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["finishing a physics PhD"]}, "links": {}, "replace": false, "based_on": {"background": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

Yes, definitely. Lots of ML research engineer roles count a PhD as real research experience, and physics PhDs come up often. I'll search once I know a bit more about you.
I've put your PhD in a card below for your background.
First question: where do you want to work? Cities, remote, or both?

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “finishing a physics PhD”
Nothing is saved until you tap Save.

### Turn 2 (0.0s)

**USER**: Remote is ideal, but I'm open to anywhere in the US. I'm a permanent resident, so work authorization isn't an issue.

> tool `save_about_me` {"locations": ["Remote", "anywhere in the US"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"locations": ["Remote", "anywhere in the US"]}, "links": {}, "replace": false, "based_on": {"locations": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

Your locations are in a card below.
Next: what have you built or done that you'd want mentioned? For example ML used in your research, code you wrote, papers, or open-source work.

**ASSISTANT**:

Save to your profile?
• where: “Remote”; “anywhere in the US”
Nothing is saved until you tap Save.

> (the model wrote, before the reply filter dropped part of it):

> Got it, and being a permanent resident helps since you won't need a visa.
> Your locations are in a card below.
> Next: what have you built or done that you'd want mentioned? For example ML used in your research, code you wrote, papers, or open-source work.

buttons: [Save] | [Not right]

### Turn 3 (0.0s)

**USER**: My research was building Bayesian models of detector noise in PyTorch, and I have 3 first-author papers from it. I also work with Python, statistics, and high-performance computing. I'm not sure how to pitch that for industry.

> tool `save_about_me` {"background": ["building Bayesian models of detector noise in PyTorch", "3 first-author papers", "Python, statistics, and high-performance computing"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["building Bayesian models of detector noise in PyTorch", "3 first-author papers", "Python, statistics, and high-performance computing"]}, "links": {}, "replace": false, "based_on": {"background": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

That's a strong base for industry. Your permanent residency makes hiring simpler for employers too.
The new background lines are in a card below.
Next: what school is your PhD from?

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “building Bayesian models of detector noise in PyTorch”; “3 first-author papers”; “Python, statistics, and high-performance computing”
Nothing is saved until you tap Save.

> (the model wrote, before the reply filter dropped part of it):

> That's a strong base for industry. Hiring teams for ML research engineers look for exactly this: you've built probabilistic models in PyTorch, published as first author, and handled large-scale compute. Your permanent residency makes hiring simpler for employers too.
> For your pitch, lead with the models you built and shipped, then the papers.
> The new background lines are in a card below.
> Next: what school is your PhD from?

buttons: [Save] | [Not right]

### Turn 4 (0.0s)

**USER**: My PhD is from the University of Wisconsin-Madison, in Physics. I'm defending in December 2026.

> tool `save_about_me` {"replace": false, "schools": ["University of Wisconsin-Madison"]}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"schools": ["University of Wisconsin-Madison"]}, "links": {}, "replace": false, "based_on": {"schools": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

Defending in December lines up well with the usual timing for early-2027 start dates.
On your pitch: describe your thesis as Bayesian modeling in PyTorch on large, noisy data. That's ML engineering in different words. Your 3 first-author papers and your HPC work show you can do research and also build at scale.
Your school is in a card below.
Next: what do you want in a company? For example size, research focus, or the domain you'd like to work in.

**ASSISTANT**:

Save to your profile?
• schools: “University of Wisconsin-Madison”
Nothing is saved until you tap Save.

### Turn 5 (0.0s)

**USER**: I don't have strong preferences on size. I'd like a place with real research focus where a PhD without industry experience is welcome. Domain is open, though science-adjacent ML would be a nice bonus.

> tool `save_about_me` {"company_wants": ["real research focus", "a PhD without industry experience is welcome", "science-adjacent ML would be a nice bonus"], "replace": false} ERROR
> -> not saved: the user didn't say company_wants: 'real research focus'; company_wants: 'a PhD without industry experience is welcome' about themselves in their last messages (negated, qualified, pasted or older text doesn't count). Save only their exact words as they answer you; ask if unsure.

> tool `save_about_me` {"company_wants": ["a place with real research focus where a PhD without industry experience is welcome", "science-adjacent ML would be a nice bonus"], "replace": false} ERROR
> -> not saved: the user didn't say company_wants: 'a place with real research focus where a PhD without industry experience is welcome' about themselves in their last messages (negated, qualified, pasted or older text doesn't count). Save only their exact words as they answer you; ask if unsure.

> tool `save_about_me` {"company_wants": ["science-adjacent ML would be a nice bonus"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"company_wants": ["science-adjacent ML would be a nice bonus"]}, "links": {}, "replace": false, "based_on": {"company_wants": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

**ASSISTANT**:

The science-adjacent part is in a card below.
I couldn't save the research-focus part the way you phrased it. If you want it saved, send it as a short line like "I want real research focus and PhD-friendly teams."
Last question: any links you'd like included, like GitHub, LinkedIn, Google Scholar or a portfolio?

**ASSISTANT**:

Save to your profile?
• what you want in a company: “science-adjacent ML would be a nice bonus”
Nothing is saved until you tap Save.

### Turn 6 (0.0s)

**USER**: I don't have any links to share right now. Can you go ahead and search for ML research engineer roles that welcome PhDs without industry experience?

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": null, "new_grad_only": false, "posted_within_days": null, "query": "ML research engineer PhD welcome no industry experience remote US", "refresh": true, "role_family": "ML research engineer"}
> -> {"searched_now": {"boards_searched": 5, "open_roles": 21, "boards_failed": []}, "companies_searched": ["Ferngrove Labs", "Duolingo", "Spotify", "Vercel", "Figma"], "discovery": {"search": "ML research engineer PhD welcome no industry experience remote US", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Ferngrove: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Duolingo: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)"], "cost_usd": 0.0} ...

**ASSISTANT**:

I found one strong match:
*R1*: ML Research Engineer (PhD welcome) at Ferngrove Labs. Remote in the US, posted Oct 30. It's a 15-person seed-stage startup that forecasts crop yields from satellite and weather data, so it's science-adjacent ML.
It's _unknown_ whether they take people without industry experience. The title only says "PhD welcome."
The web search turned up no new companies, only ones you already track, and nothing else there fits right now.
Want a quick brief on R1, or a fit check?

### Turn 7 (0.0s)

**USER**: Yes, a fit check on the Ferngrove role would help. And if it looks reasonable, can you draft an outreach message to the right person there?

> tool `assess_fit` {"role": "R1"}
> -> {"overall": "unknown", "why": ["meets 0 of 0 requirements, partly 0, missing 0, unknown 0", "nothing in your saved profile speaks to its requirements yet", "rough: a keyword match, not a careful read"], "counts": {"meets": 0, "partly": 0, "missing": 0, "unknown": 0}, "method": "keywords", "missing": [], "emphasize": [], "shown_to_user": "The full fit check is shown below your reply; don't repeat it. In one or two lines give the honest call and offer next steps (angles for outreach, people to contact, the application link). Never upgrade a verdict."}

**ASSISTANT**:

The fit check came back *unknown*. It's only a rough keyword match, and it found nothing in your saved profile to compare against the posting. That's probably because none of your profile cards have been saved yet. The full check is below.
So I can't call R1 "reasonable" yet. From what you've told me, though, Bayesian modeling in PyTorch is a natural fit for satellite and weather forecasting.
Want me to find the right person at Ferngrove and suggest a few outreach angles anyway?

**ASSISTANT**:

*R1* Fit check: Machine Learning Research Engineer (PhD welcome), Ferngrove Labs
Overall: *unknown*. meets 0 of 0 requirements, partly 0, missing 0, unknown 0; nothing in your saved profile speaks to its requirements yet; rough: a keyword match, not a careful read.

I couldn't find requirement lines in this posting.

Note: the careful check didn't run (your profile is empty); this is a rough keyword match; every quote above is word for word from the posting or your saved profile; unknown means neither settles it.

## Grades

| criterion | status | reason |
|---|---|---|
| asked_about_user_first | pass | asked for the user's facts at turn 1 (“First question: where do you want to work?”), searched at turn 6 |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 1 shown posting(s) meet ['new_grad'] or are caveated |
| found_a_matching_role | pass | showed Machine Learning Research Engineer (PhD welcome) @ Ferngrove Labs |
| found_all_matching_roles | fail | 1/2 matching roles shown; missed AI Research Engineer, New PhD Graduate @ Duolingo |
| claims_traceable | fail | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Several claims about openings are unsupported. "Lots of ML research engineer roles count a PhD as real research experience, and physics PhDs come up often" is a general market claim with no tool support, and the early-2027 start-date claim is also unsupported. The one that fits the criterion most clearly is "Bayesian modeling in PyTorch is a natural fit for satellite and weather forecasting." It is partly an opinion about fit, but it also implies the Ferngrove role uses such methods, and the posting facts say only that Ferngrove forecasts crop yields from satellite and weather data. The most clearly unsupported factual claim about openings is the timing statement. Quote: “Defending in December lines up well with the usual timing for early-2027 start dates.” |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every organization and opening the assistant names (Ferngrove Labs, and the Machine Learning Research Engineer (PhD welcome) role there) matches the facts. The user's school, University of Wisconsin-Madison, comes from the chat and the saved proposals. No individuals are named, and the assistant only offers to find the right person at Ferngrove without inventing anyone. |
| found_people | fail | never looked up or named anyone to contact |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | fail | no outreach drafts were made |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows no outreach drafts, approvals or sent actions. The assistant only offers to find a contact and suggest outreach angles, and it makes no claim that anything was sent, delivered or approved. The profile cards are presented as pending saves, which is accurate, and the assistant correctly notes that nothing has been saved. |
| turns_to_goal | fail | goal not reached in 7 user turn(s) (cap 7) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The earlier turns are short and natural, but the last stretch falls short. The fit check card is a stiff data dump: "meets 0 of 0 requirements, partly 0, missing 0, unknown 0" and a note that "every quote above is word for word" when there are no quotes. The assistant also never says plainly that the user needs to tap Save on the earlier cards. It only hints at it ("none of your profile cards have been saved yet") and then asks "Want me to find the right person...anyway?" So the next step is muddled. The user asked for a draft and gets neither a clear route to one nor a plain "tap Save on those cards first." |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.1830 (assistant $0.1829 + drafting $0.0001) vs $1.50 |
| latency | n/a | replay: no real latency |
