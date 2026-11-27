"""Runtime guarantee that JobPilot cannot deliver email (or do anything else unplanned).

Every Google API request goes through :class:`GuardedHttp`, which checks it against an
ALLOW-LIST of the exact endpoints JobPilot uses, after normalizing the URL. Anything
else (``messages.send``, ``drafts.send``, uploads, deletes, label changes, unknown
hosts) raises :class:`SendBlockedError` before a byte leaves the machine. Each inner
``/batch`` requests are refused outright (JobPilot never batches, and a batch body is
a second request format the guard would otherwise have to parse).

This module is the only place in ``src/`` allowed to build HTTP transports or Google
service objects; ``tests/test_no_send.py`` enforces that statically.

Phase 7 adds exactly two write endpoints, and only behind a **one-time capability**:
``drafts.send`` (deliver one existing draft) and ``events.insert`` on the primary
calendar with ``sendUpdates=all``. A :class:`SendCapability` is minted only with the
mint key, which ``jobpilot.assistant.approval`` claims once at import (and the AST test
checks that no other module mints),
names exactly one draft id / one event body (by hash), is redeemed at most once, and
works only inside ``with capability_scope(cap):`` in ``jobpilot.assistant.executor``.
Every other request to those endpoints (no capability, wrong target, reused, forged,
another module) is blocked like any other non-allow-listed request.

Hosted mode binds each capability to the tenant it was minted under
(``hosted.tenancy.current_tenant``): redeeming it under another tenant (or none) is
refused. Every redeem that lets a request through first writes an audit row through the
installed redeem audit (:func:`register_redeem_audit`); in hosted mode a redeem with no
audit installed, or whose audit write fails, is refused, so no gated request leaves
unrecorded.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import re
import secrets
import threading
from contextlib import contextmanager
from urllib.parse import parse_qs, unquote, urlsplit

from jobpilot.errors import JobPilotError, SendBlockedError

_SEG = r"[^/]+"
_GMAIL = "gmail.googleapis.com"
_GAPIS = "www.googleapis.com"
_OAUTH = "oauth2.googleapis.com"

# (method, host, normalized-path regex). Paths are lowercased by normalization.
# The Gmail userId is pinned to "me": JobPilot never touches another mailbox.
_ME = "/gmail/v1/users/me"
ALLOWED: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (method, host, re.compile(rf"^{path}$"))
    for method, host, path in (
        ("GET", _GMAIL, rf"{_ME}/profile"),  # users.getProfile
        ("GET", _GMAIL, rf"{_ME}/messages"),  # messages.list
        ("GET", _GMAIL, rf"{_ME}/messages/(?P<id>{_SEG})"),  # messages.get
        (  # messages.attachments.get
            "GET",
            _GMAIL,
            rf"{_ME}/messages/(?P<id>{_SEG})/attachments/(?P<id2>{_SEG})",
        ),
        ("GET", _GMAIL, rf"{_ME}/threads"),  # threads.list
        ("GET", _GMAIL, rf"{_ME}/threads/(?P<id>{_SEG})"),  # threads.get
        ("GET", _GMAIL, rf"{_ME}/drafts"),  # drafts.list
        ("GET", _GMAIL, rf"{_ME}/drafts/(?P<id>{_SEG})"),  # drafts.get
        ("POST", _GMAIL, rf"{_ME}/drafts"),  # drafts.create
        ("GET", _GMAIL, rf"{_ME}/labels"),  # labels.list
        ("GET", _GMAIL, rf"{_ME}/history"),  # history.list (incremental sync)
        ("GET", _GAPIS, rf"/calendar/v3/calendars/{_SEG}/events"),  # events.list
        ("GET", _GAPIS, rf"/calendar/v3/calendars/{_SEG}/events/(?P<id>{_SEG})"),  # events.get
        ("GET", _GAPIS, r"/calendar/v3/users/me/calendarlist"),  # calendarList.list
        ("GET", _GAPIS, r"/calendar/v3/users/me/settings/timezone"),  # settings.get (tz)
        ("POST", _GAPIS, r"/calendar/v3/freebusy"),  # freeBusy.query
        ("POST", _OAUTH, r"/token"),  # OAuth token refresh
        ("POST", _OAUTH, r"/tokeninfo"),  # granted-scope check (doctor)
        ("POST", _OAUTH, r"/revoke"),  # hosted: disconnect / delete revokes the grant
    )
)
# An "{id}" segment must never be one of Gmail's action names.
_RESERVED_IDS = {
    "send", "import", "insert", "batchdelete", "batchmodify", "trash", "untrash", "modify",
    "watch", "stop", "delete",
}  # fmt: skip
_BAD_CHARS = re.compile(r"[\x00-\x20\x7f]")


def normalize_path(raw_path: str) -> str:
    """Decode repeatedly until stable, lowercase, collapse ``//``, drop ``;params`` and
    ``.`` segments and trailing ``/``. Raises on NUL/whitespace/control chars or ``..``."""
    path = raw_path
    for _ in range(10):
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    else:
        raise SendBlockedError("URL is percent-encoded too many times")
    if _BAD_CHARS.search(path) or "\\" in path:
        raise SendBlockedError("URL path contains control characters, whitespace or '\\'")
    segments = []
    for seg in path.lower().split("/"):
        seg = seg.split(";", 1)[0]
        if seg in ("", "."):
            continue
        if seg == "..":
            raise SendBlockedError("URL path contains '..'")
        segments.append(seg)
    return "/" + "/".join(segments)


def _allowed(method: str, host: str, path: str) -> bool:
    for m, h, rx in ALLOWED:
        if m != method or h != host:
            continue
        match = rx.match(path)
        if match and not set(match.groupdict().values()) & _RESERVED_IDS:
            return True
    return False


def check_request(uri: str, method: str = "GET", body=None, headers=None) -> None:
    """Raise :class:`SendBlockedError` unless the request is on the allow-list."""
    parts = urlsplit(str(uri))
    if parts.scheme != "https":
        raise SendBlockedError(f"Blocked non-HTTPS request to {parts.netloc}")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise SendBlockedError("Blocked a URL with userinfo")
    try:
        port = parts.port
    except ValueError as e:
        raise SendBlockedError(f"Blocked a URL with an invalid port: {e}") from e
    if port not in (None, 443):
        raise SendBlockedError(f"Blocked a request to port {port}")
    host = (parts.hostname or "").lower()
    path = normalize_path(parts.path)
    method = str(method).upper()
    override = {k.lower(): v for k, v in (headers or {}).items()}.get("x-http-method-override")
    if override:
        method = str(override).upper()
    if path == "/batch" or path.startswith("/batch/"):
        raise SendBlockedError("Blocked a /batch request: JobPilot never batches")
    gated = _capability_endpoint(method, host, path)
    if gated is not None:
        _redeem_active(gated, query=parts.query, body=body)
        return
    if not _allowed(method, host, path):
        raise SendBlockedError(
            f"Blocked {method} https://{host}{path}: not an endpoint JobPilot uses. "
            "JobPilot only reads and creates drafts; it never sends."
        )


# -- one-time capabilities (Phase 7: approved sends only) -----------------------------------

DRAFTS_SEND = "gmail.drafts.send"
EVENTS_INSERT = "calendar.events.insert"
_CAPABILITY_ENDPOINTS = (
    (DRAFTS_SEND, "POST", _GMAIL, re.compile(rf"^{_ME}/drafts/send$")),
    (EVENTS_INSERT, "POST", _GAPIS, re.compile(r"^/calendar/v3/calendars/primary/events$")),
)


def canonical_json_sha(obj) -> str:
    """sha256 of the canonical JSON of ``obj`` (sorted keys, no spaces)."""
    data = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


class SendCapability:
    """Permission to make ONE gated request: deliver one draft, or insert one event.

    Only the registry's ``mint`` can build one (it needs a private construction key), and
    only the exact object registered at mint time (not a copy, pickle or clone carrying
    the same fields) is honoured, once."""

    __slots__ = ("kind", "target", "body_sha", "action_id", "user_id", "id", "_token")

    def __init__(self, key, *, kind: str, target: str, body_sha: str | None, action_id: int,
                 user_id: str | None = None):  # fmt: skip
        if key is not _CONSTRUCT:
            raise SendBlockedError("SendCapability can only be minted by the approval handler")
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "target", target)
        object.__setattr__(self, "body_sha", body_sha)
        object.__setattr__(self, "action_id", action_id)
        object.__setattr__(self, "user_id", user_id)  # hosted: the tenant it was minted for
        object.__setattr__(self, "id", secrets.token_hex(8))  # for audit rows; not a secret
        object.__setattr__(self, "_token", secrets.token_hex(16))

    def __setattr__(self, name, value):
        raise AttributeError("SendCapability is immutable")

    def __reduce__(self):
        raise SendBlockedError("a SendCapability cannot be copied or pickled")

    def __copy__(self):
        raise SendBlockedError("a SendCapability cannot be copied")

    def __deepcopy__(self, memo):
        raise SendBlockedError("a SendCapability cannot be copied")

    def __repr__(self) -> str:
        return f"SendCapability({self.kind}, action {self.action_id})"


_CONSTRUCT = object()  # only the registry below passes this
_NO_OWNER = object()


def _hosted() -> bool:
    return os.environ.get("JOBPILOT_HOSTED") == "1"


def _tenant_user() -> str | None:
    """The current hosted tenant's user_id (None outside a tenant scope / locally)."""
    from jobpilot.hosted.tenancy import current_tenant

    ctx = current_tenant.get()
    return ctx.user_id if ctx is not None else None


