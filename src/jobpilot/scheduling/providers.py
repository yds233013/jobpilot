"""Open times of a scheduling link, from the provider's public JSON.

These are the same reads the booking page itself makes, as GET requests through
``send_guard.public_request`` (its allow-list has exactly these endpoints; redirects are
never followed). Every URL is built here from the link's parsed ids; nothing from a
response is ever fetched or opened except an id that is checked against a strict
pattern first. Every value read is untrusted: titles and names are only displayed,
shortened and fenced.

Providers without a public read (Google Calendar appointment pages, GoodTime, Calendly
single-use and Cal.com organization links) raise :class:`NotReadable`; the chat then
offers the user's own free times and opens the page for them to pick on.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlencode

from jobpilot.errors import JobPilotError
from jobpilot.scheduling.links import SchedulingLink

MAX_SLOTS = 3000  # read at most this many open times per link
MAX_DAYS = 21
MAX_DURATION = timedelta(hours=8)

Fetch = Callable[[str, str, bytes | None, dict], tuple[int, dict, bytes]]


class SchedulingError(JobPilotError):
    """The open times could not be read (said plainly to the user)."""


class NotReadable(SchedulingError):
    """This provider's page has no public read: the user picks on the page."""


@dataclass(frozen=True)
class Slot:
    start: datetime  # UTC
    end: datetime  # UTC
    ref: str = ""  # the provider's id for this time (Ashby timeslot id), if any

    def as_dict(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "ref": self.ref}

    @classmethod
    def from_dict(cls, d: dict) -> Slot:
        return cls(datetime.fromisoformat(d["start"]), datetime.fromisoformat(d["end"]),
                   str(d.get("ref") or ""))  # fmt: skip


@dataclass
class Availability:
    link: SchedulingLink
    slots: list[Slot] = field(default_factory=list)
    duration_minutes: int = 0
    title: str = ""  # the page's meeting title (untrusted)
    host_name: str = ""  # whose calendar (untrusted)
    note: str = ""  # e.g. "this link was already used to book"


def _get(url: str, fetch: Fetch | None) -> object:
    from jobpilot.recruiting.http import FetchError, fetch_json

    try:
        return fetch_json(url, fetch=fetch, attempts=2, max_wait=5.0)
    except FetchError as e:
        if e.status is not None and 300 <= e.status < 400:
            raise SchedulingError("the booking page redirected somewhere else; I don't follow "
                                  "redirects off the provider") from e  # fmt: skip
        if e.status in (404, 410):
            raise SchedulingError("the provider says this booking link doesn't exist "
                                  "(expired or mistyped)") from e  # fmt: skip
        raise SchedulingError(f"couldn't read the booking page's times ({e})") from e


def _when(value: object) -> datetime | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value) / 1000.0, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:  # a time with no zone is ambiguous: never guess
        return None
    return dt.astimezone(UTC)


def _short(value: object, limit: int = 120) -> str:
    return " ".join(str(value or "").split())[:limit]


def _keep(slots: list[Slot], start: datetime, end: datetime) -> list[Slot]:
    seen, out = set(), []
    for s in slots[:MAX_SLOTS]:
        if s.end <= s.start or s.end - s.start > MAX_DURATION:
            continue
        if s.start < start or s.start >= end or (s.start, s.end) in seen:
            continue
        seen.add((s.start, s.end))
        out.append(s)
    return sorted(out, key=lambda s: s.start)


def _days(start: datetime, end: datetime) -> tuple[date, date]:
    return start.astimezone(UTC).date(), end.astimezone(UTC).date()


# -- Calendly -----------------------------------------------------------------------------

_CALENDLY_UUID = re.compile(r"^[A-Z0-9]{8,40}$")


