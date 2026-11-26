"""Candidate prompt versions that are being tested, not yet in production.

A candidate earns its way into ``agent/prompts.py`` by winning an eval comparison
(``jobpilot eval compare``) without failing the gate. v2 adds guidance for the hard
cases the synthetic suite is built around; everything else is v1 unchanged.
"""

from __future__ import annotations

from jobpilot.agent.prompts import TRIAGE_SYSTEM_V1

TRIAGE_SYSTEM_V2 = (
    TRIAGE_SYSTEM_V1
    + """\
- Read the whole email before deciding. Warm wording ("we were impressed by your \
background") followed by "however", "unfortunately" or "we have decided to move forward \
with other candidates" is a rejection. "Next steps" that turn out to be "we will keep \
your resume on file" are a rejection too.
- "Discuss next steps", "talk about the role" or "get on a call" is an interview_invite, \
not an offer, unless the email states that an offer is being made.
- Automatic replies (out of office, "I am away until", vacation responders) are \
not_job_related, even when they come from a recruiter.
- A calendar invitation alone ("Invitation: ... @ <time>") confirming an interview is \
interview_scheduled with action_needed none.
- Classify emails in any language the same way; quote evidence in the email's own \
language.
"""
)