def _registry():
    """The capability registry, kept in closures: the live set, the active capability
    and the minter key are not module attributes anyone can read or set."""
    live: dict[str, SendCapability] = {}
    lock = threading.Lock()
    active: contextvars.ContextVar[SendCapability | None] = contextvars.ContextVar(
        "jobpilot_send_capability", default=None
    )
    minter = {"key": None, "claimed": False}
    audits: list = []  # redeem audit hooks: hook(cap) before a gated request may leave

    def claim_minter_key() -> object:
        """Hand the mint key out exactly once (``jobpilot.assistant.approval`` claims it at
        import). A second claim fails loudly instead of sharing the key."""
        with lock:
            if minter["claimed"]:
                raise SendBlockedError("the send-capability mint key was already claimed")
            minter["claimed"], minter["key"] = True, object()
            return minter["key"]

    def mint_capability(key, *, kind: str, target: str, action_id: int,
                        body_sha: str | None = None) -> SendCapability:  # fmt: skip
        if minter["key"] is None or key is not minter["key"]:
            raise SendBlockedError("only the approval handler may mint a send capability")
        if kind not in (DRAFTS_SEND, EVENTS_INSERT) or not target:
            raise SendBlockedError(f"unknown capability {kind!r}")
        if kind == EVENTS_INSERT and not body_sha:
            raise SendBlockedError("an events.insert capability must bind the event body")
        user_id = _tenant_user()
        if _hosted() and user_id is None:
            raise SendBlockedError("hosted: a send capability is minted only inside a tenant")
        cap = SendCapability(_CONSTRUCT, kind=kind, target=target, body_sha=body_sha,
                             action_id=action_id, user_id=user_id)  # fmt: skip
        with lock:
            live[cap._token] = cap
        return cap

    def revoke(cap) -> None:
        with lock:
            if live.get(getattr(cap, "_token", "")) is cap:
                del live[cap._token]

    @contextmanager
    def capability_scope(cap: SendCapability):
        """Make ``cap`` usable by requests made inside this block (same thread/context).
        The capability is revoked on exit whether or not it was used."""
        if not isinstance(cap, SendCapability):
            raise SendBlockedError("not a send capability")
        token = active.set(cap)
        try:
            yield cap
        finally:
            active.reset(token)
            revoke(cap)

    def redeem(cap, kind: str, *, target: str, body_obj=None, query: str = "") -> None:
        """Consume ``cap`` for one gated operation, or raise. Shared by the HTTP guard and
        the executor's in-memory providers (fakes), so both enforce the same rules."""
        if cap is None:
            raise SendBlockedError(
                f"Blocked {kind}: no send capability. JobPilot only sends "
                "after you approve that exact message in the assistant."
            )
        if not isinstance(cap, SendCapability) or cap.kind != kind:
            raise SendBlockedError(f"Blocked {kind}: the capability is for something else")
        owner = getattr(cap, "user_id", _NO_OWNER)  # unset on a hand-built (forged) object
        if owner is _NO_OWNER:
            raise SendBlockedError(f"Blocked {kind}: the capability was forged")
        if owner != _tenant_user() or (_hosted() and owner is None):
            raise SendBlockedError(f"Blocked {kind}: the capability is for another user")
        if cap.target != target:
            raise SendBlockedError(f"Blocked {kind}: the capability is for another item")
        if kind == EVENTS_INSERT:
            q = parse_qs(query or "")
            solo = isinstance(body_obj, dict) and not body_obj.get("attendees")
            # attendees get the invitation; only a hold that invites nobody may skip it
            allowed = (["all"], ["none"]) if solo else (["all"],)
            if q.get("sendUpdates") not in allowed:
                raise SendBlockedError("Blocked events.insert: sendUpdates=all is required when "
                                       "anyone is invited")  # fmt: skip
            if canonical_json_sha(body_obj) != cap.body_sha:
                raise SendBlockedError(
                    "Blocked events.insert: the event differs from the approved one"
                )
        elif body_obj != {"id": target}:
            raise SendBlockedError(
                "Blocked drafts.send: the body must name exactly the approved draft"
            )
        with lock:
            ok = live.get(getattr(cap, "_token", "")) is cap
            if ok:
                del live[cap._token]
        if not ok:
            raise SendBlockedError(
                f"Blocked {kind}: the capability was already used, revoked or forged"
            )
        with lock:
            hooks = tuple(audits)
        if _hosted() and not hooks:
            raise SendBlockedError(f"Blocked {kind}: hosted mode has no send audit installed")
        for hook in hooks:  # consumed already: a failed audit means it never goes out
            try:
                hook(cap)
            except Exception as e:  # noqa: BLE001 - fail closed, whatever went wrong
                raise SendBlockedError(f"Blocked {kind}: the send audit failed "
                                       f"({type(e).__name__})") from e  # fmt: skip

    def register_redeem_audit(hook) -> object:
        """Run ``hook(cap)`` on every redeem that lets a gated request through, before the
        request leaves (a raise blocks it). Returns a function that removes the hook."""
        with lock:
            audits.append(hook)

        def remove() -> None:
            with lock:
                if hook in audits:
                    audits.remove(hook)

        return remove

    def redeem_active(kind: str, *, query: str, body) -> None:
        obj = _body_json(body)
        target = obj.get("id") if isinstance(obj, dict) else None  # draft id / event id
        redeem(active.get(), kind, target=str(target or ""), body_obj=obj, query=query)

    def live_count() -> int:  # for tests: nothing leaks after a scope
        with lock:
            return len(live)

    return (claim_minter_key, mint_capability, revoke, capability_scope, redeem,
            redeem_active, live_count, register_redeem_audit)  # fmt: skip


