"""The booking window: the provider's page, in the visible hand-off window of
:mod:`jobpilot.apply` (Playwright's own Chromium, a fresh profile, the never-submit
guard), with the chosen time selected and ONLY the user's name and email filled.

The user clicks the provider's Confirm. JobPilot never clicks, presses or submits
anything (the guard's static test scans this package too): only the user's real click
on the page's visible native submit button can book, and only on the provider's own
host (any other top-level page is refused before anything is typed).

How the time is selected: Calendly and Cal.com take it in the booking page's URL (their
own deep links), so the page opens on the form for that time. Ashby, HubSpot, Google
Calendar and GoodTime pages open on their calendar; the user taps the time we name.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from jobpilot.scheduling.links import WINDOW_HOSTS, SchedulingLink, parse
from jobpilot.scheduling.providers import Slot

log = logging.getLogger(__name__)

NAME_EMAIL = frozenset({"full_name", "first_name", "last_name", "email"})
PRESELECTS = frozenset({"calendly", "calcom"})  # the URL selects the time
CONFIRM_WORD = {"calendly": "Schedule Event", "calcom": "Confirm",
                "ashby": "the booking button", "hubspot": "Confirm", "google": "Book",
                "goodtime": "the booking button"}  # fmt: skip


def booking_url(link: SchedulingLink, slot: Slot | None, tz: ZoneInfo) -> str:
    """The page to open, rebuilt from the link's parsed ids (never the email's string)."""
    base = link.url
    if slot is None or not link.readable or link.provider not in PRESELECTS:
        return base
    local = slot.start.astimezone(tz)
    if link.provider == "calendly":
        when = slot.start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return (f"{base}/{when}?"
                + urlencode({"month": local.strftime("%Y-%m"), "date": local.date().isoformat()}))
    when = slot.start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return f"{base}?" + urlencode({"month": local.strftime("%Y-%m"),
                                   "date": local.date().isoformat(), "slot": when})  # fmt: skip


@dataclass
class WindowResult:
    opened: bool = False
    filled: list[str] = field(default_factory=list)  # labels of what was typed
    errors: list[str] = field(default_factory=list)
    submitted_by_us: bool = False  # must always be False (checked anyway)


def read_posts_for(link: SchedulingLink):  # noqa: ANN201 - guard.ReadPosts | None
    """The provider page's own read-only POSTs the window lets through (Ashby loads the
    meeting and its times with GraphQL queries over POST); None for the others."""
    if link.provider != "ashby":
        return None
    from jobpilot.apply.guard import ReadPosts
    from jobpilot.scheduling.providers import ashby_read_post

    class AshbyReads(ReadPosts):
        prefixes = ("https://you.ashbyhq.com/api/non-user-graphql",)

        def allows(self, url: str, body: str | None, method: str) -> bool:
            return ashby_read_post(url, body, method)

    return AshbyReads()


def open_window(link: SchedulingLink, slot: Slot | None, *, name: str, email: str,
                tz: ZoneInfo, out_dir: Path, make_filler: Callable[..., object] | None = None,
                on_refused: Callable[[str], None] | None = None,
                on_closed: Callable[[WindowResult], None] | None = None,
                wait: bool = True) -> WindowResult:  # fmt: skip
    """Open the window and (``wait``) block until the user closes it. Call it off the chat's
    thread (Playwright's sync API wants its own). ``on_refused(url)``: a submit on the page
    was refused by the guard (a script button); ``on_closed(result)`` when it's closed."""
    from jobpilot.apply.applicant import Applicant
    from jobpilot.apply.filler import AutoFiller

    url = booking_url(link, slot, tz)
    preselected = slot is not None and link.readable and link.provider in PRESELECTS
    again = parse(link.url)
    if again is None or again.key != link.key or not url.startswith(link.url):
        # belt and braces: never a page off the allow-list
        return WindowResult(errors=["refused: the booking URL is not the provider's own page"])
    first, _, last = " ".join(name.split()).partition(" ")
    applicant = Applicant(first_name=first, last_name=last, email=email.strip())
    af = (make_filler or AutoFiller)(headless=False)
    result = WindowResult()
    try:
        report = af.fill(url, applicant, out_dir, ats="generic", handoff=True,
                         only_keys=NAME_EMAIL, allowed_hosts=WINDOW_HOSTS[link.provider],
                         read_posts=read_posts_for(link), timezone_id=tz.key,
                         ready_timeout_ms=None if preselected else 3_000)  # fmt: skip
        result.filled = [f.label or f.key for f in report.filled]
        result.errors = list(report.errors)
        result.submitted_by_us = bool(report.submitted)
        result.opened = bool(report.handed_off and getattr(af, "handoff", None) is not None)
        if result.opened:
            if on_refused is not None:
                af.handoff.on_blocked_submit(on_refused)
            if wait:
                af.handoff.wait_closed()  # only waits; no automation call
    except Exception as e:  # noqa: BLE001 - a broken page never breaks the chat
        log.warning("booking window failed: %s", e)
        result.errors.append(f"{type(e).__name__}: {str(e)[:160]}")
    finally:
        if wait:
            try:
                af.close()
            except Exception:  # noqa: BLE001
                pass
    if on_closed is not None:
        try:
            on_closed(result)
        except Exception:  # noqa: BLE001
            log.exception("booking window callback failed")
    return result


def open_window_in_background(**kw) -> threading.Thread:
    t = threading.Thread(target=open_window, kwargs=kw, name="booking-window", daemon=True)
    t.start()
    return t