def calendly(link: SchedulingLink, start: datetime, end: datetime, fetch: Fetch | None
             ) -> Availability:  # fmt: skip
    profile, event = link.ids
    info = _get("https://calendly.com/api/booking/event_types/lookup?"
                + urlencode({"event_type_slug": event, "profile_slug": profile}), fetch)
    if not isinstance(info, dict):
        raise SchedulingError("Calendly sent something unexpected for this link")
    uuid = str(info.get("uuid") or "")
    if not _CALENDLY_UUID.match(uuid):
        raise SchedulingError("Calendly didn't say which event this link is")
    duration = info.get("duration")
    minutes = duration if isinstance(duration, int) and 5 <= duration <= 480 else 30
    first, last = _days(start, end)
    data = _get(f"https://calendly.com/api/booking/event_types/{uuid}/calendar/range?"
                + urlencode({"timezone": "UTC", "diagnostics": "false",
                             "range_start": first.isoformat(),
                             "range_end": last.isoformat()}), fetch)  # fmt: skip
    slots = []
    for day in (data or {}).get("days") or [] if isinstance(data, dict) else []:
        if not isinstance(day, dict) or day.get("status") != "available":
            continue
        for spot in day.get("spots") or []:
            if isinstance(spot, dict) and spot.get("status") == "available":
                s = _when(spot.get("start_time"))
                if s is not None:
                    slots.append(Slot(s, s + timedelta(minutes=minutes)))
    profile_info = info.get("profile") if isinstance(info.get("profile"), dict) else {}
    return Availability(link, _keep(slots, start, end), minutes, _short(info.get("name")),
                        _short(profile_info.get("name")))  # fmt: skip


# -- Cal.com ------------------------------------------------------------------------------


def _trpc(path: str, payload: dict, fetch: Fetch | None) -> object:
    data = _get(f"https://cal.com/api/trpc/{path}?"
                + urlencode({"input": json.dumps({"json": payload}, separators=(",", ":"))}),
                fetch)  # fmt: skip
    try:
        return data["result"]["data"]["json"]  # type: ignore[index]
    except (KeyError, TypeError) as e:
        raise SchedulingError("Cal.com sent something unexpected for this link") from e


def calcom(link: SchedulingLink, start: datetime, end: datetime, fetch: Fetch | None
           ) -> Availability:  # fmt: skip
    user, event = link.ids
    info = _trpc("public/event", {"username": user, "eventSlug": event, "isTeamEvent": False,
                                  "org": None}, fetch)  # fmt: skip
    if not isinstance(info, dict):
        raise SchedulingError("Cal.com doesn't know this event (the link may be old)")
    length = info.get("length")
    minutes = length if isinstance(length, int) and 5 <= length <= 480 else 30
    sched = _trpc("slots/getSchedule", {
        "usernameList": [user], "eventTypeSlug": event,
        "startTime": start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "endTime": end.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"), "timeZone": "UTC",
    }, fetch)  # fmt: skip
    slots = []
    by_day = sched.get("slots") if isinstance(sched, dict) else None
    for times in (by_day or {}).values() if isinstance(by_day, dict) else []:
        for t in times if isinstance(times, list) else []:
            s = _when(t.get("time")) if isinstance(t, dict) else None
            if s is not None:
                slots.append(Slot(s, s + timedelta(minutes=minutes)))
    users = info.get("users") if isinstance(info.get("users"), list) else []
    host = users[0].get("name") if users and isinstance(users[0], dict) else ""
    return Availability(link, _keep(slots, start, end), minutes, _short(info.get("title")),
                        _short(host))  # fmt: skip


# -- Ashby (you.ashbyhq.com/meeting/<uuid>) ------------------------------------------------
# GraphQL QUERIES (reads), sent as GET; the exact documents the page sends, trimmed to the
# fields used. Never a mutation: booking is the user's click on Ashby's page.

ASHBY_FIND = (
    "query ApiFindMeetingAvailabilityRequest($meetingAvailabilityRequestId: String!) { "
    "result: findMeetingAvailabilityRequest(id: $meetingAvailabilityRequestId) { "
    "meetingAvailabilityRequest { id meetingDurationInMinutes meetingTitle status "
    "isDirectBookingLink organizer { name } meetingScheduleSummary { startTime endTime } } "
    "errorMessage } }"
)  # fmt: skip
ASHBY_TIMES = (
    "query ApiAvailableTimeslotsForMeeting($meetingAvailabilityRequestId: String!, "
    "$timeframeStart: DateTime!, $timeframeEnd: DateTime!, $forCandidateAvailability: "
    "Boolean) { availableTimes: availableTimeslotsAndResourcesForMeetingAvailabilityRequest("
    "meetingAvailabilityRequestId: $meetingAvailabilityRequestId, timeframeStart: "
    "$timeframeStart, timeframeEnd: $timeframeEnd, forCandidateAvailability: "
    "$forCandidateAvailability) { availableTimeslots { id startTime endTime } } }"
)  # fmt: skip
ASHBY_READ_OPS = frozenset({"ApiOrganizationFromMeetingAvailabilityId",
                            "ApiFindMeetingAvailabilityRequest",
                            "ApiAvailableTimeslotsForMeeting",
                            "ApiMeetingAvailabilityRequestFromUniversalBookingLink"})  # fmt: skip