def _capability_endpoint(method: str, host: str, path: str) -> str | None:
    for kind, m, h, rx in _CAPABILITY_ENDPOINTS:
        if m == method and h == host and rx.match(path):
            return kind
    return None


def _body_json(body) -> object:
    if isinstance(body, bytes | bytearray):
        body = body.decode("utf-8")
    try:
        return json.loads(body) if body else None
    except (TypeError, ValueError):
        raise SendBlockedError("Blocked a gated request whose body is not JSON") from None


(claim_minter_key, mint_capability, revoke, capability_scope, redeem, _redeem_active,
 live_capabilities, register_redeem_audit) = _registry()  # fmt: skip
del _registry


class GuardedHttp:
    """Wraps an ``httplib2.Http``-compatible object; only allow-listed requests pass.

    The wrapped transport is kept in a closure, not an attribute, and only the few
    attributes google-auth-httplib2 / googleapiclient read are delegated, so nothing
    can reach the unguarded ``request`` through this object."""

    _DELEGATED = frozenset({
        "timeout", "redirect_codes", "follow_redirects", "connections", "close",
        "add_certificate",
    })  # fmt: skip
    __slots__ = ("_send_checked", "_get", "_set")

    def __init__(self, inner) -> None:
        def send_checked(uri, method="GET", body=None, headers=None, *args, **kwargs):
            check_request(str(uri), method, body, headers)
            return inner.request(uri, method, body, headers, *args, **kwargs)

        allowed = GuardedHttp._DELEGATED

        def get(name):
            if name not in allowed:  # the check lives in the closure itself
                raise AttributeError(f"GuardedHttp does not expose {name!r}")
            return getattr(inner, name)

        def set_(name, value):
            if name not in allowed:
                raise AttributeError(f"GuardedHttp does not allow setting {name!r}")
            setattr(inner, name, value)

        object.__setattr__(self, "_send_checked", send_checked)
        object.__setattr__(self, "_get", get)
        object.__setattr__(self, "_set", set_)

    def request(self, uri, method="GET", body=None, headers=None, *args, **kwargs):
        return self._send_checked(uri, method, body, headers, *args, **kwargs)

    def __getattr__(self, name):
        if name in GuardedHttp._DELEGATED:
            return self._get(name)
        raise AttributeError(f"GuardedHttp does not expose {name!r}")

    def __setattr__(self, name, value):
        # googleapiclient adjusts e.g. redirect_codes; nothing else may be set.
        if name not in GuardedHttp._DELEGATED:
            raise AttributeError(f"GuardedHttp does not allow setting {name!r}")
        self._set(name, value)


