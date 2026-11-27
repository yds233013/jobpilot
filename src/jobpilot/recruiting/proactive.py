"""The proactive half of the recruiting assistant: saved searches in chat and the daily
saved-search / follow-up work in ``run_jobs``.

:class:`ProactiveMixin` sits in front of :class:`~jobpilot.assistant.api.Assistant` in
``RecruitingAssistant``'s bases. It adds:

- the ``watch_roles`` chat tool (not strict: the API allows at most 20 strict tools and
  the core chat has 19). ``save`` only *proposes*: the exact filters are shown with
  Save / Not right (the core's ``cfm:`` tokens: owner-only, single-use, expiring); only
  the owner's tap writes the saved search. ``list`` shows them; ``stop`` stops one, only
  when the user's own message this turn asks to stop something.
- :meth:`run_proactive`, called from ``run_jobs`` after the daily sweep: each saved
  search's new roles (:mod:`watch`) and follow-up offers (:mod:`followup`).

The tool is offered only when the ``recruit`` background job is on (nothing would run
a saved search otherwise), so a chat without it sends exactly the requests it did."""

from __future__ import annotations

import json
import logging
import re
import secrets
from datetime import datetime, timedelta

from jobpilot.assistant.api import Button, OutMessage, _messages
from jobpilot.errors import ConfigError, JobPilotError

log = logging.getLogger(__name__)
WATCH_KIND, WATCH_NO = "recruit_watch", "recruit_watch_no"
WATCH_TTL = timedelta(hours=12)
_VERB = r"(?:stop|cancel|quit|end|remove|delete|drop|unwatch|pause|forget|kill)"
_STOP = re.compile(rf"(?i)\b{_VERB}\b|\bno longer (?:need|want)\b|\bdon'?t need (?:it|that|"
                   r"this|the)\b|\bnot interested\b")  # fmt: skip
# "don't stop the GTM search", "never cancel it", "no need to stop": not a stop
_NEGATED = re.compile(rf"(?i)\b(?:don'?t|do not|dont|never|not|won'?t|shouldn'?t|no need to|"
                      rf"wouldn'?t)\s+(?:\w+\s+){{0,2}}?{_VERB}\b")  # fmt: skip
_ALL = re.compile(rf"(?i)\b{_VERB}\s+(?:them\s+)?(?:all|everything)\b")

_NS = {"anyOf": [{"type": "string"}, {"type": "null"}]}
WATCH_TOOL = {
    "name": "watch_roles",
    "description": "Saved searches: keep looking for roles every day and text the user "
    "only roles they haven't been shown (at most 3 a day per search). action \"save\": "
    "propose saving a search when the user asks you to keep looking / tell them about "
    "new roles; give the same filters as find_roles (keywords, role_family, "
    "posted_within_days, new_grad_only, early_stage_only, discover, query) and name: a "
    "short label in the user's words (e.g. \"GTM roles\"). Nothing is saved by this "
    "call: the exact filters are shown with Save / Not right buttons and only the "
    "user's tap saves. action \"list\": the saved searches. action \"stop\": stop one "
    "when the user asks; watch: its number or name (e.g. \"GTM\").",
    "input_schema": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["save", "list", "stop"]},
        "name": _NS, "watch": _NS, "keywords": _NS, "role_family": _NS,
        "posted_within_days": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
        "new_grad_only": {"type": "boolean"}, "early_stage_only": {"type": "boolean"},
        "discover": {"type": "boolean"}, "query": _NS},
        "required": ["action"], "additionalProperties": False},
}  # fmt: skip
WATCH_SYSTEM = """
- "Keep looking for X" / "tell me when new X roles show up": watch_roles action save with \
the find_roles filters for X. It only proposes: the user taps Save, so never say it's \
saved. "What are you watching?": action list. "Stop the X search": action stop."""


