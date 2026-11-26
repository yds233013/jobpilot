import json
from unittest.mock import MagicMock, patch

import pytest
from conftest import RecordingHttp, guarded_service

from jobpilot.errors import SendBlockedError
from jobpilot.retry import call_with_retry
from jobpilot.send_guard import (
    GuardedHttp,
    assert_guarded,
    build_service,
    check_request,
    guarded_authorized_http,
    normalize_path,
    post_form,
)

G = "https://gmail.googleapis.com"
U = f"{G}/gmail/v1/users/me"
CAL = "https://www.googleapis.com/calendar/v3"

ALLOWED = [
    ("GET", f"{U}/profile"),
    ("GET", f"{U}/messages?q=from%3Ax&maxResults=10"),
    ("GET", f"{U}/messages/18c2f?format=full"),
    ("GET", f"{U}/threads"),
    ("GET", f"{U}/threads/abc"),
    ("GET", f"{U}/drafts?maxResults=100"),
    ("GET", f"{U}/drafts/r-123?format=metadata"),
    ("POST", f"{U}/drafts?alt=json"),
    ("GET", f"{U}/labels"),
    ("GET", f"{U}/history?startHistoryId=5000"),
    ("GET", f"{CAL}/calendars/primary/events?singleEvents=true"),
    ("GET", f"{CAL}/users/me/calendarList"),
    ("GET", f"{CAL}/users/me/settings/timezone"),
    ("POST", f"{CAL}/freeBusy"),
    ("POST", "https://oauth2.googleapis.com/token"),
    ("POST", "https://oauth2.googleapis.com/tokeninfo"),
]

BLOCKED = [
    ("POST", f"{U}/messages/send"),
    ("POST", f"{U}/drafts/send"),
    ("POST", f"{G}/upload/gmail/v1/users/me/messages/send?uploadType=multipart"),
    ("POST", f"{G}/upload/gmail/v1/users/me/drafts?uploadType=media"),  # upload variant
    ("POST", f"{U}/messages/SEND"),
    ("POST", f"{U}/messages/%73end"),
    ("POST", f"{U}/messages/%2573end"),  # double-encoded
    ("POST", f"{U}/messages/%252573end"),  # triple-encoded
    ("POST", f"{U}/drafts/send/"),
    ("POST", f"{U}/drafts/send/."),
    ("POST", f"{U}//drafts//send"),
    ("POST", f"{U}/drafts/send;x=1"),
    ("POST", f"{U}/drafts;p=1/send"),
    ("POST", f"{U}/drafts/x/../send"),
    ("POST", f"{U}/drafts%2Fsend"),
    ("POST", f"{U}/drafts/send%00"),
    ("POST", f"{U}/drafts/send%20"),
    ("GET", f"{U}/messages/send"),  # reserved name as an "id"
    ("DELETE", f"{U}/drafts/r-123"),
    ("PUT", f"{U}/drafts/r-123"),
    ("POST", f"{U}/messages/m1/trash"),
    ("POST", f"{U}/messages/import"),
    ("POST", f"{U}/messages"),  # messages.insert
    ("POST", f"{U}/labels"),
    ("POST", f"{U}/history"),
    ("GET", "https://gmail.googleapis.com/gmail/v1/users/other/history"),
    ("POST", f"{U}/settings/forwardingAddresses"),
    ("GET", f"{U}/settings/filters"),
    ("POST", f"{CAL}/calendars/primary/events"),  # events.insert
    ("GET", "https://evil.example.com/gmail/v1/users/me/profile"),
    ("GET", "http://gmail.googleapis.com/gmail/v1/users/me/profile"),  # not https
    ("GET", "https://gmail.googleapis.com/$discovery/rest?version=v1"),
]


@pytest.mark.parametrize("method,uri", ALLOWED)
def test_allow_listed_endpoints_pass(method, uri):
    inner = RecordingHttp()
    GuardedHttp(inner).request(uri, method)
    assert inner.requests == [(method, uri)]


@pytest.mark.parametrize("method,uri", BLOCKED)
def test_everything_else_is_blocked_before_leaving(method, uri):
    inner = RecordingHttp()
    with pytest.raises(SendBlockedError):
        GuardedHttp(inner).request(uri, method, body=b"{}")
    assert inner.requests == []


def test_method_override_header_is_honoured():
    with pytest.raises(SendBlockedError):
        check_request(f"{U}/drafts", "POST", headers={"X-HTTP-Method-Override": "DELETE"})
    check_request(f"{U}/messages", "POST", headers={"x-http-method-override": "GET"})


def test_normalize_path():
    assert normalize_path("/Gmail//V1/users/me/./drafts/;a=b") == "/gmail/v1/users/me/drafts"
    assert normalize_path("/a%252Fb") == "/a/b"
    for bad in ("/a/../b", "/a%00", "/a b", "/a%09b", "/a\\b"):
        with pytest.raises(SendBlockedError):
            normalize_path(bad)
    with pytest.raises(SendBlockedError):
        normalize_path("/%" + "25" * 15 + "41")  # 16 levels of encoding


@pytest.mark.parametrize(
    "uri",
    [
        f"{G}/batch",
        f"{G}/BATCH/gmail/v1",
        f"{G}/batch/gmail/v1",
        f"{G}//Batch//gmail/v1/",
        f"{G}/%62atch/gmail/v1",
        "https://www.googleapis.com/batch/calendar/v3",
    ],
)
def test_batch_is_blocked_entirely(uri):
    inner = RecordingHttp()
    body = b"--b\r\n\r\nGET /gmail/v1/users/me/messages/a HTTP/1.1\r\n\r\n--b--"
    with pytest.raises(SendBlockedError, match="batch"):
        GuardedHttp(inner).request(uri, "POST", body=body)
    assert inner.requests == []


