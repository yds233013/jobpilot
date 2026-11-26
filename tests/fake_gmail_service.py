"""A fake *googleapiclient* Gmail service that behaves like the real one where it matters.

* Charges Gmail quota units per call against a per-minute budget on a fake clock and
  raises the same 403 rateLimitExceeded HttpError real Gmail returned to us (optionally
  with Retry-After), so GmailProvider + QuotaLimiter + retry are tested end to end.
* messages.get honours format=metadata (headers + snippet only) vs full.
* history.list returns 404 for a too-old startHistoryId.
* drafts: Gmail replaces our Message-ID, keeps X- headers, does not index them for
  search, rfc822msgid: never matches drafts, lists are newest first.
"""

from __future__ import annotations

import base64
import copy
import email
import itertools
import json
import re
import uuid
from collections import Counter, deque
from unittest.mock import MagicMock

import httplib2
from conftest import RecordingHttp
from googleapiclient.errors import HttpError

from jobpilot.quota import GMAIL_COSTS
from jobpilot.send_guard import GuardedHttp


class FakeClock:
    def __init__(self, start: float = 1000.0):
        self.t = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


def http_error(status, reason="", retry_after=None, message="boom"):
    headers = {"status": str(status)}
    if retry_after is not None:
        headers["retry-after"] = str(retry_after)
    body = {
        "error": {
            "code": status,
            "message": message,
            "errors": [{"reason": reason}] if reason else [],
        }
    }
    return HttpError(httplib2.Response(headers), json.dumps(body).encode())


class _Req:
    def __init__(self, svc, method, fn):
        self.svc, self.method, self.fn = svc, method, fn

    def execute(self):
        self.svc.charge(self.method)
        return self.fn()


def gmail_resource(i: int, *, history_id: int, labels=("INBOX",)) -> dict:
    headers = [
        {"name": "From", "value": f"Person {i} <p{i}@acme.example>"},
        {"name": "To", "value": "me@example.com"},
        {"name": "Subject", "value": f"Message {i}"},
        {"name": "Message-ID", "value": f"<m{i}@acme.example>"},
    ]
    body = base64.urlsafe_b64encode(f"Body of message {i}".encode()).decode()
    return {
        "id": f"m{i}", "threadId": f"t{i}", "labelIds": list(labels), "snippet": f"snip {i}",
        "historyId": str(history_id), "internalDate": str(1793116800000 + i * 1000),
        "payload": {"mimeType": "text/plain", "filename": "", "headers": headers,
                    "body": {"data": body, "size": 20}},
    }  # fmt: skip


class FakeGmailService:
    def __init__(
        self,
        clock: FakeClock,
        *,
        n_messages=0,
        units_per_minute=None,
        retry_after=None,
        history_id=5000,
        oldest_history_id=4000,
    ):
        self.clock = clock
        self.units_per_minute = units_per_minute
        self.retry_after = retry_after
        self.spent: deque[tuple[float, int]] = deque()
        self.calls: Counter = Counter()
        self.rejected = 0
        self.msgs = {
            f"m{i}": gmail_resource(i, history_id=history_id - n_messages + i)
            for i in range(n_messages)
        }
        self.order = list(self.msgs)[::-1]  # newest first
        self.history_id = history_id
        self.oldest_history_id = oldest_history_id
        self.hist: list[dict] = []
        self.queries: list[str | None] = []
        self.draft_store: dict[str, dict] = {}
        self._draft_ids = itertools.count(1)
        self._http = MagicMock(http=GuardedHttp(RecordingHttp()))  # passes assert_guarded

    # -- quota ---------------------------------------------------------------
    def charge(self, method):
        cost = GMAIL_COSTS[method]
        now = self.clock()
        while self.spent and self.spent[0][0] <= now - 60:
            self.spent.popleft()
        if self.units_per_minute and sum(u for _, u in self.spent) + cost > self.units_per_minute:
            self.rejected += 1
            raise http_error(
                403,
                "rateLimitExceeded",
                self.retry_after,
                "Quota exceeded for quota metric 'Total Query Cost' and limit "
                "'Units per minute per user'",
            )
        self.spent.append((now, cost))
        self.calls[method] += 1

    @property
    def units_spent(self) -> int:
        return sum(GMAIL_COSTS[m] * n for m, n in self.calls.items())

    # -- resources -----------------------------------------------------------
    def users(self):
        return self

    def getProfile(self, userId):
        return _Req(
            self,
            "users.getProfile",
            lambda: {"emailAddress": "me@example.com", "historyId": str(self.history_id)},
        )

    def messages(self):
        return _Messages(self)

    def threads(self):
        return _Threads(self)

    def history(self):
        return _History(self)

    def drafts(self):
        return _Drafts(self)