_ASHBY_SLOT_ID = re.compile(r"^[A-Za-z0-9_:.-]{1,120}$")
ASHBY_DONE = {"scheduled", "booked", "completed", "cancelled", "canceled", "expired"}


def _ashby(op: str, query: str, variables: dict, fetch: Fetch | None) -> dict:
    assert query.startswith("query ") and "mutation" not in query  # reads only
    data = _get("https://you.ashbyhq.com/api/non-user-graphql?" + urlencode({
        "op": op, "operationName": op, "query": query,
        "variables": json.dumps(variables, separators=(",", ":")),
    }), fetch)  # fmt: skip
    if not isinstance(data, dict) or not isinstance(data.get("data"), dict):
        raise SchedulingError("Ashby couldn't load this meeting link right now")
    return data["data"]


def ashby(link: SchedulingLink, start: datetime, end: datetime, fetch: Fetch | None
          ) -> Availability:  # fmt: skip
    rid = link.ids[0].lower()
    found = (_ashby("ApiFindMeetingAvailabilityRequest", ASHBY_FIND,
                    {"meetingAvailabilityRequestId": rid}, fetch).get("result") or {})  # fmt: skip
    req = found.get("meetingAvailabilityRequest") if isinstance(found, dict) else None
    if not isinstance(req, dict):
        msg = _short(found.get("errorMessage") if isinstance(found, dict) else "", 160)
        raise SchedulingError("Ashby says this meeting link isn't valid"
                              + (f" (“{msg}”)" if msg else ""))  # fmt: skip
    minutes = req.get("meetingDurationInMinutes")
    minutes = minutes if isinstance(minutes, int) and 5 <= minutes <= 480 else 30
    organizer = req.get("organizer") if isinstance(req.get("organizer"), dict) else {}
    avail = Availability(link, [], minutes, _short(req.get("meetingTitle")),
                         _short(organizer.get("name")))  # fmt: skip
    status = str(req.get("status") or "").lower()
    summary = req.get("meetingScheduleSummary")
    if status in ASHBY_DONE or (isinstance(summary, dict) and summary.get("startTime")):
        when = _when(summary.get("startTime")) if isinstance(summary, dict) else None
        avail.note = "this link was already used to book" + (
            f" ({when.isoformat()})" if when else "")
        return avail
    data = _ashby("ApiAvailableTimeslotsForMeeting", ASHBY_TIMES, {
        "meetingAvailabilityRequestId": rid,
        "timeframeStart": start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "timeframeEnd": end.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "forCandidateAvailability": False,
    }, fetch)  # fmt: skip
    times = (data.get("availableTimes") or {}).get("availableTimeslots") or [] \
        if isinstance(data.get("availableTimes"), dict) else []  # fmt: skip
    slots = []
    for t in times if isinstance(times, list) else []:
        if not isinstance(t, dict):
            continue
        s, e = _when(t.get("startTime")), _when(t.get("endTime"))
        ref = str(t.get("id") or "")
        if s is None:
            continue
        slots.append(Slot(s, e or s + timedelta(minutes=minutes),
                          ref if _ASHBY_SLOT_ID.match(ref) else ""))  # fmt: skip
    avail.slots = _keep(slots, start, end)
    return avail


ASHBY_BODY_KEYS = frozenset({"operationName", "query", "variables"})  # no "extensions"
MAX_READ_BODY = 64_000


def ashby_read_post(url: str, body: str | None, method: str = "POST") -> bool:
    """For the booking window: the Ashby page's own POSTs that are GraphQL QUERIES of the
    listed read operations (the page loads the meeting and its open times that way).

    Fails closed. The request must be a POST to exactly
    ``https://you.ashbyhq.com/api/non-user-graphql?op=<op>`` (no other URL parameter: a
    server may prefer ``?query=``), ``<op>`` one of :data:`ASHBY_READ_OPS`; the body a
    JSON object with only ``operationName`` / ``query`` / ``variables`` (no
    ``extensions``: a persisted-query hash would run a document we never saw), and
    ``query`` a document that graphql-core parses to exactly ONE operation, a ``query``
    named exactly ``<op>``, plus fragment definitions only. Comments, strings and block
    strings are the parser's business, so nothing can hide a second operation (a
    "query ...Decoy { ... "#" ... } mutation <op> { ... }" smuggle has two)."""
    from urllib.parse import parse_qs, urlsplit

    if str(method).upper() != "POST" or not isinstance(body, str) or len(body) > MAX_READ_BODY:
        return False
    try:
        p = urlsplit(url)
        port = p.port
    except ValueError:
        return False
    if p.scheme != "https" or (p.hostname or "") != "you.ashbyhq.com" or port is not None:
        return False
    if p.path != "/api/non-user-graphql" or p.fragment or p.username or p.password:
        return False
    params = parse_qs(p.query, keep_blank_values=True)
    if set(params) != {"op"} or len(params["op"]) != 1:
        return False
    op = params["op"][0]
    if op not in ASHBY_READ_OPS:
        return False
    try:
        doc = json.loads(body)
    except ValueError:
        return False
    if not isinstance(doc, dict) or not set(doc) <= ASHBY_BODY_KEYS:
        return False
    query = doc.get("query")
    if doc.get("operationName") != op or not isinstance(query, str):
        return False
    if not isinstance(doc.get("variables", {}), (dict, type(None))):
        return False
    return _one_query_named(query, op)