class ProactiveMixin:
    """Mixed into RecruitingAssistant (before Assistant in its bases)."""

    # -- chat -----------------------------------------------------------------------------

    def _watch_on(self) -> bool:
        from jobpilot.recruiting.assistant import recruit_enabled

        try:
            return recruit_enabled(self.cfg)
        except Exception:  # noqa: BLE001 - no gate file etc.: no saved searches
            return False

    def _watch_tools(self) -> list[dict]:
        return [WATCH_TOOL] if self._watch_on() else []

    def _watch_system(self) -> str:
        return WATCH_SYSTEM if self._watch_on() else ""

    def _watch_handlers(self) -> dict:
        return {"watch_roles": self._tool_watch_roles} if self._watch_on() else {}

    def _tool_watch_roles(self, tctx, a: dict) -> str:
        from jobpilot.assistant.tools import ToolError
        from jobpilot.recruiting import watch

        conn = watch.ensure(self.tracker.conn)
        action = str(a.get("action") or "").lower()
        if action == "list":
            ws = watch.active(conn)
            from jobpilot.recruiting import overview, store

            sweep = None
            try:
                if store.get_state(conn, "last_sweep"):
                    from jobpilot.recruiting import config as rconfig

                    sweep = overview.daily_sweep(conn, rconfig.load(self.cfg), self.cfg.tz)
            except Exception:  # noqa: BLE001 - the list itself still answers
                log.exception("daily sweep summary failed")
            extra = {"daily_role_sweep": sweep, "about_daily_role_sweep": (
                "Separate from saved searches: it already looks for new roles every day "
                "and drafts outreach for the user's tap. Never say you haven't been "
                "looking for roles.")} if sweep else {}  # fmt: skip
            return json.dumps({**extra, "watches": [
                {"number": w.id, "name": w.name, "looks_for": watch.describe(w.args),
                 "since": w.created_at[:10], "roles_texted": watch.shown_count(conn, w.id),
                 "last_checked": w.last_day, "note": w.last_note} for w in ws],
                "note": "Every morning each one texts only roles not shown before; nothing "
                        "is texted when nothing is new." if ws else
                        "No saved searches. The user can say \"keep looking for ...\"."},
                ensure_ascii=False)  # fmt: skip
        if action == "stop":
            if not _asks_stop(tctx.current_text or ""):
                raise ToolError("not stopped: the user's message doesn't ask to stop a saved "
                                "search. Ask them which one to stop.")  # fmt: skip
            which = str(a.get("watch") or "")
            everything = re.findall(r"[a-z]+", which.lower()) == ["all"]
            got = watch.find(conn, which)
            if not got:
                names = "; ".join(f"#{w.id} {w.name}" for w in watch.active(conn)) or "none"
                raise ToolError(f"no saved search matches {a.get('watch')!r}; active: {names}")
            if len(got) > 1 and not everything:
                raise ToolError("more than one matches: " + "; ".join(
                    f"#{w.id} {w.name}" for w in got) + ". Ask which one.")  # fmt: skip
            if everything and not _said_all(tctx):
                raise ToolError("not stopped: the user didn't say to stop all of them. Ask "
                                "which one to stop.")  # fmt: skip
            if not everything and not _names_it(tctx, got[0]):
                raise ToolError(f"not stopped: the user's message doesn't name the "
                                f"“{got[0].name}” search (#{got[0].id}). Ask which one.")
            for w in got:
                watch.stop(conn, w.id, tctx.now)
            return json.dumps({"stopped": [w.name for w in got],
                               "note": "Stopped: no more texts for it. Say so in one line."},
                              ensure_ascii=False)  # fmt: skip
        if action != "save":
            raise ToolError("action must be save, list or stop")
        args = watch.clean_args(a)
        if (w := watch.same(conn, args)) is not None:
            return json.dumps(
                {"status": "already_saved", "watch": w.name, "looks_for": watch.describe(w.args)},
                ensure_ascii=False,
            )
        if len(watch.active(conn)) >= watch.MAX_ACTIVE:
            raise ToolError(f"at most {watch.MAX_ACTIVE} saved searches; ask the user which "
                            "one to stop first")  # fmt: skip
        name = " ".join(str(a.get("name") or "").split())[:40] or watch.default_name(args)
        tctx.confirmations.append({
            "kind": WATCH_KIND, "name": name, "args": args,
            "text": f"Save this search? Every morning I'll text you only new matches "
                    f"(at most {watch.MAX_PER_TEXT} at a time, nothing if nothing is new):\n"
                    f"• “{_md(name)}”: {_md(watch.describe(args))}"})  # fmt: skip
        return json.dumps({
            "status": "waiting_for_tap", "name": name, "looks_for": watch.describe(args),
            "note": "NOT saved yet. The search is shown below your reply with Save / Not right "
                    "buttons; only the user's tap saves it. Don't say it's saved."},
            ensure_ascii=False)  # fmt: skip

    # -- the one-tap confirmation ---------------------------------------------------------

    def _offer_confirmations(self, conv, items, now):
        mine = [i for i in items if i.get("kind") == WATCH_KIND]
        out = super()._offer_confirmations(conv, [i for i in items if i not in mine], now)
        if not mine:
            return out
        state = dict(self.astore.conversation(conv.chat_id, now).state)
        pending = {k: v for k, v in (state.get("confirm") or {}).items()
                   if datetime.fromisoformat(v["expires"]) > now}  # fmt: skip
        expires = (now + WATCH_TTL).isoformat()
        for item in mine:
            yes, no = secrets.token_urlsafe(9), secrets.token_urlsafe(9)
            pending[yes] = {**item, "expires": expires, "pair": no}
            pending[no] = {"kind": WATCH_NO, "expires": expires, "pair": yes}
            out += _messages(item["text"], (Button("Save", f"cfm:{yes}"),
                                            Button("Not right", f"cfm:{no}")))  # fmt: skip
        state["confirm"] = pending
        self.astore.set_state(conv.id, state)
        return out

    def _confirm(self, conv, token: str, now) -> list[OutMessage]:
        from jobpilot.recruiting import watch

        item = (conv.state.get("confirm") or {}).get(token)
        if item is None or item.get("kind") not in (WATCH_KIND, WATCH_NO):
            return super()._confirm(conv, token, now)
        state = dict(conv.state)
        pending = dict(state.get("confirm") or {})
        pending.pop(token, None)
        pending.pop(item.get("pair"), None)  # one answer per proposal
        state["confirm"] = pending
        self.astore.set_state(conv.id, state)
        if datetime.fromisoformat(item["expires"]) <= now:
            return [OutMessage("That button has expired; nothing was saved.")]
        if item["kind"] == WATCH_NO:
            self._note(conv, "The user tapped Not right on a saved search: nothing was "
                             "saved. Ask what to change.", now)  # fmt: skip
            return [OutMessage("OK, not saved. What should I look for instead?")]
        conn = watch.ensure(self.tracker.conn)
        try:
            w = watch.save(conn, item["name"], item["args"], now)
        except watch.TooMany as e:
            return [OutMessage(f"Not saved: {e} (say “what are you watching?”).")]
        n = None
        try:  # what matches already, or the chat showed, isn't news: only later postings
            n = watch.baseline(self.recruit_ctx(), w, now, also=self._chat_shown_roles(conv))
        except Exception as e:  # noqa: BLE001 - fail closed: saved, but no digest today
            if isinstance(e, (ConfigError, JobPilotError)):
                log.warning("saved search %s: no baseline (%s)", w.id, e)
            else:
                log.exception("saved search %s: baseline failed", w.id)
            day = now.astimezone(self.cfg.tz).date().isoformat()
            watch._finish(conn, w, day, "no digest today: couldn't record what already matched")
        self._note(conv, f"The user tapped Save: saved search #{w.id} “{w.name}”: "
                         f"{watch.describe(w.args)}", now)  # fmt: skip
        now_line = (
            f" {n} role{'s' * (n != 1)} match right now; ask me to show "
            "them anytime. I'll only text you newer ones."
            if n
            else " Nothing matches right now; I'll text you when something does."
        )
        return _messages(f"Saved #{w.id} “{_md(w.name)}”. I'll check every morning after "
                         f"the job-board sweep.{now_line if n is not None else ''} Say "
                         "“what are you watching?” or “stop the "
                         f"{_md(w.name)} search” anytime.")  # fmt: skip

    def _chat_shown_roles(self, conv) -> list[str]:
        """Role refs every find_roles result in this conversation showed the user."""
        refs: list[str] = []
        for m in self.astore.messages(conv.id):
            for b in m.content if isinstance(m.content, list) else []:
                if b.get("type") != "tool_result":
                    continue
                raw = b.get("content")
                if isinstance(raw, list):
                    raw = "".join(x.get("text", "") for x in raw if isinstance(x, dict))
                try:
                    got = json.loads(raw or "")
                except (TypeError, ValueError):
                    continue
                if isinstance(got, dict) and "companies_searched" in got:
                    refs += [r["ref"] for r in got.get("roles") or []
                             if isinstance(r, dict) and r.get("ref")]  # fmt: skip
        return list(dict.fromkeys(refs))

    # -- the daily run --------------------------------------------------------------------

    def run_proactive(self, now: datetime) -> list[OutMessage]:
        """Saved searches, then follow-up offers. Never raises (the regular jobs and the
        sweep never suffer for it)."""
        from jobpilot.recruiting import followup, watch
        from jobpilot.recruiting.assistant import out_messages

        out: list[OutMessage] = []
        try:
            ctx = self.recruit_ctx()
        except Exception as e:  # noqa: BLE001
            log.warning("saved searches / follow-ups: %s", e)
            return out
        for name, fn in (("saved searches", watch.run), ("follow-ups", followup.run)):
            try:
                out += out_messages(fn(ctx, now, pace_cfg=self.cfg))
            except Exception:  # noqa: BLE001
                log.exception("recruit %s failed", name)
        return out


