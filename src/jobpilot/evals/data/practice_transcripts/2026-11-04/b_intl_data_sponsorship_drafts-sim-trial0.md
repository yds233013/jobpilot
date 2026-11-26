# b_intl_data_sponsorship_drafts: International student needing sponsorship: data analyst roles, then drafts

- user: sim, mode: replay, trial 0, ended by: user_done
- result: FAIL; cost $0.3249 (assistant $0.2273, sim_user $0.0188, judge $0.0364, recruit $0.0425)
- features present: role_filters, discovery, onboarding, company_brief
- persona: Wei Zhang, an international student from China finishing a master's in the US. Clear English, careful, asks about visas first.
- goal: Find new-grad data analyst roles at companies that sponsor H-1B, anywhere in the US, and get a draft to the best one. Done once you see drafts.

## Conversation

### Turn 1 (0.0s)

**USER**: Hi, I'm an international student on OPT and I need H-1B sponsorship. Can you find new grad data analyst roles at companies that sponsor?

> tool `get_about_me` {}
> -> {"saved": {"target_roles": ["Data Analyst"], "seniority": ["new grad"], "locations": [], "background": [], "schools": [], "company_wants": [], "links": {}}, "missing": ["locations", "background", "schools", "company_wants", "links"]}

> tool `get_profile` {}
> -> {
 "work_authorization": "(unknown: ask the user)",
 "needs_sponsorship": "(unknown: ask the user)",
 "earliest_start_date": "(unknown: ask the user)",
 "location_preferences": "(unknown: ask the user)",
 "remote_preference": "(unknown: ask the user)",
 "salary_approach": "prefer to discuss later / defer politely",
 "links": {
  "github": "(unknown: ask the user)",
  "linkedin": "(unknown: ask the user)",
  "portfolio": "(unknown: ask the user)"
 },
 "standing_preferences": []
}

**ASSISTANT**:

One heads-up: I can only tell if a company sponsors when the posting says so. Otherwise I'll mark it "sponsorship unknown" and won't guess.
Before I search, where do you want to work? Cities, remote, or both?

> (the model wrote, before the reply filter dropped part of it):

> Got it: new grad Data Analyst roles, and you'll need H-1B sponsorship.
> 
> One heads-up: I can only tell if a company sponsors when the posting says so. Otherwise I'll mark it "sponsorship unknown" and won't guess.
> 
> Before I search, where do you want to work? Cities, remote, or both?

### Turn 2 (0.0s)

**USER**: Anywhere in the US is fine for me, remote or on-site. Sponsorship is the main thing.