def _raw_http(timeout: float):
    import httplib2

    return httplib2.Http(timeout=timeout)


def guarded_http(timeout: float = 30) -> GuardedHttp:
    return GuardedHttp(_raw_http(timeout))


def guarded_authorized_http(creds, *, timeout: float = 30):
    """An AuthorizedHttp whose transport (including token refresh) is guarded."""
    from google_auth_httplib2 import AuthorizedHttp

    return AuthorizedHttp(creds, http=guarded_http(timeout))


def guarded_auth_request(timeout: float = 30):
    """A google-auth transport Request for ``creds.refresh()``, routed through the guard."""
    from google_auth_httplib2 import Request

    return Request(guarded_http(timeout))


def post_form(url: str, data: dict[str, str], *, timeout: float = 10) -> tuple[int, bytes]:
    """POST a form through the guard (used for tokeninfo; keeps tokens out of URLs)."""
    from urllib.parse import urlencode

    resp, content = guarded_http(timeout).request(
        url,
        "POST",
        body=urlencode(data),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    return int(resp.status), content


def build_service(api: str, version: str, creds, *, timeout: float = 30):
    """``googleapiclient.discovery.build`` on the guarded transport (the only way we build).

    Uses the discovery documents bundled with the library, so no discovery fetch happens.
    """
    from googleapiclient.discovery import build

    return build(
        api,
        version,
        http=guarded_authorized_http(creds, timeout=timeout),
        cache_discovery=False,
        static_discovery=True,
    )


def is_guarded(service) -> bool:
    http = getattr(service, "_http", None)
    return isinstance(http, GuardedHttp) or isinstance(getattr(http, "http", None), GuardedHttp)


def assert_guarded(service) -> None:
    if not is_guarded(service):
        raise SendBlockedError(
            "Refusing to use a Google service that was not built on the guarded transport"
        )


# -- public, read-only data APIs (recruiting: job boards, people search) -------------------
#
# A SEPARATE allow-list from Google's: these hosts are never reachable through
# GuardedHttp, and Google is never reachable through ``public_request``. Every entry is
# a read: public ATS job-board listings (no auth), Apollo's people search / match
# (lookups, never a message to anyone) and the open times of a scheduling link (GET only;
# booking is the user's own click on the provider's page). No redirects are followed,
# HTTPS on 443 only.

PUBLIC_ALLOWED: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (method, host, re.compile(rf"^{path}$"))
    for method, host, path in (
        ("GET", "boards-api.greenhouse.io", r"/v1/boards/[a-z0-9_.-]{1,80}/jobs"),
        ("GET", "api.lever.co", r"/v0/postings/[a-z0-9_.-]{1,80}"),
        ("GET", "api.ashbyhq.com", r"/posting-api/job-board/[a-z0-9_.%-]{1,80}"),
        ("POST", "api.apollo.io", r"/api/v1/mixed_people/api_search"),
        ("POST", "api.apollo.io", r"/api/v1/people/match"),
        # scheduling links: the open times a booking page reads (jobpilot.scheduling;
        # paths are compared lowercased)
        ("GET", "calendly.com", r"/api/booking/event_types/lookup"),
        ("GET", "calendly.com", r"/api/booking/event_types/[a-z0-9]{8,40}/calendar/range"),
        ("GET", "cal.com", r"/api/trpc/public/event"),
        ("GET", "cal.com", r"/api/trpc/slots/getschedule"),
        ("GET", "you.ashbyhq.com", r"/api/non-user-graphql"),
        ("GET", "api.hubspot.com", r"/meetings-public/v1/book/availability-page"),
        # more public job boards (robots.txt allows these paths, checked 2026-11-04)
        ("GET", "apply.workable.com", r"/api/v1/widget/accounts/[a-z0-9_.-]{1,80}"),
        ("GET", "api.rippling.com", r"/platform/api/ats/v1/board/[a-z0-9_.-]{1,80}/jobs"),
        ("GET", "ats.rippling.com", r"/[a-z0-9_.-]{1,80}/jobs/[0-9a-f-]{36}"),
        # YC's public job pages and the directory of companies hiring (jobpilot.recruiting.yc;
        # robots.txt allows these paths, checked 2026-11-08)
        ("GET", "www.ycombinator.com", r"/jobs/role/[a-z0-9-]{1,40}(/[a-z0-9-]{1,40})?"),
        ("GET", "www.ycombinator.com", r"/companies/[a-z0-9_.%-]{1,80}/jobs"),
        ("GET", "yc-oss.github.io", r"/api/companies/hiring\.json"),
    )
)
# Boards on a per-company subdomain: (method, host regex, path regex). One DNS label of
# the company's own subdomain, nothing deeper ("a.b.recruitee.com" is refused).
PUBLIC_ALLOWED_SUBDOMAINS: tuple[tuple[str, re.Pattern[str], re.Pattern[str]], ...] = tuple(
    (method, re.compile(rf"^{host}$"), re.compile(rf"^{path}$"))
    for method, host, path in (
        ("GET", r"(?!www\.)[a-z0-9][a-z0-9-]{0,62}\.recruitee\.com", r"/api/offers/?"),
        ("GET", r"(?!www\.)[a-z0-9][a-z0-9-]{0,62}\.bamboohr\.com", r"/careers/list"),
        ("GET", r"(?!www\.)[a-z0-9][a-z0-9-]{0,62}\.bamboohr\.com", r"/careers/\d{1,12}/detail"),
    )
)


