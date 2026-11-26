import base64
import email
import json
import socket
import ssl

import httplib2
import pytest
from conftest import gmail_message, guarded_service, part
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError

from jobpilot.errors import (
    AuthExpiredError,
    ClientError,
    NetworkError,
    NotFoundError,
    PermissionDeniedError,
    ProviderTimeout,
    ServerError,
)
from jobpilot.mail.base import MailProvider, reply_args, reply_subject
from jobpilot.mail.gmail import GmailProvider, build_mime
from jobpilot.mail.mime import parse_message
from jobpilot.retry import RetryPolicy, call_with_retry, map_error


def http_error(status: int, reason: str = "") -> HttpError:
    body = {
        "error": {
            "code": status,
            "message": "boom",
            "errors": [{"reason": reason}] if reason else [],
        }
    }
    return HttpError(httplib2.Response({"status": status}), json.dumps(body).encode())


class Sleeps(list):
    def __call__(self, seconds):
        self.append(seconds)


@pytest.fixture
def svc():
    return guarded_service()


@pytest.fixture
def sleeps():
    return Sleeps()


@pytest.fixture
def gmail(svc, sleeps):
    return GmailProvider(
        svc,
        user_email="candidate@example.com",
        sleep=sleeps,
        policy=RetryPolicy(max_attempts=4, base_delay=1, max_delay=8),
    )


def drafts_api(svc):
    return svc.users.return_value.drafts.return_value


def messages_api(svc):
    return svc.users.return_value.messages.return_value


def sent_mime(svc) -> email.message.Message:
    body = drafts_api(svc).create.call_args.kwargs["body"]
    raw = base64.urlsafe_b64decode(body["message"]["raw"])
    return email.message_from_bytes(raw), body


def test_gmail_provider_satisfies_protocol(gmail):
    assert isinstance(gmail, MailProvider)


def test_reply_draft_threads_correctly(gmail, svc):
    original = parse_message(
        gmail_message(
            part("text/plain", "Are you free?"),
            headers=[
                {"name": "References", "value": "<root@x>"},
            ],
        )
    )
    drafts_api(svc).create.return_value.execute.return_value = {"id": "d1"}

    draft_id = gmail.create_draft(body="Yes, Tuesday works.", **reply_args(original))

    assert draft_id == "d1"
    mime, body = sent_mime(svc)
    assert body["message"]["threadId"] == "thr1"
    assert mime["In-Reply-To"] == "<abc123@mail.heynoah.io>"
    assert mime["References"] == "<root@x> <abc123@mail.heynoah.io>"
    assert mime["Subject"] == "Re: Interview availability"
    assert mime["To"] == "riley@heynoah.io"
    assert mime["From"] == "candidate@example.com"
    assert mime.get_payload(decode=True).decode().strip() == "Yes, Tuesday works."


def test_in_reply_to_alone_seeds_references(gmail, svc):
    drafts_api(svc).create.return_value.execute.return_value = {"id": "d2"}
    gmail.create_draft(
        "a@x.io", "Re: hi", "body", thread_id="t9", in_reply_to="<p@x>", cc=["b@x.io", "c@x.io"]
    )
    mime, _ = sent_mime(svc)
    assert mime["References"] == "<p@x>"
    assert mime["Cc"] == "b@x.io, c@x.io"


def test_new_draft_has_no_thread_headers(gmail, svc):
    drafts_api(svc).create.return_value.execute.return_value = {"id": "d3"}
    gmail.create_draft(["a@x.io"], "Hello", "body")
    mime, body = sent_mime(svc)
    assert "threadId" not in body["message"]
    assert mime["In-Reply-To"] is None and mime["References"] is None


@pytest.mark.parametrize(
    "subject,expected",
    [
        ("hi", "Re: hi"),
        ("Re: hi", "Re: hi"),
        ("RE: hi", "Re: hi"),
        ("Re: Re: RE: hi", "Re: hi"),
        ("Re[2]: hi", "Re: hi"),
        ("Re [3]: hi", "Re: hi"),
        ("AW: hi", "Re: hi"),
        ("Fwd: hi", "Re: Fwd: hi"),
        ("FW: hi", "Re: FW: hi"),
        ("Re: Fwd: hi", "Re: Fwd: hi"),
        ("Regarding the role", "Re: Regarding the role"),
        ("", "Re:"),
    ],
)
def test_reply_subject(subject, expected):
    assert reply_subject(subject) == expected


