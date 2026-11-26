"""Recruiting legwork: find roles, find people, draft outreach, co-write application
answers. Everything here SUGGESTS or DRAFTS; nothing sends, posts or messages anyone.

Module map (one direction of imports: config/store/http -> ats/roles/people/voice ->
outreach/answers -> agent -> assistant/cli):

- ``config``    the ``[recruiting]`` table of profile.toml (targets, companies, limits)
- ``store``     its own ``recruit_*`` tables in the tracker DB (created on first use)
- ``http``      public JSON fetches through ``send_guard.public_request``, with retries
- ``ats``       Greenhouse / Lever / Ashby job boards -> normalized :class:`Role`
- ``roles``     the role finder: sweep the boards, dedupe, rank with reasons
- ``people``    people finder providers (Apollo API, Claude web search)
- ``voice``     pluggable style sources for "sounds like the user"
- ``outreach``  cold email + LinkedIn note per person, checks, batches, approval
- ``answers``   application-question co-writer (asks first, drafts from your words)
- ``agent``     the background ``recruit`` job (find -> pick -> draft -> one text)
- ``assistant`` Telegram / ``jobpilot chat`` commands and buttons
"""
