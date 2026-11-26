# Jack & Jill (jackandjill.ai, "Jack" candidate agent): what Yash's real chats show (read 2026-11-06)

Used as a training ground for JobPilot: real user turns that a competing job agent handled badly.

## Their settings model (structured search profile)
Areas; up to 5 role titles (GTM Associate, Operations Associate, Founder's Associate, AI Engineer,
Forward Deployed Engineer); levels (entry-level/graduate, junior 1-2y); employment type (full-time);
industries; locations SF / NYC; work mode; right to work (US, no sponsorship); salary floor ($80k);
technologies; and EXCLUSIONS that hide jobs from every search: titles "Sales Associate",
"Account Manager", "Marketing Associate", "Public Relations", "Community Manager",
"Partnership Manager", "HR Generalist", "recruiter", "2027", "Summer 2027".

## What they do well (ideas)
- Shows a funnel per search: "118 roles -> 3 matches" (find, filter mismatches, pick top).
- One line on why each role is interesting plus salary (posted or "est.").
- Per-role "Track" / "Not for me" buttons; Not-for-me is feedback.
- Quick actions: Search for roles, Simulate an application, Salary help, Coaching.

## Where it failed Yash (the user turns, verbatim, in order)
1. "try again" -> 3 roles, all clearly experienced (ECI AI FDE $140-170k, Reflex GTM *Lead*,
   Traversal FDE est. $200-300k), recommended to a new grad.
2. "this are all experienced roles its ok find me new roles no need for take home" -> 112 roles -> 0.
3. "thers no way it will come empty check gain u will find some roles for me" -> 2 roles (Sierra
   Associate Sales Engineer, Ramp Applied AI Engineer that "appears substantially more experienced").
4. "give me more roles" -> 156 -> 0. "check again" -> 128 -> 0 ("I'm adjusting ... loosening location
   and salary" but each retry says the same and still finds nothing).
5. "can u find new roles for me" -> 1 role from a recruiting AGENCY ("True Talent Solutions Partners"),
   not the real employer.
6. "no gtm roles?" -> 83 -> 0. "any gtm associate role" -> 121 -> 0. "any new roles for me" -> 146 -> 0.
Pattern: repeated empty results, promises to "loosen" filters without saying exactly which filter
changed or asking; seniority mismatch; agency postings; no memory of what was already shown.
