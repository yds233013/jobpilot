"""Scheduling links: an allow-list of exact hosts and path shapes.

A link in an email is untrusted text. :func:`parse` accepts only ``https`` on the
default port, no user info, a host from :data:`HOSTS` exactly (no lookalikes, no
punycode, no "calendly.com.evil.example"), and a path of the provider's known shape. The
canonical URL is rebuilt from the parsed ids; the original string (its query, fragment,
anything else) is never opened.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

PROVIDERS = {
    "ashby": "Ashby", "calendly": "Calendly", "calcom": "Cal.com",
    "google": "Google Calendar", "hubspot": "HubSpot", "goodtime": "GoodTime",
}  # fmt: skip

_SLUG = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}"
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
# first path segments that are app pages, not a person's booking page
_CALENDLY_RESERVED = {"app", "api", "login", "signup", "event_types", "integrations",
                      "pages", "blog", "help", "resources", "pricing", "d", "cancellations",
                      "reschedulings"}  # fmt: skip
_CALCOM_RESERVED = {"api", "auth", "apps", "settings", "booking", "bookings", "team",
                    "event-types", "availability", "workflows", "signup", "login"}  # fmt: skip

# (provider, hosts, path regex, readable): ``readable`` = JobPilot can read its open
# times from the provider's public JSON; the others open as a page the user picks on.
_RULES: tuple[tuple[str, frozenset[str], re.Pattern[str], bool], ...] = tuple(
    (prov, frozenset(hosts), re.compile(rf"^{path}/?$"), readable)
    for prov, hosts, path, readable in (
        ("ashby", ("you.ashbyhq.com",), rf"/meeting/(?P<a>{_UUID})", True),
        ("calendly", ("calendly.com", "www.calendly.com"), rf"/(?P<a>{_SLUG})/(?P<b>{_SLUG})",
         True),
        ("calendly", ("calendly.com", "www.calendly.com"), rf"/d/(?P<a>{_SLUG})/(?P<b>{_SLUG})",
         False),
        ("calcom", ("cal.com", "app.cal.com"), rf"/(?P<a>{_SLUG})/(?P<b>{_SLUG})", True),
        ("calcom", ("i.cal.com",), rf"/(?P<a>{_SLUG})/(?P<b>{_SLUG})", False),
        ("google", ("calendar.google.com",),
         r"/calendar(?:/u/\d)?/appointments/schedules/(?P<a>[A-Za-z0-9_-]{10,200})", False),
        ("google", ("calendar.app.google",), r"/(?P<a>[A-Za-z0-9]{6,40})", False),
        ("hubspot", ("meetings.hubspot.com", "meetings-eu1.hubspot.com"),
         rf"/(?P<a>{_SLUG}(?:/{_SLUG})?)", True),
        ("goodtime", ("app.goodtime.io",),
         r"/(?P<a>[A-Za-z0-9_-]{2,80}(?:/[A-Za-z0-9_-]{1,120}){1,4})", False),
    )
)  # fmt: skip

# every host a booking window may show as its top-level page, per provider (the link's
# own host plus where the provider itself lands; nothing else)
WINDOW_HOSTS = {
    "ashby": frozenset({"you.ashbyhq.com"}),
    "calendly": frozenset({"calendly.com", "www.calendly.com"}),
    "calcom": frozenset({"cal.com", "app.cal.com", "i.cal.com"}),
    "google": frozenset({"calendar.google.com", "calendar.app.google"}),
    "hubspot": frozenset({"meetings.hubspot.com", "meetings-eu1.hubspot.com"}),
    "goodtime": frozenset({"app.goodtime.io"}),
}

_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"'`\[\]{}|\\^]+", re.I)
_TRAIL = ".,;:!?)>*_'\""


@dataclass(frozen=True)
class SchedulingLink:
    provider: str  # a PROVIDERS key
    host: str
    ids: tuple[str, ...]  # the parsed ids (user + event, a uuid, a slug)
    readable: bool  # open times readable from the provider's public JSON

    @property
    def url(self) -> str:
        """Rebuilt from the parsed parts: always the provider's own host."""
        if self.provider == "ashby":
            return f"https://{self.host}/meeting/{self.ids[0].lower()}/"
        if self.provider == "calendly" and not self.readable:
            return f"https://{self.host}/d/{self.ids[0]}/{self.ids[1]}"
        if self.provider == "google" and self.host == "calendar.google.com":
            return f"https://{self.host}/calendar/appointments/schedules/{self.ids[0]}"
        return f"https://{self.host}/" + "/".join(self.ids)

    @property
    def name(self) -> str:
        return PROVIDERS[self.provider]

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.host}:{'/'.join(self.ids)}".lower()


def parse(url: str) -> SchedulingLink | None:
    """The link if it is an allow-listed scheduling page, else None."""
    raw = str(url or "").strip()
    if not raw or len(raw) > 600 or any(ord(c) < 33 or ord(c) > 126 for c in raw):
        return None  # spaces, control characters, non-ASCII (lookalike hosts)
    try:
        p = urlsplit(raw)
        port = p.port
    except ValueError:
        return None
    if p.scheme.lower() != "https" or port not in (None, 443):
        return None
    if p.username is not None or p.password is not None or "@" in p.netloc:
        return None
    host = (p.hostname or "").lower()
    if not host or "%" in p.netloc or host.startswith("xn--") or ".xn--" in host:
        return None
    path = p.path or "/"
    if "%" in path or "//" in path or "/./" in path or "/../" in path:
        return None
    for prov, hosts, rx, readable in _RULES:
        if host not in hosts:
            continue
        m = rx.match(path)
        if m is None:
            continue
        ids = tuple(v for k, v in sorted(m.groupdict().items()) if v)
        if prov == "calendly" and readable and ids[0].lower() in _CALENDLY_RESERVED:
            continue
        if prov == "calcom" and ids[0].lower() in _CALCOM_RESERVED:
            continue
        if prov == "hubspot":
            ids = tuple(ids[0].split("/"))
        if prov == "goodtime":
            ids = tuple(ids[0].split("/"))
        return SchedulingLink(prov, host, ids, readable)
    return None


def find_links(text: str) -> list[SchedulingLink]:
    """Every allow-listed scheduling link in ``text`` (first seen first, no repeats)."""
    out: dict[str, SchedulingLink] = {}
    for m in _URL_IN_TEXT.finditer(str(text or "")):
        candidate = m.group(0).rstrip(_TRAIL)
        link = parse(candidate)
        if link is not None:
            out.setdefault(link.key, link)
    return list(out.values())


def same_link(a: SchedulingLink, b: SchedulingLink) -> bool:
    return a.key == b.key