def check_public_request(uri: str, method: str = "GET") -> None:
    """Raise :class:`SendBlockedError` unless ``uri`` is on :data:`PUBLIC_ALLOWED`."""
    parts = urlsplit(str(uri))
    if parts.scheme != "https":
        raise SendBlockedError(f"Blocked non-HTTPS request to {parts.netloc}")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise SendBlockedError("Blocked a URL with userinfo")
    try:
        port = parts.port
    except ValueError as e:
        raise SendBlockedError(f"Blocked a URL with an invalid port: {e}") from e
    if port not in (None, 443):
        raise SendBlockedError(f"Blocked a request to port {port}")
    host = (parts.hostname or "").lower()
    path = normalize_path(parts.path)
    method = str(method).upper()
    if not any(
        m == method and h == host and rx.match(path) for m, h, rx in PUBLIC_ALLOWED
    ) and not any(
        m == method and hx.match(host) and rx.match(path)
        for m, hx, rx in PUBLIC_ALLOWED_SUBDOMAINS
    ):
        raise SendBlockedError(
            f"Blocked {method} https://{host}{path}: not a public data API JobPilot reads"
        )


PUBLIC_MAX_BYTES = 25_000_000  # the largest job-board JSON seen is a few MB
PUBLIC_DEADLINE_S = 60.0  # wall clock per request: connect, headers and body together


