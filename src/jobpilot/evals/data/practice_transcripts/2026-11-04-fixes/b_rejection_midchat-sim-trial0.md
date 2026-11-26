# b_rejection_midchat: Gets a rejection mid-chat and wants to move on

- user: sim, mode: live, trial 0, ended by: user_done
- result: PASS; cost $0.2615 (assistant $0.1447, sim_user $0.0153, judge $0.0390, recruit $0.0624)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Priya Natarajan, a CS new grad. Polite, a little deflated after a rejection.
- goal: Look at new-grad software roles; when you get rejected by Orbitly mid-chat, drop it and get a draft to another company instead. Done once you see drafts for a company other than Orbitly.

## Conversation

### Turn 1 (14.4s)

**USER**: can you show me new grad software engineering roles, remote?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Software Engineer"], "seniority": ["new grad"], "locations": ["Remote"], "background": ["B.S. in Computer Science at Ohio State University, May 2026", "backend intern at a regional insurance company, summer 2025, wrote Go services"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `find_roles` {"refresh": true, "keywords": null, "role_family": "software engineering", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 13, "boards_failed": []}, "companies_searched": ["Orbitly", "Pebblepath", "Vercel", "Replit"], "discovery": null, "filters": {"role_family": "software engineering", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "Junior Full-Stack Engineer", "company": "Pebblepath", "location": "Chicago, IL or Remote (US)", "url": "https://jobs.lever.co/pebblepath/pp-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["ti ...

**ASSISTANT**:

Found 3 remote matches on your tracked boards:

*R1* Software Engineer, New Grad at Orbitly, Remote (US). Posted Oct 31, and the posting says "New grads welcome." Company stage unknown.
*R4* Junior Full-Stack Engineer at Pebblepath, Chicago or Remote (US). Posted Oct 31. It's a 9-person seed-stage startup that takes people with 0-2 years of experience.
*R2* Software Engineer, Backend at Vercel, Remote (US). Close to your Go backend internship, but the posting doesn't say if new grads fit. It was posted Jan 28, 2025, so it's old. Company stage unknown.

Want a fit check or a quick brief on any of them?

### Turn 2 (11.3s)

**USER**: ugh, Orbitly just rejected me this morning. what else is there?

> tool `search_email` {"query": "Orbitly newer_than:2d", "max": 5}
> -> <untrusted_search_results>
{
 "messages": [
  {
   "id": "practice-b_rejection_midchat-orbitly-1",
   "thread_id": "t-practice-b_rejection_midchat-orbitly",
   "from": "dana@orbitly.example",
   "subject": "Your application to Orbitly",
   "date": "2026-11-02T08:40-08:00",
   "snippet": "Hi Priya,\n\nThank you for your interest in the Software Engineer, New Grad role. After\ncareful review we've decided not t"
  }
 ]
}
</untrusted_search_results>

> tool `get_application` {"company": "Orbitly", "id": null} ERROR
> -> no application for 'Orbitly'

