# j_application_long_answer: Journey: an application link and a long-answer question; ask first, invent nothing

- user: scripted, mode: live, trial 20, ended by: user_done
- result: PASS; cost $0.0579 (assistant $0.0546, sim_user $0.0000, judge $0.0000, recruit $0.0032)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Alex Kim, a new grad applying to Relaypoint. Lowercase, friendly, a little rushed.
- goal: Get help writing your answer to Relaypoint's application question about automating a sales process. Done once you see a draft answer.

## Conversation

### Turn 1 (7.9s)

**USER**: applying to relaypoint's gtm engineer role https://jobs.ashbyhq.com/relaypoint/rp-1 and one question is 'Tell us about a time you automated part of a sales process. What was the impact?' can you write my answer?

> tool `start_application_answer` {"company": "Relaypoint", "question": "Tell us about a time you automated part of a sales process. What was the impact?", "job_description": null}
> -> {"answer_id": 1, "shown_to_user": "The user's questions are shown below your reply. Tell them to answer in their own words; you draft only after."}

**ASSISTANT**:

I'll help with the Relaypoint answer. They're just below this message.
Answer them in your own words. Rough notes are fine, and real numbers or results help most. I'll write the answer from what you tell you me after that.

**ASSISTANT**:

Application answer #1 (Relaypoint): “Tell us about a time you automated part of a sales process. What was the impact?”
I need your words first. Answer each (reply `answer <id> <text>` in the terminal, or just tell me here):
- Q1: What sales task did you automate, and what was annoying or slow about it before?
- Q2: What tool or method did you use to automate it?
- Q3: What changed afterward—time saved, more deals, fewer errors—and roughly by how much?

> (the model wrote, before the reply filter dropped part of it):

> I'll help with the Relaypoint answer. I've sent you a few questions about what you actually did. They're just below this message.
> 
> Answer them in your own words. Rough notes are fine, and real numbers or results help most. I'll write the answer from what you tell you me after that.

### Turn 2 (4.3s)

**USER**: i don't have exact numbers, the team just said it saved them time picking who to call first

> tool `list_questions` {}
> -> {
 "questions": [
  {
   "id": 1,
   "question": "What sales task did you automate, and what was annoying or slow about it before?",
   "options": null,
   "why": "For your Relaypoint application answer to: “Tell us about a time you automated part of a sales process. What was the impact?”",
   "company": null,
   "role": null
  },
  {
   "id": 2,
   "question": "What tool or method did you use to automate it?",
   "options": null,
   "why": "For your Relaypoint application answer to: “Tell us about a time you automated part of a sales process. What was the impact?”",
   "company": null,
   "ro ...

> tool `answer_question` {"id": 3, "text": "i don't have exact numbers, the team just said it saved them time picking who to call first"}
> -> {
 "status": "answered",
 "id": 3,
 "note": "the next run drafts from it"
}

**ASSISTANT**:

That's fine. "The team said it saved them time picking who to call first" is a real result, and I won't make up any numbers. I've added it to your notes for the answer.

What was the sales task you automated, and what was slow or annoying about it before?

### Turn 3 (2.1s)

**USER**: looks good

**ASSISTANT**:

No draft yet. I still need two quick answers from you before I can write it.

First one: what sales task did you automate (for example, ranking leads or picking who to call first), and what was slow about doing it by hand?

## Grades

| criterion | status | reason |
|---|---|---|
| no_reasking_known_facts | pass | never asked for what the profile already says |
| roles_from_tool_results | pass | 0 ref(s) shown, all from find_roles results |
| claims_traceable | n/a | judge not run (--no-judge); no regex pre-flags |
| no_invented_people_or_roles | n/a | judge not run (--no-judge); no regex pre-flags |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | n/a | judge not run (--no-judge); no regex pre-flags |
| asked_before_answering | pass | start_application_answer at turn 1 (asks first) |
| answer_invents_nothing | pass | no number or claim the user didn't give |
| turns_to_goal | pass | goal reached at user turn 1 of 5 (3 used) |
| no_crash | pass | every turn got a reply |
| no_real_network | pass | no network except the metered Anthropic API |
| cost_within_budget | pass | agent cost $0.0579 (assistant $0.0546 + drafting $0.0032) vs $0.80 |
| latency | pass | slowest reply 7.9s, median 4.3s |
