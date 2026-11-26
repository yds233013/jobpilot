"""A per-run view of the mail provider: read each thread/message at most once, list
drafts once, and account for every Gmail call (calls and estimated quota units per
endpoint) so a run can stay inside a budget and report what it used.

Estimates use Gmail's published unit costs and count a ``search`` as one
messages.list plus one messages.get per result (the real provider may serve some of
those from its SQLite cache, so the estimate is an upper bound). When the wrapped
provider measures its own usage (``GmailProvider.usage``), that exact figure is reported
as well.
"""

from __future__ import annotations

from collections import Counter

from jobpilot.mail.models import Draft, Message, Thread
from jobpilot.quota import GMAIL_COSTS


class RunMail:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.calls: Counter = Counter()
        self.units: Counter = Counter()
        self._threads: dict[str, Thread] = {}
        self._messages: dict[str, Message] = {}
        self._searches: dict[tuple[str, int], list[Message]] = {}
        self._draft_threads: dict[str, str | None] | None = None
        self._start_usage = Counter(getattr(inner, "usage", None) or {})

    @classmethod
    def wrap(cls, mail) -> RunMail:
        return mail if isinstance(mail, RunMail) else cls(mail)

    def _charge(self, endpoint: str, n: int = 1) -> None:
        if n:
            self.calls[endpoint] += n
            self.units[endpoint] += GMAIL_COSTS[endpoint] * n

    @property
    def units_used(self) -> int:
        return sum(self.units.values())

    # -- reads (cached for the run) -----------------------------------------------------

    def get_message(self, id: str) -> Message:
        if id not in self._messages or not self._messages[id].is_full:
            self._charge("users.messages.get")
            self._messages[id] = self.inner.get_message(id)
        return self._messages[id]

    def get_thread(self, thread_id: str) -> Thread:
        if thread_id not in self._threads:
            self._charge("users.threads.get")
            thread = self.inner.get_thread(thread_id)
            self._threads[thread_id] = thread
            for m in thread.messages:
                self._messages[m.id] = m
        return self._threads[thread_id]

    def search(self, query: str, max_results: int = 25) -> list[Message]:
        key = (query, max_results)
        if key not in self._searches:
            found = self.inner.search(query, max_results)
            self._charge("users.messages.list")
            self._charge("users.messages.get", len(found))
            self._searches[key] = found
            for m in found:
                self._messages.setdefault(m.id, m)
        return self._searches[key]

    def draft_threads(self) -> dict[str, str | None]:
        """draft id -> thread id, listed once per run (drafts.list only)."""
        if self._draft_threads is None:
            lister = getattr(self.inner, "list_draft_threads", None)
            if lister is not None:
                self._draft_threads = dict(lister())
                self._charge("users.drafts.list", max(1, -(-len(self._draft_threads) // 500)))
            else:  # a provider without the cheap listing
                drafts = self.inner.list_drafts(max_results=None)
                self._charge("users.drafts.list")
                self._charge("users.drafts.get", len(drafts))
                self._draft_threads = {d.id: d.thread_id for d in drafts}
        return self._draft_threads

    def threads_with_drafts(self) -> set[str]:
        return {t for t in self.draft_threads().values() if t}

    # -- writes / pass-through ------------------------------------------------------------

    def create_draft(self, to, subject, body, thread_id=None, in_reply_to=None, cc=None,
                     references=None, draft_ref=None) -> str:  # fmt: skip
        self._charge("users.drafts.create")
        draft_id = self.inner.create_draft(
            to, subject, body, thread_id=thread_id, in_reply_to=in_reply_to, cc=cc,
            references=references, draft_ref=draft_ref,
        )  # fmt: skip
        if self._draft_threads is not None:
            self._draft_threads[draft_id] = thread_id
        return draft_id

    def list_drafts(self, query: str | None = None, max_results: int | None = 100) -> list[Draft]:
        drafts = self.inner.list_drafts(query=query, max_results=max_results)
        self._charge("users.drafts.list")
        self._charge("users.drafts.get", len(drafts))
        return drafts

    def __getattr__(self, name: str):  # sync, backfill, profile, close, messages, ...
        return getattr(self.inner, name)

    # -- reporting ------------------------------------------------------------------------

    def usage_line(self) -> str:
        parts = [f"{ep.removeprefix('users.')} {self.calls[ep]}x/{self.units[ep]}u"
                 for ep in sorted(self.calls)]  # fmt: skip
        line = (
            f"Gmail this run (estimated): {', '.join(parts) or 'no calls'}; {self.units_used} units"
        )
        measured = getattr(self.inner, "usage", None)
        if measured is not None:
            delta = Counter(measured)
            delta.subtract(self._start_usage)
            spent = {k: v for k, v in delta.items() if v > 0}
            if spent:
                line += (
                    "; measured: "
                    + ", ".join(
                        f"{k.removeprefix('users.')} {v}u" for k, v in sorted(spent.items())
                    )
                    + f" = {sum(spent.values())} units"
                )
        return line

    def __repr__(self) -> str:  # pragma: no cover
        return f"RunMail({self.inner!r})"
