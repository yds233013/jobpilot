"""Gmail implementation of :class:`MailProvider`. Read + draft only; never sends.

Quota: every request first takes its cost (in Gmail quota units) from a per-user
:class:`~jobpilot.quota.QuotaLimiter`; rate-limit errors are retried with long waits.
Caching: messages are cached by id (``MessageCache``), so re-runs never refetch.
"""

from __future__ import annotations

import base64
import logging
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate
from typing import Protocol

from jobpilot.errors import NotFoundError
from jobpilot.mail.mime import header_value, parse_message
from jobpilot.mail.models import Draft, Message, Thread
from jobpilot.quota import DEFAULT_UNITS_PER_MINUTE, GMAIL_COSTS, QuotaLimiter, shared_limiter
from jobpilot.retry import RetryPolicy, call_with_retry
from jobpilot.send_guard import assert_guarded, build_service

log = logging.getLogger(__name__)
HTTP_TIMEOUT_SECONDS = 30
# A neutral, common header name; Gmail preserves custom headers on drafts (verified
# live). Not X-Entity-Ref-ID: it has known grouping side effects for recipients.
DRAFT_REF_HEADER = "X-Correlation-ID"
LEGACY_REF_HEADERS = ("X-Entity-Ref-ID", "X-Draft-Ref")  # still read during reconcile
# Never new mail for us: spam, trash, drafts (including our own), sent, chats.
SKIP_LABELS = frozenset({"SPAM", "TRASH", "DRAFT", "SENT", "CHAT"})
FULL_SYNC_EXCLUDE = "-in:sent -in:drafts -in:chats"  # list excludes spam/trash by default


def _as_list(value: Sequence[str] | str | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return [v.strip() for v in value if v and v.strip()]


def build_mime(
    *,
    to: Sequence[str] | str,
    subject: str,
    body: str,
    in_reply_to: str | None = None,
    references: Sequence[str] | None = None,
    cc: Sequence[str] | None = None,
    from_addr: str | None = None,
    draft_ref: str | None = None,
) -> EmailMessage:
    """The draft's MIME message. No Message-ID is set: Gmail assigns its own anyway."""
    recipients = _as_list(to)
    if not recipients:
        raise ValueError("A draft needs at least one recipient")
    msg = EmailMessage()
    if from_addr:
        msg["From"] = from_addr
    msg["To"] = ", ".join(recipients)
    if cc_list := _as_list(cc):
        msg["Cc"] = ", ".join(cc_list)
    msg["Subject"] = subject  # EmailMessage rejects CR/LF here (header injection)
    msg["Date"] = formatdate(localtime=False)
    if draft_ref:
        msg[DRAFT_REF_HEADER] = draft_ref  # preserved by Gmail on drafts (not searchable)
    refs = list(references or [])
    if in_reply_to:
        if in_reply_to not in refs:
            refs.append(in_reply_to)
        msg["In-Reply-To"] = in_reply_to
    if refs:
        msg["References"] = " ".join(refs)
    msg.set_content(body)
    return msg


def _draft_ref(message: dict) -> str | None:
    """Our reference from the current header, or from either legacy name."""
    for name in (DRAFT_REF_HEADER, *LEGACY_REF_HEADERS):
        value = (header_value(message, name) or "").strip()
        if value:
            return value
    return None


class MessageCache(Protocol):
    def get(self, message_id: str) -> tuple[str, dict] | None: ...  # (format, resource)

    def put(self, message_id: str, resource: dict, fmt: str) -> None: ...

    def delete(self, message_id: str) -> None: ...

    def update_labels(self, message_id: str, add: Sequence[str], remove: Sequence[str]) -> None: ...


@dataclass
class SyncResult:
    history_id: str | None
    added: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)  # gone, or moved to spam/trash
    label_changes: int = 0
    full: bool = False  # True when we fell back to a bounded full listing
    truncated: bool = False  # the full listing hit its bound (backfill continues later)
    skipped: int = 0  # added messages dropped (SPAM/TRASH/DRAFT/SENT/CHAT)
    rescued: list[str] = field(default_factory=list)  # moved out of spam/trash to inbox
    backfill_query: str | None = None  # where a truncated full listing should resume
    backfill_token: str | None = None