def test_reply_args_uses_every_reply_to_address():
    original = parse_message(
        gmail_message(
            part("text/plain", "x"),
            headers=[{"name": "Reply-To", "value": "Riley <riley@acme.example>, hm@acme.example"}],
        )
    )
    assert reply_args(original)["to"] == "riley@acme.example, hm@acme.example"


def test_reply_to_preferred():
    original = parse_message(
        gmail_message(
            part("text/plain", "x"), headers=[{"name": "Reply-To", "value": "talent@acme.example"}]
        )
    )
    assert reply_args(original)["to"] == "talent@acme.example"


def test_build_mime_rejects_header_injection_and_empty_to():
    with pytest.raises(ValueError):
        build_mime(to="a@x.io", subject="hi\r\nBcc: evil@x.io", body="b").as_bytes()
    with pytest.raises(ValueError):
        build_mime(to=[], subject="s", body="b")


def test_list_drafts_paginates_and_passes_query(gmail, svc):
    api = drafts_api(svc)
    api.list.return_value.execute.side_effect = [
        {"drafts": [{"id": "d1"}, {"id": "d2"}], "nextPageToken": "p2"},
        {"drafts": [{"id": "d3"}]},
    ]
    api.get.return_value.execute.side_effect = lambda: {
        "id": api.get.call_args.kwargs["id"],
        "message": gmail_message(part("text/plain", "draft body"), id="m9"),
    }
    drafts = gmail.list_drafts(query="to:riley@heynoah.io")
    assert [d.id for d in drafts] == ["d1", "d2", "d3"]
    first, second = api.list.call_args_list
    assert first.kwargs["q"] == second.kwargs["q"] == "to:riley@heynoah.io"
    assert first.kwargs["pageToken"] is None and second.kwargs["pageToken"] == "p2"
    assert all(c.kwargs["format"] == "metadata" for c in api.get.call_args_list)
    assert drafts[0].thread_id == "thr1" and drafts[0].subject == "Interview availability"


def test_list_drafts_respects_max_results_and_omits_empty_query(gmail, svc):
    api = drafts_api(svc)
    api.list.return_value.execute.return_value = {
        "drafts": [{"id": f"d{i}"} for i in range(5)],
        "nextPageToken": "more",
    }
    api.get.return_value.execute.return_value = {
        "id": "x",
        "message": gmail_message(part("text/plain", "b")),
    }
    assert len(gmail.list_drafts(max_results=3)) == 3
    assert "q" not in api.list.call_args.kwargs
    assert api.list.call_args.kwargs["maxResults"] == 3
    assert api.get.call_count == 3


def test_search_paginates_and_caps(gmail, svc):
    msgs = messages_api(svc)
    msgs.list.return_value.execute.side_effect = [
        {"messages": [{"id": "a"}, {"id": "b"}], "nextPageToken": "p2"},
        {"messages": [{"id": "c"}, {"id": "d"}], "nextPageToken": "p3"},
    ]
    msgs.get.return_value.execute.side_effect = lambda: gmail_message(part("text/plain", "x"))
    found = gmail.search("from:heynoah.io", max_results=3)
    assert len(found) == 3
    assert msgs.list.return_value.execute.call_count == 2
    assert msgs.list.call_args_list[1].kwargs["pageToken"] == "p2"
    assert msgs.list.call_args_list[1].kwargs["maxResults"] == 1


# --- retry & error mapping -----------------------------------------------------------


@pytest.mark.parametrize("status", [500, 503])
def test_reads_retry_with_backoff_then_succeed(gmail, svc, sleeps, status):
    get = messages_api(svc).get.return_value.execute
    get.side_effect = [
        http_error(status),
        http_error(status),
        http_error(status),
        gmail_message(part("text/plain", "finally")),
    ]
    assert gmail.get_message("msg1").body_text == "finally"
    assert get.call_count == 4
    assert len(sleeps) == 3
    # equal jitter: delay n is within [cap/2, cap] with cap = 1, 2, 4
    for delay, cap in zip(sleeps, (1, 2, 4), strict=True):
        assert cap / 2 <= delay <= cap


def test_gives_up_after_max_attempts(gmail, svc, sleeps):
    get = messages_api(svc).get.return_value.execute
    get.side_effect = http_error(503)
    with pytest.raises(ServerError) as ei:
        gmail.get_message("msg1")
    assert ei.value.retryable and ei.value.status == 503
    assert isinstance(ei.value.__cause__, HttpError)
    assert get.call_count == 4 and len(sleeps) == 3