@pytest.mark.parametrize(
    "uri",
    [
        f"{G}/gmail/v1/users/someone@example.com/messages",
        f"{G}/gmail/v1/users/other/drafts",
        f"{G}/gmail/v1/users/0/profile",
    ],
)
def test_gmail_user_is_pinned_to_me(uri):
    with pytest.raises(SendBlockedError):
        check_request(uri, "GET")


def test_new_read_only_endpoints():
    check_request(f"{U}/messages/m1/attachments/a1", "GET")
    check_request(f"{CAL}/calendars/primary/events/e1", "GET")
    for method, uri in [
        ("POST", f"{U}/messages/m1/attachments/a1"),
        ("GET", f"{U}/messages/m1/attachments/send"),
        ("PUT", f"{CAL}/calendars/primary/events/e1"),
        ("DELETE", f"{CAL}/calendars/primary/events/e1"),
        ("POST", f"{CAL}/calendars/primary/events/e1/move"),
    ]:
        with pytest.raises(SendBlockedError):
            check_request(uri, method)


@pytest.mark.parametrize(
    "uri,ok",
    [
        ("https://gmail.googleapis.com:443/gmail/v1/users/me/profile", True),
        ("https://gmail.googleapis.com:8443/gmail/v1/users/me/profile", False),
        ("https://gmail.googleapis.com:0/gmail/v1/users/me/profile", False),
        ("https://gmail.googleapis.com:abc/gmail/v1/users/me/profile", False),
        ("https://user@gmail.googleapis.com/gmail/v1/users/me/profile", False),
        ("https://u:p@gmail.googleapis.com/gmail/v1/users/me/profile", False),
        ("https://gmail.googleapis.com@evil.example/gmail/v1/users/me/profile", False),
    ],
)
def test_port_and_userinfo(uri, ok):
    if ok:
        check_request(uri, "GET")
    else:
        with pytest.raises(SendBlockedError):
            check_request(uri, "GET")


def test_guard_used_by_authorized_http_and_token_refresh():
    inner = RecordingHttp()
    assert GuardedHttp(inner).timeout == 30
    with patch("jobpilot.send_guard._raw_http", return_value=inner):
        authed = guarded_authorized_http(MagicMock(), timeout=5)
        assert isinstance(authed.http, GuardedHttp)
        with pytest.raises(SendBlockedError):
            authed.http.request(f"{U}/messages/send", "POST")
        status, _ = post_form("https://oauth2.googleapis.com/tokeninfo", {"access_token": "t"})
    assert status == 200 and inner.requests == [("POST", "https://oauth2.googleapis.com/tokeninfo")]


def test_service_builders_use_guard_and_static_discovery():
    with patch("googleapiclient.discovery.build") as build, patch("jobpilot.send_guard._raw_http"):
        build_service("gmail", "v1", MagicMock())
    kw = build.call_args.kwargs
    assert isinstance(kw["http"].http, GuardedHttp) and kw["static_discovery"] is True
    from jobpilot.calendar.gcal import GoogleCalendarProvider
    from jobpilot.mail.gmail import GmailProvider

    for cls in (GmailProvider, GoogleCalendarProvider):
        with patch(f"{cls.__module__}.build_service", return_value=guarded_service()) as bs:
            cls.from_credentials(MagicMock())
        assert bs.called


def test_real_build_produces_a_guarded_service_offline():
    from google.oauth2.credentials import Credentials

    from jobpilot.calendar.gcal import GoogleCalendarProvider
    from jobpilot.mail.gmail import GmailProvider

    creds = Credentials(token="t")
    svc = build_service("gmail", "v1", creds)  # bundled discovery doc: no network
    GmailProvider(svc)
    GoogleCalendarProvider(build_service("calendar", "v3", creds))
    with pytest.raises(SendBlockedError):
        svc.users().drafts().create(userId="me", body={}).http.request(f"{U}/drafts/send", "POST")


@pytest.mark.parametrize(
    "cls_path",
    ["jobpilot.mail.gmail.GmailProvider", "jobpilot.calendar.gcal.GoogleCalendarProvider"],
)
def test_providers_refuse_unguarded_services(cls_path):
    import importlib

    mod, _, name = cls_path.rpartition(".")
    cls = getattr(importlib.import_module(mod), name)
    with pytest.raises(SendBlockedError):
        cls(MagicMock())  # a plain mock has no GuardedHttp underneath
    svc = MagicMock()
    svc._http = MagicMock(http=RecordingHttp())
    with pytest.raises(SendBlockedError):
        cls(svc)
    assert_guarded(guarded_service())


def test_blocked_error_is_never_retried():
    calls = []

    def boom():
        calls.append(1)
        raise SendBlockedError("no")

    with pytest.raises(SendBlockedError):
        call_with_retry(boom, sleep=lambda s: None)
    assert calls == [1]


def test_tokeninfo_payload_is_not_in_url():
    inner = RecordingHttp(content=json.dumps({"scope": "a b"}).encode())
    with patch("jobpilot.send_guard._raw_http", return_value=inner):
        post_form("https://oauth2.googleapis.com/tokeninfo", {"access_token": "secret"})
    assert "secret" not in inner.requests[0][1]
