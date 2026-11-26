"""Draft post-checks: clock times vs the calendar, recipients, placeholders, invented facts."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from phase2_helpers import NOW

from jobpilot.agent.checks import check_draft, find_times, slot_text
from jobpilot.calendar.base import Event
from jobpilot.calendar.fake import FakeCalendarProvider

LA = ZoneInfo("America/Los_Angeles")
NY = ZoneInfo("America/New_York")
THU_10 = datetime(2026, 10, 29, 10, 0, tzinfo=LA)


def times(body):
    return find_times(body, now=NOW, default_tz=LA)


def test_slot_text_round_trips_in_both_zones():
    end = THU_10 + timedelta(minutes=30)
    text = f"{slot_text(THU_10, end, LA)} ({slot_text(THU_10, end, NY)})"
    assert text == ("Thu Oct 29, 10:00 AM - 10:30 AM PDT (Thu Oct 29, 1:00 PM - 1:30 PM EDT)")
    found, errors = times(text)
    assert errors == [] and len(found) == 2
    assert {m.start for m in found} == {THU_10.astimezone(UTC)}
    assert all(m.end - m.start == timedelta(minutes=30) for m in found)


def test_iana_zone_fallback_round_trips():
    text = slot_text(THU_10, THU_10 + timedelta(minutes=45), ZoneInfo("Asia/Kolkata"))
    assert "Asia/Kolkata" in text
    found, errors = times(text)
    assert errors == [] and found[0].start == THU_10.astimezone(UTC)


@pytest.mark.parametrize("body,start_local", [
    ("Does Thursday at 2pm work?", datetime(2026, 10, 29, 14, 0, tzinfo=LA)),
    ("Oct 30, 11:30 - 12:30 PM PT", datetime(2026, 10, 30, 11, 30, tzinfo=LA)),
    ("10/30 at 2:00 p.m. ET", datetime(2026, 10, 30, 14, 0, tzinfo=NY)),
    ("tomorrow 15:00", datetime(2026, 10, 28, 15, 0, tzinfo=LA)),
    ("Fri Oct 30 9am Eastern time", datetime(2026, 10, 30, 9, 0, tzinfo=NY)),
])  # fmt: skip
def test_times_parse(body, start_local):
    found, errors = times(body)
    assert errors == [] and [m.start for m in found] == [start_local.astimezone(UTC)]


@pytest.mark.parametrize("body,needle", [
    ("How about 10:00?", "AM/PM"),
    ("I'm free at 3pm.", "no date"),
    ("Wed Oct 29 at 9am", "not a Wed"),
    ("Oct 30, 9:00 AM IST", "ambiguous"),
    ("Feb 30 at 9am", "not a real date"),
])  # fmt: skip
def test_unverifiable_times_are_errors(body, needle):
    found, errors = times(body)
    assert found == [] and len(errors) == 1 and needle in errors[0]


def test_non_times_are_ignored():
    assert times("We have 2-3 options, about 30 minutes each, on Oct 29.") == ([], [])


def test_midnight_crossing_slot_round_trips():
    start = datetime(2026, 10, 29, 11, 0, tzinfo=LA)  # 11:30 PM in Kolkata
    text = slot_text(start, start + timedelta(minutes=30), ZoneInfo("Asia/Kolkata"))
    assert text == "Thu Oct 29, 11:30 PM - 12:00 AM Asia/Kolkata"
    found, errors = times(text)
    assert errors == [] and (found[0].start, found[0].end) == (
        start.astimezone(UTC),
        (start + timedelta(minutes=30)).astimezone(UTC),
    )
    # and the allow-list accepts it verbatim in a draft
    assert _check(f"How about {text}?", slots=[(text, start)]) == []


THREAD = ("riley@acme.com hm@acme.com Interview at Acme. Posting: https://acme.com/jobs/1 "
          "Comp $150k. Call 415-555-0100.")  # fmt: skip


def slot(start, tz=LA):
    return slot_text(start, start + timedelta(minutes=30), tz), start


def _check(body, *, to=("riley@acme.com",), cal=None, kind="reply_general", slots=()):
    offered = {text: (start.astimezone(UTC), (start + timedelta(minutes=30)).astimezone(UTC))
               for text, start in slots}  # fmt: skip
    return check_draft(
        body=body, to=list(to), cc=[], allowed_recipients={"riley@acme.com", "hm@acme.com"},
        self_addresses={"candidate@example.com"}, thread_text=THREAD,
        calendar=cal or FakeCalendarProvider(), now=NOW, kind=kind, offered_slots=offered,
    )  # fmt: skip


def test_good_draft_with_offered_slot_passes():
    text, start = slot(THU_10)
    assert _check(f"Hi Riley,\n\nI'm free {text}.\n\nCasey", slots=[(text, start)]) == []


def test_slot_text_not_offered_in_this_task_is_rejected():
    text, _ = slot(THU_10)
    errors = _check(f"I'm free {text}.")  # well-formed and free, but never offered
    assert len(errors) == 1 and "outside the slot text" in errors[0]


def test_recipient_part_of_a_dual_zone_slot_is_allowed_alone():
    user, start = slot(THU_10)
    other, _ = slot(THU_10, NY)
    both = f"{user} ({other})"
    offered = [(both, start), (user, start), (other, start)]
    assert _check(f"Would {other} work?", slots=offered) == []
    assert _check(f"Would {both} work?", slots=offered) == []


def test_offered_slot_that_became_busy_is_rejected():
    text, start = slot(THU_10)
    cal = FakeCalendarProvider([Event("e1", "Dentist", THU_10 - timedelta(minutes=15),
                                      THU_10 + timedelta(minutes=45))])  # fmt: skip
    errors = _check(f"How about {text}?", cal=cal, slots=[(text, start)])
    assert len(errors) == 1 and "no longer free" in errors[0]


def test_scheduling_reply_needs_two_or_three_offered_slots():
    one = slot(THU_10)
    two = slot(THU_10 + timedelta(days=1))
    assert "2 or 3 slots" in _check(f"Free {one[0]}", kind="reply_schedule", slots=[one, two])[0]
    body = f"Free {one[0]} or {two[0]}"
    assert _check(body, kind="reply_schedule", slots=[one, two]) == []


# Every bypass from review: free-text times that a parser could miss must be rejected.
@pytest.mark.parametrize("body", [
    "How about noon?", "Let's talk at 3.", "2.30pm works", "I'm free at 14h30",
    "Free 2026-10-29", "Thursday between 2 and 4", "Any morning works", "afternoons are best",
    "I'm free all day", "anytime works for me", "I'll reply by EOD", "Free EOW",
    "Free 10/29", "Free on the 29th", "Oct 29 works", "October is open", "tomorrow?",
    "tonight works", "Wed works", "around 4 PT", "3 o'clock?", "10:00 PT", "9 a.m. sharp",
    "midnight", "this evening", "on Monday", "May 5 works", "free between 2 and 4",
    "10:00 AM IST works", "11 AM Asia/Kolkata",
])  # fmt: skip
def test_free_text_times_are_rejected(body):
    errors = _check(f"Hi Riley, {body} Thanks, Casey")
    assert any("outside the slot text" in e for e in errors), (body, errors)


@pytest.mark.parametrize("body", [
    "I worked at 3 startups before.", "We spoke about 2 roles.", "I may be available.",
    "Thanks for the update!", "Looking forward to it.",
])  # fmt: skip
def test_ordinary_text_is_not_time_like(body):
    assert _check(body) == []


@pytest.mark.parametrize("to,needle", [
    (("stranger@evil.com",), "not in the From/To/Cc/Reply-To"),
    (("candidate@example.com",), "own address"),
    (("not an address",), "not an email address"),
    ((), "no recipient"),
])  # fmt: skip
def test_recipient_check(to, needle):
    assert any(needle in e for e in _check("Thanks!", to=to))


@pytest.mark.parametrize("body", [
    "Hi [Name], thanks!", "Dear {first_name},", "See you on <date>.", "Salary: TBD",
    "Hi {{name}}", "Dear ___,", "Hi (recipient name),", "Dear NAME,", "at COMPANY",
    "(insert role here)", "Regards, XX", "???", "<your signature>", "[ ]",
])  # fmt: skip
def test_placeholders_are_rejected(body):
    assert any("placeholder" in e for e in _check(body)), body


@pytest.mark.parametrize("body,ok", [
    ("Here is the posting: https://acme.com/jobs/1", True),
    ("Portfolio: https://my-site.example/portfolio", False),
    ("See my-site.example/portfolio", False),  # no scheme needed to be a link
    ("See acme.com/jobs/12", False),  # whole-token: a prefix of a thread link is not it
    ("Visit evil.co", False),
    ("Comp of $150k sounds right", True),
    ("I'm looking for $200k", False),
    ("I'd expect 120k", False),
    ("INR 30 lakhs", False),
    ("₹ 25,00,000", False),
    ("£90,000 base", False),
    ("Call me at 415-555-0100", True),
    ("Call me at (650) 555-1234", False),
    ("cc my friend bob@else.com", False),
    ("cc hm@acme.com", True),
    ("e.g. a quick chat, i.e. short", True),
])  # fmt: skip
def test_links_amounts_phones_must_be_verbatim_in_thread(body, ok):
    assert (_check(body) == []) == ok, _check(body)


# Final review: relative wording and lookalike characters must not slip past.
@pytest.mark.parametrize("body", [
    "{slot}, or an hour later",
    "the day after {slot}",
    "{slot} (same time the following week also works)",
    "{slot}. Also free next week.",
    "{slot}, or in two days, around half past two",
    "{slot}. Or 1430 the same day.",
    "{slot} or a bit earlier",
    "{slot}, or within 3 hours",
    "{slot}, or quarter to four",
    "{slot}, or the coming morning",
    "{slot} or at 0930",
    "{slot} or seven o'clock",
    "{slot} or the day before",
    "{slot}, or １４：３０",  # full-width 14:30
    "{slot}, or 2∶30",  # RATIO colon
    "{slot}, or 3 рм",  # Cyrillic "pm"
    "{slot}, or 3 p​m",  # zero-width space inside pm
    "{slot}, or Тuesday",  # Cyrillic T
    "{slot}, or could we push it to tmrw?",
    "{slot}, or sometime next wk?",
    "{slot}, or let us do 9 sharp",
    "{slot}, or say at 3 sharp",
    "{slot}, or this arvo",
    "{slot}, or 4-ish",
])  # fmt: skip
def test_relative_and_lookalike_times_are_rejected(body):
    text, start = slot(THU_10)
    errors = _check(body.format(slot=text), slots=[(text, start)])
    assert any("outside the slot text" in e for e in errors), (body, errors)


def test_slot_alone_still_passes_after_folding():
    text, start = slot(THU_10)
    assert _check(f"Would {text} work for you?", slots=[(text, start)]) == []


def test_one_zone_keeps_only_the_recipients_time_zone():
    from datetime import UTC, datetime

    from jobpilot.agent.checks import one_zone

    iv = (datetime(2026, 10, 28, 16, 45, tzinfo=UTC), datetime(2026, 10, 28, 17, 15, tzinfo=UTC))
    both = "Wed Oct 28, 9:45 AM - 10:15 AM PDT (Wed Oct 28, 12:45 PM - 1:15 PM EDT)"
    theirs = "Wed Oct 28, 12:45 PM - 1:15 PM EDT"
    offered = {both: iv, theirs: iv, "Wed Oct 28, 9:45 AM - 10:15 AM PDT": iv}
    body = f"Any of these work:\n- {both}\n\nBest,\nCasey"
    assert one_zone(body, offered) == f"Any of these work:\n- {theirs}\n\nBest,\nCasey"
    # one zone only, or a parenthesis that is not an offered slot: untouched
    assert one_zone("- Wed Oct 28, 9:45 AM - 10:15 AM PDT", offered).endswith("PDT")
    odd = {"X (Y)": iv}
    assert one_zone("at X (Y)", odd) == "at X (Y)"
