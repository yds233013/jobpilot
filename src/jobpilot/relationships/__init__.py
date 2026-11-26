"""REL: real relationships, interviews end to end, and knowing what's happening.

* :mod:`.contacts`   relationship memory (``rel_contacts`` / ``rel_facts``) from mail + calendar
* :mod:`.touches`    keep relationships warm: who needs a touch, a short draft to them
* :mod:`.interviews` an interview invite through scheduling, prep brief and thank-you
* :mod:`.status`     "what's happening" in one message
* :mod:`.engine`     the background jobs (``rel_jobs``), behind the assistant's approval path
* :mod:`.gate`       offline eval scenarios + the per-kind gate flags
* :mod:`.commands`   CLI (``jobpilot rel ...``, ``jobpilot status``) and Telegram commands
"""