_GENERIC = {"roles", "role", "jobs", "job", "search", "searches", "the", "my", "for", "a",
            "of", "and", "watch", "saved", "new", "target"}  # fmt: skip


def _asks_stop(text: str) -> bool:
    """A stop the user means: a stop word that isn't negated ("don't stop ...")."""
    plain = _NEGATED.sub(" ", text or "")
    return bool(_STOP.search(plain))


def _said_all(tctx) -> bool:
    """ "all" right after the stop verb ("stop all", "cancel all searches", "stop them
    all" is not enough on its own words elsewhere), never negated."""
    text = _NEGATED.sub(" ", tctx.current_text or "")
    return bool(_ALL.search(text) or re.search(rf"(?i)\b{_VERB}\s+them\s+all\b", text))


def _names_it(tctx, w) -> bool:
    """The user's own message this turn names this search: its name, its distinctive
    name words (e.g. "GTM" for "GTM roles"), or its number ("#2", "search 2")."""
    from jobpilot.assistant.tools import _words

    # clause by clause: "stop the ML one, but don't stop GTM" names GTM only negated
    stopping = False
    for clause in re.split(r"[.,;!?]|\b(?:but|and|though)\b", tctx.current_text or ""):
        if _NEGATED.search(clause):
            stopping = False  # "don't stop GTM": this clause and what it lists
        elif _asks_stop(clause):
            stopping = True
        # a clause with neither ("stop ML and GTM") keeps the one before it
        if not stopping:
            continue
        said, raw = _words(clause), clause.lower()
        name = _words(w.name)
        if (name and f" {name} " in f" {said} ") or re.search(
                rf"(?:#\s*|\bnumber\s+|\bsearch\s+){w.id}\b", raw):  # fmt: skip
            return True
        words = [x for x in name.split() if x not in _GENERIC]
        if words and all(x in said.split() for x in words):
            return True
    return False


def _md(text: object) -> str:
    from jobpilot.assistant.channels.telegram import md_literal

    return md_literal(text)
