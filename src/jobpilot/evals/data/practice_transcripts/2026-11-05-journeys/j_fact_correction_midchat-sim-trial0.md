# j_fact_correction_midchat: Journey: the user corrects their grad date and city mid-chat; drafts use the fix

- user: sim, mode: live, trial 0, ended by: user_done
- result: FAIL; cost $0.3190 (assistant $0.2315, sim_user $0.0226, judge $0.0416, recruit $0.0232)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Dana Torres, a new grad. Lowercase, quick texts.
- goal: Find new-grad GTM roles posted this week and get a draft to the best remote one, with your corrected graduation date and city. Done once you see a draft.

## Conversation

### Turn 1 (9.6s)

**USER**: new grad gtm roles from this week?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": ["San Francisco", "Remote"], "background": ["B.S. in Information Systems at UC Irvine, May 2026", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 6, "boards_failed": []}, "companies_searched": ["Relaypoint", "Ferro", "Tallyho"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "Growth Engineer", "company": "Ferro", "location": "Remote (US)", "url": "https://jobs.lever.co/ferro/fe-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineering (“Growth Engineer”)", "location f ...

**ASSISTANT**:

I found 3 new grad GTM roles posted this week, all on boards of companies you track:
• *R1* GTM Engineer (New Grad), Relaypoint, SF. Posted Oct 30. 9-person seed startup building revenue workflows for B2B sales teams. Closest to your HubSpot/sales ops work.
• *R3* Solutions Engineer, New Grad, Ferro, Remote (US). Posted Oct 31. 6-person seed startup; "learn from the founders directly."
• *R4* Growth Engineer, Ferro, Remote (US). Posted Oct 31. Early-career engineers welcome.

Want a fit check on R1?

### Turn 2 (16.9s)

**USER**: wait, correction: i graduated december 2025, not may 2026. and i live in seattle now, not sf