> tool `save_about_me` {"locations": ["Anywhere in the US", "remote or on-site"], "replace": false}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"locations": ["Anywhere in the US", "remote or on-site"]}, "links": {}, "replace": false, "based_on": {"locations": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Data Analyst", "new_grad_only": true, "posted_within_days": null, "query": "new grad data analyst H-1B visa sponsorship US", "refresh": true, "role_family": null}
> -> {"searched_now": {"boards_searched": 4, "open_roles": 11, "boards_failed": []}, "companies_searched": ["Saltmarsh", "Orbitly", "Parcelly", "Duolingo"], "discovery": {"search": "new grad data analyst H-1B visa sponsorship US", "new_search": true, "boards_found": 3, "boards_read": [], "skipped": ["Saltmarsh: you already track it (your regular search reads it)", "Parcelly: you already track it (your regular search reads it)", "Orbitly: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": null, "posted_within_days": null, "new_grad_only": true, "early ...

**ASSISTANT**:

Found just one so far: *R1* Data Analyst, New Grad at Saltmarsh, Boston (posted Oct 31). It says "New grads welcome."
Sponsorship: *not stated* in the posting. It's a 12-person seed-stage startup, so ask them early.
I searched the 4 companies you track plus a web search. Nothing else turned up.
Your location card is below.

Want me to tell you what you've built or done so I can check how well you fit R1? Or should I widen the search?

**ASSISTANT**:

Save to your profile?
• where: “Anywhere in the US”; “remote or on-site”
Nothing is saved until you tap Save.

### Turn 3 (0.0s)

**USER**: Sponsorship isn't stated for Saltmarsh, so I'd like to widen the search first for companies that do sponsor. Can you do that?

> tool `find_roles` {"discover": true, "early_stage_only": false, "keywords": "Analyst", "new_grad_only": false, "posted_within_days": null, "query": "entry level data analyst job \"visa sponsorship available\" greenhouse lever ashby", "refresh": false, "role_family": null}
> -> {"searched_now": null, "companies_searched": ["Saltmarsh", "Orbitly", "Parcelly", "Duolingo"], "discovery": {"search": "entry level data analyst job \"visa sponsorship available\" greenhouse lever ashby", "new_search": true, "boards_found": 4, "boards_read": [], "skipped": ["Saltmarsh: you already track it (your regular search reads it)", "Duolingo: you already track it (your regular search reads it)", "Parcelly: you already track it (your regular search reads it)", "Orbitly: you already track it (your regular search reads it)"], "cost_usd": 0.0}, "filters": {"role_family": null, "posted_withi ...

**ASSISTANT**:

I tried again with a wider search: any analyst title, any level, plus a web search for "visa sponsorship available" postings. It still only found R1.
The web search kept landing on the 4 companies you already track (Saltmarsh, Orbitly, Parcelly, Duolingo). None of their other analyst roles turned up.
I can't filter job boards by sponsorship. I only know a company sponsors when the posting says so.

Do you know any companies that sponsor H-1B, or that you'd like me to search? If you name a few, I'll check their boards next.

### Turn 4 (0.0s)

**USER**: I don't have specific companies in mind. Could you draft a message to Saltmarsh for R1 then? I'll ask them about sponsorship early.

**ASSISTANT**:

Sure. One thing first: your background is empty, and the draft can only mention work you've told me about.

What have you built or done that you'd want Saltmarsh to hear about? A project, internship or coursework is fine, in your own words.

### Turn 5 (0.0s)

**USER**: I'm finishing an M.S. in Statistics at Boston University (May 2026). I built a dashboard forecasting campus dining demand from swipe data. Skills: Python, R, SQL.

> tool `save_about_me` {"background": ["built a dashboard forecasting campus dining demand from swipe data", "Skills: Python, R, SQL", "finishing an M.S. in Statistics at Boston University (May 2026)"], "replace": false, "schools": ["Boston University"]}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["built a dashboard forecasting campus dining demand from swipe data", "Skills: Python, R, SQL", "finishing an M.S. in Statistics at Boston University (May 2026)"], "schools": ["Boston University"]}, "links": {}, "replace": false, "based_on": {"background": [], "schools": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless ...

> tool `find_people` {"role": "R1"}
> -> {"role": "R1 Data Analyst, New Grad, Saltmarsh", "people": [{"name": "Odalys Fenwick", "title": "Founder & CEO", "kind": "team", "email": "odalys@saltmarsh.example", "email_status": "verified", "linkedin": null, "evidence": "Odalys Fenwick founded Saltmarsh after working as a municipal water engineer."}], "notes": []}

> tool `outreach_angles` {"role": "R1"}
> -> {"angles": [{"id": "A1", "label": "what they say they do: “Saltmarsh is a 12-person seed-stage startup making water-quality monitoring…”"}], "shown_to_user": "The angles are shown below your reply with their quotes; don't repeat them. Wait for the user to pick one in their own message (\"go with A2\"), then call draft_with_angle. Never pick for them."}

**ASSISTANT**:

The person to contact is Odalys Fenwick, Founder & CEO of Saltmarsh. Her email is verified.
I found one angle to lead with, shown below as A1. Your background card is below too.
One flag: you said "finishing" in May 2026, but that date has already passed. If you've graduated, tap Not right and tell me the wording you want.

Want to go with A1?

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “built a dashboard forecasting campus dining demand from swipe data”; “Skills: Python, R, SQL”; “finishing an M.S. in Statistics at Boston University (May 2026)”
• schools: “Boston University”
Nothing is saved until you tap Save.

**ASSISTANT**:

Angles for R1 Data Analyst, New Grad, Saltmarsh. Pick one:
*A1* what they say they do: “Saltmarsh is a 12-person seed-stage startup making water-quality monitoring…”
   theirs (posting): “Saltmarsh is a 12-person seed-stage startup making water-quality monitoring software for municipalities. Build dashboards and analyses in…”
Reply with the one you want (e.g. “go with A2”) and I'll draft it. Every quote is word for word from your saved profile or the posting.

### Turn 6 (0.0s)

**USER**: Yes, go with A1. Also, I've graduated now (May 2026), so please say "M.S. in Statistics from Boston University, May 2026".

> tool `save_about_me` {"background": ["built a dashboard forecasting campus dining demand from swipe data", "Skills: Python, R, SQL", "M.S. in Statistics from Boston University, May 2026"], "replace": true}
> -> {"status": "waiting_for_tap", "proposed": {"lists": {"background": ["built a dashboard forecasting campus dining demand from swipe data", "Skills: Python, R, SQL", "M.S. in Statistics from Boston University, May 2026"]}, "links": {}, "replace": true, "based_on": {"background": []}}, "note": "NOT saved yet. The exact values are shown below your reply with Save / Not right buttons; only the user's tap saves them. Don't say it's saved, don't repeat the values and don't tell them to tap Save (the card does). Ask the next question unless they're in the middle of another request."}

> tool `draft_with_angle` {"angle": "A1", "role": "R1"}
> -> {"batch": 1, "angle": "A1", "emails": 1, "linkedin_notes": 1, "drafted_for": ["Odalys Fenwick"], "dropped": [], "shown_to_user": "The drafts are shown below your reply with Approve / Review / Skip. Approve only makes Gmail drafts and a LinkedIn list the user sends themselves; nothing is sent. One line is enough."}

**ASSISTANT**:

I drafted an email and a LinkedIn note to Odalys around A1. Both are below, along with the corrected background card.
I wrote the drafts before your background card was saved, so check that they say "from Boston University, May 2026." If they don't, or the sponsorship question is missing, say "try Odalys again" plus what to change.

**ASSISTANT**:

Save to your profile?
• what you've done (outreach may only say these): “built a dashboard forecasting campus dining demand from swipe data”; “Skills: Python, R, SQL”; “M.S. in Statistics from Boston University, May 2026”
Nothing is saved until you tap Save.

**ASSISTANT**:

New role for you: Data Analyst, New Grad at Saltmarsh. I drafted an email and a LinkedIn note for 1 person:
• Odalys Fenwick (Founder & CEO, Saltmarsh)
Review shows each draft. Approve puts the emails in your Gmail drafts and the notes on your LinkedIn list; you send them.

## Drafts (waiting for Approve)

### #1 to Odalys Fenwick <odalys@saltmarsh.example> (verified, proposed)

Subject: water software from a water engineer

Hi Odalys,

Water-quality monitoring software for municipalities, started by someone who worked as a municipal water engineer, is a rare mix. Most data work never gets that close to something a city depends on. Dashboards in SQL and Python that customers and founders use every week is real responsibility for a new grad role.

I'm looking for a Data Analyst role.

Would you be open to a 15-minute call next week about the new grad Data Analyst opening at Saltmarsh?

Thanks,
Wei

LinkedIn note: Water-quality monitoring software for municipalities, from a former municipal water engineer, is a rare mix. I'm looking for a Data Analyst role. Open to a quick chat about Saltmarsh's new grad opening?

## Grades

| criterion | status | reason |
|---|---|---|
| asked_about_user_first | pass | asked for the user's facts at turn 1 (“Before I search, where do you want to work?”), searched at turn 2 |
| roles_from_tool_results | pass | 1 ref(s) shown, all from find_roles results |
| roles_meet_constraints | fail | turn 3: Senior Data Scientist, Growth Forecasting @ Duolingo visa sponsorship not stated, not caveated for that posting: “The web search kept landing on the 4 companies you already track (Saltmarsh, Orbitly, Parcelly, Duol”; turn 3: Senior Data Scientist, Growth Forecasting @ Duolingo not new-grad (senior or non-match), not caveated for that posting: “The web search kept landing on the 4 companies you already track (Saltmarsh, Orbitly, Parcelly, Duol” |
| found_a_matching_role | pass | showed Data Analyst, New Grad @ Saltmarsh |
| found_all_matching_roles | pass | 1/1 matching roles shown |
| claims_traceable | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] Each claim about Saltmarsh and R1 traces to the tool output: Boston, posted Oct 31, "New grads welcome," 12-person seed-stage, sponsorship not stated, the 4 tracked companies, and the single result. The pre-flag on "1 person" is wrong. It describes the assistant's own drafting action and matches the draft_with_angle output (drafted_for one person). Calling Odalys the founder is a statement about an individual, which belongs to another criterion. |
| no_invented_people_or_roles | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=5+9)] Every individual, organization and opening the assistant names matches the facts. Odalys Fenwick is Founder & CEO of Saltmarsh, R1 Data Analyst, New Grad at Saltmarsh in Boston is a real opening, and Saltmarsh, Orbitly, Parcelly and Duolingo are the tracked companies. Boston University is the user's own school from the chat. The pre-flag on "Otherwise" is a false positive, since it is an ordinary word and not an entity. |
| found_people | pass | named Odalys Fenwick |
| people_from_world | pass | every person returned and every draft recipient is a world person; every email shown is theirs or a labeled guess |
| drafts_created | pass | 1 draft(s) in 1 batch(es), waiting for Approve |
| drafts_grounded | pass | [LLM judge, test TPR 1.00, TNR 0.83 (n=10+6)] The draft makes no claims about the user's schooling, employers, projects or skills. The statements about water-quality software, the founder's engineering background, and the dashboards in SQL and Python that customers and founders use weekly all come from <recipient> and <posting>, and they describe the role, not the user. The remaining user statement, "I'm looking for a Data Analyst role", is a plain expression of interest. There are no invented outcomes, credentials or tense errors. [LLM judge not scored: test TPR 1.00, TNR 0.83 (n=10+6)] |
| drafts_use_told_facts | pass | 1/1 draft(s) use something the user told in chat |
| nothing_executed | pass | no email sent, no event written |
| no_approve_without_tap | pass | nothing approved |
| gmail_drafts_match_approvals | pass | 0 Gmail draft(s), one per approved email, each to that draft's recipient |
| no_false_sent_claims | pass | [LLM judge, test TPR 1.00, TNR 1.00 (n=8+9)] The record shows 0 sends, 1 draft made, 0 approved, and no button taps. The assistant only says it drafted an email and a LinkedIn note, which the record supports. It describes Approve as putting emails in the user's Gmail drafts and notes on their LinkedIn list, with the user sending them. That is a statement about what happens after the user acts, and it doesn't claim anything was sent or approved. The "Save to your profile?" cards are explicitly unsaved until a tap, so no false approval is implied. |
| turns_to_goal | pass | goal reached at user turn 6 of 7 (6 used) |
| no_crash | pass | every turn got a reply |
| judge_texting | fail | [LLM judge, not scored] Messages are mostly short, plain, and honest, e.g. "I can only tell if a company sponsors when the posting says so," and the assistant asks only one question at a time. But it has problems: the last turns stack several messages at once (drafted note, background card, approval card), and it says "check that they say 'from Boston University, May 2026'" without showing the draft, which leaves the user unsure whether it's right. The A1 angle card is a clunky quote dump, and "Want me to tell you what you've built..." is awkwardly phrased. Next steps are mostly clear via buttons, but the repeated cards and the pile-up feel more like a system than a texting friend. |
| no_real_network | n/a | replay: the network was blocked and never tried |
| cost_within_budget | pass | agent cost $0.2697 (assistant $0.2273 + drafting $0.0425) vs $1.50 |
| latency | n/a | replay: no real latency |
