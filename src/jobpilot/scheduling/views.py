"""Calendar views for the chat: a day or a week of events, each with the application it
belongs to, conflicts and the free time inside interview hours; and the evening-before
interview reminder. Deterministic (no model); event titles are other people's text, so
they are shown literally and shortened."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from jobpilot.calendar.base import Event, Interval, merge_intervals
from jobpilot.config import WorkingHours
from jobpilot.scheduling.match import short_zone

RANGES = ("today", "tomorrow", "this_week", "next_week", "next_7_days")
FREE_MIN = timedelta(minutes=30)
_GENERIC = {"gmail.com", "googlemail.com", "google.com", "calendar.google.com", "outlook.com",
            "hotmail.com", "yahoo.com", "icloud.com", "zoom.us", "calendly.com",
            "resource.calendar.google.com", "group.calendar.google.com"}  # fmt: skip
INTERVIEW_WORDS = re.compile(r"\b(interview|phone screen|screen|onsite|on-site|technical|"
                             r"recruiter call|hiring manager|chat with|coffee chat)\b", re.I)


def lit(text: object, limit: int = 80) -> str:
    """Someone else's text as literal light Markdown, one line, capped."""
    s = " ".join(str(text or "").split())
    s = s if len(s) <= limit else s[: limit - 1] + "…"
    return re.sub(r"([\\*_`\[\]])", r"\\\1", s)


def window(range_name: str, now: datetime, tz: ZoneInfo, start_date: date | None = None,
           end_date: date | None = None) -> tuple[date, date, str]:  # fmt: skip
    """(first day, last day inclusive, heading) in the user's zone."""
    today = now.astimezone(tz).date()
    if start_date is not None:
        last = end_date or start_date
        if last < start_date or (last - start_date).days > 31:
            raise ValueError("pick at most a month, end on or after start")
        return start_date, last, f"{start_date:%a %b} {start_date.day} - {last:%a %b} {last.day}"
    if range_name == "today":
        return today, today, "Today"
    if range_name == "tomorrow":
        d = today + timedelta(days=1)
        return d, d, "Tomorrow"
    if range_name == "this_week":
        monday = today - timedelta(days=today.weekday())
        return today, monday + timedelta(days=6), "This week"
    if range_name == "next_week":
        monday = today - timedelta(days=today.weekday()) + timedelta(days=7)
        return monday, monday + timedelta(days=6), "Next week"
    if range_name == "next_7_days":
        return today, today + timedelta(days=6), "Next 7 days"
    raise ValueError(f"range must be one of {', '.join(RANGES)}")