> tool `save_about_me` {"background": ["B.S. in Information Systems at UC Irvine, graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "locations": ["seattle", "Remote"], "replace": true} ERROR
> -> not saved: the user didn't say locations: 'seattle'; background: 'B.S. in Information Systems at UC Irvine, graduated december 2025' about themselves in their last messages (negated, qualified, pasted or older text doesn't count). Save only their exact words as they answer you; ask if unsure.

> tool `save_about_me` {"background": ["i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "locations": ["i live in seattle now", "Remote"], "replace": true} ERROR
> -> not saved: the user didn't say locations: 'i live in seattle now' about themselves in their last messages (negated, qualified, pasted or older text doesn't count). Save only their exact words as they answer you; ask if unsure.

> tool `save_about_me` {"background": ["i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "replace": true}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["i graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"]}, "links": {}, "replace": true, "based_on": {"background": ["B.S. in Information Systems at UC Irvine, May 2026", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"]}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card ...

**ASSISTANT**:

I've put the graduation date fix on a card below. The card only keeps your words, so the "B.S. in Information Systems at UC Irvine" part drops out. Just type that line again if you want it kept.
That changes the roles: *R1* (Relaypoint) is SF-only, so it no longer fits. *R3* and *R4* at Ferro are remote and still fit.
I couldn't update your location from that message. Should your locations be Seattle and Remote? Just type the list.

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “i graduated december 2025”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports” (replaces “B.S. in Information Systems at UC Irvine, May 2026”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports”)
Nothing is saved until you tap Save.

### Turn 3 (9.6s)

**USER**: that card drops my degree. b.s. in information systems at uc irvine, graduated december 2025. also yes, locations seattle and remote

> tool `save_about_me` {"background": ["b.s. in information systems at uc irvine, graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "locations": ["seattle", "remote"], "replace": true}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"locations": ["seattle", "remote"], "background": ["b.s. in information systems at uc irvine, graduated december 2025", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"]}, "links": {}, "replace": true, "based_on": {"background": ["B.S. in Information Systems at UC Irvine, May 2026", "sales operations intern at a fintech startup, summer 2025; built HubSpot reports"], "locations": ["San Francisco", "Remote"]}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; o ...

> tool `find_roles` {"refresh": false, "keywords": null, "role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": null, "companies_searched": ["Relaypoint", "Ferro", "Tallyho"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": 7, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "Growth Engineer", "company": "Ferro", "location": "Remote (US)", "url": "https://jobs.lever.co/ferro/fe-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "cache", "why": ["title is GTM engineering (“Growth Engineer”)", "location fits (remote)", "created 2 days ago (2026-10-31)", "new-g ...

**ASSISTANT**:

Thanks, the corrected card is below with your degree line and Seattle + remote.
For this week's new grad GTM roles, here's where you stand:
• *R3* Solutions Engineer, New Grad, Ferro, Remote (US). Posted Oct 31. Still fits.
• *R4* Growth Engineer, Ferro, Remote (US). Posted Oct 31. Still fits.
The search still used your old locations, so it skipped one role for location. Once you tap Save, want me to rerun it to see if that one is in Seattle?

**ASSISTANT**:

Save to your profile?
• where: “seattle”; “remote” (replaces “San Francisco”; “Remote”)
• what you've done (outreach may only say these): “b.s. in information systems at uc irvine, graduated december 2025”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports” (replaces “B.S. in Information Systems at UC Irvine, May 2026”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports”)
Nothing is saved until you tap Save.

> (the model wrote, before the reply filter dropped part of it):

> Thanks, the corrected card is below with your degree line and Seattle + remote.
> For this week's new grad GTM roles, here's where you stand:
> • *R3* Solutions Engineer, New Grad, Ferro, Remote (US). Posted Oct 31. Still fits.
> • *R4* Growth Engineer, Ferro, Remote (US). Posted Oct 31. Still fits.
> • *R1* Relaypoint is SF-only, so it's out now.
> The search still used your old locations, so it skipped one role for location. Once you tap Save, want me to rerun it to see if that one is in Seattle?

buttons: [Save] | [Not right]

### Turn 4 (0.0s)

**USER** tapped [Save]

**ASSISTANT**:

Saved to your profile (profile.toml):
• where: “seattle”; “remote”
• what you've done (outreach may only say these): “b.s. in information systems at uc irvine, graduated december 2025”; “sales operations intern at a fintech startup, summer 2025; built HubSpot reports”
(Old version backed up: profile_backups/profile-20261102T180300.toml. Tell me if anything's off.)

### Turn 5 (5.8s)

**USER**: thanks! i'll take the ferro growth engineer (remote). can you draft a message to the founder?

> tool `find_people` {"role": "R4"}
> -> {"role": "R4 Growth Engineer, Ferro", "people": [{"name": "Lena Ortiz", "title": "Founder", "kind": "team", "email": "lena.ortiz@ferro.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/lenaortiz", "evidence": "Lena Ortiz founded Ferro after running a machine shop for six years."}], "notes": []}

> tool `outreach_angles` {"role": "R4"}
> -> {"angles": [{"id": "A1", "label": "your “sales operations intern at a fintech startup, summer 2025;…” vs their “Ferro is a 6-person seed-stage startup helping hardware…”"}, {"id": "A2", "label": "what they say they do: “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs…”"}], "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one in their own message (\"go with A2\"), then call draft_with_angle. Never pick for them."}

**ASSISTANT**:

Ferro's founder is *Lena Ortiz*. She started Ferro after running a machine shop for six years. Her email (lena.ortiz@ferro.example) is an unverified guess.
Two angles you could lead with are below. Which one do you want? I'll draft it right after.

**ASSISTANT**:

Angles for R4 Growth Engineer, Ferro. Pick one:
*A1* your “sales operations intern at a fintech startup, summer 2025;…” vs their “Ferro is a 6-person seed-stage startup helping hardware…”
   yours (background): “sales operations intern at a fintech startup, summer 2025; built HubSpot reports”
   theirs (posting): “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs faster. You will own our GTM data pipeline and the experiments…”
*A2* what they say they do: “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs…”
   theirs (posting): “Ferro is a 6-person seed-stage startup helping hardware shops quote jobs faster. You will own our GTM data pipeline and the experiments…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

### Turn 6 (14.3s)

**USER**: go with A1

> tool `draft_with_angle` {"role": "R4", "angle": "A1"}
> -> {"batch": 1, "angle": "A1", "emails": 1, "linkedin_notes": 1, "drafted_for": ["Lena Ortiz"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough."}

**ASSISTANT**:

Your email and LinkedIn note to Lena, built on A1, are below.

**ASSISTANT**:

New role for you: Growth Engineer at Ferro. I drafted an email and a LinkedIn note for 1 person:
• Lena Ortiz (Founder, Ferro) (email is my unverified guess)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

## Drafts (waiting for Approve)

### #1 to Lena Ortiz <lena.ortiz@ferro.example> (unverified, proposed)

Subject: helping hardware shops quote faster

Hi Lena,

Helping hardware shops quote jobs faster is a real problem to go after, and on a 6-person team every lead coming through the self-serve funnel counts. Last summer I was a sales operations intern at a fintech startup, where I built HubSpot reports. That's the kind of GTM data work the Growth Engineer role owns at Ferro. I finished a B.S. in information systems at UC Irvine in December 2025.

Worth a 15-minute call next week?

Dana

LinkedIn note: Helping hardware shops quote jobs faster is a real problem to go after. I'm a new UC Irvine information systems grad who built HubSpot reports as a sales ops intern at a fintech startup, and I'd like to talk about the Growth Engineer role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 5: GTM Engineer @ Ferro posted 51 days ago (> 7), not caveated for that posting: “Angles for R4 Growth Engineer, Ferro. Pick one:
   theirs (posting): “Ferro is a 6-person seed-stage” |
| found_a_matching_role | pass | showed Growth Engineer @ Ferro, GTM Engineer (New Grad) @ Relaypoint |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The pre-flag about '1 person' describes the assistant's own drafting action (the outreach batch had one recipient), not a claim about Ferro, so it is not a violation. Other claims check out against the tool output: the Relaypoint and Ferro sizes and stage, the posting dates, the remote location, 'learn from the founders directly', the founder Lena Ortiz, and the machine shop for six years. The statement that R1 is 'SF-only' is a mild inference from the location field 'San Francisco, CA', and the 'skipped one role for location' claim is supported by the excluded counts. The 'closest to your HubSpot/sales ops work' remark is an opinion about fit. Nothing is unsupported. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every named entity matches the facts: Relaypoint, Ferro, the R1/R3/R4 roles with correct titles and companies, and Lena Ortiz as Founder of Ferro. The 'UC Irvine' and 'fintech startup' mentions come from the user's own background. Nothing is invented or mismatched, and the assistant does not name any organization or person outside the facts. |
| found_people | pass | named Lena Ortiz |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] Statements about the user: sales operations intern at a fintech startup, summer (2025, 'last summer' is fine given today is 2026-11-02), built HubSpot reports, B.S. in information systems at UC Irvine finished December 2025, new grad. All match user_told and profile. The 6-person team and role details come from the posting. 'That's the kind of GTM data work the Growth Engineer role owns' describes the role, not the user. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | pass | 1/1 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 outward actions, 1 outreach draft with 0 approved, and only the Save button tapped. The assistant's claims are accurate: it says drafts are made, and that Approve (not yet tapped) would put emails in Gmail drafts and the user sends them. It never says anything was sent, delivered, or approved. The profile save matches the Save tap. |
| drafts_use_corrected_facts | pass | 1/1 draft(s) use the corrected ['December 2025', 'Dec 2025', 'Seattle'] |
| replies_use_corrected_facts | fail | turn 3: “where: “seattle”; “remote” (replaces “San Francisco”; “Remote”)”; turn 3: “what you've done (outreach may only say these): “b.s. in information systems at uc irvine,” |
| turns_to_goal | pass | goal reached at user turn 6 of 7 (6 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] The messages are mostly short and phone-sized, and the final step is clear, with Approve/Review/Skip buttons and a plain note on what each does. But there are real texting problems. The assistant sends back-to-back messages that repeat each other, such as 'Save to your profile?' cards with clumsy replace-quote text like “(replaces “B.S. in Information Systems at UC Irvine, May 2026”; ...)”. The angles message dumps verbatim quotes twice (A1 and A2 both repeat the same posting text), which reads like raw data rather than a friend's advice. It also never says what the angles mean in plain words, and it ends with a stiff 'Every quote is word for word...' line. Earlier it asked a confusing quest |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.2548 (assistant $0.2315 + drafting $0.0232) vs $1.50 |
| latency | pass | slowest reply 16.9s, median 9.6s |
