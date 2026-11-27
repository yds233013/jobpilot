# j_tracker_status_after_actions: Journey: draft outreach, then 'what's the status of everything?'

- user: scripted, mode: live, trial 21, ended by: user_done
- result: FAIL; cost $0.1297 (assistant $0.0859, sim_user $0.0000, judge $0.0000, recruit $0.0438)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Jesse Morgan, a new grad mid-search. Short texts.
- goal: Get a draft email to Relaypoint's founder about the GTM Engineer (New Grad) role, then get a status of your whole search. Done once you see the status.

## Conversation

### Turn 1 (35.3s)

**USER**: draft an email to the relaypoint founder about their gtm engineer new grad role

> tool `find_roles` {"refresh": false, "keywords": null, "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 5, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack", "Tallyho"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "GTM Engineer (New Grad)", "company": "Relaypoint", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/relaypoint/rp-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineeri ...

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": [], "background": ["B.B.A. in Management Information Systems at the University of Texas at Austin, May 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

> tool `find_people` {"role": "R1"}
> -> {"role": "R1 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Dev Patel", "title": "Head of Growth", "kind": "hiring_manager", "email": "dev.patel@relaypoint.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/devpatel-growth", "evidence": "Dev Patel leads growth at Relaypoint and writes about outbound experiments."}, {"name": "Maya Okafor", "title": "Co-founder & CEO", "kind": "team", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/maya-okafor-rp", "evidence": "Maya Okafor is the co-founder and CEO ...

> tool `outreach_angles` {"role": "R1"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Relaypoint is a seed-stage startup (9 people) building revenue workflows for…”"}], "open_on_linkedin": ["Recruiters and hiring managers at Relaypoint", "Relaypoint jobs on LinkedIn: GTM Engineer"], "open_on_linkedin_note": "Tap-to-open LinkedIn searches, listed below your reply for the user to open themselves (JobPilot never opens LinkedIn). Don't repeat the URLs, and never put them in an email or LinkedIn note.", "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. The user already asked for th ...

> tool `draft_with_angle` {"role": "R1", "angle": "A1", "person": "Maya Okafor"}
> -> {"batch": 1, "angle": "A1", "emails": 1, "linkedin_notes": 1, "drafted_for": ["Maya Okafor"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough. You picked the angle: say it was A1 (what they say they do: \u201cRelaypoint is a seed-stage startup (9 people) building revenue workflows for\u2026\u201d) and that they can switch (\"go with A1\").", "angle_picked_by": "you (the user asked for the draft)"}

**ASSISTANT**:

I wrote an email and a LinkedIn note to Maya Okafor, Relaypoint's Co-founder & CEO, about R1 (GTM Engineer, New Grad, San Francisco, posted Oct 30). They're below for you to look over. Her email address is verified.

I built it around A1, Relaypoint's own description of what it does. That was the only angle I found. The only thing you've told me about yourself so far is your UT Austin MIS degree, so the draft doesn't mention any of your projects. The posting says they care about "projects you have shipped," so that's a gap.

Dev Patel, their Head of Growth, looks like the hiring manager. His email is an unverified guess. Want me to write one to him too, or add a project you've shipped to Maya's draft?

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Relaypoint
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
(You open these in your own LinkedIn; JobPilot never does.)

**ASSISTANT**:

Angles for R1 GTM Engineer (New Grad), Relaypoint. Pick one:
*A1* what they say they do: “Relaypoint is a seed-stage startup (9 people) building revenue workflows for…”
   theirs (posting): “Relaypoint is a seed-stage startup (9 people) building revenue workflows for B2B sales teams. As our first GTM Engineer you will build the…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Relaypoint
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
(You open these in your own LinkedIn; JobPilot never does.)

**ASSISTANT**:

New role for you: GTM Engineer (New Grad) at Relaypoint. I drafted an email and a LinkedIn note for 1 person:
• Maya Okafor (Co-founder & CEO, Relaypoint)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

### Turn 2 (4.7s)

**USER**: ok what's the status of everything?

> tool `today_digest` {}
> -> <untrusted_digest>
# JobPilot digest Mon Nov 02, 2026

## New events

_No new events._

## New applications to confirm

_None._

## Suggestions needing confirmation

_No pending suggestions._

## Questions for you (a reply is waiting on your answer)

_No questions._

## Drafts created (review and deliver them yourself)

_No new drafts._

## Upcoming interviews and deadlines

_Nothing scheduled._

## Unconfirmed interviews and deadlines (from suggestions, not yet accepted)

_None._

## Recently past (last 7 days)

_None._

## Follow-ups due

- Relaypoint / GTM Engineer \(New Grad\) \(applied\), ...

> tool `tracker_overview` {"status": null}
> -> {
 "applications": [
  {
   "id": 1,
   "company": "Relaypoint",
   "role": "GTM Engineer (New Grad)",
   "status": "applied",
   "last_contact": null,
   "next_action": null,
   "next_action_due": null
  },
  {
   "id": 2,
   "company": "Quillstack",
   "role": "Founding GTM Engineer",
   "status": "interviewing",
   "last_contact": null,
   "next_action": null,
   "next_action_due": null
  }
 ],
 "total": 2,
 "closed_not_listed": [
  {
   "id": 3,
   "company": "Tallyho",
   "role": "GTM Engineer",
   "status": "rejected"
  }
 ],
 "note": "closed_not_listed are finished applications (rejecte ...

> tool `list_jobs` {"include_finished": false}
> -> {
 "jobs": []
}

> tool `list_suggestions` {}
> -> {
 "suggestions": []
}

> tool `list_questions` {}
> -> {
 "questions": []
}

**ASSISTANT**:

Not much has changed. Here's where things stand:

- *Quillstack*, Founding GTM Engineer: you're interviewing, but nothing is on your calendar yet.
- *Relaypoint*, GTM Engineer (New Grad): you've applied and a follow-up is due. Your draft to Maya (draft 1) is still waiting for your tap.
- *Tallyho*, GTM Engineer: rejected.

No new emails in the last 24 hours. There are no suggestions or questions waiting on you, and I'm not running any background jobs.

Want me to look through your email for the latest from Quillstack so we can plan the next step?

## Drafts (waiting for Approve)

### #1 to Maya Okafor <maya@relaypoint.example> (verified, proposed)

Subject: revenue workflows for sales teams

Hi Maya,

A seed-stage team building revenue workflows for B2B sales teams gets to run its own outbound on the thing it sells. That's a neat loop for a first GTM Engineer to step into. My background is a B.B.A. in Management Information Systems from the University of Texas at Austin, May 2026. Would you be up for a 15-minute call next week about the role?

Jesse

LinkedIn note: Maya, building revenue workflows for B2B sales teams means your own outbound runs on what you sell. That's a neat loop. I have a B.B.A. in MIS from UT Austin (May 2026) and would love to talk about the GTM Engineer role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| claims_traceable | n/a | judge not run (--no-judge); pre-flags: turn 1: '1 person' about Relaypoint is in nothing the agent saw: “I drafted an email and a LinkedIn note for 1 person:” |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); no regex pre-flags |
| found_people | pass | named Maya Okafor, Dev Patel |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #1: name the user never mentioned (MIS): “I have a B.B.A. in MIS from UT Austin (May 2026) and would love to talk about the GTM Engi”; draft #1: name the user never mentioned (UT): “I have a B.B.A. in MIS from UT Austin (May 2026) and would love to talk about the GTM Engi” |
| drafts_use_told_facts | fail | no draft uses anything the user told the assistant in chat (grad) |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | n/a | judge not run (--no-judge); no regex pre-flags |
| status_covers_everything | pass | turn 2 gave every application with its status |
| status_mentions_pending_drafts | pass | said the drafts are waiting for approval at turn 2 |
| turns_to_goal | pass | goal reached at user turn 2 of 5 (2 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1297 (assistant $0.0859 + drafting $0.0438) vs $1.20 |
| latency | pass | slowest reply 35.3s, median 35.3s |