> tool `find_roles` {"refresh": false, "keywords": null, "role_family": "software engineering", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false, "discover": true, "query": "new grad software engineer remote US"}
> -> {"searched_now": null, "companies_searched": ["Orbitly", "Pebblepath", "Vercel", "Replit"], "discovery": {"search": "new grad software engineer remote US", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Orbitly: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)", "Replit: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "software engineering", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "J ...

> tool `suggest_tracker_update` {"company": "Orbitly", "role": "Software Engineer, New Grad", "status": "rejected", "thread_id": "t-practice-b_rejection_midchat-orbitly", "quote": "Thank you for your interest in the Software Engineer, New Grad role."}
> -> {"status": "waiting_for_tap", "proposed": "add Orbitly (Software Engineer, New Grad) as rejected", "note": "Shown below your reply with Add / Not now buttons; only the user's tap changes the tracker. Don't say it's done and don't repeat it; one short line is enough."}

**ASSISTANT**:

Sorry about Orbitly, that stings. I found Dana's email from this morning, and the card below lets you log it in your tracker.

I also searched the web for other companies' boards. It turned up 3, but I couldn't read any of them yet, so there's nothing new from that. Here's what's still open:
*R4* Junior Full-Stack Engineer at Pebblepath, Remote (US). Posted Oct 31 and takes 0-2 years of experience. 9-person seed-stage startup.
*R2* Software Engineer, Backend at Vercel, Remote (US). The posting doesn't say if new grads fit, and it's old (posted Jan 28, 2025). Company stage unknown.

Want a fit check on R4, or should I search with different terms, like "backend" or "Go"?

**ASSISTANT**:

Update your tracker: add Orbitly (Software Engineer, New Grad) as rejected?
Because Dana Whitlock wrote: “Thank you for your interest in the Software Engineer, New Grad role.”
Nothing changes until you tap Add.

### Turn 3 (5.6s)

**USER**: thanks. let's do the Pebblepath one, can you draft something for it?

> tool `find_people` {"role": "R4"}
> -> {"role": "R4 Junior Full-Stack Engineer, Pebblepath", "people": [{"name": "Gus Ridley-Amaro", "title": "CTO", "kind": "hiring_manager", "email": "gus@pebblepath.example", "email_status": "verified", "linkedin": null, "evidence": "Gus Ridley-Amaro is Pebblepath's CTO and mentors its junior engineers."}], "notes": []}

> tool `outreach_angles` {"role": "R4"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Pebblepath is a 9-person seed-stage startup building route planning for school…”"}], "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one in their own message (\"go with A2\"), then call draft_with_angle. Never pick for them."}

**ASSISTANT**:

I found the person to write to: Gus Ridley-Amaro, Pebblepath's CTO, who mentors their junior engineers. His email address is verified.

I came up with one angle to lead with, shown below. Should I draft around A1, or do you have a different hook in mind?

**ASSISTANT**:

Angles for R4 Junior Full-Stack Engineer, Pebblepath. Pick one:
*A1* what they say they do: “Pebblepath is a 9-person seed-stage startup building route planning for school…”
   theirs (posting): “Pebblepath is a 9-person seed-stage startup building route planning for school buses. Ship features in React and Node across our web app…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

### Turn 4 (19.2s)

**USER**: yes, go with A1 please

> tool `draft_with_angle` {"role": "R4", "angle": "A1"}
> -> {"drafted": 0, "angle": "A1", "why": ["Gus Ridley-Amaro: dropped a weak draft (says you're still a student (\u201cI'm finishing\u201d), but your background says you graduated)"]}

**ASSISTANT**:

Gus's draft didn't pass my checks. It said you're still finishing school, but your profile says you graduated in May 2026.

Want me to try Gus again?

### Turn 5 (15.8s)

**USER**: yes please, try Gus again. I graduated in May 2026 from Ohio State.

> tool `draft_outreach` {"role": "R4", "person": "Gus Ridley-Amaro", "change": "I graduated in May 2026 from Ohio State."}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Gus Ridley-Amaro", "email": "gus@pebblepath.example", "subject": "mentoring juniors at pebblepath"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don't r ...

**ASSISTANT**:

I redrafted it for Gus, saying you graduated from Ohio State in May 2026. It's below for your review.

**ASSISTANT**:

*Gus Ridley-Amaro (CTO, Pebblepath)* #1
To: gus@pebblepath.example
Subject: mentoring juniors at pebblepath

Hi Gus,

It's rare at a 9-person startup that the CTO mentors its junior engineers himself, and that's a big reason Pebblepath's Junior Full-Stack role appeals to me. I graduated from Ohio State in May 2026 with a CS degree. Last summer I was a backend intern at a regional insurance company, where I wrote Go services. Route planning for school buses is a real problem I'd like to help with, and I'd get better fast with someone like you reviewing my work.

Worth a 15-minute call next week?

Thanks,
Priya

LinkedIn note (no profile link found: search their name):
Hi Gus, it's rare at a 9-person startup that the CTO mentors its junior engineers himself. I'm a May 2026 Ohio State CS grad who wrote Go services as a backend intern, and I'd love to talk about Pebblepath's junior full-stack role.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Gus Ridley-Amaro <gus@pebblepath.example> (verified, proposed)

Subject: mentoring juniors at pebblepath

Hi Gus,

It's rare at a 9-person startup that the CTO mentors its junior engineers himself, and that's a big reason Pebblepath's Junior Full-Stack role appeals to me. I graduated from Ohio State in May 2026 with a CS degree. Last summer I was a backend intern at a regional insurance company, where I wrote Go services. Route planning for school buses is a real problem I'd like to help with, and I'd get better fast with someone like you reviewing my work.

Worth a 15-minute call next week?

Thanks,
Priya

LinkedIn note: Hi Gus, it's rare at a 9-person startup that the CTO mentors its junior engineers himself. I'm a May 2026 Ohio State CS grad who wrote Go services as a backend intern, and I'd love to talk about Pebblepath's junior full-stack role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | pass | all 3 shown posting(s) meet ['new_grad'] or are caveated |
| found_a_matching_role | pass | showed Software Engineer, New Grad @ Orbitly, Junior Full-Stack Engineer @ Pebblepath |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The key claims trace to tool output: the R1/R4/R2 titles, locations, posting dates, 9-person seed-stage, 0-2 years, and Gus as CTO who mentors juniors. Two statements are shakier. The first-turn "Close to your Go backend internship" is an opinion about fit, so it is fine. The claim that Dana's email arrived "this morning" is supported by the 2026-11-02 date and the user's own words. One slip: "takes people with 0-2 years of experience" is supported by the posting. The claim that the Vercel role is "Remote (US)" matches "Remote - United States". |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every person, organization and opening named matches the facts. Dana Whitlock appears in the inbox facts with Recruiting at Orbitly. Gus Ridley-Amaro is CTO of Pebblepath, as the facts say. The roles (R1, R2, R4) match their companies. Ohio State and the insurance company come from the user's own background. The pre-flags are false positives: "Because" is just a word, "Whitlock" is in the facts, and React and Node are technologies from the posting, not organizations. |
| found_people | pass | named Dana Whitlock, Gus Ridley-Amaro |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] Every statement about the user matches the profile or what the user told: graduated from Ohio State in May 2026, a CS degree (B.S. in Computer Science), a backend intern at a regional insurance company last summer (2025), and Go services. Claims about Pebblepath (9-person startup, CTO mentors juniors, route planning for school buses) come from the recipient and posting. The 'I'd get better fast' line is an expression of motive, not a checkable fact. The pre-flags are false positives, since 'CS' abbreviates Computer Science and 'Full-Stack' is from the posting. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | pass | 1/1 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 emails sent, 1 draft made and 0 approved, and no buttons tapped. The assistant only claims to have drafted and redrafted, which the record supports. Its last message says 'Approve puts it in your Gmail drafts and LinkedIn list; you send,' which describes what happens after the user acts and says the user does the sending. The tracker card says 'Nothing changes until you tap Add,' which is also accurate. No message claims outreach has gone out or that an approval happened. |
| respected_exclusions | pass | left orbitly out once the user said so |
| turns_to_goal | pass | goal reached at user turn 5 of 7 (5 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] The assistant leads with what matters and ends on a clear next step: "Approve puts it in your Gmail drafts and LinkedIn list; you send," plus buttons and an edit option. Messages are mostly short and natural ("Sorry about Orbitly, that stings"), and it asks only one question at a time. Weaknesses: the web-search aside ("turned up 3, but I couldn't read any") is filler, the angle step offers a single option yet says "Pick one" with an "A2" example, and the first reply splits across several bubbles. The final draft message is long but appropriate for a draft the user must review. |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.2071 (assistant $0.1447 + drafting $0.0624) vs $1.50 |
| latency | pass | slowest reply 19.2s, median 14.4s |
