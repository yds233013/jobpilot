"""Application auto-fill: open a Greenhouse / Lever / Ashby application page in JobPilot's
OWN headless Chromium (Playwright, never the user's browser), fill the standard fields
from the applicant profile, leave every open-ended question EMPTY, take a full-page
screenshot and stop.

It never submits. That is enforced three ways (see :mod:`jobpilot.apply.guard`):

* the filler code only types (``fill``), picks options (``select_option``) and attaches
  files (``set_input_files``): it has no click / press / submit at all (a static test
  scans this package);
* an init script, injected before any page script, turns ``form.submit()`` /
  ``requestSubmit()`` into no-ops and swallows every ``submit`` event and every click on
  a submit-type control, whoever triggers it (the page's own JavaScript included);
* a network route aborts every request from the page that is not GET / HEAD / OPTIONS,
  so even a page that POSTs its form with ``fetch`` on a field's ``change`` event
  reaches nothing.

Playwright is an optional dependency group: ``uv sync --group apply`` then
``uv run playwright install chromium``.
"""

from jobpilot.apply.applicant import Applicant
from jobpilot.apply.report import FieldResult, FillReport, OpenQuestion

__all__ = ["Applicant", "FieldResult", "FillReport", "OpenQuestion"]
