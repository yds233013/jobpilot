"""Reading public web pages, read-only: URL safety, robots.txt, page text, JSON-LD.

A :class:`Reader` reads one page through a :data:`Source` (production:
:class:`jobpilot.apply.reader.BrowserSource`, JobPilot's own headless Chromium that can't
reach the network by itself: every request it makes is fetched by
:func:`jobpilot.send_guard.page_get`, public addresses only, DNS pinned, behind the
never-submit guard; tests: :class:`FixtureSource`). Before any page, and before EVERY
hop of its redirect chain, it checks:

- the URL: https, port 443, no userinfo, no IP literal, no local / private host names;
- LinkedIn (and licdn.com) is never read: its terms forbid automated access; LinkedIn
  URLs from search results are only leads, verified on the company's own board
  (:mod:`leads`);
- the site's robots.txt for ``JobPilot``, per RFC 9309 (:class:`RobotsRules`: groups
  by product token, ``*`` and ``$`` patterns, the longest match wins, allow on a tie; a
  4xx robots.txt allows everything; a 5xx or an unreachable one disallows).

Page text is untrusted: only what a person would see is kept (visually hidden text is
dropped), it is fenced before any model sees it, and only verbatim quotes from it are
ever shown as facts (:mod:`research`). Job pages' schema.org ``JobPosting`` JSON-LD gives
a role with ``datePosted`` / ``validThrough`` (:func:`job_postings`); its text fields are
length-limited, dropped when they read like instructions, and its URL kept only on the
page's own site or a known job board."""

from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit, urlunsplit

from jobpilot.errors import JobPilotError

USER_AGENT = "JobPilot"  # the robots.txt product token
MAX_PAGE_TEXT = 20000
MAX_JSONLD = 20  # JSON-LD blocks read per page

# (url) -> (status, final url, html, visible text or None)
Source = Callable[[str], tuple[int, str, str, str | None]]

LINKEDIN_HOSTS = ("linkedin.com", "lnkd.in", "licdn.com")
_LOCAL_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home.arpa", ".corp",
                   ".test", ".intranet", ".localdomain")  # fmt: skip
# job-board hosts a JSON-LD posting may link to even from another site's page
ATS_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "recruitee.com",
             "bamboohr.com", "rippling.com", "smartrecruiters.com", "workday.com",
             "myworkdayjobs.com")  # fmt: skip


