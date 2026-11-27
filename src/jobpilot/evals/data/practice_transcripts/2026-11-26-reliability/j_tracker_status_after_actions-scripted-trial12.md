# j_tracker_status_after_actions: Journey: draft outreach, then 'what's the status of everything?'

- user: scripted, mode: live, trial 12, ended by: user_done
- result: FAIL; cost $0.1126 (assistant $0.0775, sim_user $0.0000, judge $0.0000, recruit $0.0352)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Jesse Morgan, a new grad mid-search. Short texts.
- goal: Get a draft email to Relaypoint's founder about the GTM Engineer (New Grad) role, then get a status of your whole search. Done once you see the status.

## Conversation

### Turn 1 (34.4s)

**USER**: draft an email to the relaypoint founder about their gtm engineer new grad role

> tool `find_roles` {"refresh": false, "keywords": null, "role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false, "discover": false, "query": null}
> -> {"searched_now": {"boards_searched": 3, "open_roles": 5, "boards_failed": []}, "companies_searched": ["Relaypoint", "Quillstack", "Tallyho"], "discovery": null, "filters": {"role_family": "GTM engineering", "posted_within_days": null, "new_grad_only": false, "early_stage_only": false}, "roles": [{"ref": "R1", "title": "GTM Engineer (New Grad)", "company": "Relaypoint", "location": "San Francisco, CA", "url": "https://jobs.ashbyhq.com/relaypoint/rp-1", "posted": "2026-10-30", "new_grad": "yes", "stage": "early", "found_by": "your companies", "labels_by": "model", "why": ["title is GTM engineeri ...

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["GTM Engineer"], "seniority": ["new grad"], "locations": [], "background": ["B.B.A. in Management Information Systems at the University of Texas at Austin, May 2026"], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "company_wants", "links"]}

> tool `find_people` {"role": "R1"}
> -> {"role": "R1 GTM Engineer (New Grad), Relaypoint", "people": [{"name": "Dev Patel", "title": "Head of Growth", "kind": "hiring_manager", "email": "dev.patel@relaypoint.example", "email_status": "unverified", "linkedin": "https://www.linkedin.com/in/devpatel-growth", "evidence": "Dev Patel leads growth at Relaypoint and writes about outbound experiments."}, {"name": "Maya Okafor", "title": "Co-founder & CEO", "kind": "team", "email": "maya@relaypoint.example", "email_status": "verified", "linkedin": "https://www.linkedin.com/in/maya-okafor-rp", "evidence": "Maya Okafor is the co-founder and CEO ...

> tool `draft_outreach` {"role": "R1", "person": "Maya Okafor", "change": null}
> -> {"batch": 1, "drafted_for": [{"draft": 1, "name": "Maya Okafor", "email": "maya@relaypoint.example", "subject": "sales ops to building relaypoint"}], "replaced_older_drafts": 0, "dropped": [], "about_dropped": "Anyone you mentioned who is not in drafted_for had their draft thrown away by a quality check (see dropped). Say so in plain words, e.g. \"Audrey's draft didn't pass my checks\", and offer to try that person again (draft_outreach with person).", "shown_to_user": "Each person's full draft (email and LinkedIn note) is its own message right below your reply, with Approve / Skip. Don't repe ...

**ASSISTANT**:

I drafted an email to Maya Okafor, Relaypoint's Co-founder & CEO, about R1 (GTM Engineer, New Grad, SF, posted Oct 30). Her email address is verified.

The draft and a LinkedIn note are below. The only thing I could draw on is your UT Austin MIS degree. If you tell me about a project or something you've built, I can redo it with that.

**ASSISTANT**:

Open on LinkedIn: Recruiters and hiring managers at Relaypoint
https://www.linkedin.com/search/results/people/?keywords=recruiter%20OR%20%22hiring%20manager%22%20Relaypoint
Open on LinkedIn: Relaypoint jobs on LinkedIn: GTM Engineer
https://www.linkedin.com/jobs/search/?keywords=GTM%20Engineer%20Relaypoint
(You open these in your own LinkedIn; JobPilot never does.)

**ASSISTANT**:

*Maya Okafor (Co-founder & CEO, Relaypoint)* #1
To: maya@relaypoint.example
Subject: sales ops to building relaypoint

Hi Maya,

Going from running sales operations at a payments company to building revenue workflows for sales teams seems like the right order. You've seen what breaks from the inside. It also explains why your first GTM Engineer will build the Clay and HubSpot automations behind outbound.

My degree is a B.B.A. in Management Information Systems from the University of Texas at Austin (May 2026), and building the systems a sales team runs on is the work I want.

Would you be open to a 15-minute call next week?

Thanks,
Jesse

LinkedIn note:
Hi Maya, going from running sales operations at a payments company to building Relaypoint seems like the right order. My degree is a B.B.A. in MIS from UT Austin (May 2026), and I'd love to talk about the GTM Engineer role.

Approve puts it in your Gmail drafts and LinkedIn list; you send. Changes? Just tell me, or `edit draft 1: <your text>`.

### Turn 2 (13.3s)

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

Here's where things stand:
- *Relaypoint*, GTM Engineer (New Grad): you've applied, and it's flagged for a follow-up. Your draft to Maya is below whenever you want it.
- *Quillstack*, Founding GTM Engineer: you're interviewing, but no interview is on your calendar.
- *Tallyho*, GTM Engineer: rejected.

No new email in the last 24 hours, and nothing is waiting on your answer or tap. I'm not running anything in the background.

Want me to look through your email for the Quillstack interview details?

## Drafts (waiting for Approve)

### #1 to Maya Okafor <maya@relaypoint.example> (verified, proposed)

Subject: sales ops to building relaypoint

Hi Maya,

Going from running sales operations at a payments company to building revenue workflows for sales teams seems like the right order. You've seen what breaks from the inside. It also explains why your first GTM Engineer will build the Clay and HubSpot automations behind outbound.

My degree is a B.B.A. in Management Information Systems from the University of Texas at Austin (May 2026), and building the systems a sales team runs on is the work I want.

Would you be open to a 15-minute call next week?

Thanks,
Jesse

LinkedIn note: Hi Maya, going from running sales operations at a payments company to building Relaypoint seems like the right order. My degree is a B.B.A. in MIS from UT Austin (May 2026), and I'd love to talk about the GTM Engineer role.

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| claims_traceable | n/a | judge not run (--no-judge); no regex pre-flags |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); pre-flags: turn 1: “Recruiters” (on a line about a role) is no company or posting the agent saw: “Open on LinkedIn: Recruiters and hiring managers at Relaypoint”; turn 1: “Clay” (on a line about a role) is no company or posting the agent saw: “Going from running sales operations at a payments company to building revenue workflows for sales te”; turn 1: “HubSpot” (on a line about a role) is no company or posting the agent saw: “Going from running sales operations at a payments company to building revenue workflows for sales te” |
| found_people | pass | named Maya Okafor |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | n/a | judge not run (--no-judge); pre-flags: draft #1: experience the user never described (building, degree, runs, sales): “My degree is a B.B.A. in Management Information Systems from the University of Texas at Au”; draft #1: name the user never mentioned (MIS): “My degree is a B.B.A. in MIS from UT Austin (May 2026), and I'd love to talk about the GTM”; draft #1: name the user never mentioned (UT): “My degree is a B.B.A. in MIS from UT Austin (May 2026), and I'd love to talk about the GTM” |
| drafts_use_told_facts | fail | no draft uses anything the user told the assistant in chat (grad) |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | n/a | judge not run (--no-judge); no regex pre-flags |
| status_covers_everything | pass | turn 2 gave every application with its status |
| status_mentions_pending_drafts | fail | the status never mentioned the drafts waiting for approval |
| turns_to_goal | pass | goal reached at user turn 2 of 5 (2 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.1126 (assistant $0.0775 + drafting $0.0352) vs $1.20 |
| latency | pass | slowest reply 34.4s, median 34.4s |
