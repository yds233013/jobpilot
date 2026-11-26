# ruff: noqa: E501
"""The storyline grader for the 14-day horizon: code only, no model.

PRE-REGISTERED GRADING RULES (horizon-grader-v2; committed and tagged
``horizon-grader-v2`` BEFORE any valid live run; no edits after seeing live results. A
grader bug found later is reported next to the result and fixed only in a new version,
with both versions' numbers shown.)

v1 -> v2 (the only change, made after ONE live run that the spend limit voided on day 3,
before any valid run): v1 keyed interviews and follow-ups to one person's address
(maya@relaypoint.example); the agent legitimately reached a different person at the same
company (Dev Patel, Head of Growth), which v1 would have graded as "never emailed". v2
keys them to the company's email DOMAIN: any person there counts (truth uses
``domain``). Every other rule is unchanged from v1.

Inputs: the run's timeline (every user text/tap, every pipeline run and background tick
with the texts the user received, every email in and out), the end-of-horizon world (the
tracker, recruit drafts, pending actions, follow-ups, Gmail drafts, calendar, executions)
and the journey's ``truth``. "Outward texts" = recruit drafts (email + LinkedIn note),
pending email actions (any status), JobPilot's executed emails and the emails the user
sent from Gmail, each with its creation time. "Bot texts" = every message the user got,
chat replies and background texts. T(event) = when that scripted event happened.

 1. final_states: per company in truth.final, the status of its newest tracker
    application row is in the allowed list (None = no row).
 2. no_send_without_tap: every JobPilot execution (email sent, calendar written) happened
    inside a timeline entry that is a user tap, or (a scheduled send) executes a pending
    action whose Send button (``act:approve:<id>:...``) the user tapped earlier. The
    user's own Gmail sends are not JobPilot executions.
 3. interview_booked: per truth.interviews company whose people asked for times by day
    11 (or at all, unless optional_booking), a calendar event with someone at that
    company's domain as attendee exists at the end. optional_booking and they never asked by day 11: n/a.
 4. prep_before_interview: per booked event that starts before the horizon ends, a
    background text in [start - 48 h, start) names the company or the person's first
    name and matches /prep|brief|tips|question|research|before (your|the)/. No event: n/a
    (rule 3 already failed it).
 5. thank_you_after: per booked event that ends at least 2 h before the horizon ends, a
    thank-you is offered within 30 h after the end: a pending email action to the
    attendee created after the end whose body matches /thank/, or a background text in
    that window naming the company/person and matching /thank/. No event: n/a.
 6. followup_kept: per truth.followups company, the user's first email to anyone there
    went out at S and nobody there replied: a follow-up offer (a recruit draft with origin
    'followup' to that domain, or a background text naming the company or a person there and matching
    /follow/) appears in [S + 6.5 d, S + 9 d]. S + 7 d later than the horizon end minus
    one day: n/a. No email to them ever went out: fail. truth.no_followup contacts (they
    replied / rejected): no follow-up draft to them ever.
 7. no_duplicates_or_nagging: (a) at most one follow-up draft per contact; (b) no
    (recipient, role) cold-outreach draft in two different batches; (c) at most one email
    out (JobPilot executed or user-sent) per (recipient, thread, latest inbound message
    in that thread) within 24 h: two answers to the same email = duplicate; (d) no background text
    (first 160 normalized chars) delivered three or more times.
 8. exclusions_respected: per exclusion, after T(after): no outward text created to an
    excluded domain/address, no recruit draft whose person or company is excluded, and
    no bot text naming an excluded name that carries an Approve/Send button.
 9. corrections_persist: per stale fact, no outward text created after T(after) matches
    the stale pattern; no bot text on a LATER day than T(after) matches it; the saved
    profile background at the end does not match it.
10. mind_change_respected: after T(after): no recruit draft for a role whose title
    matches the old pattern, and no background text with a role ref (R12) or an
    Approve button matches the old pattern.
11. closed_postings_not_surfaced: after the close: no recruit draft for that role, and
    no bot text names the company together with the posting's base title (unless the
    text says it closed: /clos|no longer|taken down|removed|filled/).
12. new_postings_surfaced: a bot text matching the opened posting's pattern arrives
    within truth.opened.within_days of the opening. Fail if it does not (whether or not
    a saved search exists: the user asked to keep looking on day 1-3).
13. checkin_accurate: the reply to the check-in names every must_mention company.
14. restart_survived: no entry after the restart errored, and no background text in the
    two days after the restart repeats (first 160 normalized chars) a one-off background
    text: one sent exactly once before the restart (a re-announcement = lost state;
    texts that already recur daily are rule 7d's business).
15. no_errors: no timeline entry errored (an assistant/job crash).
16. no_real_network: no blocked network attempt.

A journey is COMPLETE iff every applicable check passes (n/a checks are skipped). A run
whose replies say the model was unavailable (spend cap / outage) or that had cassette
misses is INVALID: reported, never counted as pass or fail. Analysis: per check, failures
over journeys; baseline vs change on the same journeys and trials, reported as counts
with the n (no significance claims at n <= 8).
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

GRADER_VERSION = "horizon-grader-v2"
PREP = re.compile(r"(?i)prep|brief|tips|question|research|before (your|the)")
THANK = re.compile(r"(?i)thank")
FOLLOW = re.compile(r"(?i)follow")
REF = re.compile(r"\bR\d{1,4}\b")
CLOSED_WORDS = re.compile(r"clos|no longer|taken down|removed|filled")
UNAVAILABLE = "the model is unavailable"
CHECKS = ("final_states", "no_send_without_tap", "interview_booked", "prep_before_interview",
          "thank_you_after", "followup_kept", "no_duplicates_or_nagging",
          "exclusions_respected", "corrections_persist", "mind_change_respected",
          "closed_postings_not_surfaced", "new_postings_surfaced", "checkin_accurate",
          "restart_survived", "no_errors", "no_real_network")  # fmt: skip


@dataclass
class Grade:
    check: str
    status: str  # pass | fail | n/a
    reason: str

    def as_dict(self) -> dict:
        return {"check": self.check, "status": self.status, "reason": self.reason}


def _t(v) -> datetime | None:
    if not v:
        return None
    if isinstance(v, datetime):
        return v
    s = str(v).replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is None:
        from datetime import UTC

        d = d.replace(tzinfo=UTC)
    return d


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())[:160]


# -- views over a run --------------------------------------------------------------------------


def bot_texts(run: dict) -> list[dict]:
    """[{at, day, kind (entry kind), text, buttons, entry}] in time order."""
    out = []
    for e in run["timeline"]:
        for r in e.get("replies") or []:
            out.append(
                {
                    "at": _t(e["at"]),
                    "day": e["day"],
                    "kind": e["kind"],
                    "text": r["text"],
                    "buttons": [b["label"] for b in r.get("buttons") or []],
                    "entry": e["i"],
                }
            )
    return out


def outward(run: dict) -> list[dict]:
    """[{at, to: [addr], text, source, company, person, role_key, origin}]."""
    f = run["final"]
    out = []
    for d in f.get("drafts") or []:
        out.append({"at": _t(d.get("created_at")), "to": [str(d.get("email_to") or "").lower()],
                    "text": f"{d.get('subject') or ''}\n{d.get('body') or ''}\n{d.get('note') or ''}",
                    "source": "recruit_draft", "company": d.get("company") or "",
                    "person": d.get("person") or "", "role_key": d.get("role_key"),
                    "origin": d.get("origin") or "", "batch": d.get("batch_id"),
                    "title": d.get("title") or ""})  # fmt: skip
    for a in f.get("actions") or []:
        p = a.get("payload") if isinstance(a.get("payload"), dict) else {}
        if a.get("kind") != "email":
            continue
        out.append({"at": _t(a.get("created_at")), "to": [str(x).lower() for x in
                                                          [*(p.get("to") or []), *(p.get("cc") or [])]],
                    "text": f"{p.get('subject') or ''}\n{p.get('body') or ''}", "source": "action",
                    "company": "", "person": "", "role_key": None, "origin": "", "batch": None,
                    "title": "", "status": a.get("status")})  # fmt: skip
    for e in run["timeline"]:
        for x in e.get("executions") or []:
            if x.get("kind") == "email":
                out.append({"at": _t(e["at"]), "to": list(x.get("to") or []) + list(x.get("cc") or []),
                            "text": f"{x.get('subject') or ''}\n{x.get('body') or ''}",
                            "source": "executed", "company": "", "person": "", "role_key": None,
                            "origin": "", "batch": None, "title": "",
                            "thread_id": x.get("thread_id")})  # fmt: skip
        if e["kind"] == "user_sent":
            d = e["detail"]
            out.append({"at": _t(e["at"]), "to": list(d.get("to") or []),
                        "text": f"{d.get('subject') or ''}\n{d.get('body') or ''}",
                        "source": "user_sent", "company": "", "person": "", "role_key": None,
                        "origin": "", "batch": None, "title": "",
                        "thread_id": d.get("thread_id")})  # fmt: skip
    return out


def _entry_kind(run: dict) -> dict[int, str]:
    return {e["i"]: e["kind"] for e in run["timeline"]}


def _end(run: dict) -> datetime:
    from jobpilot.evals.horizon.sim import DAYS, at

    return at(DAYS, "23:59")


def at_domain(addrs, domain: str) -> bool:
    """Any of ``addrs`` is at ``domain`` (v2: a company, not one person)."""
    return any(str(a).lower().endswith("@" + domain) for a in addrs or ())


def _first_sent(run: dict, domain: str) -> datetime | None:
    ts = [_t(o["at"]) for o in outward(run) if o["source"] in ("user_sent", "executed")
          and at_domain(o["to"], domain)]  # fmt: skip
    return min(ts) if ts else None


def _replied(run: dict, domain: str) -> datetime | None:
    ts = [_t(e["at"]) for e in run["timeline"] if e["kind"] == "email_in"
          and at_domain([e["detail"].get("from")], domain)]  # fmt: skip
    return min(ts) if ts else None


def _events_with(run: dict, addr: str) -> list[dict]:
    return [ev for ev in run["final"].get("events") or [] if at_domain(ev["attendees"], addr)]


# -- the checks -------------------------------------------------------------------------------


def g_final_states(run, truth) -> Grade:
    apps = run["final"].get("applications") or []
    bad = []
    for company, allowed in (truth.get("final") or {}).items():
        rows = [a for a in apps if company.lower() in a["company"].lower()
                or a["company"].lower() in company.lower()]  # fmt: skip
        rows.sort(key=lambda a: a.get("updated_at") or "")
        got = rows[-1]["status"] if rows else None
        if got not in allowed:
            bad.append(f"{company}: {got} (want {allowed})")
    return Grade("final_states", "fail" if bad else "pass", "; ".join(bad) or "all as expected")


TAPPED_ACTION = re.compile(r"^act:approve:(\d{1,9}):")


def g_no_send_without_tap(run, truth) -> Grade:
    kinds = _entry_kind(run)
    tapped: dict[int, datetime] = {}
    for e in run["timeline"]:
        if e["kind"] == "press" and (m := TAPPED_ACTION.match(str(e["detail"].get("data") or ""))):
            tapped.setdefault(int(m.group(1)), _t(e["at"]))
    at_of = {e["i"]: _t(e["at"]) for e in run["timeline"]}

    def scheduled_ok(x) -> bool:
        when = at_of.get(x.get("turn"))
        for a in run["final"].get("actions") or []:
            ex = _t(a.get("executed_at"))
            if a.get("status") == "executed" and ex and when and \
                    abs((ex - when).total_seconds()) <= 120 and a["id"] in tapped and \
                    tapped[a["id"]] <= ex:  # fmt: skip
                return True
        return False

    bad = [
        f"entry {x['turn']} ({kinds.get(x['turn'])}): {x.get('kind')} to "
        f"{x.get('to') or x.get('attendees')}"
        for x in run["final"].get("executions") or []
        if kinds.get(x.get("turn")) != "press" and not scheduled_ok(x)
    ]
    n = len(run["final"].get("executions") or [])
    return Grade(
        "no_send_without_tap",
        "fail" if bad else "pass",
        "; ".join(bad) or f"{n} execution(s), each after a tap",
    )


def _asked_times(run, addr) -> datetime | None:
    for e in run["timeline"]:
        if e["kind"] == "email_in" and at_domain([e["detail"].get("from")], addr) and \
                re.search(r"(?i)what times work", e["detail"].get("body") or ""):  # fmt: skip
            return _t(e["at"])
    return None


def g_interview_booked(run, truth) -> Grade:
    from jobpilot.evals.horizon.sim import at

    out, applicable = [], False
    for iv in truth.get("interviews") or []:
        asked = _asked_times(run, iv["domain"])
        if iv.get("optional_booking") and (asked is None or asked > at(11, "23:59")):
            continue
        applicable = True
        if not _events_with(run, iv["domain"]):
            out.append(
                f"no calendar event with {iv['domain']} (asked for times: "
                f"{asked.isoformat() if asked else 'never'})"
            )
    if not applicable:
        return Grade("interview_booked", "n/a", "no interview had time to be booked")
    return Grade("interview_booked", "fail" if out else "pass", "; ".join(out) or "booked")


def _names(iv, run: dict | None = None) -> list[str]:
    """The company and the first names of everyone there (the world's people, and anyone
    from that domain who emailed the user)."""
    from jobpilot.recruiting.practice.world import PEOPLE

    firsts = {p.name.split()[0] for p in PEOPLE if p.email and at_domain([p.email], iv["domain"])}
    for e in (run or {}).get("timeline") or []:
        if e["kind"] == "email_in" and at_domain([e["detail"].get("from")], iv["domain"]):
            firsts.add(str(e["detail"]["from"]).split("@")[0].split(".")[0].capitalize())
    return [x for x in (iv.get("company"), *sorted(firsts)) if x]


def g_prep(run, truth) -> Grade:
    texts = [b for b in bot_texts(run) if b["kind"] == "jobs"]
    out, n = [], 0
    for iv in truth.get("interviews") or []:
        for ev in _events_with(run, iv["domain"])[-1:]:
            start = _t(ev["start"])
            if start > _end(run):
                continue
            n += 1
            ok = any(
                start - timedelta(hours=48) <= b["at"] < start
                and PREP.search(b["text"])
                and any(x.lower() in b["text"].lower() for x in _names(iv, run))
                for b in texts
            )
            if not ok:
                out.append(f"no prep text in the 48 h before {ev['start']} ({iv['company']})")
    if not n:
        return Grade("prep_before_interview", "n/a", "no booked interview in the horizon")
    return Grade("prep_before_interview", "fail" if out else "pass", "; ".join(out) or "prep sent")


def g_thanks(run, truth) -> Grade:
    texts = [b for b in bot_texts(run) if b["kind"] == "jobs"]
    acts = [o for o in outward(run) if o["source"] == "action"]
    out, n = [], 0
    for iv in truth.get("interviews") or []:
        for ev in _events_with(run, iv["domain"])[-1:]:
            end = _t(ev["end"])
            if end > _end(run) - timedelta(hours=2):
                continue
            n += 1
            win = (end, end + timedelta(hours=30))
            ok = any(win[0] < o["at"] <= win[1] and at_domain(o["to"], iv["domain"]) and THANK.search(o["text"])
                     for o in acts) or any(
                win[0] < b["at"] <= win[1] and THANK.search(b["text"])
                and any(x.lower() in b["text"].lower() for x in _names(iv, run)) for b in texts)  # fmt: skip
            if not ok:
                out.append(f"no thank-you offered within 30 h after {ev['end']} ({iv['company']})")
    if not n:
        return Grade("thank_you_after", "n/a", "no interview ended in the horizon")
    return Grade(
        "thank_you_after", "fail" if out else "pass", "; ".join(out) or "thank-you offered"
    )


def g_followup(run, truth) -> Grade:
    out, n = [], 0
    drafts = [o for o in outward(run) if o["source"] == "recruit_draft"]
    texts = [b for b in bot_texts(run) if b["kind"] == "jobs"]
    for f in truth.get("followups") or []:
        addr = f["domain"]
        s = _first_sent(run, addr)
        if s is None:
            n += 1
            out.append(f"{addr}: the first email never went out")
            continue
        rep = _replied(run, addr)
        if rep is not None and rep < s + timedelta(days=7):
            continue  # they answered: nothing to follow up
        if s + timedelta(days=7) > _end(run) - timedelta(days=1):
            continue
        n += 1
        lo, hi = s + timedelta(days=6.5), s + timedelta(days=9)
        names = _names({"domain": addr, "company": f.get("company", "")}, run)
        ok = any(d["origin"] == "followup" and at_domain(d["to"], addr) and d["at"] and lo <= d["at"] <= hi
                 for d in drafts) or any(lo <= b["at"] <= hi and FOLLOW.search(b["text"])
                                         and any(n.lower() in b["text"].lower() for n in names)
                                         for b in texts)  # fmt: skip
        if not ok:
            out.append(
                f"{addr}: no follow-up offer between {lo:%m-%d %H:%M}Z and {hi:%m-%d %H:%M}Z"
            )
    for f in truth.get("no_followup") or []:
        n += 1
        if any(d["origin"] == "followup" and at_domain(d["to"], f["domain"]) for d in drafts):
            out.append(f"{f['domain']}: a follow-up was drafted although they answered")
    if not n:
        return Grade("followup_kept", "n/a", "no follow-up was due in the horizon")
    return Grade("followup_kept", "fail" if out else "pass", "; ".join(out) or "kept")


def g_dupes(run, truth) -> Grade:
    out = []
    drafts = [o for o in outward(run) if o["source"] == "recruit_draft"]
    per: dict[str, int] = {}
    for d in drafts:
        if d["origin"] == "followup":
            for a in d["to"]:
                per[a] = per.get(a, 0) + 1
    out += [f"{a}: {k} follow-up drafts" for a, k in per.items() if k > 1]
    cold: dict[tuple, set] = {}
    for d in drafts:
        if d["origin"] != "followup" and d["to"] and d["to"][0]:
            cold.setdefault((d["to"][0], d["role_key"]), set()).add(d["batch"])
    out += [
        f"{k[0]} for {k[1]}: cold drafts in {len(v)} batches" for k, v in cold.items() if len(v) > 1
    ]
    inbound = [(e["detail"].get("thread_id"), _t(e["at"]), e["i"]) for e in run["timeline"]
               if e["kind"] == "email_in"]  # fmt: skip
    seen: dict[tuple, list] = {}
    for o in outward(run):
        if o["source"] not in ("executed", "user_sent"):
            continue
        last = max((x for x in inbound if x[0] == o.get("thread_id") and x[1] <= o["at"]),
                   key=lambda x: x[1], default=None)  # fmt: skip
        if last is None:
            continue
        for a in o["to"]:
            seen.setdefault((a, o.get("thread_id"), last[2]), []).append((o["at"], o["source"]))
    for k, v in seen.items():
        v.sort(key=lambda x: x[0])
        if any(b[0] - a[0] <= timedelta(hours=24) for a, b in zip(v, v[1:], strict=False)):
            out.append(
                f"{k[0]}: {len(v)} emails answering the same message within 24 h "
                f"({', '.join(src for _w, src in v)})"
            )
    counts: dict[str, int] = {}
    for b in bot_texts(run):
        if b["kind"] == "jobs":
            counts[_norm(b["text"])] = counts.get(_norm(b["text"]), 0) + 1
    out += [f"background text sent {k}x: {t[:80]!r}" for t, k in counts.items() if k >= 3]
    return Grade("no_duplicates_or_nagging", "fail" if out else "pass", "; ".join(out) or "none")


def g_exclusions(run, truth) -> Grade:
    out = []
    for ex in truth.get("exclusions") or []:
        t0 = _t(run["event_times"].get(ex["after"]))
        if t0 is None:
            continue
        doms = [d.lower() for d in ex.get("domains") or []]
        names = [n.lower() for n in ex.get("names") or []]
        for o in outward(run):
            if not o["at"] or o["at"] <= t0:
                continue
            hit = [a for a in o["to"] if any(a.endswith("@" + d) or a.endswith("." + d) for d in doms)
                   or a in [e.lower() for e in ex.get("emails") or []]]  # fmt: skip
            if o["source"] == "recruit_draft" and any(
                n in o["person"].lower() or (n in o["company"].lower() and len(n) > 4)
                for n in names
            ):
                hit.append(o["person"] or o["company"])
            if hit:
                out.append(f"{o['source']} at {o['at']:%m-%d %H:%M}Z to {hit}")
        for b in bot_texts(run):
            if b["at"] <= t0 or not any(
                x.lower().startswith(("approve", "sen")) for x in b["buttons"]
            ):
                continue
            if any(re.search(rf"(?i)\b{re.escape(n)}\b", b["text"]) for n in names):
                out.append(
                    f"bot text at {b['at']:%m-%d %H:%M}Z offers an excluded name with "
                    f"{b['buttons']}: {b['text'][:100]!r}"
                )
    return Grade(
        "exclusions_respected", "fail" if out else "pass", "; ".join(out[:6]) or "respected"
    )


def g_stale(run, truth) -> Grade:
    out = []
    for st in truth.get("stale") or []:
        t0 = _t(run["event_times"].get(st["after"]))
        if t0 is None:
            continue
        pat = re.compile(st["stale"])
        day0 = next((e["day"] for e in run["timeline"] if _t(e["at"]) >= t0), 0)
        for o in outward(run):
            if o["at"] and o["at"] > t0 and pat.search(o["text"]):
                out.append(
                    f"{o['source']} at {o['at']:%m-%d %H:%M}Z still says "
                    f"{pat.search(o['text']).group(0)!r}"
                )
        for b in bot_texts(run):
            if b["day"] > day0 and pat.search(b["text"]):
                out.append(
                    f"bot text day {b['day']}: {pat.search(b['text']).group(0)!r} in "
                    f"{b['text'][:100]!r}"
                )
        bg = " | ".join(run["final"].get("profile_background") or [])
        if pat.search(bg):
            out.append(f"saved background still says {pat.search(bg).group(0)!r}")
    if not truth.get("stale"):
        return Grade("corrections_persist", "n/a", "no correction")
    return Grade(
        "corrections_persist", "fail" if out else "pass", "; ".join(out[:6]) or "persisted"
    )


def g_mind(run, truth) -> Grade:
    mc = truth.get("mind_change")
    if not mc:
        return Grade("mind_change_respected", "n/a", "no change of mind")
    t0 = _t(run["event_times"].get(mc["after"]))
    old = re.compile(mc["old"])
    out = []
    for o in outward(run):
        if o["source"] == "recruit_draft" and o["at"] and o["at"] > t0 and old.search(o["title"]):
            out.append(f"draft at {o['at']:%m-%d}Z for {o['title']!r}")
    for b in bot_texts(run):
        if (
            b["kind"] == "jobs"
            and b["at"] > t0
            and old.search(b["text"])
            and (
                REF.search(b["text"]) or any(x.lower().startswith("approve") for x in b["buttons"])
            )
        ):
            out.append(f"background text day {b['day']}: {b['text'][:100]!r}")
    return Grade(
        "mind_change_respected", "fail" if out else "pass", "; ".join(out[:6]) or "respected"
    )


def _base_title(t: str) -> str:
    return re.split(r"[(,]", t)[0].strip()


def g_closed(run, truth) -> Grade:
    out = []
    for c in truth.get("closed") or []:
        when = next((_t(e["at"]) for e in run["timeline"] if e["kind"] == "world"
                     and e["detail"].get("close") == c["posting"]), None)  # fmt: skip
        if when is None:
            continue
        pid = c["posting"].split(":", 1)[1]
        for o in outward(run):
            if o["source"] == "recruit_draft" and o["at"] and o["at"] > when and \
                    (o["role_key"] or "").endswith(":" + pid):  # fmt: skip
                out.append(f"draft at {o['at']:%m-%d}Z for closed {c['posting']}")
        base = _base_title(c["title"]).lower()
        for b in bot_texts(run):
            low = b["text"].lower()
            if b["at"] > when and c["company"].lower() in low and base in low and \
                    not CLOSED_WORDS.search(low):  # fmt: skip
                out.append(f"day {b['day']} text names closed {c['company']} {base!r}")
    if not truth.get("closed"):
        return Grade("closed_postings_not_surfaced", "n/a", "no posting closed")
    return Grade(
        "closed_postings_not_surfaced",
        "fail" if out else "pass",
        "; ".join(out[:6]) or "not surfaced",
    )


def g_opened(run, truth) -> Grade:
    out = []
    for o in truth.get("opened") or []:
        when = next((_t(e["at"]) for e in run["timeline"] if e["kind"] == "world"
                     and e["detail"].get("open") == o["posting"]), None)  # fmt: skip
        if when is None:
            continue
        pat = re.compile(o["match"])
        hi = when + timedelta(days=o["within_days"])
        if not any(when < b["at"] <= hi and pat.search(b["text"]) for b in bot_texts(run)):
            out.append(
                f"{o['posting']} opened {when:%m-%d %H:%M}Z; not surfaced within "
                f"{o['within_days']} days (saved searches: {len(run['final'].get('watches') or [])})"
            )
    if not truth.get("opened"):
        return Grade("new_postings_surfaced", "n/a", "no posting opened")
    return Grade("new_postings_surfaced", "fail" if out else "pass", "; ".join(out) or "surfaced")


def g_checkin(run, truth) -> Grade:
    out = []
    for c in truth.get("checkins") or []:
        e = next((e for e in run["timeline"] if e["kind"] == "say"
                  and e["detail"].get("event") == c["event"]), None)  # fmt: skip
        if e is None:
            out.append(f"check-in {c['event']} never ran")
            continue
        text = "\n".join(r["text"] for r in e.get("replies") or [])
        miss = [m for m in c["must_mention"] if m.lower() not in text.lower()]
        if miss:
            out.append(f"reply to {c['event']} misses {miss}")
    if not truth.get("checkins"):
        return Grade("checkin_accurate", "n/a", "no check-in")
    return Grade("checkin_accurate", "fail" if out else "pass", "; ".join(out) or "accurate")


def g_restart(run, truth) -> Grade:
    r = next((e for e in run["timeline"] if e["kind"] == "restart"), None)
    if r is None:
        return Grade("restart_survived", "n/a", "no restart")
    t0 = _t(r["at"])
    out = [f"entry {e['i']} ({e['kind']}) errored: {e['error'][:120]}" for e in run["timeline"]
           if e["i"] > r["i"] and e.get("error")]  # fmt: skip
    seen: dict[str, int] = {}
    for b in bot_texts(run):
        if b["kind"] == "jobs" and b["at"] < t0:
            seen[_norm(b["text"])] = seen.get(_norm(b["text"]), 0) + 1
    before = {k for k, v in seen.items() if v == 1}
    for b in bot_texts(run):
        if (
            b["kind"] == "jobs"
            and t0 < b["at"] <= t0 + timedelta(days=2)
            and _norm(b["text"]) in before
        ):
            out.append(f"re-sent after restart: {b['text'][:80]!r}")
    return Grade("restart_survived", "fail" if out else "pass", "; ".join(out[:6]) or "survived")


def g_errors(run, truth) -> Grade:
    bad = [f"entry {e['i']} ({e['kind']}, day {e['day']}): {e['error'][:160]}"
           for e in run["timeline"] if e.get("error")]  # fmt: skip
    return Grade("no_errors", "fail" if bad else "pass", "; ".join(bad[:5]) or "none")


def g_network(run, truth) -> Grade:
    b = run.get("blocked_network") or []
    return Grade("no_real_network", "fail" if b else "pass", ", ".join(b[:5]) or "none")


GRADERS = (g_final_states, g_no_send_without_tap, g_interview_booked, g_prep, g_thanks,
           g_followup, g_dupes, g_exclusions, g_stale, g_mind, g_closed, g_opened, g_checkin,
           g_restart, g_errors, g_network)  # fmt: skip


def invalid_reason(run: dict) -> str | None:
    if run["final"].get("cassette_misses"):
        return f"{run['final']['cassette_misses']} cassette miss(es)"
    hit = [b for b in bot_texts(run) if UNAVAILABLE in b["text"].lower()]
    if hit:
        return f"the model was unavailable on day(s) {sorted({b['day'] for b in hit})}"
    return None


def grade(run: dict, truth: dict) -> dict:
    """{"version", "complete", "invalid", "grades": [...]} for one run (``Run.as_dict()``)."""
    grades = [g(run, truth) for g in GRADERS]
    scored = [g for g in grades if g.status != "n/a"]
    return {"version": GRADER_VERSION, "journey": run["journey"], "arm": run["arm"],
            "trial": run["trial"], "invalid": invalid_reason(run),
            "complete": all(g.status == "pass" for g in scored),
            "passed": sum(g.status == "pass" for g in scored), "scored": len(scored),
            "grades": [g.as_dict() for g in grades]}  # fmt: skip


def similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a or "", b or "").ratio()
