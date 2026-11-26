"""Book an interview through a recruiter's scheduling link (Ashby, Calendly, Cal.com,
Google Calendar appointment pages, HubSpot meetings, GoodTime).

* :mod:`.links` finds scheduling links in a thread: an allow-list of exact hosts and
  path shapes. A link is untrusted text: only its parsed ids are used, every URL JobPilot
  opens is rebuilt from them on the provider's own host.
* :mod:`.providers` reads the open times from the provider's public JSON (the same reads
  the booking page makes), GET only, no redirects followed.
* :mod:`.match` keeps the times that are free on the user's Google Calendar, inside
  their interview hours with buffers, all arithmetic in UTC.
* :mod:`.book` opens the visible hand-off window (the never-submit guard of
  :mod:`jobpilot.apply`) on the provider's page with the chosen time selected and only
  the user's name and email filled. The USER clicks the provider's Confirm; JobPilot
  never clicks anything.
* :mod:`.assistant` wires it into the chat (tools, buttons, the follow-up when the
  confirmation arrives) plus the calendar views.
"""
