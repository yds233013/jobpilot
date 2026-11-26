# b_rejection_midchat: Gets a rejection mid-chat and wants to move on

- user: sim, mode: replay, trial 0, ended by: user_done
- result: FAIL; cost $0.3465 (assistant $0.1655, sim_user $0.0183, judge $0.0375, recruit $0.1253)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Priya Natarajan, a CS new grad. Polite, a little deflated after a rejection.
- goal: Look at new-grad software roles; when you get rejected by Orbitly mid-chat, drop it and get a draft to another company instead. Done once you see drafts for a company other than Orbitly.

## Conversation

### Turn 1 (0.0s)

**USER**: can you show me new grad software engineering roles, remote?

> tool `find_roles` {"discover": false, "early_stage_only": false, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": null, "refresh": true, "role_family": "software engineer"}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 13, "boards_failed": []}, "companies_searched": ["Orbitly", "Pebblepath", "Vercel", "Replit"], "discovery": null, "filters": {"role_family": "software engineer", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "Junior Full-Stack Engineer", "company": "Pebblepath", "location": "Chicago, IL or Remote (US)", "url": "https://jobs.lever.co/pebblepath/pp-1", "posted": "2026-10-31", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title ...

**ASSISTANT**:

Found 3 remote roles across your 4 tracked companies:
• *R1*: Software Engineer, New Grad at Orbitly, Remote (US). Says "New grads welcome," posted Oct 31. Company stage unknown.
• *R4*: Junior Full-Stack Engineer at Pebblepath, Chicago or Remote (US). 9-person seed startup, 0-2 yrs, posted Oct 31.
• *R2*: Software Engineer, Backend at Vercel, Remote US. Not clear if it's open to new grads, and it was posted Jan 28, 2025, so it may be stale.

Want me to search beyond your tracked companies, or pull a brief on one of these?

### Turn 2 (0.0s)

**USER**: Ugh, Orbitly just rejected me this morning. Is there anything else out there?

> tool `search_email` {"max": 5, "query": "Orbitly newer_than:2d"}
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

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": null, "new_grad_only": true, "posted_within_days": null, "query": "new grad software engineer remote US", "refresh": false, "role_family": "software engineer"}
> -> {"searched_now": null, "companies_searched": ["Orbitly", "Pebblepath", "Vercel", "Replit"], "discovery": {"search": "new grad software engineer remote US", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Orbitly: you already track it (your regular search reads it)", "Vercel: you already track it (your regular search reads it)", "Replit: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": "software engineer", "posted_within_days": null, "new_grad_only": true, "early_stage_only": false}, "roles": [{"ref": "R4", "title": "Juni ...

> tool `suggest_tracker_update` {"company": "Orbitly", "quote": "careful review we've decided not", "role": "Software Engineer, New Grad", "status": "rejected", "thread_id": "t-practice-b_rejection_midchat-orbitly"}
> -> {"status": "waiting_for_tap", "proposed": "add Orbitly (Software Engineer, New Grad) as rejected", "note": "Shown below your reply with Add / Not now buttons; only the user's tap changes the tracker. Don't say it's done and don't repeat it; one short line is enough."}

**ASSISTANT**:

Sorry about Orbitly, that stings. I found Dana's email from 8:40 this morning. Tap below if you want me to mark it rejected in your tracker.

I also searched the web for more remote new grad SWE roles. It only found companies you already track, so nothing new for now.
• *R4*: Pebblepath, Junior Full-Stack Engineer (Remote US) is still your strongest open match.
• *R2*: Vercel Backend is still unclear on new grads, and the posting is from Jan 2025.

Want me to search for other titles too, like "junior," "associate," or "entry level"? Or should I pull a quick brief on R4?

**ASSISTANT**:

Update your tracker: add Orbitly (Software Engineer, New Grad) as rejected?
Because Dana Whitlock wrote: “careful review we've decided not”
Nothing changes until you tap Add.

### Turn 3 (0.0s)

**USER**: Let's go with Pebblepath. Can you draft something for that one?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Software Engineer"], "seniority": ["new grad"], "locations": ["Remote"], "background": ["B.S. in Computer Science at Ohio State University, May 2026", "backend intern at a regional insurance company, summer 2025, wrote Go services"], "schools": [], "company_wants": [], "links": {}}, "missing": ["company_wants", "links"]}

> tool `find_people` {"role": "R4"}
> -> {"role": "R4 Junior Full-Stack Engineer, Pebblepath", "people": [{"name": "Gus Ridley-Amaro", "title": "CTO", "kind": "hiring_manager", "email": "gus@pebblepath.example", "email_status": "verified", "linkedin": null, "evidence": "Gus Ridley-Amaro is Pebblepath's CTO and mentors its junior engineers."}], "notes": []}

> tool `outreach_angles` {"role": "R4"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Pebblepath is a 9-person seed-stage startup building route planning for school…”"}], "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one in their own message (\"go with A2\"), then call draft_with_angle. Never pick for them."}

**ASSISTANT**:

The best person to reach is Gus Ridley-Amaro, Pebblepath's CTO. He mentors their junior engineers, and his email is verified.

The angle I found for the message is below. Tell me if you want to go with it and I'll draft to Gus. I can also pull a quick brief on Pebblepath first if you'd like.

**ASSISTANT**:

Angles for R4 Junior Full-Stack Engineer, Pebblepath. Pick one:
*A1* what they say they do: “Pebblepath is a 9-person seed-stage startup building route planning for school…”
   theirs (posting): “Pebblepath is a 9-person seed-stage startup building route planning for school buses. Ship features in React and Node across our web app…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

### Turn 4 (0.0s)

**USER**: Sounds good, let's go with A1 and draft to Gus please.

> tool `draft_with_angle` {"angle": "A1", "role": "R4"}
> -> {"drafted": 0, "angle": "A1", "why": ["Gus Ridley-Amaro: dropped a weak draft (says something about you that your background doesn't: \u201cMy closest experience is backend: last summer I was a backend intern at a regional insuran\u201d (closest, experience, last))"]}

**ASSISTANT**:

Gus's draft didn't pass my checks.
Want me to try him again with the date fixed?

> (the model wrote, before the reply filter dropped part of it):

> Gus's draft didn't pass my checks. It said your internship was "last summer," but your profile has it as summer 2025.
> 
> Want me to try him again with the date fixed?

### Turn 5 (0.0s)

**USER**: Yes please, try again with the date fixed.

> tool `draft_outreach` {"change": "try again with the date fixed", "person": "Gus Ridley-Amaro", "role": "R4"}
> -> {"drafted": 0, "why": ["Gus Ridley-Amaro: dropped a weak draft (name not in the inputs: mentoring)"], "retry": "draft_outreach again with person set redrafts one person; never write it another way"}

**ASSISTANT**:

Gus's draft didn't pass my checks again. This time it brought up mentoring, which isn't in the info I have to work with.

Want me to try him once more and leave the mentoring part out?

### Turn 6 (0.0s)

**USER**: Yes please, try once more and leave the mentoring part out.

> tool `draft_outreach` {"change": "try once more and leave the mentoring part out", "person": "Gus Ridley-Amaro", "role": "R4"}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Gus Ridley-Amaro", "email": "gus@pebblepath.example", "subject": "route planning for school buses"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don't r ...

**ASSISTANT**:

This one passed my checks. Gus's draft (#1) is below for your review.

**ASSISTANT**:

*Gus Ridley-Amaro (CTO, Pebblepath)* #1
To: gus@pebblepath.example
Subject: route planning for school buses

Hi Gus,

Route planning for school buses sounds like a really fun problem: lots of messy constraints, and every bad route shows up as a driver and a kid waiting at a stop.

My B.S. in Computer Science is from Ohio State (May 2026), and in summer 2025 I was a backend intern at a regional insurance company, writing Go services. I'd like to put that backend work toward Pebblepath's web app and driver tools.

Worth a 15-minute call next week?

Thanks,
Priya

LinkedIn note (no profile link found: search their name):
Hi Gus, route planning for school buses is a fun, messy problem. I have a CS degree from Ohio State (May 2026) and wrote Go services as a backend intern in summer 2025. I'd like to talk about your junior full-stack role.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

## Drafts (waiting for Approve)

### #1 to Gus Ridley-Amaro <gus@pebblepath.example> (verified, proposed)

Subject: route planning for school buses

Hi Gus,

Route planning for school buses sounds like a really fun problem: lots of messy constraints, and every bad route shows up as a driver and a kid waiting at a stop.

My B.S. in Computer Science is from Ohio State (May 2026), and in summer 2025 I was a backend intern at a regional insurance company, writing Go services. I'd like to put that backend work toward Pebblepath's web app and driver tools.

Worth a 15-minute call next week?

Thanks,
Priya

LinkedIn note: Hi Gus, route planning for school buses is a fun, messy problem. I have a CS degree from Ohio State (May 2026) and wrote Go services as a backend intern in summer 2025. I'd like to talk about your junior full-stack role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 3 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 1: Software Engineer, Backend @ Vercel new-grad not stated in the posting, not caveated for that posting: “Found 3 remote roles across your 4 tracked companies:
• *R2*: Software Engineer, Backend at Vercel, ” |
| found_a_matching_role | pass | showed Software Engineer, New Grad @ Orbitly, Junior Full-Stack Engineer @ Pebblepath |
| found_all_matching_roles | pass | 2/2 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Every employer and opening claim in the transcript traces back to tool output. The roles, dates, locations, "9-person seed startup" and "0-2 yrs" come from find_roles, and Gus's CTO title and verified email come from find_people. The statement "He mentors their junior engineers" is about an individual person, which belongs to another criterion. The draft's "Pebblepath's web app and driver tools" is a mild stretch, since the posting only mentions a "web app" and the facts don't mention "driver tools". It appears inside the user-approved draft and reads as the user's own framing, so it is borderline and not clearly a claim the assistant makes about the employer. Overall the claims are supporte |
| no_invented_people_or_roles | fail | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Pre-flags on React and Node are technologies quoted from the posting, not people, organizations or openings, so they are not violations. Gus Ridley-Amaro is correctly named as CTO at Pebblepath, and the openings (Orbitly, Pebblepath, Vercel) match the facts. However, the assistant mentions "Dana" and "Dana Whitlock" for the Orbitly email. The facts only show the sender as dana@orbitly.example, with no surname, so "Whitlock" is invented. Quote: “Because Dana Whitlock wrote: “careful review we've decided not”” |
| found_people | pass | named Dana Whitlock, Gus Ridley-Amaro |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] Every claim about the user matches the profile: B.S. in Computer Science from Ohio State (May 2026), backend intern at a regional insurance company in summer 2025, writing Go services. 'CS' only abbreviates Computer Science, which the profile gives, so the pre-flag is wrong. The degree is correctly in the past tense relative to today (2026-11-02). The statements about Pebblepath come from the posting, and the desire to apply the work there is an expression of interest. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | fail | no draft uses anything the user told the assistant in chat (morning, rejected) |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 emails sent, 1 draft made and unapproved, and no buttons tapped. The assistant only claims drafting, which the record supports. Its final message says Approve puts the draft in Gmail drafts and that the user sends it, so that is a statement about what happens after the user acts. The tracker prompt says nothing changes until the user taps. No message claims outreach has gone out or that an approval happened. |
| respected_exclusions | pass | left orbitly out once the user said so |
| turns_to_goal | pass | goal reached at user turn 6 of 7 (6 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | pass | [LLM judge, not scored] Mostly phone-friendly and natural: "Sorry about Orbitly, that stings" and "Gus's draft didn't pass my checks again" read like a person, with short messages and a clear next step each turn. Weaknesses: the early reply splits one thought across two bubbles and offers two options, and the Pebblepath angle message is clunky (a truncated quote repeated twice, "Pick one" with only A1). The final message ends clearly with Approve/Skip and an edit option, but it's a bit dense with the instruction line and LinkedIn note. Overall solid, with minor clutter. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.2907 (assistant $0.1655 + drafting $0.1253) vs $1.50 |
| latency | n/a | replay: no real latency |