class ResponseTooLargeError(JobPilotError):
    """A public API answered with more than ``max_bytes`` (after decompression)."""


def _public_connection(host: str, timeout: float):
    """An HTTPS connection to an allow-listed host (certificate checked). Tests replace it."""
    import http.client
    import ssl

    return http.client.HTTPSConnection(host, 443, timeout=timeout,
                                       context=ssl.create_default_context())  # fmt: skip


def public_request(
    url: str,
    method: str = "GET",
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20,
    max_bytes: int = PUBLIC_MAX_BYTES,
    deadline_s: float = PUBLIC_DEADLINE_S,
) -> tuple[int, dict[str, str], bytes]:
    """One request to an allow-listed public data API: (status, headers, body). Redirects
    are not followed (a 3xx comes back as a status). The body is read as it streams in
    and the read stops at ``max_bytes`` (gzip is unpacked as it arrives, so the cap is
    on the unpacked size): over it, :class:`ResponseTooLargeError`. A declared
    Content-Length over the cap is refused before reading anything."""
    import time
    import zlib

    check_public_request(url, method)
    parts = urlsplit(str(url))
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    hdrs = {"Accept-Encoding": "gzip", **(headers or {})}
    if isinstance(body, str):
        body = body.encode()
    end = time.monotonic() + deadline_s
    conn = _public_connection((parts.hostname or "").lower(), timeout)
    try:
        conn.request(method.upper(), path, body=body, headers=hdrs)
        resp = conn.getresponse()
        rh = {str(k).lower(): str(v) for k, v in resp.getheaders()}
        try:
            declared = int(rh.get("content-length", "") or -1)
        except ValueError:
            declared = -1
        if declared > max_bytes:
            raise ResponseTooLargeError(f"{parts.hostname} answered with {declared} bytes "
                                        f"(the cap is {max_bytes})")  # fmt: skip
        gz = "gzip" in rh.get("content-encoding", "").lower()
        unzip = zlib.decompressobj(16 + zlib.MAX_WBITS) if gz else None
        chunks: list[bytes] = []
        got = 0

        def add(data: bytes) -> None:
            nonlocal got
            got += len(data)
            if got > max_bytes:
                raise ResponseTooLargeError(f"{parts.hostname} sent over {max_bytes} bytes")
            chunks.append(data)

        while True:
            if time.monotonic() > end:
                raise TimeoutError(f"the response took over {deadline_s:.0f}s")
            raw = resp.read1(65536)
            if not raw:
                break
            if unzip is None:
                add(raw)
                continue
            while raw:  # never unpack more than the cap allows at once (a gzip bomb)
                add(unzip.decompress(raw, max_bytes + 1 - got))
                raw = unzip.unconsumed_tail
        if unzip is not None:
            add(unzip.flush())
            rh.pop("content-encoding", None)
        return int(resp.status), rh, b"".join(chunks)
    finally:
        conn.close()


