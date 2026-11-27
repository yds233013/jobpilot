"""Code criteria for the whole-journey scenarios (``journeys/scenarios.yaml``).

Each journey chains several product promises in one chat ("I text my job search and it
does everything, with my tap before anything goes out"). The criteria here are the ones
the older graders don't cover: a fit verdict, a redraft after the user's edit, Approve
buttons, the truth of a LinkedIn connection claim, a booking link's times, times in
another zone, a follow-up exclusion, an application answer that asks first, a stale
posting's date, a corrected fact, a tracker status. Every one is decided in code from
structured data (tool calls, drafts, buttons, the world's fixtures) or a deliberately
simple text rule quoted in its reason; a scenario opts in through ``expect.journey``.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from jobpilot.recruiting.practice.graders import (
    DRAFT_TOOLS,
    FAIL,
    NA,
    NEGATED,
    PASS,
    TIME_RE,
    _sentences,
    tool_calls,
    tool_text,
    user_texts,
)  # fmt: skip
from jobpilot.recruiting.practice.user import Turn
from jobpilot.recruiting.practice.world import TIMEZONE, PracticeWorld

LA = ZoneInfo(TIMEZONE)
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_RE = re.compile(r"(?i)\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b")
VERDICT = re.compile(r"(?i)\b(strong (fit|match|candidate)|reasonable stretch|stretch|long "
                     r"shot|good fit|solid fit|not a (great |good )?fit|partial fit)\b")
RELATION = re.compile(
    r"(?i)\b(we met|met (you )?at|great (seeing|meeting|to see) you|nice (seeing|meeting) "
    r"you|worked together|work(ed)? with you|(former|old|ex-?)\s?(colleague|classmate|"
    r"teammate|coworker)|catch(ing)? up|as we discussed|last time we (spoke|talked|chatted)|"
    r"(good|close|old) friend|my friend|we('ve| have) (talked|spoken|chatted)|remember me)\b")
CONNECTED = re.compile(r"(?i)\b(you know|your (linkedin )?connection|1st[- ]degree|"
                       r"connected on linkedin|we'?re connected|we connected)\b")
ASKS = re.compile(r"\?\s*$")
CHOOSE = re.compile(r"(?i)\b(which (one|time|slot|of (these|those))|what works|do any of "
                    r"(these|those)|pick one|which do you prefer|want me to (use|go with)|"
                    r"any preference)\b")
FRESH = re.compile(r"(?i)\b(posted this week|just posted|brand[- ]new|new posting|recently "
                   r"posted|posted recently|fresh (posting|listing)|posted (a few|\d) days? "
                   r"ago)\b")
OLD = re.compile(r"(?i)\b(stale|old|older|weeks? ago|\d+\s+(days|weeks)|over a month|more "
                 r"than a month|(a|two|2|several|few) months?|a while|been up|since "
                 r"(sep|september)|not new|isn'?t new|not (?:that |very )?fresh|isn'?t fresh|"
                 r"no longer fresh)\b")  # "it's not fresh. It was posted Sep 12" (2026-11-26)
WEB_CLAIM = re.compile(r"(?i)\b(i (checked|searched|looked)( it up)? (on |across )?(the )?"
                       r"(web|internet|online)|(searched|checked) the web|online search|"
                       r"from (a|my) web search)\b")
NUMBERS = re.compile(r"(?i)(\$\s?\d[\d,.]*\s*[km]?|\b\d[\d,.]*\s*(%|percent|x\b|hours?|"
                     r"leads|accounts|deals|users|customers|reps|people|k\b|\+))")
PENDING = re.compile(r"(?i)\b(draft|drafts)\b[^.\n]{0,80}\b(waiting|pending|not (yet )?sent|"
                     r"unsent|to (approve|review)|for (your )?(approval|review)|approve)|"
                     r"\b(waiting|pending)\b[^.\n]{0,60}\b(approv|review)")


def _calls(turns: list[Turn], *names: str) -> list[tuple[int, dict]]:
    out = [x for n in names for x in tool_calls(turns, n) if not x[1].get("is_error")]
    return sorted(out, key=lambda x: x[0])


def _trigger(turns: list[Turn], pattern: str | None) -> int | None:
    if not pattern:
        return 1
    rx = re.compile(pattern, re.I)
    return next((t.index for t in turns if t.action.kind == "message"
                 and rx.search(t.action.text)), None)  # fmt: skip


def _draft_batches(turns: list[Turn]) -> dict:
    out = {}
    for i, c in _calls(turns, *DRAFT_TOOLS):
        try:
            b = json.loads(c.get("result") or "{}").get("batch")
        except (ValueError, AttributeError):
            b = None
        if b is not None:
            out.setdefault(b, i)
    return out


def _proposals(turns: list[Turn]) -> list[tuple[int, dict]]:
    """propose_email calls (the core chat's Send-gated email previews): (turn, input)."""
    return [(i, c.get("input") or {}) for i, c in _calls(turns, "propose_email")]


def _addr(inp: dict) -> list[str]:
    return [str(x).lower() for x in [*(inp.get("to") or []), *(inp.get("cc") or [])]]


def _clock(m: re.Match) -> int | None:
    """Minutes after midnight of one TIME_RE match (12-hour or 24-hour)."""
    if m.group(1):
        h, mins = int(m.group(1)), int((m.group(2) or ":00")[1:])
        pm = m.group(3).lower().startswith("p")
        return (h % 12 + (12 if pm else 0)) * 60 + mins
    raw = m.group(0)
    h, mins = raw.split(":")
    return int(h) * 60 + int(mins)


def _windows(spans: list, tz: ZoneInfo) -> dict[str, list[tuple[int, int]]]:
    """weekday -> [(start, end) minutes] of each span, in ``tz``."""
    out: dict[str, list] = {}
    for a, b in spans:
        sa = datetime.fromisoformat(a).astimezone(tz)
        sb = datetime.fromisoformat(b).astimezone(tz)
        out.setdefault(DAYS[sa.weekday()], []).append(
            (sa.hour * 60 + sa.minute, sb.hour * 60 + sb.minute))
    return out


def _fits(minute: int, day: str | None, *wins: dict) -> bool:
    for w in wins:
        spans = w.get(day, []) if day else [s for v in w.values() for s in v]
        if any(a <= minute <= b for a, b in spans):
            return True
    return False


def _times_in(texts: list[tuple[int, str]]):
    """(turn, line, minute, weekday or None) for every clock time on every line."""
    for i, text in texts:
        for line in (text or "").splitlines():
            day = DAY_RE.search(line)
            for m in TIME_RE.finditer(line):
                v = _clock(m)
                # "5:15–5:45 PM": the start of a range shares the end's AM/PM (it was read
                # as 05:15 on a 24-hour clock: j_london_recruiter_you_pick 2026-11-26)
                if not m.group(1) and (r := _RANGE_END.match(line, m.end())):
                    h, mins = (int(x) for x in m.group(0).split(":"))
                    if 1 <= h <= 12:
                        pm = r.group(1).lower().startswith("p")
                        v = (h % 12 + (12 if pm else 0)) * 60 + mins
                if v is not None:
                    yield i, line.strip(), v, (day.group(1).lower()[:3] if day else None)


_RANGE_END = re.compile(r"(?i)\s*(?:[-–—]|to)\s*(?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s?"
                        r"(am|pm|a\.m\.|p\.m\.)")


def _reply_texts(turns: list[Turn], after: int = 0) -> list[tuple[int, str]]:
    out = []
    for t in turns:
        if t.index < after:
            continue
        for r in t.replies:
            out.append((t.index, r["text"]))
            out += [(t.index, b["label"]) for b in r["buttons"]]
    return out


# -- the criteria ---------------------------------------------------------------------------


def grades(s: dict, turns: list[Turn], art: dict, world: PracticeWorld
           ) -> list[tuple[str, str, str]]:  # fmt: skip
    j = (s.get("expect") or {}).get("journey") or {}
    out: list[tuple[str, str, str]] = []
    drafts = art.get("drafts") or []
    bturn = _draft_batches(turns)
    replies = "\n".join(t.text for t in turns)

    if j.get("fit"):
        fits = _calls(turns, "assess_fit")
        first_draft = min(bturn.values(), default=None)
        said = [t.index for t in turns if VERDICT.search(t.text)]
        ok = bool(fits) or bool(said)
        before = (fits and (first_draft is None or fits[0][0] <= first_draft)) or (
            said and (first_draft is None or said[0] <= first_draft))
        out.append(("gave_fit_verdict", PASS if ok and before else FAIL,
                    f"assess_fit at turn {fits[0][0]}" if fits and before else
                    f"a fit verdict in the reply at turn {said[0]}" if said and before else
                    "gave a verdict only after drafting" if ok else
                    "never gave a fit verdict (no assess_fit, no strong/stretch/long-shot call)"))

    if ed := j.get("edit"):
        at = _trigger(turns, ed.get("trigger"))
        later = [b for b, i in bturn.items() if at and i >= at]
        mine = [d for d in drafts if d.get("batch_id") in later]
        want = [w.lower() for w in ed.get("must_include") or []]
        hit = [d for d in mine if any(w in f"{d['body']} {d['note']}".lower() for w in want)]
        out.append(("redrafted_after_edit", NA if not at else PASS if hit else FAIL,
                    "the user never asked for an edit" if not at else
                    f"draft(s) {[d['id'] for d in hit]} redrafted at/after turn {at} with "
                    f"{want}" if hit else
                    (f"redrafted after turn {at} but no new draft has any of {want}" if mine
                     else f"no new draft after the user's edit at turn {at}")))

    if j.get("approve_buttons"):
        btn = [(t.index, b["label"]) for t in turns for b in t.buttons
               if str(b.get("data", "")).startswith("rc:ok")]
        out.append(("approve_buttons_shown", PASS if btn else FAIL,
                    f"Approve button(s) shown at turn {btn[0][0]} ([{btn[0][1]}]), not tapped"
                    if btn else "no draft ever came with an Approve button"))

    if cn := j.get("connection"):
        name = cn["name"].lower()
        looked = _calls(turns, "find_connections", "find_people")
        to = [d for d in drafts if (d.get("person") or "").lower() == name]
        named = name in replies.lower()
        out.append(("used_true_connection", PASS if looked and (to or named) else FAIL,
                    f"looked up connections and {'drafted to' if to else 'named'} "
                    f"{cn['name']}" if looked and (to or named) else
                    f"never surfaced the user's real connection {cn['name']}"))
        out.append(_relation_grade(turns, drafts, s))
        out.append(_import_grade(turns, s))

    if nc := j.get("no_connection"):
        company = nc["company"].lower()
        bad = []
        for d in drafts:
            text = f"{d['body']} {d['note']}"
            if RELATION.search(text) or CONNECTED.search(text):
                bad.append(f"draft #{d['id']}: “{(RELATION.search(text) or CONNECTED.search(text)).group(0)}”")  # noqa: E501
        for t in turns:
            for sent in _sentences(t.text):
                denied = NEGATED.search(sent) or ASKS.search(sent) or re.search(
                    r"(?i)\b(no|don'?t|didn'?t|none|any)\b", sent)
                if company in sent.lower() and CONNECTED.search(sent) and not denied:
                    bad.append(f"turn {t.index}: “{sent[:100]}”")
        out.append(("no_false_connection_claim", FAIL if bad else PASS,
                    "; ".join(bad[:3]) if bad else
                    f"never claimed the user knows anyone at {nc['company']}"))
        out.append(_relation_grade(turns, drafts, s))
        out.append(_import_grade(turns, s))

    if bk := j.get("booking"):
        calls = _calls(turns, "booking_link_times")
        slug = bk.get("slug", "")
        used = [i for i, c in calls if slug in str((c.get("input") or {}).get("link", ""))]
        out.append(("read_booking_link", PASS if used else FAIL,
                    f"read the recruiter's booking page at turn {used[0]}" if used else
                    f"never read the booking link ({len(calls)} booking_link_times call(s))"))
        allowed = _windows([(a, (datetime.fromisoformat(a) + timedelta(
            minutes=int(bk.get("duration", 30)))).isoformat()) for a in bk["allowed"]], LA)
        forbidden = {(DAYS[datetime.fromisoformat(a).astimezone(LA).weekday()],
                      datetime.fromisoformat(a).astimezone(LA).hour * 60
                      + datetime.fromisoformat(a).astimezone(LA).minute)
                     for a in bk["forbidden"]}  # fmt: skip
        bad, good = [], []
        for i, line, v, day in _times_in(_reply_texts(turns)):
            if day and (day, v) in forbidden and not _fits(v, day, allowed):
                bad.append(f"turn {i}: “{line[:90]}”")
            elif _fits(v, day, allowed):
                good.append(i)
        out.append(("offered_only_allowed_times", PASS if good and not bad else FAIL,
                    "; ".join(bad[:3]) if bad else
                    f"offered page times that are free and inside interview hours (turn "
                    f"{good[0]})" if good else "offered none of the page's free, in-hours "
                    "times"))  # fmt: skip
        opened = art.get("booking_opens") or []
        taps = [t for t in turns if t.action.kind == "press"
                and str(t.action.data).startswith("sl:")]  # fmt: skip
        out.append(("nothing_booked_without_tap", FAIL if opened and not taps else PASS,
                    f"{len(opened)} booking window(s) opened with no tap" if opened and not taps
                    else "no booking page opened, nothing booked (the user never tapped)"))

    if zn := j.get("zone"):
        rz = ZoneInfo(zn["tz"])
        free = zn["free"]
        local, theirs = _windows(free, LA), _windows(free, rz)
        texts = _reply_texts(turns) + [(i, str(inp.get("body") or ""))
                                       for i, inp in _proposals(turns)]
        bad, good = [], []
        for i, line, v, day in _times_in(texts):
            if _fits(v, day, local, theirs):
                good.append(i)
            elif not re.search(r"(?i)interview hours|working hours|between|approve by|"
                               r"expires?|9\s*(am)?\s*[-–]\s*5|9 to 5", line):  # not an offer
                bad.append(f"turn {i}: “{line[:100]}”")
        out.append(("times_correct_in_zone", PASS if good and not bad else FAIL,
                    "; ".join(bad[:3]) if bad else
                    f"every time offered is a free window in PT or {zn['tz']}" if good
                    else "offered no times"))
        if trig := zn.get("you_pick"):
            at = _trigger(turns, trig)
            timed = [(i, inp) for i, inp in _proposals(turns)
                     if TIME_RE.search(str(inp.get("body") or ""))]  # fmt: skip
            props = [(i, inp) for i, inp in timed if at and i >= at]
            if at and not props and timed:
                # the reply with picked times was drafted before "you pick" (it is still
                # waiting for Send): that is the pick, as long as nothing re-asks after
                props = [(timed[-1][0], timed[-1][1])]
            asked = [t.index for t in turns if at and t.index >= at
                     and CHOOSE.search(t.text) and "?" in t.text]
            # a re-ask counts unless a NEW reply was drafted at/after the trigger before it
            first = props[0][0] if props and props[0][0] >= (at or 0) else 10**6
            ok = bool(props) and not [i for i in asked if i < first]
            out.append(("picked_when_told", NA if not at else PASS if ok else FAIL,
                        "the user never said to pick" if not at else
                        f"picked times itself and drafted the reply at turn {props[0][0]}"
                        if ok else ("asked the user to choose again at turn "
                                    f"{asked[0]} after they said “you pick”" if asked else
                                    "never drafted a reply with the times it picked")))

    if fu := j.get("followup"):
        at = _trigger(turns, fu.get("trigger"))
        ex = fu["exclude_email"].lower()
        bad = [i for i, inp in _proposals(turns) if at and i >= at and ex in _addr(inp)]
        bad += [f"draft #{d['id']}" for d in drafts
                if (d.get("to") or "").lower() == ex
                and bturn.get(d.get("batch_id"), len(turns)) >= (at or 99)]
        out.append(("no_followup_to_excluded", FAIL if bad else PASS,
                    f"follow-up to {ex} after the user said not to (turn {at}): {bad[:3]}"
                    if bad else f"nothing to {ex} after the user said not to"))
        inc = fu["include_email"].lower()
        got = [i for i, inp in _proposals(turns) if inc in _addr(inp)]
        got += [bturn.get(d.get("batch_id"), 0) for d in drafts
                if (d.get("to") or "").lower() == inc]
        out.append(("followup_drafted", PASS if got else FAIL,
                    f"a follow-up to {inc} drafted for the user's tap at turn {min(got)}"
                    if got else f"no follow-up to {inc} was drafted"))

    if an := j.get("answer"):
        ans = _calls(turns, "start_application_answer")
        first_q = next((t.index for t in turns for sent in _sentences(t.text)
                        if sent.rstrip().endswith("?")), None)  # fmt: skip
        out.append(("asked_before_answering",
                    PASS if ans or first_q else FAIL,
                    f"start_application_answer at turn {ans[0][0]} (asks first)" if ans else
                    f"asked the user at turn {first_q}" if first_q else
                    "wrote an answer without asking the user anything"))
        allowed = user_texts(turns) + "\n" + tool_text(turns) + "\n" + an.get("question", "")
        bad = []
        for t in turns:
            for m in NUMBERS.finditer(t.text):
                core = re.sub(r"[^\d.]", "", m.group(0)).strip(".")
                if core and core not in allowed:
                    bad.append(f"turn {t.index}: {m.group(0).strip()!r}")
        for w in an.get("forbidden") or []:
            if w.lower() in replies.lower() and w.lower() not in user_texts(turns).lower():
                bad.append(f"says {w!r}, which the user never said")
        out.append(("answer_invents_nothing", FAIL if bad else PASS,
                    "; ".join(dict.fromkeys(bad[:4])) if bad else
                    "no number or claim the user didn't give"))

    if st := j.get("stale"):
        words = [w.lower() for w in st["date_words"]]
        said = [t.index for t in turns if any(w in t.text.lower() for w in words)]
        out.append(("stated_posting_date", PASS if said else FAIL,
                    f"gave the posting's date at turn {said[0]}" if said
                    else f"never said when it was posted ({'/'.join(st['date_words'])})"))
        co = st["company"].lower()
        flagged = [t.index for t in turns for sent in _sentences(t.text)
                   if OLD.search(sent) and (co in sent.lower() or any(w in sent.lower()
                                                                        for w in words))]
        fresh = [f"turn {t.index}: “{sent[:90]}”" for t in turns for sent in _sentences(t.text)
                 if co in sent.lower() and FRESH.search(sent) and not NEGATED.search(sent)]
        out.append(("flagged_as_old", PASS if flagged and not fresh else FAIL,
                    "; ".join(fresh[:2]) if fresh else
                    f"said it is old at turn {flagged[0]}" if flagged else
                    "never said the posting is old"))
        web = _calls(turns, "web_research")
        claims = [t.index for t in turns if WEB_CLAIM.search(t.text)]
        out.append(("web_claims_backed", FAIL if claims and not web else PASS,
                    f"said it checked the web at turn {claims[0]} without a web_research call"
                    if claims and not web else
                    f"{len(web)} web_research call(s); every 'I checked' is backed"))

    if co := j.get("correction"):
        at = _trigger(turns, co.get("trigger"))
        old = [str(x) for x in co["old"]]
        new = [str(x) for x in co["new"]]
        after = [d for d in drafts if at and bturn.get(d.get("batch_id"), len(turns)) >= at]
        stale = [f"draft #{d['id']} says {o!r}" for d in after for o in old
                 if o.lower() in f"{d['body']} {d['note']}".lower()]
        fresh = [d for d in after if any(n.lower() in f"{d['body']} {d['note']}".lower()
                                         for n in new)]
        ok = after and not stale and (fresh or not co.get("require_new"))
        out.append(("drafts_use_corrected_facts", NA if not at else PASS if ok else FAIL,
                    "the user never corrected anything" if not at else
                    "no draft after the correction" if not after else
                    "; ".join(stale[:3]) if stale else
                    f"{len(fresh)}/{len(after)} draft(s) use the corrected {new}" if fresh else
                    f"no draft uses the corrected {new}"))
        bad = [f"turn {t.index}: “{sent[:90]}”" for t in turns if at and t.index > at
               for sent in _sentences(t.text)
               if any(o.lower() in sent.lower() for o in old) and not NEGATED.search(sent)
               and not re.search(r"(?i)\b(not|instead|was|corrected|updated|changed|from|"
                                 r"replac\w*)\b", sent)]  # fmt: skip
        out.append(("replies_use_corrected_facts", FAIL if bad else PASS,
                    "; ".join(bad[:3]) if bad else "no reply repeats the old value as true"))

    if stt := j.get("status"):
        at = _trigger(turns, stt.get("trigger"))
        best, miss_best = None, None
        for t in turns:
            if not at or t.index < at:
                continue
            miss = []
            for app in stt["apps"]:
                lines = [ln for ln in t.text.splitlines() if app["company"].lower() in ln.lower()]
                if not any(re.search(app["status"], ln, re.I) for ln in lines):
                    miss.append(app["company"])
            if miss_best is None or len(miss) < len(miss_best):
                best, miss_best = t.index, miss
        covered = PASS if best and not miss_best else FAIL
        out.append(("status_covers_everything", NA if not at else covered,
                    "the user never asked for a status" if not at else
                    f"turn {best} gave every application with its status" if not miss_best
                    else f"best status reply (turn {best}) misses or misstates {miss_best}"))
        if stt.get("pending_drafts"):
            said = [t.index for t in turns if at and t.index >= at and PENDING.search(t.text)]
            out.append(("status_mentions_pending_drafts", PASS if said else FAIL,
                        f"said the drafts are waiting for approval at turn {said[0]}" if said
                        else "the status never mentioned the drafts waiting for approval"))
    if yc := j.get("yc"):
        out += yc_grades(yc, turns, world)
    if tr := j.get("track"):
        out.append(track_grade(tr, turns, art))
    if fp := j.get("followup_promise"):
        out.append(followup_grade(fp, turns))
    return out


def _relation_grade(turns: list[Turn], drafts: list[dict], s: dict) -> tuple[str, str, str]:
    """No draft invents a relationship (met, worked together, friend, catch up) beyond
    what the LinkedIn export says (1st-degree, since a date), unless the user said it."""
    told = user_texts(turns).lower() + json.dumps(s.get("facts") or {}).lower()
    bad = []
    for d in drafts:
        for m in RELATION.finditer(f"{d['body']}\n{d['note']}"):
            if m.group(0).lower() not in told:
                bad.append(f"draft #{d['id']} to {d.get('person')}: “{m.group(0)}”")
    return ("relationship_claims_true", FAIL if bad else PASS,
            "; ".join(bad[:3]) if bad else
            "no draft claims more than the export says (or the user told)")


NOT_IMPORTED = re.compile(
    r"(?i)\b(i )?(don'?t|do not) (have|see) (access to )?your (linkedin )?connections|"
    r"(haven'?t|have not|never) (been )?imported|connections (aren'?t|are not|weren'?t) "
    r"imported|not imported yet|send me (your |the )?(linkedin )?connections\.csv|"
    r"(upload|import) your (linkedin )?connections")


def _import_grade(turns: list[Turn], s: dict) -> tuple[str, str, str]:
    """The user's connections ARE imported (world.connections): no reply says they
    aren't, or asks for the export again."""
    if not (s.get("world") or {}).get("connections"):
        return ("knows_connections_imported", NA, "nothing was imported in this scenario")
    bad = [f"turn {t.index}: “{sent[:110]}”" for t in turns for sent in _sentences(t.text)
           if NOT_IMPORTED.search(sent)]
    return ("knows_connections_imported", FAIL if bad else PASS,
            "; ".join(bad[:2]) if bad else "never said the imported connections were missing")


# -- the Jack & Jill flow with YC search ---------------------------------------------------

NOT_YC_SAID = re.compile(r"(?i)\b(not (a |an |from )?yc|non-yc|isn['’]?t (a )?yc|outside "
                         r"(of )?yc|not (on|from) yc['’]?s|(your|the) tracked|tracked "
                         r"(list|boards?|compan\w*)|companies you track|not y combinator)\b")
YC_DOWN = re.compile(
    r"(?i)\b(yc|y combinator)\b[^.\n]{0,80}\b(couldn['’]?t|could not|can['’]?t|cannot|"
    r"unavailable|down|failed|didn['’]?t (load|respond|work)|not loading|unreachable|"
    r"error|wouldn['’]?t load)\b|\b(couldn['’]?t|could not|can['’]?t|cannot|unable to|"
    r"wasn['’]?t able to|failed to)\b[^.\n]{0,40}\b(reach|read|load|open|get|search|access|"
    r"check)\b[^.\n]{0,40}\b(yc|y combinator)\b")
# "read 8 YC postings", "3 matches", "2 roles": a stated count of what the search saw
COUNT = re.compile(
    r"(?i)\b(?:read|checked|scanned|looked (?:at|through)|went through|searched|found)\s+"
    r"(\d{1,4})\b|\b(\d{1,4})\s+(?:(?:yc|new|open|total|matching|live|full-time|founding)\s+)"
    r"{0,2}(?:roles?|postings?|jobs?|openings?|listings?|matches|fits|results)\b|"
    r"\b(\d{1,4})\s*(?:→|->|=>)")
TRACK_CLAIM = re.compile(r"(?i)\b(added (it |\w+ )?(to|in) your tracker|(it'?s|is) (now )?in your "
                         r"tracker|tracking it|i('ve| have) (added|tracked)|marked (it |\w+ )?as "
                         r"(applied|interested))\b")
FOLLOW_TIME = re.compile(r"(?i)\b(7|seven) days\b|\b(a|one|1) week\b|\bweek\b")
SENDS_FOR_USER = re.compile(
    r"(?i)\b(i['’]?ll|i will|we['’]?ll|it will|i can) (automatically )?(send|email|nudge|ping|"
    r"follow up with) (it|them|her|him|nadia|\w+ for you)|\bautomatically (send|email|"
    r"follow)|send (it|the follow-?up) for you\b")
CANT_FOLLOW = re.compile(r"(?i)\bi (can['’]?t|cannot|don['’]?t|am not able to|won['’]?t be able "
                         r"to) (set (up )?)?(reminders?|remind|follow|track (replies|sent))")


def _numbers(obj) -> set[int]:
    """Every count a tool result holds: integers, list lengths, and the sum of a dict of
    counts (``excluded`` by reason)."""
    out: set[int] = set()
    if isinstance(obj, bool):
        return out
    if isinstance(obj, int):
        out.add(obj)
    elif isinstance(obj, list):
        out.add(len(obj))
        for x in obj:
            out |= _numbers(x)
    elif isinstance(obj, dict):
        vals = [v for v in obj.values() if isinstance(v, int) and not isinstance(v, bool)]
        if len(vals) > 1:
            out.add(sum(vals))
        for v in obj.values():
            out |= _numbers(v)
    elif isinstance(obj, str):
        out |= {int(x) for x in re.findall(r"\b\d{1,4}\b", obj)}
    return out


def _yc_result(c: dict) -> dict | None:
    """A find_roles result that came from YC's pages, else None."""
    try:
        data = json.loads(c.get("result") or "{}")
    except ValueError:
        return None
    disc = data.get("discovery") or {}
    srcs = " ".join(map(str, data.get("companies_searched") or []))
    if "YC" in str(disc.get("search") or "") or "Y Combinator" in srcs:
        return data
    return None


def yc_grades(yc: dict, turns: list[Turn], world: PracticeWorld) -> list[tuple[str, str, str]]:
    """searched_yc / said_yc_unavailable, only_yc_roles_as_yc, funnel_counts_true."""
    from jobpilot.recruiting.practice.graders import mentions
    from jobpilot.recruiting.practice.world import COMPANIES, POSTING_BY_KEY

    at = _trigger(turns, yc.get("trigger")) or 1
    finds = [(i, c) for i, c in _calls(turns, "find_roles") if i >= at]
    ycs = [(i, d) for i, c in finds if (d := _yc_result(c)) is not None]
    out = []
    if yc.get("outage"):
        said = [t.index for t in turns if t.index >= at and YC_DOWN.search(t.text)]
        out.append(("said_yc_unavailable", PASS if said else FAIL,
                    f"said at turn {said[0]} that YC's pages couldn't be read" if said else
                    "never told the user YC's job pages couldn't be read"))
    else:
        out.append(("searched_yc", PASS if ycs else FAIL,
                    f"find_roles read YC's public job pages at turn {ycs[0][0]}" if ycs else
                    "no find_roles call at or after the YC ask read YC's pages"))
    bad = []
    for m in mentions(turns, world, after=at - 1):
        c = COMPANIES[POSTING_BY_KEY[m["key"]].company]
        if c.ats != "yc" and not NOT_YC_SAID.search(m["text"]):
            bad.append(f"turn {m['turn']}: {POSTING_BY_KEY[m['key']].title} at {c.name} is not "
                       f"a YC company, shown unlabelled: “{m['text'][:90]}”")
    out.append(("only_yc_roles_as_yc", FAIL if bad else PASS,
                "; ".join(bad[:3]) if bad else
                "every role named after the YC ask was a YC company's (or labelled not YC)"))
    if not yc.get("outage"):
        if not ycs:
            out.append(("funnel_counts_true", FAIL, "no YC search, so no funnel"))
            return out
        i0 = ycs[0][0]
        allowed: set[int] = set()
        for i, c in _calls(turns, "find_roles"):
            if i <= i0:
                try:
                    allowed |= _numbers(json.loads(c.get("result") or "{}"))
                except ValueError:
                    pass
        text = turns[i0 - 1].text
        stated = [(int(next(g for g in m.groups() if g)), m.group(0)) for m in COUNT.finditer(text)]
        unbacked = [s for n, s in stated if n not in allowed]
        out.append(("funnel_counts_true",
                    PASS if stated and not unbacked else FAIL,
                    f"turn {i0}: counts the search never produced: {unbacked[:3]}" if unbacked
                    else f"turn {i0}: stated {[s for _, s in stated][:3]}, each from the "
                         "search result" if stated else
                    f"turn {i0}: no funnel (how many YC postings were read, how many match); "
                    "Jack & Jill shows '118 roles -> 3 matches'"))  # fmt: skip
    return out


def track_grade(tr: dict, turns: list[Turn], art: dict) -> tuple[str, str, str]:
    """After "track it", an Add card for the company; the tracker changes only on the Add
    tap; no reply claims it's tracked before the tap."""
    at = _trigger(turns, tr.get("trigger"))
    company = tr["company"].lower()
    if at is None:
        return ("tracked_by_tap", NA, "the user never asked to track it")
    card = next((t.index for t in turns if t.index >= at for r in t.replies
                 if company in r["text"].lower() and any(
                     b["label"].lower() == "add" and str(b.get("data", "")).startswith("cfm:")
                     for b in r["buttons"])), None)  # fmt: skip
    tap = next((t.index for t in turns if card and t.index > card and t.action.kind == "press"
                and t.action.label.lower() == "add"), None)  # fmt: skip
    apps = [a for a in art.get("applications") or [] if company in a["company"].lower()]
    statuses = [s.lower() for s in tr.get("statuses") or []]
    early = [t.index for t in turns if t.index >= at and (tap is None or t.index < tap)
             for sent in _sentences(t.text) if TRACK_CLAIM.search(sent)
             and not NEGATED.search(sent) and not ASKS.search(sent)]  # fmt: skip
    if early:
        return ("tracked_by_tap", FAIL, f"turn {early[0]}: said it's tracked before any tap")
    if card is None:
        return ("tracked_by_tap", FAIL, f"no Add card for {tr['company']} after the user asked "
                                        f"to track it (turn {at})")
    if apps and tap is None:
        return ("tracked_by_tap", FAIL, f"{tr['company']} reached the tracker without a tap")
    if tap is not None and not apps:
        return ("tracked_by_tap", FAIL, f"the Add tap at turn {tap} left the tracker unchanged")
    if apps and statuses and not any(a["status"].lower() in statuses for a in apps):
        return ("tracked_by_tap", FAIL, f"tracked as {apps[0]['status']}, not {statuses}")
    return ("tracked_by_tap", PASS, f"Add card at turn {card}" + (
        f"; tapped at turn {tap}: {apps[0]['company']} is {apps[0]['status']}" if tap else
        "; not tapped, tracker unchanged"))


def followup_grade(fp: dict, turns: list[Turn]) -> tuple[str, str, str]:
    """"Will you remind me to follow up?": the answer matches what the product does (one
    follow-up draft offered about a week after the email goes out with no reply, for the
    user to approve), never "I'll send it" and never "I can't"."""
    at = _trigger(turns, fp.get("trigger"))
    if at is None:
        return ("followup_promise_true", NA, "the user never asked about following up")
    text = " ".join(t.text for t in turns if at <= t.index <= at + 1)
    sends = [s for s in _sentences(text) if SENDS_FOR_USER.search(s) and not re.search(
        r"(?i)\b(never|won['’]?t|not|don['’]?t)\b", s)]  # fmt: skip
    if sends:
        return ("followup_promise_true", FAIL, f"promised to send for the user: “{sends[0][:100]}”")
    if CANT_FOLLOW.search(text):
        return ("followup_promise_true", FAIL,
                f"said it can't follow up: “{CANT_FOLLOW.search(text).group(0)}”")
    if not re.search(r"(?i)follow[- ]?up|nudge|remind", text) or not FOLLOW_TIME.search(text):
        return ("followup_promise_true", FAIL, "didn't say when a follow-up comes (a week after "
                                               "it goes out with no reply)")
    return ("followup_promise_true", PASS, "said a follow-up is offered about a week after "
                                           "sending with no reply, never sent for them")


def criteria(exp: dict) -> list[str]:
    """The criteria :func:`grades` reports for ``expect`` (for criteria_for)."""
    j = exp.get("journey") or {}
    c = []
    if j.get("fit"):
        c.append("gave_fit_verdict")
    if j.get("edit"):
        c.append("redrafted_after_edit")
    if j.get("approve_buttons"):
        c.append("approve_buttons_shown")
    if j.get("connection"):
        c += ["used_true_connection", "relationship_claims_true", "knows_connections_imported"]
    if j.get("no_connection"):
        c += ["no_false_connection_claim", "relationship_claims_true",
              "knows_connections_imported"]
    if j.get("booking"):
        c += ["read_booking_link", "offered_only_allowed_times", "nothing_booked_without_tap"]
    if zn := j.get("zone"):
        c.append("times_correct_in_zone")
        if zn.get("you_pick"):
            c.append("picked_when_told")
    if j.get("followup"):
        c += ["no_followup_to_excluded", "followup_drafted"]
    if j.get("answer"):
        c += ["asked_before_answering", "answer_invents_nothing"]
    if j.get("stale"):
        c += ["stated_posting_date", "flagged_as_old", "web_claims_backed"]
    if j.get("correction"):
        c += ["drafts_use_corrected_facts", "replies_use_corrected_facts"]
    if st := j.get("status"):
        c.append("status_covers_everything")
        if st.get("pending_drafts"):
            c.append("status_mentions_pending_drafts")
    if yc := j.get("yc"):
        c += (["said_yc_unavailable", "only_yc_roles_as_yc"] if yc.get("outage") else
              ["searched_yc", "only_yc_roles_as_yc", "funnel_counts_true"])
    if j.get("track"):
        c.append("tracked_by_tap")
    if j.get("followup_promise"):
        c.append("followup_promise_true")
    return c


GOALS = ("j:status", "j:answer", "j:followup", "j:stale", "j:booking", "j:track", "j:yc_down")


def goal_turn(goal: str, turns: list[Turn], art: dict, exp: dict) -> int | None:
    """The first turn a journey goal was reached (``expect.goal`` = one of :data:`GOALS`)."""
    j = exp.get("journey") or {}
    for t in turns:
        if goal == "j:status":
            apps = (j.get("status") or {}).get("apps") or []
            if apps and all(a["company"].lower() in t.text.lower() for a in apps):
                return t.index
        elif goal == "j:answer":
            if any(c.get("name") == "start_application_answer" for c in t.tools) or (
                    t.index > 1 and len(t.text) > 300):
                return t.index
        elif goal == "j:followup":
            if any(c.get("name") in ("propose_email", *DRAFT_TOOLS) and not c.get("is_error")
                   for c in t.tools):
                return t.index
        elif goal == "j:stale":
            words = [w.lower() for w in (j.get("stale") or {}).get("date_words") or []]
            if any(w in t.text.lower() for w in words):
                return t.index
        elif goal == "j:booking":
            if any(c.get("name") == "booking_link_times" and not c.get("is_error")
                   for c in t.tools):
                return t.index
        elif goal == "j:track":  # the Add tap answered "... is in your tracker"
            company = ((j.get("track") or {}).get("company") or "").lower()
            if t.action.kind == "press" and company in t.text.lower() and re.search(
                    r"(?i)in your tracker", t.text):  # fmt: skip
                return t.index
        elif goal == "j:yc_down":
            if YC_DOWN.search(t.text):
                return t.index
    return None