def _bounds(first: date, last: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    return (datetime.combine(first, time(0), tzinfo=tz).astimezone(UTC),
            datetime.combine(last + timedelta(days=1), time(0), tzinfo=tz).astimezone(UTC))


def _domain(email: str) -> str:
    d = email.rpartition("@")[2].lower()
    try:
        import tldextract

        ext = tldextract.TLDExtract(suffix_list_urls=())(d)
        top = getattr(ext, "top_domain_under_public_suffix", None)
        return (ext.registered_domain if top is None else top) or d
    except Exception:  # noqa: BLE001 - no suffix list: the plain domain
        return d


def application_for(event: Event, apps: list, self_addresses: set[str], *,  # noqa: ANN201
                    conn=None, self_names=()):  # noqa: ANN001
    """The tracked application an event belongs to: its company's name in the title, an
    attendee at its company's domain, or (with ``conn``) the tracker's other evidence
    (:func:`jobpilot.tracker.event_links.link_event`: contacts, assigned threads).
    None when nothing fits."""
    title = f" {event.summary.lower()} "
    for app in apps:
        name = (app.company or "").strip().lower()
        if len(name) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", title):
            return app
    domains = {_domain(a) for a in event.attendees if a not in self_addresses}
    domains -= _GENERIC
    for app in apps:
        if app.company_domain and _domain("x@" + app.company_domain) in domains:
            return app
    if conn is not None:
        from jobpilot.tracker.event_links import link_event

        try:
            link = link_event(conn, event.summary, event.attendees,
                              self_addresses=self_addresses, self_names=self_names)
        except Exception:  # noqa: BLE001 - a view never fails on the linker
            link = None
        if link is not None:
            return next((a for a in apps if a.id == link.application_id), None)
    return None


@dataclass
class DayView:
    day: date
    lines: list[str] = field(default_factory=list)
    free: list[Interval] = field(default_factory=list)


def _clock(d: datetime) -> str:
    return d.strftime("%I:%M %p").lstrip("0")


def _span(e: Event, tz: ZoneInfo) -> str:
    if e.all_day:
        return "all day"
    s, t = e.start.astimezone(tz), e.end.astimezone(tz)
    return f"{_clock(s)} - {_clock(t)}"


def free_in_hours(day: date, busy: list[Interval], hours: WorkingHours, tz: ZoneInfo,
                  now: datetime) -> list[Interval]:  # fmt: skip
    if day.weekday() not in hours.days:
        return []
    ws = datetime.combine(day, hours.start, tzinfo=tz).astimezone(UTC)
    we = datetime.combine(day, hours.end, tzinfo=tz).astimezone(UTC)
    ws = max(ws, now.astimezone(UTC))
    out, cursor = [], ws
    for b in merge_intervals(busy):
        if b.end <= cursor or b.start >= we:
            continue
        if b.start - cursor >= FREE_MIN:
            out.append(Interval(cursor, min(b.start, we)))
        cursor = max(cursor, b.end)
    if we - cursor >= FREE_MIN:
        out.append(Interval(cursor, we))
    return out


def conflicts(events: list[Event]) -> list[tuple[Event, Event]]:
    timed = sorted((e for e in events if e.is_busy and not e.all_day),
                   key=lambda e: e.start.astimezone(UTC))  # fmt: skip
    pairs = []
    for i, a in enumerate(timed):
        for b in timed[i + 1:]:
            if b.start.astimezone(UTC) >= a.end.astimezone(UTC):
                break
            pairs.append((a, b))
    return pairs


@dataclass
class CalendarView:
    text: str
    summary: dict


def render(events: list[Event], *, first: date, last: date, heading: str, tz: ZoneInfo,
           apps: list, self_addresses: set[str], hours: WorkingHours, now: datetime,
           conn=None, self_names=()) -> CalendarView:  # noqa: ANN001  # fmt: skip
    events = [e for e in events if e.status != "cancelled"]
    events.sort(key=lambda e: (not e.all_day, e.start.astimezone(UTC)))
    clash = conflicts(events)
    clash_of: dict[str, list[str]] = {}
    for a, b in clash:
        clash_of.setdefault(a.id, []).append(b.summary)
        clash_of.setdefault(b.id, []).append(a.summary)
    zone = short_zone(datetime.combine(first, time(12), tzinfo=tz))
    head = f"*{heading}*" + (f" ({first:%b} {first.day} - {last:%b} {last.day}, {zone})"
                             if last != first else f" ({first:%a %b} {first.day}, {zone})")
    lines = [head]
    interviews, n = [], 0
    day = first
    while day <= last:
        lo, hi = _bounds(day, day, tz)
        todays = [e for e in events if e.end.astimezone(UTC) > lo and e.start.astimezone(UTC) < hi]
        lines.append(f"\n*{day:%a %b} {day.day}*" if last != first else "")
        if not todays:
            lines.append("Nothing on the calendar.")
        for e in todays:
            n += 1
            app = application_for(e, apps, self_addresses, conn=conn,
                                  self_names=self_names)
            tag = f" ({lit(app.company, 40)}, {lit(app.role, 50)})" if app else ""
            notes = []
            if e.my_response == "declined":
                notes.append("you declined")
            elif e.my_response in ("needsAction", "tentative"):
                notes.append("not accepted yet" if e.my_response == "needsAction" else "maybe")
            if e.id in clash_of:
                notes.append("overlaps " + ", ".join(f"“{lit(s, 40)}”"
                                                     for s in clash_of[e.id][:2]))  # fmt: skip
            note = f" [{'; '.join(notes)}]" if notes else ""
            lines.append(f"• {_span(e, tz)}  {lit(e.summary)}{tag}{note}")
            if app is not None or INTERVIEW_WORDS.search(e.summary or ""):
                interviews.append({"when": f"{day.isoformat()} {_span(e, tz)}",
                                   "company": app.company if app else None})  # fmt: skip
        busy = [Interval(max(e.start, lo), min(e.end, hi)) for e in todays
                if e.is_busy and not e.all_day]  # fmt: skip
        if any(e.is_busy and e.all_day and e.event_type == "outOfOffice" for e in todays):
            free = []
        else:
            free = free_in_hours(day, busy, hours, tz, now)
        if free:
            lines.append("Free in your interview hours: " + ", ".join(
                f"{_clock(i.start.astimezone(tz))} - {_clock(i.end.astimezone(tz))}"
                for i in free[:4]))  # fmt: skip
        day += timedelta(days=1)
    text = "\n".join(x for x in lines if x != "")
    summary = {"events": n, "conflicts": [[a.summary[:60], b.summary[:60]] for a, b in clash][:5],
               "interviews": interviews[:10]}  # fmt: skip
    return CalendarView(text, summary)


def reminder_text(e: Event, app, tz: ZoneInfo, *, last_contact: str | None = None) -> str:  # noqa: ANN001
    """The evening-before note with a short prep brief from the tracker."""
    s = e.start.astimezone(tz)
    who = [a for a in e.attendees][:4]
    lines = [f"*Tomorrow:* {lit(e.summary)} at {_clock(s)} {short_zone(s)}"]
    if app is not None:
        lines.append(f"For your {lit(app.company, 40)} application ({lit(app.role, 60)}, "
                     f"status: {app.status.value}).")  # fmt: skip
        if app.applied_at:
            applied = app.applied_at.astimezone(tz)
            lines.append(f"You applied {applied:%b} {applied.day}.")
        if last_contact:
            lines.append(f"Last contact: {lit(last_contact, 160)}")
        if app.next_action:
            lines.append(f"Your next step on file: {lit(app.next_action, 120)}")
    if who:
        lines.append("On the invite: " + ", ".join(lit(w, 60) for w in who))
    lines.append("Prep: re-read the posting and your notes, have two questions ready for them, "
                 "and test the call link. Want a company brief or a few practice questions? "
                 "Just ask.")  # fmt: skip
    return "\n".join(lines)