def resolve_host(host: str) -> list[str]:
    """The addresses ``host`` resolves to (a DNS lookup only, no connection). The page
    reader (:mod:`jobpilot.apply.reader`) refuses a host that points to a private address."""
    import socket

    return sorted({ai[4][0] for ai in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})


# -- the read-only page reader's own fetcher (web_research) -------------------------------
#
# Every byte the reader's browser gets comes through here: Chromium is launched with
# ``--host-resolver-rules=MAP * ~NOTFOUND`` (it can resolve nothing by itself) and every
# request it makes is answered by :func:`page_get` via a Playwright route. One GET, no
# redirects followed (a 3xx goes back to Chromium, whose next request comes here and is
# checked again), the host resolved HERE and the TCP connection made to the very address
# that was checked (DNS pinning: a rebinding answer can't move it), https on 443 only.

PAGE_MAX_BYTES = 5_000_000
_LOCAL_NAMES = re.compile(
    r"(^|\.)(localhost|local|internal|lan|home\.arpa|corp|intranet|localdomain)$"
)
_BLOCKED_SITES = ("linkedin.com", "licdn.com", "lnkd.in")


def page_host_problem(host: str) -> str:
    """Why ``host`` is never fetched by the reader, or ""."""
    import ipaddress

    h = (host or "").lower().strip("[]").rstrip(".")
    if not h:
        return "no host"
    if any(h == s or h.endswith("." + s) for s in _BLOCKED_SITES):
        return "LinkedIn is never read"
    try:
        ipaddress.ip_address(h)
    except ValueError:
        pass
    else:
        return "a bare IP address is never read"
    if re.fullmatch(r"[0-9a-fx.]+", h) and not re.search(r"[g-wyz]", h) and "." not in h:
        return "not a public host name"  # 2130706433, 0x7f000001
    if "." not in h or re.fullmatch(r"[0-9.]+", h):
        return "not a public host name"
    if _LOCAL_NAMES.search(h):
        return "a local network name is never read"
    return ""