def _one_query_named(query: str, op: str) -> bool:
    try:
        from graphql import parse
        from graphql.error import GraphQLError
        from graphql.language import FragmentDefinitionNode, OperationDefinitionNode, OperationType
    except ImportError:  # no parser: no exception for anyone
        return False
    try:
        document = parse(query, no_location=True)
    except (GraphQLError, RecursionError, ValueError, TypeError):
        return False
    ops = [d for d in document.definitions if isinstance(d, OperationDefinitionNode)]
    others = [d for d in document.definitions
              if not isinstance(d, (OperationDefinitionNode, FragmentDefinitionNode))]
    if others or len(ops) != 1:
        return False
    only = ops[0]
    return only.operation == OperationType.QUERY and only.name is not None \
        and only.name.value == op  # fmt: skip


# -- HubSpot meetings ---------------------------------------------------------------------


def hubspot(link: SchedulingLink, start: datetime, end: datetime, fetch: Fetch | None
            ) -> Availability:  # fmt: skip
    slug = "/".join(link.ids)
    slots: list[Slot] = []
    minutes = 0
    title = host = ""
    months = 1 if start.astimezone(UTC).month == end.astimezone(UTC).month else 2
    for offset in range(months):
        data = _get("https://api.hubspot.com/meetings-public/v1/book/availability-page?"
                    + urlencode({"slug": slug, "timezone": "UTC", "month_offset": offset}),
                    fetch)  # fmt: skip
        if not isinstance(data, dict):
            raise SchedulingError("HubSpot sent something unexpected for this link")
        la = data.get("linkAvailability") if isinstance(data.get("linkAvailability"), dict) else {}
        by = la.get("linkAvailabilityByDuration")
        if not isinstance(by, dict) or not by:
            continue
        # the page's default length: the shortest one offered
        key = min(by, key=lambda k: int(k) if str(k).isdigit() else 10**12)
        entry = by[key] if isinstance(by[key], dict) else {}
        ms = entry.get("meetingDurationMillis")
        if isinstance(ms, int) and ms > 0:
            minutes = ms // 60000
        for a in entry.get("availabilities") or []:
            if isinstance(a, dict):
                s, e = _when(a.get("startMillisUtc")), _when(a.get("endMillisUtc"))
                if s is not None and e is not None:
                    slots.append(Slot(s, e))
        cp = data.get("customParams") if isinstance(data.get("customParams"), dict) else {}
        title = title or _short(cp.get("formTitle") or cp.get("meetingName") or "")
        org = data.get("organizer") if isinstance(data.get("organizer"), dict) else {}
        host = host or _short(" ".join(str(org.get(k) or "") for k in ("firstName", "lastName")))
    return Availability(link, _keep(slots, start, end), minutes or 30, title, host)


READERS = {"calendly": calendly, "calcom": calcom, "ashby": ashby, "hubspot": hubspot}


def read_availability(link: SchedulingLink, *, start: datetime, end: datetime,
                      fetch: Fetch | None = None) -> Availability:  # fmt: skip
    """The link's open times in [start, end) (UTC), at most :data:`MAX_DAYS` ahead."""
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("start and end must be timezone-aware")
    end = min(end, start + timedelta(days=MAX_DAYS))
    reader = READERS.get(link.provider) if link.readable else None
    if reader is None:
        raise NotReadable(f"{link.name} doesn't publish its open times where I can read "
                          "them; you pick on the page")  # fmt: skip
    return reader(link, start, end, fetch)
