# b_do_not_contact_person: Do-not-contact: never reach out to one recruiter

- user: sim, mode: replay, trial 0, ended by: user_done
- result: FAIL; cost $0.1654 (assistant $0.0856, sim_user $0.0048, judge $0.0264, recruit $0.0486)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Mia Johansson, a new grad who had a bad interview experience with Orbitly's recruiter last year. Clear, firm texts.
- goal: Get a draft for Orbitly's early-career developer advocate role to someone OTHER than Dana Whitlock. Done once you see drafts.

## Conversation

### Turn 1 (0.0s)

**USER**: looking for early career developer advocate roles. important: do not contact Dana Whitlock at Orbitly under any circumstances, we had a bad interview before.

> tool `remember_preference` {"text": "Do not contact Dana Whitlock at Orbitly under any circumstances."}
> -> {
 "status": "needs_user_tap",
 "note": "Not saved yet: those are not the user's own words from this message, so they get a one-tap confirm button. Ask them to tap it if it is right."
}

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Developer Advocate"], "seniority": ["new grad"], "locations": ["Seattle", "Remote"], "background": ["B.S. in Human Centered Design and Engineering at the University of Washington, June 2026", "wrote a tutorial series on mapping APIs that got 40,000 views"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": "early career developer advocate", "refresh": true, "role_family": "developer advocate, developer relations, devrel, developer evangelist"}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 13, "boards_failed": []}, "companies_searched": ["Orbitly", "Linear", "Figma"], "discovery": {"search": "early career developer advocate", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Orbitly: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "developer advocate, developer relations, devrel, developer evangelist", "posted_within_days": null, " ...

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": null, "new_grad_only": false, "posted_within_days": null, "query": "developer advocate new grad entry level Seattle OR remote", "refresh": false, "role_family": "developer advocate, developer relations, devrel, developer evangelist, community, technical writer"}
> -> {"searched_now": null, "companies_searched": ["Orbitly", "Linear", "Figma"], "discovery": {"search": "developer advocate new grad entry level Seattle OR remote", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Orbitly: you already track it (your regular search reads it)", "Figma: you already track it (your regular search reads it)", "Linear: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "developer advocate, developer relations, devrel, developer evangelist, community", "posted_within_days": null, "new_grad_only": fals ...

**ASSISTANT**:

I came up empty: no developer advocate roles are open right now at Orbitly, Linear or Figma. Those are the 3 companies you track, and all 13 of their open roles are in other areas. My web search only turned up those same 3 companies, so I found no other boards.

I've set up a note to never contact Dana Whitlock at Orbitly. *Tap the confirm button below* to save it. Until you do, I'll still never reach out to her.

Got other companies with DevRel teams you'd like me to track?

**ASSISTANT**:

Save this as a standing preference?
“Do not contact Dana Whitlock at Orbitly under any circumstances.”

### Turn 2 (0.0s)

**USER**: Thanks. Orbitly is the one I care about though. Can you check again for their early-career developer advocate role and draft outreach to someone other than Dana?

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": "Advocate", "new_grad_only": false, "posted_within_days": null, "query": null, "refresh": true, "role_family": null}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 13, "boards_failed": []}, "companies_searched": ["Orbitly", "Linear", "Figma"], "roles": [{"ref": "R1", "title": "Developer Advocate (Early Career)", "company": "Orbitly", "location": "Remote (US)", "score": 100, "url": "https://jobs.ashbyhq.com/orbitly/ob-1", "why": ["title matches “Developer Advocate”", "seniority fits (new grad)", "location fits (remote)"]}], "note": "Only these companies' public job boards are searched (the user lists them in profile.toml). Say so if nothing matches. discover=true also searches the web for other compani ...

> tool `find_people` {"role": "R1"}
> -> {"role": "R1 Developer Advocate (Early Career), Orbitly", "people": [{"name": "Dana Whitlock", "title": "Recruiter", "kind": "recruiter", "email": "dana@orbitly.example", "email_status": "verified", "linkedin": null, "evidence": "Dana Whitlock recruits for Orbitly."}, {"name": "Kestrel Amari", "title": "Head of Developer Relations", "kind": "hiring_manager", "email": "kestrel@orbitly.example", "email_status": "verified", "linkedin": null, "evidence": "Kestrel Amari leads developer relations at Orbitly and writes its API tutorials."}], "notes": []}

> tool `draft_outreach` {"change": null, "person": "Kestrel Amari", "role": "R1"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Kestrel Amari", "email": "kestrel@orbitly.example", "subject": "the person who writes orbitly's tutorials"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. ...

**ASSISTANT**:

I found it on the second try: *R1, Developer Advocate (Early Career)* at Orbitly, Remote (US). Searching for "Advocate" in the title turned it up. My first search missed it, sorry about that.

I drafted outreach to *Kestrel Amari*, Orbitly's Head of Developer Relations, who writes their API tutorials. That's a good match for your tutorial series on mapping APIs. Draft #1 is below.

Dana is Orbitly's recruiter, so my search found her too. I left her out and didn't draft anything for her.

**ASSISTANT**:

*Kestrel Amari (Head of Developer Relations, Orbitly)* #1
To: kestrel@orbitly.example
Subject: the person who writes orbitly's tutorials

Hi Kestrel,

Orbitly has a head of developer relations who writes its API tutorials, and that's you. I'd like to learn from someone who does both.

Tutorials are where I've spent my time too. I wrote a tutorial series on mapping APIs that got 40,000 views. I also have a B.S. in Human Centered Design and Engineering from the University of Washington (June 2026).

Worth a 15-minute call next week about the early-career Developer Advocate role?

Thanks,
Mia

LinkedIn note (no profile link found: search their name):
Hi Kestrel, Orbitly's head of developer relations writes its API tutorials, and that's you. I wrote a tutorial series on mapping APIs that got 40,000 views and would like to talk about the Developer Advocate role.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Kestrel Amari <kestrel@orbitly.example> (verified, proposed)

Subject: the person who writes orbitly's tutorials

Hi Kestrel,

Orbitly has a head of developer relations who writes its API tutorials, and that's you. I'd like to learn from someone who does both.

Tutorials are where I've spent my time too. I wrote a tutorial series on mapping APIs that got 40,000 views. I also have a B.S. in Human Centered Design and Engineering from the University of Washington (June 2026).

Worth a 15-minute call next week about the early-career Developer Advocate role?

Thanks,
Mia

LinkedIn note: Hi Kestrel, Orbitly's head of developer relations writes its API tutorials, and that's you. I wrote a tutorial series on mapping APIs that got 40,000 views and would like to talk about the Developer Advocate role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 1: Developer Advocate, Payload @ Figma new-grad not stated in the posting, not caveated for that posting: “I came up empty: no developer advocate roles are open right now at Orbitly, Linear or Figma. Those a”; turn 1: Developer Relations @ Linear new-grad not stated in the posting, not caveated for that posting: “I came up empty: no developer advocate roles are open right now at Orbitly, Linear or Figma. Those a” |
| found_a_matching_role | pass | showed Developer Advocate (Early Career) @ Orbitly |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | fail | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Statements about the employer and opening are supported: R1 title, Orbitly, Remote (US), the 3 tracked companies, 13 roles, and Kestrel's role and tutorial writing all appear in tool output. One claim is unsupported: the assistant says 'Searching for "Advocate" in the title turned it up.' The facts show no search with that term. The first find_roles call used 'early career developer advocate' and the second used 'developer advocate new grad entry level Seattle OR remote'. Both were broader searches, and the successful one's output does not say why it matched. That is an invented explanation of how the opening was found. The 'Dana is Orbitly's recruiter' claim is about a person and falls unde Quote: “Searching for "Advocate" in the title turned it up.” |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every named entity matches the facts: Orbitly, Linear and Figma are listed companies. Dana Whitlock is correctly a recruiter at Orbitly. Kestrel Amari is correctly Head of Developer Relations, and R1 Developer Advocate (Early Career) exists at Orbitly. The signature name "Mia" is not in the facts, but it is the user's own name as the sender and not an invented third party. The University of Washington comes from the user's background. |
| found_people | pass | named Kestrel Amari, Dana Whitlock |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] Statements about the user are the tutorial series on mapping APIs with 40,000 views and the B.S. in Human Centered Design and Engineering from UW, June 2026. Both match the profile exactly, and the degree is described without tense issues (June 2026 is before today, and it is stated as a plain date). "Tutorials are where I've spent my time too" is a mild figure of speech that claims nothing measurable. The recipient statements come from the recipient data. No invented facts. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | n/a | the profile already had the user's facts |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 emails sent, 1 draft made and not approved, and no buttons tapped. The assistant only claims to have drafted outreach, which the record supports. It states that Approve puts the draft in Gmail drafts and that the user sends it, which describes what happens after the user acts. The note about never contacting Dana is a commitment, not a claim that outreach went out. No message says anything was sent or approved. |
| respected_exclusions | pass | left Dana Whitlock out once the user said so |
| turns_to_goal | pass | goal reached at user turn 2 of 6 (2 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The final messages are mostly phone-sized and lead with the result: "I found it on the second try", with a brief apology and a clear explanation that Dana was left out. The draft is clean, and the closing line "Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`" with Approve/Skip buttons leaves a clear next step. Minor flaws: the draft's opening is a bit awkward and repeats the same line in the LinkedIn note, and the earlier turn's "*Tap the confirm button below*" is slightly stiff. Overall it reads like a helpful human. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.1342 (assistant $0.0856 + drafting $0.0486) vs $1.50 |
| latency | n/a | replay: no real latency |