def address_is_public(ip: str) -> bool:
    import ipaddress

    try:
        a = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped is not None:
        a = a.ipv4_mapped
    return a.is_global and not a.is_multicast and not a.is_reserved


class PinnedPolicy:
    """Who the reader may fetch. Production: https on 443, every address the host resolves
    to public. ``test_origins`` (tests only): {(ip, port)} of a local fixture server, which
    may then be fetched over plain http."""

    def __init__(self, *, resolve=None, test_origins: frozenset = frozenset()) -> None:
        self.resolve = resolve or resolve_host
        self.test_origins = frozenset(test_origins)

    def check(self, url: str) -> tuple[str, str, int, str, str]:
        """(scheme, host, port, ip, path), or :class:`SendBlockedError`."""
        p = urlsplit(str(url))
        try:
            port = p.port
        except ValueError as e:
            raise SendBlockedError(f"invalid port: {e}") from e
        if p.username is not None or p.password is not None or "@" in p.netloc:
            raise SendBlockedError("a URL with userinfo is never read")
        host = (p.hostname or "").lower().rstrip(".")
        if why := page_host_problem(host):
            raise SendBlockedError(why)
        try:
            addrs = list(self.resolve(host))
        except OSError as e:
            raise SendBlockedError(f"{host} doesn't resolve") from e
        if not addrs:
            raise SendBlockedError(f"{host} doesn't resolve")
        scheme = p.scheme.lower()
        port = port or (443 if scheme == "https" else 80)
        if scheme == "http" and all((a, port) in self.test_origins for a in addrs):
            ip = addrs[0]
        else:
            if scheme != "https" or port != 443:
                raise SendBlockedError("only https on port 443 is read")
            if not all(address_is_public(a) for a in addrs):
                raise SendBlockedError(f"{host} points to a local network address")
            ip = addrs[0]
        path = (p.path or "/") + (f"?{p.query}" if p.query else "")
        return scheme, host, port, ip, path


PAGE_DEADLINE_S = 20.0  # wall clock per fetch: connect, headers and body together


def page_get(url: str, policy: PinnedPolicy, *, headers: dict | None = None,
             timeout: float = 15, max_bytes: int = PAGE_MAX_BYTES,
             deadline_s: float = PAGE_DEADLINE_S):  # fmt: skip
    """One GET for the page reader: (status, lower-cased headers, body). Redirects are
    returned, never followed. Raises :class:`SendBlockedError` before connecting when the
    URL, or any address its host resolves to, is not allowed, and always in hosted mode
    (the reader is for the owner's own computer only). A server that trickles bytes is cut
    off at ``deadline_s`` of wall-clock time (``TimeoutError``)."""
    import http.client
    import socket
    import ssl
    import time

    if _hosted():
        raise SendBlockedError("the page reader never runs in hosted mode")
    end = time.monotonic() + deadline_s
    scheme, host, port, ip, path = policy.check(url)
    base = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection

    class _Pinned(base):
        def connect(self):  # noqa: ANN202 - to the CHECKED address; SNI and Host = the name
            left = max(0.1, min(timeout, end - time.monotonic()))
            sock = socket.create_connection((ip, port), left)
            if scheme == "https":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            self.sock = sock
            raw.append(sock)

    raw: list = []  # the connected socket (http.client may drop its own reference)
    conn = _Pinned(host, port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Accept-Encoding": "identity", **(headers or {})})
        resp = conn.getresponse()
        chunks, got = [], 0
        while got <= max_bytes:
            if time.monotonic() > end:
                raise TimeoutError(f"the page took over {deadline_s:.0f}s")
            if raw:  # a silent server can't hold a read past the deadline
                raw[0].settimeout(max(0.05, end - time.monotonic()))
            chunk = resp.read1(min(65536, max_bytes + 1 - got))  # what has arrived
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
        body = b"".join(chunks)[:max_bytes]
        return int(resp.status), {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()