class GmailProvider:
    def __init__(
        self,
        service,
        *,
        user_email: str = "",
        policy: RetryPolicy = RetryPolicy(),
        sleep: Callable[[float], None] = time.sleep,
        limiter: QuotaLimiter | None = None,
        cache: MessageCache | None = None,
    ) -> None:
        assert_guarded(service)  # refuse services not built on the guarded transport
        self._svc = service
        self._user_email = user_email
        self._policy = policy
        self._sleep = sleep
        self._limiter = limiter or shared_limiter(user_email, DEFAULT_UNITS_PER_MINUTE)
        self._cache = cache
        self.usage: Counter = Counter()  # quota units charged, per endpoint
        self.calls: Counter = Counter()

    @classmethod
    def from_credentials(cls, creds, **kwargs) -> GmailProvider:
        # The service is always built on the allow-listing transport.
        service = call_with_retry(
            lambda: build_service("gmail", "v1", creds, timeout=HTTP_TIMEOUT_SECONDS)
        )
        return cls(service, **kwargs)

    def _exec(self, method: str, request_factory: Callable[[], object], *, is_write=False):
        """Charge quota, then execute; each retry attempt is charged again (Gmail does)."""
        cost = GMAIL_COSTS[method]

        def attempt():
            self._limiter.acquire(cost, what=method)
            self.usage[method] += cost  # every attempt is charged by Gmail, so count it
            self.calls[method] += 1
            return request_factory().execute()

        return call_with_retry(
            attempt,
            is_write=is_write,
            policy=self._policy,
            sleep=self._sleep,
            what=method,
            on_rate_limit=self._limiter.penalize,
        )

    def close(self) -> None:
        close = getattr(self._cache, "close", None)
        if close is not None:
            close()

    def _users(self):
        return self._svc.users()

    def profile(self) -> dict:
        return self._exec("users.getProfile", lambda: self._users().getProfile(userId="me"))

    # -- reading -------------------------------------------------------------------------

    def list_message_ids(self, query: str, max_results: int = 25) -> list[str]:
        return self._list_ids(query, max_results)[0][:max_results]

    def _list_ids(
        self, query: str, max_results: int, page_token: str | None = None
    ) -> tuple[list[str], str | None]:
        """IDs matching ``query`` from ``page_token`` on, and the token to resume from
        (None when the listing is exhausted). Stops on a page boundary, so resuming
        from the returned token never skips or repeats a message."""
        ids: list[str] = []
        while len(ids) < max_results:
            want = min(500, max_results - len(ids))
            resp = self._exec(
                "users.messages.list",
                lambda token=page_token, want=want: (
                    self._users()
                    .messages()
                    .list(userId="me", q=query, maxResults=want, pageToken=token)
                ),
            )
            ids += [m["id"] for m in resp.get("messages", [])]
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return ids, page_token

    def backfill(
        self, query: str, page_token: str | None, max_results: int
    ) -> tuple[list[str], str | None]:
        """Continue a truncated full listing from ``page_token``."""
        return self._list_ids(query, max_results, page_token)

    def _fetch(self, message_id: str, fmt: str) -> dict:
        res = self._exec(
            "users.messages.get",
            lambda: self._users().messages().get(userId="me", id=message_id, format=fmt),
        )
        if self._cache is not None:
            self._cache.put(message_id, res, fmt)
        return res

    def search(self, query: str, max_results: int = 25) -> list[Message]:
        """IDs via messages.list, then headers only (format=metadata), cached.

        Returned messages have ``is_full=False`` unless already cached in full; call
        :meth:`get_message` for the body.
        """
        out = []
        for message_id in self.list_message_ids(query, max_results):
            cached = self._cache.get(message_id) if self._cache is not None else None
            if cached is not None:
                fmt, res = cached
            else:
                fmt, res = "metadata", self._fetch(message_id, "metadata")
            out.append(parse_message(res, is_full=fmt == "full"))
        return out

    def get_message(self, id: str) -> Message:
        """Full message (body included), from the cache when possible."""
        cached = self._cache.get(id) if self._cache is not None else None
        if cached is not None and cached[0] == "full":
            return parse_message(cached[1])
        return parse_message(self._fetch(id, "full"))

    def get_thread(self, thread_id: str) -> Thread:
        res = self._exec(
            "users.threads.get",
            lambda: self._users().threads().get(userId="me", id=thread_id, format="full"),
        )
        if self._cache is not None:
            for m in res.get("messages", []):
                self._cache.put(m["id"], m, "full")
        msgs = sorted((parse_message(m) for m in res.get("messages", [])), key=lambda m: m.date)
        return Thread(id=res.get("id", thread_id), messages=msgs)

    # -- incremental sync ----------------------------------------------------------------

    def sync(
        self,
        since_history_id: str | None,
        *,
        full_sync_days: int = 30,
        max_full_results: int = 2000,
    ) -> SyncResult:
        """What changed since ``since_history_id`` (users.history.list).

        If there is no stored id, or Gmail says it is too old (404), fall back to a
        bounded full listing (``newer_than:{full_sync_days}d``). The returned
        ``history_id`` is the one to store for next time. Label changes and deletions
        are applied to the message cache.
        """
        if since_history_id:
            try:
                return self._history(since_history_id)
            except NotFoundError:
                log.warning(
                    "historyId %s is too old; falling back to a %d-day full sync",
                    since_history_id, full_sync_days,
                )  # fmt: skip
        start = self.profile().get("historyId")  # take it *before* listing: nothing missed
        query = f"newer_than:{full_sync_days}d {FULL_SYNC_EXCLUDE}"
        ids, token = self._list_ids(query, max_full_results)
        if token:
            log.warning(
                "full sync stopped at %d messages (max_full_results); the rest of the "
                "%d-day window will be backfilled on the next runs", len(ids), full_sync_days,
            )  # fmt: skip
        return SyncResult(
            history_id=str(start) if start else None,
            added=ids,
            full=True,
            truncated=bool(token),
            backfill_query=query if token else None,
            backfill_token=token,
        )

    def _history(self, start: str) -> SyncResult:
        result = SyncResult(history_id=start)
        page_token = None
        seen: set[str] = set()
        rescue: set[str] = set()  # SPAM/TRASH was removed from these
        latest_labels: dict[str, set[str]] = {}
        while True:
            resp = self._exec(
                "users.history.list",
                lambda token=page_token: (
                    self._users()
                    .history()
                    .list(userId="me", startHistoryId=start, pageToken=token, maxResults=500)
                ),
            )
            for h in resp.get("history", []):
                for item in h.get("messagesAdded", []):
                    mid = item["message"]["id"]
                    if set(item["message"].get("labelIds", [])) & SKIP_LABELS:
                        result.skipped += 1  # spam/trash/draft/sent: never "new mail"
                        continue
                    if mid not in seen:
                        seen.add(mid)
                        result.added.append(mid)
                for item in h.get("messagesDeleted", []):
                    mid = item["message"]["id"]
                    result.deleted.append(mid)
                    if self._cache is not None:
                        self._cache.delete(mid)
                for key, sign in (("labelsAdded", 1), ("labelsRemoved", -1)):
                    for item in h.get(key, []):
                        result.label_changes += 1
                        mid = item["message"]["id"]
                        if "labelIds" in item["message"]:
                            latest_labels[mid] = set(item["message"]["labelIds"])
                        changed = set(item.get("labelIds", [])) & {"SPAM", "TRASH"}
                        if sign > 0 and changed:
                            result.deleted.append(mid)  # unqueue it
                            rescue.discard(mid)
                        elif sign < 0 and changed:
                            rescue.add(mid)
                        if self._cache is not None:
                            labels = item.get("labelIds", [])
                            self._cache.update_labels(
                                item["message"]["id"],
                                labels if sign > 0 else [],
                                labels if sign < 0 else [],
                            )
            if resp.get("historyId"):
                result.history_id = str(resp["historyId"])
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        for mid in sorted(rescue):  # "not spam" / restored from trash, now in the inbox
            labels = latest_labels.get(mid, set())
            if "INBOX" in labels and not labels & SKIP_LABELS:
                result.rescued.append(mid)
                if mid not in seen:
                    seen.add(mid)
                    result.added.append(mid)
                result.deleted = [d for d in result.deleted if d != mid]
        result.added = [m for m in result.added if m not in set(result.deleted)]
        return result

    # -- drafts --------------------------------------------------------------------------

    def create_draft(
        self,
        to: Sequence[str] | str,
        subject: str,
        body: str,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
        cc: Sequence[str] | None = None,
        references: Sequence[str] | None = None,
        draft_ref: str | None = None,
    ) -> str:
        mime = build_mime(
            to=to,
            subject=subject,
            body=body,
            in_reply_to=in_reply_to,
            references=references,
            cc=cc,
            from_addr=self._user_email or None,
            draft_ref=draft_ref,
        )
        message: dict = {"raw": base64.urlsafe_b64encode(mime.as_bytes()).decode("ascii")}
        if thread_id:
            message["threadId"] = thread_id
        res = self._exec(
            "users.drafts.create",
            lambda: self._users().drafts().create(userId="me", body={"message": message}),
            is_write=True,
        )
        return res["id"]

    def list_draft_threads(self) -> dict[str, str | None]:
        """draft id -> thread id for EVERY draft, from drafts.list alone: its entries
        already carry ``message.threadId``, so no per-draft drafts.get is needed."""
        out: dict[str, str | None] = {}
        page_token = None
        while True:
            resp = self._exec(
                "users.drafts.list",
                lambda token=page_token: (
                    self._users().drafts().list(userId="me", maxResults=500, pageToken=token)
                ),
            )
            for d in resp.get("drafts", []):
                out[d["id"]] = (d.get("message") or {}).get("threadId")
            page_token = resp.get("nextPageToken")
            if not page_token:
                return out

    def list_drafts(self, query: str | None = None, max_results: int | None = 100) -> list[Draft]:
        """Drafts matching ``query`` (Gmail search syntax), newest first.

        Each draft is fetched with ``format=metadata`` (headers only), so
        ``Draft.body`` is empty here; narrow the list with ``query`` to keep it cheap.
        """
        limit = float("inf") if max_results is None else max_results
        ids: list[str] = []
        page_token = None
        while len(ids) < limit:
            want = int(min(500, limit - len(ids)))
            params = {"userId": "me", "maxResults": want, "pageToken": page_token}
            if query:
                params["q"] = query
            resp = self._exec(
                "users.drafts.list", lambda params=params: self._users().drafts().list(**params)
            )
            ids += [d["id"] for d in resp.get("drafts", [])]
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        drafts = []
        for draft_id in ids[: None if max_results is None else max_results]:
            full = self._exec(
                "users.drafts.get",
                lambda i=draft_id: self._users().drafts().get(userId="me", id=i, format="metadata"),
            )
            m = parse_message(full["message"], is_full=False)
            drafts.append(
                Draft(
                    id=full["id"],
                    thread_id=m.thread_id,
                    to=m.to,
                    cc=m.cc,
                    subject=m.subject,
                    body=m.body_text,
                    in_reply_to=m.in_reply_to,
                    references=m.references,
                    rfc822_message_id=m.rfc822_message_id,
                    draft_ref=_draft_ref(full["message"]),
                )
            )
        return drafts
