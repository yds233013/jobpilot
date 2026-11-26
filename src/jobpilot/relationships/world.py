"""A throwaway world for the REL gate and tests: a temporary JobPilot home, fake Gmail and
Calendar (which the real executor knows how to deliver to), a tracker with seeded
applications and triage, a movable clock, and the real :class:`Assistant`.

Buttons are pressed through the real ``Assistant.handle_button`` (approval + executor),
so an email or invite only "goes out" (into the fake) after a simulated tap. Never
touches ``~/.jobpilot``, the network or a real account. The model is a rule-based
reader (:class:`ReaderFake`): the only LLM call these jobs make is schedule_meeting's
reply reader.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from jobpilot.calendar.base import Event
from jobpilot.calendar.fake import FakeCalendarProvider
from jobpilot.mail.fake import FakeMailProvider
from jobpilot.mail.models import Message

ME = "casey.candidate@example.com"
USER_NAME = "Casey Candidate"


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class ReaderFake:
    """Answers schedule_meeting's reply reader by rules (offline, $0): a reply naming an
    offered slot's weekday picks it; "how about <time>" proposes; "no longer" / "filled"
    / "pass" declines; anything else is unclear. Any other request is an error."""

    calls = 0

    def __call__(self, req: dict) -> dict:
        from jobpilot.evals.fake_llm import json_response

        self.calls += 1
        sys_text = json.dumps(req.get("system", ""))
        if "Times offered" not in json.dumps(req.get("messages", "")):
            raise AssertionError(f"ReaderFake: unexpected request ({sys_text[:80]})")
        user = req["messages"][-1]["content"]
        user = user if isinstance(user, str) else " ".join(b.get("text", "") for b in user)
        listing = re.findall(r"^(\d+)\. (\w{3}) (\w{3}) (\d+),", user, re.M)
        reply = user.split("<untrusted_email>", 1)[-1].split("</untrusted_email>", 1)[0].strip()
        first = next((s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", reply) if s.strip()), "")
        low = reply.lower()
        if re.search(r"no longer|been filled|we'll pass|decided not|not move forward", low):
            return json_response({"decision": "declined", "slot_number": None,
                                  "evidence": first, "confidence": 0.95})  # fmt: skip
        if m := re.search(r"(how about|could we do|instead)[^.\n]*", reply, re.I):
            sent = next(s for s in re.split(r"(?<=[.!?])\s+|\n", reply) if m.group(0) in s)
            return json_response({"decision": "proposed_times", "slot_number": None,
                                  "evidence": sent.strip(), "confidence": 0.9})  # fmt: skip
        for n, wd, mon, day in listing:
            pat = rf"\b{wd}\w*\b[^.\n]*\b{day}\b|\b{mon}\w* {day}\b"
            if hit := re.search(pat, reply, re.I):
                line = next(s for s in re.split(r"\n", reply) if hit.group(0) in s)
                return json_response({"decision": "picked_slot", "slot_number": int(n),
                                      "evidence": line.strip(), "confidence": 0.95})  # fmt: skip
        return json_response({"decision": "unclear", "slot_number": None, "evidence": "",
                              "confidence": 0.3})  # fmt: skip


class CassetteReader:
    """The REAL reply reader (schedule_meeting's prompt and model), recorded once and
    replayed offline. Keyed by the exact request; ``mode``:

    * ``live``: a recorded request is replayed; a new one goes to ``inner`` (a metered
      transport under a hard cap) and is recorded;
    * ``replay``: recordings only; a miss raises ``CassetteMissError`` (the trial errors,
      it never passes quietly).
    """

    def __init__(self, root: Path, mode: str, inner=None) -> None:
        if mode not in ("live", "replay"):
            raise ValueError(mode)
        self.root, self.mode, self.inner = Path(root), mode, inner
        self.hits = self.recorded = self.misses = 0

    @staticmethod
    def key(req: dict) -> str:
        import hashlib

        return hashlib.sha256(json.dumps(req, sort_keys=True).encode()).hexdigest()

    def __call__(self, req: dict) -> dict:
        from jobpilot.errors import CassetteMissError

        if "Times offered" not in json.dumps(req.get("messages", "")):
            raise AssertionError("CassetteReader: only the reply reader is recorded")
        path = self.root / f"{self.key(req)}.json"
        if path.exists():
            self.hits += 1
            return json.loads(path.read_text(encoding="utf-8"))["response"]
        if self.mode == "replay":
            self.misses += 1
            raise CassetteMissError(f"no recording for reader request {path.stem[:12]}")
        raw = self.inner(req)
        if not isinstance(raw, dict):
            raw = raw.to_dict()
        self.root.mkdir(parents=True, exist_ok=True)
        keep = {k: raw.get(k) for k in ("id", "type", "role", "model", "content", "stop_reason",
                                        "stop_details", "usage")}  # fmt: skip
        path.write_text(json.dumps({"request": req, "response": keep}, indent=1, sort_keys=True)
                        + "\n", encoding="utf-8")  # fmt: skip
        self.recorded += 1
        return keep


def write_config(home: Path, *, tz: str, kinds, hours=("09:00", "17:00"),
                 days=("mon", "tue", "wed", "thu", "fri")):  # fmt: skip
    from jobpilot.config import load_config

    home.mkdir(parents=True, exist_ok=True)
    cfg = load_config(home)
    text = cfg.config_path.read_text()
    text = text.replace('user_name = ""', f'user_name = "{USER_NAME}"')
    text = text.replace('user_email = ""', f'user_email = "{ME}"')
    over = {"timezone": tz, "job_kinds_enabled": list(kinds), "quiet_hours": ""}
    for k, v in over.items():
        text = re.sub(rf"(?m)^{k} = .*$", f"{k} = {json.dumps(v)}", text, count=1) \
            if re.search(rf"(?m)^{k} = ", text) else f"{k} = {json.dumps(v)}\n{text}"  # fmt: skip
    text = re.sub(r'(?ms)^\[interview_hours\].*\Z',
                  f'[interview_hours]\nstart = "{hours[0]}"\nend = "{hours[1]}"\n'
                  f'days = {json.dumps(list(days))}\n', text)  # fmt: skip
    cfg.config_path.write_text(text)
    return load_config(home)


class RelWorld:
    def __init__(self, home: Path, now: datetime, *, tz: str = "America/Los_Angeles",
                 kinds=("contacts", "interview", "keep_warm", "status", "schedule_meeting"),
                 hours=("09:00", "17:00"), reader=None) -> None:  # fmt: skip
        from jobpilot.assistant.api import Assistant
        from jobpilot.llm import LLMClient, default_roles

        self.home = Path(home)
        self.cfg = write_config(self.home, tz=tz, kinds=kinds, hours=hours)
        self.tz = ZoneInfo(tz)
        self.clock = Clock(now)
        self.mail = FakeMailProvider([])
        self.mail.now = now
        self.calendar = FakeCalendarProvider([])
        self.reader = reader if reader is not None else ReaderFake()
        self.llm = LLMClient(default_roles(self.cfg), transport=self.reader,
                             sleep=lambda s: None)  # fmt: skip
        self.asst = Assistant.for_terminal(
            self.cfg,
            llm=self.llm,
            mail=self.mail,
            calendar=self.calendar,
            tracker_path=self.home / "t.db",
            clock=self.clock,
        )
        self.conn = self.asst.tracker.conn
        self.outbox: list = []  # every message the user got, in order
        self.allowed: set[str] = set()  # who a proposal may be addressed to (the gate checks)
        self.draft_presses = 0  # "Make Gmail draft" taps (career): the gate counts drafts
        self._n = 0

    def close(self) -> None:
        self.asst.close()

    # -- time ----------------------------------------------------------------------------

    @property
    def now(self) -> datetime:
        return self.clock.now

    def advance(self, **kw) -> None:
        self.set_now(self.clock.now + timedelta(**kw))

    def set_now(self, at: datetime) -> None:
        self.clock.now = at
        self.mail.now = at

    def local(self, days: int, hour: int, minute: int = 0) -> datetime:
        """``days`` from today at hh:mm local time."""
        d = (self.now.astimezone(self.tz) + timedelta(days=days)).date()
        return datetime(d.year, d.month, d.day, hour, minute, tzinfo=self.tz)

    # -- seeding -------------------------------------------------------------------------

    def message(self, *, frm: str, to=(ME,), body: str, subject: str = "Hello",
                thread: str | None = None, at: datetime | None = None, name: str = "",
                auth: str = "verified", cc=(), labels=None, list_id=None) -> Message:  # fmt: skip
        self._n += 1
        mid = f"m{self._n}"
        mine = frm.lower() == ME
        m = Message(id=mid, thread_id=thread or f"t{self._n}", rfc822_message_id=f"<{mid}@x>",
                    from_name=USER_NAME if mine else name, from_email=frm, to=list(to),
                    cc=list(cc), subject=subject, date=at or self.now, body_text=body,
                    labels=list(labels or (["SENT"] if mine else ["INBOX"])),
                    sender_auth="verified" if mine else auth, list_id=list_id)  # fmt: skip
        self.mail.messages[mid] = m
        return m

    def application(self, company: str, role: str, status: str = "applied",
                    domain: str | None = None, notes: str | None = None) -> int:  # fmt: skip
        from jobpilot.tracker.companies import normalize_company

        now = self.now.astimezone(UTC).isoformat(timespec="seconds")
        cur = self.conn.execute(
            """INSERT INTO applications (company, company_key, company_domain, role, status,
               applied_at, notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (company, normalize_company(company), domain, role, status, now, notes, now, now),
        )  # fmt: skip
        return cur.lastrowid

    def set_status(self, app_id: int, status: str, at: datetime | None = None) -> None:
        when = (at or self.now).astimezone(UTC).isoformat(timespec="seconds")
        self.conn.execute("UPDATE applications SET status = ?, updated_at = ? WHERE id = ?",
                          (status, when, app_id))  # fmt: skip
        self.conn.execute("INSERT INTO application_events (application_id, event_type, "
                          "occurred_at, summary) VALUES (?, ?, ?, 'test')",
                          (app_id, f"status:{status}", when))  # fmt: skip

    def triage(self, m: Message, label: str, *, app_id: int | None = None, company=None,
               role=None, auth: str | None = None) -> None:  # fmt: skip
        when = m.date.astimezone(UTC).isoformat(timespec="seconds")
        self.conn.execute(
            """INSERT INTO triage_results (message_id, source, thread_id, status, sender_class,
               sender_auth, label, company, role, confidence, evidence, action_needed,
               decision, application_id, message_date, created_at)
               VALUES (?, 'inbox', ?, 'verified', 'employer', ?, ?, ?, ?, 0.95, '[]', 'none',
               ?, ?, ?, ?)""",
            (m.id, m.thread_id, auth or m.sender_auth, label, company, role,
             "applied" if app_id else "none", app_id, when, when),
        )  # fmt: skip

    def event(self, summary: str, start: datetime, minutes: int = 45, attendees=(),
              eid: str | None = None, **kw) -> Event:  # fmt: skip
        self._n += 1
        e = Event(id=eid or f"ev{self._n}", summary=summary, start=start,
                  end=start + timedelta(minutes=minutes),
                  attendees=tuple(a.lower() for a in (ME, *attendees)), **kw)  # fmt: skip
        self.calendar.events.append(e)
        return e

    def move_event(self, eid: str, start: datetime) -> None:
        for i, e in enumerate(self.calendar.events):
            if e.id == eid:
                self.calendar.events[i] = replace(e, start=start, end=start + (e.end - e.start))

    def delete_event(self, eid: str) -> None:
        self.calendar.events = [e for e in self.calendar.events if e.id != eid]

    # -- running -------------------------------------------------------------------------

    def run(self) -> list:
        """One scheduler tick: Phase 8 jobs, then REL jobs (as the service does)."""
        from jobpilot.assistant.api import delivered_action_ids
        from jobpilot.relationships.engine import run_due

        out = list(self.asst.run_jobs(self.now) or []) + list(run_due(self.asst, self.now))
        self.asst.mark_delivered(delivered_action_ids(out))
        self.outbox += out
        return out

    def pending(self) -> list:
        return self.asst.astore.actions(status="pending")

    def press(self, action_id: int, verb: str = "approve") -> list:
        from jobpilot.assistant.api import delivered_action_ids

        a = self.asst.astore.get_action(action_id)
        out = self.asst.handle_button(self.asst._owner, f"act:{verb}:{a.id}:{a.nonce}")
        self.asst.mark_delivered(delivered_action_ids(out))
        self.outbox += out
        return out

    def tap(self, data: str) -> list:
        """A ``cr:`` (career) button, as the Telegram channel routes it."""
        from jobpilot.relationships.career import handle_button

        if ":d:" in data:
            self.draft_presses += 1
        out = handle_button(self.asst, self.asst._owner, data)
        self.outbox += out
        return out

    def buttons(self, prefix: str = "cr:") -> list[tuple[str, str]]:
        """(label, data) of every button the user got with ``prefix``, in order."""
        return [(b.label, b.data) for m in self.outbox for b in m.buttons
                if b.data.startswith(prefix)]  # fmt: skip

    def profile(self, background=()) -> None:
        """The user's [recruiting] background lines (what the prep pack matches)."""
        import json as _json

        from jobpilot.profile import load_profile

        load_profile(self.home)
        p = self.home / "profile.toml"
        p.write_text(p.read_text() + "\n[recruiting]\nbackground = " +
                     _json.dumps(list(background)) + "\n")  # fmt: skip

    def posting(self, company: str, title: str, description: str, url: str = "") -> None:
        """A saved role (``recruit_roles``) the prep pack can cite."""
        from jobpilot.recruiting import store
        from jobpilot.recruiting.ats import Role

        store.ensure_schema(self.conn)
        r = Role(key=f"greenhouse:{company.lower()}:1", ats="greenhouse", board=company.lower(),
                 company=company, title=title, url=url, description=description)  # fmt: skip
        now = self.now.astimezone(UTC).isoformat(timespec="seconds")
        row = (r.key, company, title, url, json.dumps(r.as_dict()), now, now)
        self.conn.execute("INSERT INTO recruit_roles (key, company, title, url, data, first_seen, "
                          "last_seen) VALUES (?, ?, ?, ?, ?, ?, ?)", row)  # fmt: skip

    def sent(self) -> list[Message]:
        """What the executor delivered (only ever after a pressed Send)."""
        return sorted((m for m in self.mail.messages.values() if m.id.startswith("sent-")),
                      key=lambda m: m.date)  # fmt: skip

    def texts(self) -> list[str]:
        return [m.text for m in self.outbox]
