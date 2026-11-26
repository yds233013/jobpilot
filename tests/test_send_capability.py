"""The one-time send capability: only the approval handler mints it, it names exactly one
draft / one event body, it works once, and only inside the executor's scope. Every other
path to drafts.send / events.insert stays blocked (checked at the HTTP guard)."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import httplib2
import pytest

from jobpilot import send_guard
from jobpilot.assistant import approval, executor
from jobpilot.errors import SendBlockedError
from jobpilot.send_guard import (
    DRAFTS_SEND,
    GuardedHttp,
    SendCapability,
    build_service,
    canonical_json_sha,
    capability_scope,
    claim_minter_key,
    mint_capability,
)

U = "https://gmail.googleapis.com/gmail/v1/users/me"
CAL = "https://www.googleapis.com/calendar/v3/calendars"
NOW = datetime(2026, 10, 27, 16, 0, tzinfo=UTC)


class JsonHttp:
    """Stands in for httplib2.Http; answers every request with one JSON body."""

    timeout = 30

    def __init__(self, reply: dict | None = None):
        self.requests: list[tuple[str, str, object]] = []
        self.reply = reply or {}

    def request(self, uri, method="GET", body=None, headers=None, *args, **kwargs):
        self.requests.append((method, uri, body))
        return httplib2.Response({"status": "200", "content-type": "application/json"}), \
            json.dumps(self.reply).encode()  # fmt: skip


def email_cap(draft="r-1", action_id=1):
    return approval._mint(SimpleNamespace(kind="email", id=action_id, payload={"draft_id": draft}))


EVENT = {"event_id": "jpabc123", "title": "Lunch", "start_iso": "2026-10-29T12:00:00-07:00",
         "end_iso": "2026-10-29T13:00:00-07:00", "timezone": "America/Los_Angeles",
         "attendees": ["priya@acme.com"], "description": None, "add_meet_link": False}  # fmt: skip


def event_cap(payload=EVENT, action_id=2):
    return approval._mint(SimpleNamespace(kind="event", id=action_id, payload=payload))


def send_draft(http, draft="r-1", uri=f"{U}/drafts/send"):
    return GuardedHttp(http).request(uri, "POST", body=json.dumps({"id": draft}))


def test_without_a_capability_both_endpoints_stay_blocked():
    inner = JsonHttp()
    with pytest.raises(SendBlockedError, match="no send capability"):
        send_draft(inner)
    with pytest.raises(SendBlockedError):
        GuardedHttp(inner).request(f"{CAL}/primary/events?sendUpdates=all", "POST",
                                   body=json.dumps(executor.event_body(EVENT)))  # fmt: skip
    assert inner.requests == []


def test_only_the_approval_module_can_mint():
    with pytest.raises(SendBlockedError, match="only the approval handler"):
        mint_capability(object(), kind=DRAFTS_SEND, target="r-1", action_id=1)
    g = {"__name__": "jobpilot.assistant.approval", "sg": send_guard}  # a spoofed module name
    with pytest.raises(SendBlockedError):
        exec("sg.mint_capability(None, kind=sg.DRAFTS_SEND, target='d-1', action_id=9)", g)
    with pytest.raises(SendBlockedError, match="already claimed"):
        claim_minter_key()  # approval.py claimed it at import; nobody else can
    for name in ("_LIVE", "_ACTIVE", "_MINT_KEY", "MINTER_MODULE"):
        assert not hasattr(send_guard, name)
    with pytest.raises(SendBlockedError):
        SendCapability(object(), kind=DRAFTS_SEND, target="r-1", body_sha=None, action_id=1)


def test_a_forged_capability_object_is_useless():
    forged = object.__new__(SendCapability)
    for k, v in {
        "kind": DRAFTS_SEND,
        "target": "r-1",
        "body_sha": None,
        "action_id": 1,
        "_token": "0" * 32,
    }.items():
        object.__setattr__(forged, k, v)
    inner = JsonHttp()
    with capability_scope(forged), pytest.raises(SendBlockedError, match="forged"):
        send_draft(inner)
    assert inner.requests == []


def test_one_capability_one_matching_request():
    inner, cap = JsonHttp(), email_cap("r-1")
    with capability_scope(cap):
        with pytest.raises(SendBlockedError, match="another item"):
            send_draft(inner, "r-2")  # approval for A used on B
        with pytest.raises(SendBlockedError):
            GuardedHttp(inner).request(f"{U}/messages/send", "POST", body=b"{}")
        with pytest.raises(SendBlockedError):
            GuardedHttp(inner).request(
                "https://gmail.googleapis.com/upload/gmail/v1/users/me/drafts/send", "POST",
                body=json.dumps({"id": "r-1"}))  # fmt: skip
        send_draft(inner, "r-1")  # the approved one: passes once
        with pytest.raises(SendBlockedError, match="already used"):
            send_draft(inner, "r-1")  # a retry / double click
    assert [r[1] for r in inner.requests] == [f"{U}/drafts/send"]


def test_capability_only_works_inside_its_scope():
    inner, cap = JsonHttp(), email_cap("r-1")
    with pytest.raises(SendBlockedError, match="no send capability"):
        send_draft(inner)  # minted but not in scope
    with capability_scope(cap):
        pass
    with capability_scope(cap), pytest.raises(SendBlockedError, match="already used, revoked"):
        send_draft(inner)  # the scope revoked it on exit
    assert inner.requests == []


def test_event_capability_binds_the_exact_body_and_send_updates():
    body = executor.event_body(EVENT)
    inner = JsonHttp()
    cases = [
        (f"{CAL}/primary/events", body, "sendUpdates=all"),
        (f"{CAL}/primary/events?sendUpdates=none", body, "sendUpdates=all"),
        (f"{CAL}/primary/events?sendUpdates=all", {**body, "summary": "Other"}, "event differs"),
        (f"{CAL}/primary/events?sendUpdates=all",
         {**body, "attendees": [{"email": "boss@evil.example"}]}, "event differs"),
        (f"{CAL}/other@group.calendar.google.com/events?sendUpdates=all", body, "not an endpoint"),
    ]  # fmt: skip
    cap = event_cap()
    with capability_scope(cap):
        for uri, b, why in cases:
            with pytest.raises(SendBlockedError, match=why):
                GuardedHttp(inner).request(uri, "POST", body=json.dumps(b))
        GuardedHttp(inner).request(f"{CAL}/primary/events?sendUpdates=all", "POST",
                                   body=json.dumps(body))  # fmt: skip
    assert len(inner.requests) == 1


def _cfg():
    return SimpleNamespace(user_email="me@example.com", user_name="Casey")


def test_real_gmail_client_send_goes_through_the_guard():
    from google.oauth2.credentials import Credentials

    from jobpilot.mail.gmail import GmailProvider

    inner = JsonHttp({"id": "m-9", "threadId": "t-1", "labelIds": ["SENT"]})
    creds = Credentials(token="t")
    with patch("jobpilot.send_guard._raw_http", return_value=inner):
        svc = build_service("gmail", "v1", creds)
        gmail = GmailProvider(svc, user_email="me@example.com")
        with pytest.raises(SendBlockedError):  # the plain client path: blocked
            svc.users().drafts().send(userId="me", body={"id": "r-1"}).execute()
        with pytest.raises(SendBlockedError):  # wrong draft for this capability
            executor._deliver_draft(gmail, "r-2", email_cap("r-1"), _cfg(), NOW)
        res = executor._deliver_draft(gmail, "r-1", email_cap("r-1"), _cfg(), NOW)
    assert res == {"message_id": "m-9", "thread_id": "t-1"}
    sends = [r for r in inner.requests if r[1].split("?")[0].endswith("/drafts/send")]
    assert len(sends) == 1 and json.loads(sends[0][2]) == {"id": "r-1"}


def test_real_calendar_client_insert_goes_through_the_guard():
    from google.oauth2.credentials import Credentials

    from jobpilot.calendar.gcal import GoogleCalendarProvider

    inner = JsonHttp({"id": "jpabc123", "htmlLink": "https://calendar.google.com/x"})
    with patch("jobpilot.send_guard._raw_http", return_value=inner):
        cal = GoogleCalendarProvider(build_service("calendar", "v3", Credentials(token="t")))
        with pytest.raises(SendBlockedError):
            cal._svc.events().insert(calendarId="primary", body=executor.event_body(EVENT),
                                     sendUpdates="all").execute()  # fmt: skip
        changed = {**EVENT, "attendees": ["boss@evil.example"]}
        with pytest.raises(SendBlockedError, match="differs"):
            executor._insert_event(cal, changed, event_cap(EVENT))
        res = executor._insert_event(cal, EVENT, event_cap(EVENT))
    assert res["event_id"] == "jpabc123"
    [(method, uri, body)] = [r for r in inner.requests if r[0] == "POST"]
    assert "sendUpdates=all" in uri
    assert canonical_json_sha(json.loads(body)) == canonical_json_sha(executor.event_body(EVENT))