class ReadRefused(JobPilotError):
    """The page was not read (unsafe URL, LinkedIn, robots.txt, an error). ``why`` is
    said to the user as is."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


def _host(url: str) -> str:
    try:
        return (urlsplit(str(url or "")).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def is_linkedin(url: str) -> bool:
    host = _host(url)
    return any(host == h or host.endswith("." + h) for h in LINKEDIN_HOSTS)


def site_of(host: str) -> str:
    """The registrable domain (Public Suffix List): careers.acme.co.uk -> acme.co.uk."""
    from jobpilot.tracker.companies import registrable_domain

    return registrable_domain(host) if host else ""


def same_site_or_ats(url: str, page_url: str) -> bool:
    h = _host(url)
    if not h or not str(url).startswith("https://"):
        return False
    if any(h == a or h.endswith("." + a) for a in ATS_HOSTS):
        return True
    return site_of(h) == site_of(_host(page_url))


def check_url(url: str, *, allow_http: bool = False) -> str:
    """The URL, normalized (no fragment), or :class:`ReadRefused`. ``allow_http`` is for
    tests against a local fixture server only."""
    try:
        parts = urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError as e:
        raise ReadRefused(f"not a valid URL ({e})") from e
    host = (parts.hostname or "").lower().rstrip(".")
    if is_linkedin(url):
        raise ReadRefused("LinkedIn pages are never read (its terms forbid automated access)")
    if parts.scheme != "https" and not (allow_http and parts.scheme == "http"):
        raise ReadRefused("only https pages are read")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ReadRefused("a URL with a user name or password is never read")
    if port not in (None, 443) and not allow_http:
        raise ReadRefused(f"a URL on port {port} is never read")
    if not host or "." not in host or re.fullmatch(r"[0-9.]+|0x[0-9a-f.x]+", host):
        raise ReadRefused("not a public host name")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise ReadRefused("a bare IP address is never read")
    if host == "localhost" or host.endswith(_LOCAL_SUFFIXES):
        raise ReadRefused("a local network address is never read")
    netloc = host if port in (None, 443) else f"{host}:{port}"
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


def private_address(ip: str) -> bool:
    from jobpilot.send_guard import address_is_public

    return not address_is_public(ip)


# -- robots.txt (RFC 9309) ------------------------------------------------------------------


class RobotsRules:
    """One robots.txt for one product token, per RFC 9309: the group(s) whose
    user-agent matches the token (case-insensitive; several matching groups merge), else
    the ``*`` group(s); rules match the path + query by prefix with ``*`` (any run) and a
    final ``$`` (end); the LONGEST matching pattern wins and ``allow`` wins a tie; no
    match means allowed; ``/robots.txt`` is always allowed."""

    def __init__(self, text: str, token: str = USER_AGENT) -> None:
        text = (text or "").lstrip("\ufeff")  # a UTF-8 byte order mark before the first line
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        in_rules = False
        for raw in (text or "").splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, _, val = line.partition(":")
            key, val = key.strip().lower(), val.strip()
            if key in ("user-agent", "useragent"):
                if in_rules:
                    groups.append((agents, rules))
                    agents, rules, in_rules = [], [], False
                agents.append(val.lower())
            elif key in ("allow", "disallow"):
                in_rules = True
                if agents:
                    rules.append((key == "allow", val))
        if agents:
            groups.append((agents, rules))
        t = token.lower()
        mine = [r for a, r in groups if any(x != "*" and x == t for x in a)]
        if not mine:
            mine = [r for a, r in groups if "*" in a]
        self.rules = [x for r in mine for x in r]

    @staticmethod
    def _rx(pattern: str) -> re.Pattern[str]:
        end = pattern.endswith("$")
        body = pattern[:-1] if end else pattern
        rx = ".*".join(re.escape(_canon(part)) for part in body.split("*"))
        return re.compile(rx + ("$" if end else ""))

    def allowed(self, path: str) -> bool:
        path = _canon(path or "/")
        if path == "/robots.txt":
            return True
        best: tuple[int, bool] | None = None
        for allow, pat in self.rules:
            if not pat:
                continue  # "Disallow:" with no path disallows nothing
            if self._rx(pat).match(path):
                n = len(pat)
                if best is None or n > best[0] or (n == best[0] and allow):
                    best = (n, allow)
        return True if best is None else best[1]


def _canon(path: str) -> str:
    """Percent-decode unreserved characters only, so /a%2Db and /a-b compare equal."""
    return re.sub(r"%([0-9A-Fa-f]{2})",
                  lambda m: chr(int(m.group(1), 16)) if re.fullmatch(
                      r"[A-Za-z0-9\-._~]", chr(int(m.group(1), 16))) else m.group(0).upper(),
                  path)  # fmt: skip


class Robots:
    """robots.txt per origin, read once per Reader (through the same read-only source)."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self._cache: dict[str, RobotsRules | bool] = {}
        self.fetched: list[str] = []

    def allowed(self, url: str) -> tuple[bool, str]:
        p = urlsplit(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in self._cache:
            self._cache[origin] = self._load(origin)
        rules = self._cache[origin]
        if rules is True:
            return True, "no robots.txt"
        if rules is False:
            return False, f"{p.hostname}'s robots.txt could not be read, so the site is skipped"
        path = (p.path or "/") + (f"?{p.query}" if p.query else "")
        if rules.allowed(path):
            return True, "robots.txt allows it"
        return False, f"{p.hostname}'s robots.txt disallows reading {unquote(p.path or '/')}"

    def _load(self, origin: str) -> RobotsRules | bool:
        url = origin + "/robots.txt"
        self.fetched.append(url)
        get_text = getattr(self.source, "get_text", None)
        try:
            if callable(get_text):
                status, raw = get_text(url)
            else:
                status, _, body, text = self.source(url)
                raw = text if text is not None and "<" in (body or "")[:200] else body
        except Exception:  # noqa: BLE001 - unreachable: disallow (RFC 9309 2.3.1.4)
            return False
        if 400 <= status < 500:
            return True  # no robots.txt: everything is allowed
        if not 200 <= status < 300:
            return False
        return RobotsRules(raw or "")


# -- page text and JSON-LD ------------------------------------------------------------------

_DROP = re.compile(
    r"(?is)<!--.*?-->|<(script|style|noscript|template|svg|head)\b[^>]*>.*?</\1\s*>"
)
_TAG = re.compile(r"<[^>]+>")
_TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
_LD = re.compile(
    r"""(?is)<script\b[^>]*\btype\s*=\s*["']?application/ld\+json["']?[^>]*>(.*?)</script\s*>"""
)
# visually hidden text (a classic place for injected instructions), for saved pages; the
# browser source computes the visible text from the rendered page instead
_HIDE_STYLE = (r"display\s*:\s*none|visibility\s*:\s*(hidden|collapse)"
               r"|opacity\s*:\s*0(\.0*)?\s*(;|$|[\"'])|font-size\s*:\s*[0-3](\.\d+)?(px|pt)?\s*(;|$|[\"'])"
               r"|color\s*:\s*transparent|clip-path\s*:|clip\s*:\s*rect"
               r"|(left|top|right|text-indent)\s*:\s*-\d{3,}"
               r"|(width|height)\s*:\s*[01]px"
               r"|transform\s*:\s*scale\(\s*0(\.0+)?\s*[,)]|filter\s*:\s*opacity\(\s*0(\.0+)?%?\s*\)"
               # the text colour is the background's (white on white), either order
               r"|(?<![-\w])color\s*:\s*(?P<fc>[#\w]+)\s*;[^\"']*"
               r"background(-color)?\s*:\s*(?P=fc)\b"
               r"|background(-color)?\s*:\s*(?P<bc>[#\w]+)\s*;[^\"']*"
               r"(?<![-\w])color\s*:\s*(?P=bc)\b")  # fmt: skip
_HIDDEN = re.compile(
    r"""(?is)<(\w+)\b[^>]*(?:\bhidden\b|aria-hidden\s*=\s*["']?true|style\s*=\s*["'][^"']*"""
    rf"""(?:{_HIDE_STYLE}))[^>]*>.*?</\1\s*>"""
)


def page_text(raw_html: str) -> str:
    t = _DROP.sub(" ", raw_html or "")
    # a closed <details>: only its <summary> shows
    t = re.sub(r"(?is)<details\b(?![^>]*\bopen\b)[^>]*>\s*"
               r"(<summary\b.*?</summary\s*>)?.*?</details\s*>", lambda m: m.group(1) or " ", t)
    for _ in range(3):  # nested hidden elements
        t = _HIDDEN.sub(" ", t)
    t = re.sub(r"(?i)<\s*(br|/p|/li|/h\d|/div|/tr|/section|/article|/header)\s*/?>", "\n", t)
    t = html.unescape(_TAG.sub(" ", t))
    lines = [" ".join(ln.split()) for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln)[:MAX_PAGE_TEXT]


def clean_text(text: str) -> str:
    lines = [" ".join(ln.split()) for ln in (text or "").splitlines()]
    return "\n".join(ln for ln in lines if ln)[:MAX_PAGE_TEXT]


def _ld_blocks(raw_html: str) -> list:
    out = []
    for m in _LD.finditer(raw_html or ""):
        s = m.group(1).strip()
        s = re.sub(r"^\s*(<!--|<!\[CDATA\[)|(-->|\]\]>)\s*$", "", s).strip()
        for cand in (s, html.unescape(s)):
            try:
                out.append(json.loads(cand))
                break
            except ValueError:
                continue
        if len(out) >= MAX_JSONLD:
            break
    return out


def _walk(node, depth: int = 0):
    if depth > 6:
        return
    if isinstance(node, list):
        for x in node[:50]:
            yield from _walk(x, depth + 1)
    elif isinstance(node, dict):
        t = node.get("@type")
        types = t if isinstance(t, list) else [t]
        if any(str(x).lower() == "jobposting" for x in types):
            yield node
        for k in ("@graph", "itemListElement", "item", "mainEntity"):
            if k in node:
                yield from _walk(node[k], depth + 1)


def _str(v, n: int = 300) -> str:
    if isinstance(v, dict):
        v = v.get("name") or v.get("@value") or ""
    if isinstance(v, list):
        v = ", ".join(_str(x, n) for x in v[:5] if _str(x, n))
    return " ".join(html.unescape(str(v or "")).split())[:n]


def safe_field(v, n: int) -> str:
    """A short untrusted text field (a JSON-LD title, a search-result title): length
    limited, and empty when it reads like instructions to an AI."""
    from jobpilot.recruiting.brief import instructiony

    s = _str(v, n)
    return "" if instructiony(s) else s


def _place(loc) -> str:
    if isinstance(loc, list):
        return "; ".join(p for p in (_place(x) for x in loc[:5]) if p)
    if isinstance(loc, dict):
        addr = loc.get("address", loc)
        if isinstance(addr, str):
            return _str(addr, 200)
        if isinstance(addr, dict):
            parts = [_str(addr.get(k), 80) for k in
                     ("addressLocality", "addressRegion", "addressCountry")]  # fmt: skip
            return ", ".join(p for p in parts if p)
    return _str(loc, 200)


def _date(v) -> str | None:
    from jobpilot.recruiting.ats import _day

    return _day(_str(v, 40)) if v else None


@dataclass(frozen=True)
class Posting:
    """One schema.org JobPosting from a page's JSON-LD (fields already sanitized)."""

    title: str
    company: str
    location: str
    remote: bool
    url: str
    date_posted: str | None  # ISO
    valid_through: str | None  # ISO
    description: str
    raw_date_posted: str = ""


def job_postings(raw_html: str, page_url: str) -> list[Posting]:
    """JSON-LD postings. A title that reads like instructions drops the posting; the
    other text fields are cut short and blanked when they do; the posting's URL is kept
    only on the page's own site or a known job board (else the page URL)."""
    from jobpilot.recruiting.ats import html_to_text
    from jobpilot.recruiting.research import safe_lines

    out = []
    for block in _ld_blocks(raw_html):
        for j in _walk(block):
            title = safe_field(j.get("title") or j.get("name"), 160)
            if not title:
                continue
            url = _str(j.get("url"), 500)
            loc_type = _str(j.get("jobLocationType"), 60).upper()
            location = safe_field(_place(j.get("jobLocation")), 200)
            desc, _ = safe_lines(html_to_text(_str(j.get("description"), 20000)))
            out.append(Posting(
                title=title,
                company=safe_field(j.get("hiringOrganization"), 100),
                location=location,
                remote="TELECOMMUTE" in loc_type,
                url=url if same_site_or_ats(url, page_url) else page_url,
                date_posted=_date(j.get("datePosted")),
                valid_through=_date(j.get("validThrough")),
                description=desc[:6000],
                raw_date_posted=_str(j.get("datePosted"), 40),
            ))  # fmt: skip
    return out


def posting_role(p: Posting, page_url: str, *, company: str = ""):
    """A :class:`~jobpilot.recruiting.ats.Role` from a JSON-LD posting (``ats`` "jsonld",
    board = the page's host)."""
    from jobpilot.recruiting.ats import Role

    host = _host(page_url)
    digest = hashlib.sha1(f"{p.url}|{p.title}".encode()).hexdigest()[:12]
    return Role(
        key=f"jsonld:{host}:{digest}",
        ats="jsonld",
        board=host,
        company=company or p.company or host,
        title=p.title,
        location=p.location,
        remote=p.remote or bool(re.search(r"(?i)\bremote\b", p.location)),
        url=p.url,
        posted_at=p.date_posted,
        date_kind="published" if p.date_posted else "",
        description=p.description,
        valid_through=p.valid_through,
    )


# -- the reader ----------------------------------------------------------------------------


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    title: str
    text: str
    postings: list[Posting] = field(default_factory=list)


class Reader:
    """Reads public pages through ``source``: URL checks, then robots.txt, then GET; a
    source with an ``allow`` hook (the browser) gets the same checks for every redirect
    hop BEFORE it fetches it."""

    def __init__(self, source: Source, *, allow_http: bool = False, max_pages: int = 6):
        self.source = source
        self.allow_http = allow_http
        self.max_pages = max_pages
        self.robots = Robots(source)
        self.read_urls: list[str] = []  # pages read (robots.txt files are in robots.fetched)
        self.refused: list[tuple[str, str]] = []  # (url, why)
        if hasattr(source, "allow"):
            source.allow = self._hop_ok

    def _hop_ok(self, url: str) -> tuple[bool, str]:
        try:
            u = check_url(url, allow_http=self.allow_http)
        except ReadRefused as e:
            return False, e.why
        return self.robots.allowed(u)

    def read(self, url: str) -> Page:
        try:
            u = check_url(url, allow_http=self.allow_http)
            if len(self.read_urls) >= self.max_pages:
                raise ReadRefused(f"at most {self.max_pages} pages are read per request")
            ok, why = self.robots.allowed(u)
            if not ok:
                raise ReadRefused(why)
            try:
                status, final, body, visible = self.source(u)
            except ReadRefused:
                raise
            except Exception as e:  # noqa: BLE001 - a page that won't load is skipped
                raise ReadRefused(f"the page didn't load ({type(e).__name__})") from e
            self.read_urls.append(u)  # counts pages that loaded, not refusals
            if final and final != u:  # the final page must pass the same checks
                check_url(final, allow_http=self.allow_http)
                ok, why = self.robots.allowed(final)
                if not ok:
                    raise ReadRefused(why)
            if not 200 <= status < 300:
                raise ReadRefused(f"the page answered HTTP {status}")
        except ReadRefused as e:
            self.refused.append((str(url)[:300], e.why))
            raise
        m = _TITLE.search(body or "")
        title = safe_field(_TAG.sub(" ", m.group(1)) if m else "", 160)
        text = clean_text(visible) if visible is not None else page_text(body)
        return Page(u, final or u, status, title, text, job_postings(body, final or u))

    def close(self) -> None:
        close = getattr(self.source, "close", None)
        if callable(close):
            close()


class FixtureSource:
    """A :data:`Source` over saved pages: {url: html | (status, html)}; anything else is
    404. Records every URL asked for (all reads are GETs by construction)."""

    def __init__(self, pages: dict, *, fail: dict | None = None) -> None:
        self.pages = dict(pages)
        self.fail = dict(fail or {})
        self.calls: list[str] = []

    def __call__(self, url: str) -> tuple[int, str, str, str | None]:
        self.calls.append(url)
        if url in self.fail:
            raise self.fail[url]
        v = self.pages.get(url)
        if v is None:
            return 404, url, "", None
        if isinstance(v, tuple):
            status, body = v
            return status, url, body, None
        return 200, url, v, None
