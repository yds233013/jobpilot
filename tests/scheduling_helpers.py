"""Fakes for the scheduling tests: the providers' public JSON from saved fixtures."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

FIX = Path(__file__).parent / "fixtures" / "scheduling"

ASHBY_ID = "3f6c2a9e-1b7d-4c55-9e1a-0d2b7c4e8f10"  # fictional
ASHBY_LINK = f"https://you.ashbyhq.com/meeting/{ASHBY_ID}/"
CALENDLY_LINK = "https://calendly.com/riley-recruiter-example/intro-30"
CALCOM_LINK = "https://cal.com/morgan-hiring-example/30min"
HUBSPOT_LINK = "https://meetings.hubspot.com/avery-example"
GOOGLE_LINK = "https://calendar.google.com/calendar/appointments/schedules/AcZssZ3exampleExampleExample"


def load(name: str) -> bytes:
    return (FIX / name).read_bytes()


class FakeFetch:
    """(url, method, body, headers) -> (status, headers, body), answered from fixtures by
    (host, path[, ashby op]); records every request."""

    def __init__(self, routes: dict | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.routes = {
            ("calendly.com", "/api/booking/event_types/lookup"): "calendly_lookup.json",
            ("calendly.com", "/api/booking/event_types/EXAMPLEEVT000001/calendar/range"):
                "calendly_range.json",
            ("cal.com", "/api/trpc/public/event"): "calcom_event.json",
            ("cal.com", "/api/trpc/slots/getSchedule"): "calcom_slots.json",
            ("you.ashbyhq.com", "ApiFindMeetingAvailabilityRequest"): "ashby_find.json",
            ("you.ashbyhq.com", "ApiAvailableTimeslotsForMeeting"): "ashby_times.json",
            ("api.hubspot.com", "/meetings-public/v1/book/availability-page"):
                "hubspot_availability.json",
            **(routes or {}),
        }  # fmt: skip

    def __call__(self, url, method, body, headers):
        from jobpilot.send_guard import check_public_request

        check_public_request(url, method)  # the real allow-list, as in production
        self.calls.append((method, url))
        p = urlsplit(url)
        key = (p.hostname, p.path)
        if p.hostname == "you.ashbyhq.com":
            key = (p.hostname, (parse_qs(p.query).get("op") or [""])[0])
        hit = self.routes.get(key)
        if hit is None:
            return 404, {}, b'{"error": "not found"}'
        if callable(hit):
            return hit(url)
        if isinstance(hit, tuple):
            return hit
        return 200, {"content-type": "application/json"}, load(hit)

    def query(self, i: int = -1) -> dict:
        return {k: v[0] for k, v in parse_qs(urlsplit(self.calls[i][1]).query).items()}


def json_body(data) -> tuple[int, dict, bytes]:
    return 200, {"content-type": "application/json"}, json.dumps(data).encode()