@pytest.mark.parametrize(
    "status,exc",
    [
        (401, AuthExpiredError),
        (403, PermissionDeniedError),
        (404, NotFoundError),
        (400, ClientError),
    ],
)
def test_4xx_not_retried(gmail, svc, sleeps, status, exc):
    get = messages_api(svc).get.return_value.execute
    get.side_effect = http_error(status)
    with pytest.raises(exc) as ei:
        gmail.get_message("msg1")
    assert not ei.value.retryable
    assert get.call_count == 1 and sleeps == []


def test_429_uses_the_long_rate_limit_schedule(gmail, svc, sleeps):
    get = messages_api(svc).get.return_value.execute
    get.side_effect = [http_error(429), http_error(429), gmail_message(part("text/plain", "ok"))]
    assert gmail.get_message("x").body_text == "ok"
    assert 8 <= sleeps[0] <= 12 and 16 <= sleeps[1] <= 24


def test_403_rate_limit_reason_is_retried(gmail, svc, sleeps):
    get = messages_api(svc).get.return_value.execute
    get.side_effect = [
        http_error(403, "userRateLimitExceeded"),
        gmail_message(part("text/plain", "ok")),
    ]
    assert gmail.get_message("x").body_text == "ok"
    assert len(sleeps) == 1


def test_refresh_error_maps_to_auth_expired(gmail, svc, sleeps):
    messages_api(svc).get.return_value.execute.side_effect = RefreshError("invalid_grant")
    with pytest.raises(AuthExpiredError, match="jobpilot auth"):
        gmail.get_message("x")
    assert sleeps == []


def test_read_timeout_is_retried(gmail, svc, sleeps):
    get = messages_api(svc).get.return_value.execute
    get.side_effect = [TimeoutError("timed out"), gmail_message(part("text/plain", "ok"))]
    assert gmail.get_message("x").body_text == "ok"


def test_write_rate_limit_is_retried(gmail, svc, sleeps):
    create = drafts_api(svc).create.return_value.execute
    create.side_effect = [http_error(429), {"id": "d1"}]
    assert gmail.create_draft("a@x.io", "s", "b") == "d1"
    assert create.call_count == 2


@pytest.mark.parametrize("failure", [http_error(500), TimeoutError("t"), TimeoutError()])
def test_ambiguous_write_failure_is_not_retried(gmail, svc, sleeps, failure):
    create = drafts_api(svc).create.return_value.execute
    create.side_effect = failure
    with pytest.raises((ServerError, ProviderTimeout)) as ei:
        gmail.create_draft("a@x.io", "s", "b")
    assert ei.value.write_may_have_happened and not ei.value.retryable
    assert create.call_count == 1 and sleeps == []


@pytest.mark.parametrize(
    "failure",
    [
        ssl.SSLError("bad record mac"),
        ConnectionResetError("reset"),
        ConnectionRefusedError("refused"),
        socket.gaierror("Name or service not known"),
    ],
)
def test_os_and_ssl_errors_are_network_errors(gmail, svc, sleeps, failure):
    get = messages_api(svc).get.return_value.execute
    get.side_effect = [failure, gmail_message(part("text/plain", "ok"))]
    assert gmail.get_message("x").body_text == "ok"  # retried for reads
    create = drafts_api(svc).create.return_value.execute
    create.side_effect = failure
    with pytest.raises(NetworkError) as ei:
        gmail.create_draft("a@x.io", "s", "b")
    assert ei.value.write_may_have_happened and not ei.value.retryable
    assert create.call_count == 1


@pytest.mark.parametrize(
    "failure",
    [
        FileNotFoundError(2, "No such file or directory", "/x/token.json"),
        PermissionError(13, "Permission denied", "/x/jobpilot.db"),
        OSError("generic local failure"),
    ],
)
def test_local_os_errors_are_not_network_errors(gmail, svc, sleeps, failure):
    assert map_error(failure, is_write=False) is None
    get = messages_api(svc).get.return_value.execute
    get.side_effect = failure
    with pytest.raises(type(failure)):
        gmail.get_message("x")
    assert get.call_count == 1 and sleeps == []


def test_unrelated_exceptions_pass_through():
    with pytest.raises(KeyError):
        call_with_retry(lambda: {}["x"], sleep=lambda s: None)
    assert map_error(KeyError("x"), is_write=False) is None


def test_no_send_method_is_ever_touched(gmail, svc):
    drafts_api(svc).create.return_value.execute.return_value = {"id": "d"}
    drafts_api(svc).list.return_value.execute.return_value = {"drafts": []}
    messages_api(svc).list.return_value.execute.return_value = {"messages": []}
    gmail.create_draft("a@x.io", "s", "b")
    gmail.list_drafts()
    gmail.search("x", 5)
    assert not any(".send" in str(c) for c in svc.mock_calls)