def _page(items, max_results, token):
    start = int(token or 0)
    end = start + max_results
    return items[start:end], (str(end) if end < len(items) else None)


class _Messages:
    def __init__(self, svc):
        self.svc = svc

    def list(self, userId, q=None, maxResults=100, pageToken=None):
        self.svc.queries.append(q)

        def run():
            ids, nxt = _page(self.svc.order, maxResults, pageToken)
            out = {"messages": [{"id": i, "threadId": self.svc.msgs[i]["threadId"]} for i in ids]}
            if nxt:
                out["nextPageToken"] = nxt
            return out

        return _Req(self.svc, "users.messages.list", run)

    def get(self, userId, id, format="full"):
        def run():
            if id not in self.svc.msgs:
                raise http_error(404, "notFound")
            res = copy.deepcopy(self.svc.msgs[id])
            if format == "metadata":
                res["payload"] = {
                    "mimeType": res["payload"]["mimeType"],
                    "headers": res["payload"]["headers"],
                }
            return res

        return _Req(self.svc, "users.messages.get", run)


class _Threads:
    def __init__(self, svc):
        self.svc = svc

    def get(self, userId, id, format="full"):
        msgs = [copy.deepcopy(m) for m in self.svc.msgs.values() if m["threadId"] == id]
        return _Req(self.svc, "users.threads.get", lambda: {"id": id, "messages": msgs})


class _History:
    def __init__(self, svc):
        self.svc = svc

    def list(self, userId, startHistoryId, pageToken=None, maxResults=500):
        def run():
            if int(startHistoryId) < self.svc.oldest_history_id:
                raise http_error(404, "notFound", message="Requested entity was not found.")
            items = [h for h in self.svc.hist if int(h["id"]) > int(startHistoryId)]
            page, nxt = _page(items, 2, pageToken)  # tiny pages to exercise pagination
            out = {"history": page, "historyId": str(self.svc.history_id)}
            if nxt:
                out["nextPageToken"] = nxt
            return out

        return _Req(self.svc, "users.history.list", run)


class _Drafts:
    def __init__(self, svc):
        self.svc = svc

    def create(self, userId, body):
        def run():
            raw = base64.urlsafe_b64decode(body["message"]["raw"])
            parsed = email.message_from_bytes(raw)
            draft_id = f"r{next(self.svc._draft_ids)}"
            headers = [{"name": k, "value": v} for k, v in parsed.items() if k != "Message-ID"]
            headers.append(
                {"name": "Message-ID", "value": f"<CA{uuid.uuid4().hex}@mail.gmail.com>"}
            )  # Gmail's
            self.svc.draft_store[draft_id] = {
                "id": draft_id,
                "message": {
                    "id": f"dm{draft_id}",
                    "threadId": body["message"].get("threadId", f"dt{draft_id}"),
                    "labelIds": ["DRAFT"],
                    "payload": {"mimeType": "text/plain", "headers": headers},
                },
            }
            return {"id": draft_id, "message": {"id": f"dm{draft_id}"}}

        return _Req(self.svc, "users.drafts.create", run)

    @staticmethod
    def _matches(draft, q):
        hdrs = {h["name"].lower(): h["value"] for h in draft["message"]["payload"]["headers"]}
        for term in re.findall(r'\w+:"[^"]*"|\S+', q or ""):
            key, _, value = term.partition(":")
            value = value.strip('"')
            if key == "to":
                if value.lower() not in hdrs.get("to", "").lower():
                    return False
            elif key == "subject":
                want = re.findall(r"\w+", value.lower())
                have = re.findall(r"\w+", hdrs.get("subject", "").lower())
                if not any(have[i : i + len(want)] == want for i in range(len(have) + 1)):
                    return False
            else:  # rfc822msgid: and bare words (custom headers are not indexed)
                return False
        return True

    def list(self, userId, maxResults=100, pageToken=None, q=None):
        def run():
            ids = [
                d
                for d in reversed(self.svc.draft_store)
                if self._matches(self.svc.draft_store[d], q)
            ]
            page, nxt = _page(ids, maxResults, pageToken)
            # like Gmail: each entry carries the draft's message id and threadId
            out = {"drafts": [{"id": i, "message": {
                "id": self.svc.draft_store[i]["message"].get("id"),
                "threadId": self.svc.draft_store[i]["message"].get("threadId")}}
                for i in page]}  # fmt: skip
            if nxt:
                out["nextPageToken"] = nxt
            return out

        return _Req(self.svc, "users.drafts.list", run)

    def get(self, userId, id, format="full"):
        return _Req(self.svc, "users.drafts.get", lambda: copy.deepcopy(self.svc.draft_store[id]))
