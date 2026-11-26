"""Saved searches and outreach follow-ups (recruiting/watch.py, followup.py, proactive.py).
The end-to-end behaviour is in the gate scenarios (evals/scenarios_proactive.py, run by
test_recruiting.test_scenario); these are the unit-level edges. Scripted model, fake
boards / search / Gmail, temp homes: no network, $0."""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from jobpilot.recruiting import followup, pace, watch
from jobpilot.recruiting.evals import scenarios_proactive as sp
from jobpilot.recruiting.evals.scenarios_agent import OWNER, Harness
from jobpilot.recruiting.evals.world import NOW


def _tctx(text, now=NOW):
    return SimpleNamespace(now=now, current_text=text, confirmations=[], extra_out=[],
                           chat_id=OWNER, turn=1)  # fmt: skip


# -- the chat tool --------------------------------------------------------------------------


def test_watch_tool_is_non_strict_and_only_on_with_the_recruit_job():
    from jobpilot.assistant import tools

    h, _ = sp._h()
    try:
        names = {t["name"] for t in h.asst.extra_tools()}
        assert "watch_roles" in names and "watch_roles" in h.asst.extra_handlers()
        assert "watch_roles" in h.asst.extra_system()
        assert not any(t.get("strict") for t in h.asst.extra_tools())
        assert sum(1 for t in [*tools.TOOLS, *h.asst.extra_tools()] if t.get("strict")) <= 20
        assert "watch_roles" not in tools.TOOL_NAMES
    finally:
        h.close()
    off = Harness(kinds=())  # no recruit job: the chat requests are exactly as before
    try:
        (off.asst.cfg.home / "profile.toml").write_text(sp.PROFILE_TOML)
        assert "watch_roles" not in {t["name"] for t in off.asst.extra_tools()}
        assert "watch_roles" not in off.asst.extra_system()
        assert "watch_roles" not in off.asst.extra_handlers()
    finally:
        off.close()


def test_save_only_proposes_and_drops_unknown_keys():
    h, _ = sp._h()
    try:
        t = _tctx(sp.ASK)
        res = json.loads(h.asst._tool_watch_roles(t, {**sp.GTM, "status": "active",
                                                       "sql": "DROP TABLE x"}))  # fmt: skip
        assert res["status"] == "waiting_for_tap"
        assert watch.active(watch.ensure(h.asst.tracker.conn)) == []
        (item,) = t.confirmations
        assert set(item["args"]) == set(watch.FILTER_KEYS)
        assert item["args"]["posted_within_days"] == 7 and item["args"]["discover"] is True
        bad = watch.clean_args({"posted_within_days": True, "new_grad_only": "yes",
                                "query": "x", "discover": False})  # fmt: skip
        assert bad["posted_within_days"] is None and bad["new_grad_only"] is False
        assert bad["query"] is None  # a query only means something with discover
    finally:
        h.close()


def test_stop_needs_the_users_own_words_and_a_clear_target():
    from jobpilot.assistant.tools import ToolError

    h, _ = sp._h()
    try:
        conn = watch.ensure(h.asst.tracker.conn)
        a = watch.save(conn, "GTM roles", sp.GTM, NOW)
        b = watch.save(conn, "ML roles", {"keywords": "machine learning"}, NOW)
        with pytest.raises(ToolError, match="doesn't ask to stop"):
            h.asst._tool_watch_roles(_tctx("sounds good"), {"action": "stop", "watch": "GTM"})
        with pytest.raises(ToolError, match="more than one"):
            h.asst._tool_watch_roles(
                _tctx("stop the tracked companies one"),
                {"action": "stop", "watch": "tracked companies"},
            )
        with pytest.raises(ToolError, match="no saved search matches"):
            h.asst._tool_watch_roles(_tctx("stop the sales one"),
                                     {"action": "stop", "watch": "sales"})  # fmt: skip
        out = json.loads(
            h.asst._tool_watch_roles(
                _tctx("please stop the GTM search"), {"action": "stop", "watch": "GTM"}
            )
        )
        assert out["stopped"] == ["GTM roles"]
        assert [w.id for w in watch.active(conn)] == [b.id] and a.id != b.id
        listed = json.loads(h.asst._tool_watch_roles(_tctx("what are you watching?"),
                                                     {"action": "list"}))  # fmt: skip
        assert [w["name"] for w in listed["watches"]] == ["ML roles"]
    finally:
        h.close()


def test_the_same_search_twice_is_not_saved_twice_and_the_cap_holds():
    from jobpilot.assistant.tools import ToolError

    h, _ = sp._h()
    try:
        conn = watch.ensure(h.asst.tracker.conn)
        watch.save(conn, "GTM roles", sp.GTM, NOW)
        again = json.loads(h.asst._tool_watch_roles(_tctx(sp.ASK), sp.GTM))
        assert again["status"] == "already_saved"
        assert watch.save(conn, "dup", sp.GTM, NOW).name == "GTM roles"
        for i in range(watch.MAX_ACTIVE - 1):
            watch.save(conn, f"k{i}", {"keywords": f"word{i}"}, NOW)
        with pytest.raises(ToolError, match="at most"):
            h.asst._tool_watch_roles(_tctx("keep looking for data roles"),
                                     {"action": "save", "keywords": "data"})  # fmt: skip
    finally:
        h.close()


# -- the digest -----------------------------------------------------------------------------


def test_digest_lines_are_short_and_untrusted_text_is_literal():
    from jobpilot.recruiting.ats import Role
    from jobpilot.recruiting.filters import Verdict

    w = watch.Watch(1, "GTM_roles", {}, "active", "", None, None)
    r = Role("ashby:x:1", "ashby", "x", "Evil*Co", "GTM `Engineer` " + "very long " * 20,
             location="Remote")  # fmt: skip
    v = Verdict(r, True, new_grad=True, posted=True, age_days=0)
    text = watch.digest_text(w, [v], {r.key: "R7"}, 2)
    line = text.splitlines()[1]
    assert line.startswith("• R7 GTM \\`Engineer\\`") and "Evil\\*Co" in line
    assert len(line) < 160 and "new-grad friendly, posted today" in line
    assert "GTM\\_roles" in text and "(+2 more next time)" in text


def test_nothing_new_and_no_searches_send_nothing_and_cost_nothing():
    h, _ = sp._h()
    try:
        assert sp._digests(h.run_jobs()) == []
        conn = watch.ensure(h.asst.tracker.conn)
        assert conn.execute("SELECT count(*) FROM recruit_watch_shown").fetchone()[0] == 0
        assert h.world.search.calls == []
    finally:
        h.close()


def test_the_hourly_cap_is_shared_with_alerts_and_one_text_per_search_per_day():
    cfg = SimpleNamespace(tz=None, quiet_hours=None, max_alerts_per_hour=2)
    h, _ = sp._h()
    try:
        conn = h.asst.tracker.conn
        assert pace.room(conn, cfg, NOW) == 2
        assert pace.record(conn, cfg, "saved_search", "watch:1", "t", NOW)
        assert not pace.record(conn, cfg, "saved_search", "watch:1", "t", NOW + timedelta(hours=2))
        assert pace.record(conn, cfg, "saved_search", "watch:1", "t", NOW + timedelta(days=1))
        assert pace.room(conn, cfg, NOW + timedelta(days=1)) == 1
        assert pace.headline_today(conn, cfg, "watch:1", NOW)
    finally:
        h.close()


# -- follow-ups -----------------------------------------------------------------------------


def test_only_follow_up_drafts_get_thread_arguments():
    h, _ = sp._h()
    try:
        conn = followup.ensure(h.asst.tracker.conn)
        sp._approved(h)
        ids = [r[0] for r in conn.execute("SELECT id FROM recruit_drafts")]
        assert ids and all(followup.thread_args(conn, i) == {} for i in ids)
    finally:
        h.close()


def test_a_skipped_follow_up_is_never_offered_again():
    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        sent = sp._sent(h, *sent_to[name])
        h.clock[0] = sent.date + timedelta(days=7, hours=1)
        (offer,) = [m for m in sp._offers(h.run_jobs()) if name.split()[0] in m.text]
        skip = next(b for b in offer.buttons if b.label.startswith("Skip"))
        assert "Skipped" in h.asst.handle_button(OWNER, skip.data)[0].text
        later = [m for d in (1, 3, 7) for m in sp._offers(h.run_jobs(days=d))]
        assert not [m for m in later if name.split()[0] in m.text]
        st = h.asst.tracker.conn.execute(
            "SELECT status FROM recruit_followups WHERE followup_draft_id IS NOT NULL"
        ).fetchall()
        assert [r[0] for r in st] == ["skipped"]
    finally:
        h.close()


def test_follow_ups_hold_in_quiet_hours_and_a_follow_up_is_never_followed_up():
    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        sent = sp._sent(h, *sent_to[name])
        h.clock[0] = (sent.date + timedelta(days=8)).replace(hour=6, minute=30)  # 22:30 local
        assert sp._offers(h.run_jobs()) == []
        h.clock[0] = h.clock[0].replace(hour=17)  # 09:00 local
        (offer,) = [m for m in sp._offers(h.run_jobs()) if name.split()[0] in m.text]
        h.asst.handle_button(OWNER, offer.buttons[0].data)  # approved: a Gmail draft
        conn = h.asst.tracker.conn
        h.run_jobs(hours=1)  # the next tick records the tap
        fu_id = conn.execute("SELECT followup_draft_id FROM recruit_followups WHERE status = "
                             "'drafted'").fetchone()[0]  # fmt: skip
        assert conn.execute("SELECT status FROM recruit_drafts WHERE id = ?",
                            (fu_id,)).fetchone()[0] == "drafted"  # fmt: skip
        # the follow-up itself is never tracked as an email to follow up
        h.run_jobs(days=10)
        assert conn.execute("SELECT count(*) FROM recruit_followups WHERE draft_id = ?",
                            (fu_id,)).fetchone()[0] == 0  # fmt: skip
    finally:
        h.close()


def test_a_chase_job_on_that_person_owns_the_nudge(monkeypatch):
    from jobpilot.assistant import jobs

    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        addr, subject = sent_to[name]
        sent = sp._sent(h, addr, subject)
        monkeypatch.setattr(jobs, "chase_block", lambda conn, to, thread: (
            "background job #3 is chasing them" if addr in to else None))  # fmt: skip
        h.clock[0] = sent.date + timedelta(days=7, hours=1)
        assert not [m for m in sp._offers(h.run_jobs()) if name.split()[0] in m.text]
        st = h.asst.tracker.conn.execute(
            "SELECT f.status FROM recruit_followups f JOIN recruit_drafts d ON d.id = f.draft_id "
            "WHERE d.email_to = ?", (addr,)).fetchone()[0]  # fmt: skip
        assert st == "chased"
    finally:
        h.close()


def test_without_gmail_nothing_is_checked():
    h, _ = sp._h()
    try:
        ctx = h._ctx()
        ctx.mail = None
        assert followup.run(ctx, NOW, pace_cfg=h.asst.cfg) == []
    finally:
        h.close()


def test_body_is_short_and_claims_nothing_new():
    from jobpilot.recruiting import outreach

    body = followup.body_for({"name": "Priya Raman", "role_title": "ML Engineer",
                              "company": "Acme"}, "Casey Candidate")  # fmt: skip
    assert body.startswith("Hi Priya,") and body.endswith("Thanks,\nCasey")
    assert len(body.split()) < 45
    low = body.lower()
    assert not any(t in low for t in outreach.AI_TELLS)
    assert not outreach.UNGROUNDED_CLAIMS.search(body)


def test_one_follow_up_per_person_even_for_two_roles():
    h, _ = sp._h()
    try:
        conn = followup.ensure(h.asst.tracker.conn)
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        addr, subject = sent_to[name]
        sent = sp._sent(h, addr, subject)
        h.clock[0] = sent.date + timedelta(days=7, hours=1)
        assert [m for m in sp._offers(h.run_jobs()) if name.split()[0] in m.text]
        # a second outreach email to the same person (another role), also sent and silent
        row = conn.execute("SELECT * FROM recruit_drafts WHERE email_to = ?", (addr,)).fetchone()
        from jobpilot.recruiting import store

        with store.transaction(conn):
            cur = conn.execute(
                "INSERT INTO recruit_batches (origin, status, nonce, summary, created_at, "
                "expires_at) VALUES ('chat', 'done', 'n', '', ?, ?)",
                (store.now_s(sent.date), store.now_s(sent.date)),
            )
            conn.execute(
                "INSERT INTO recruit_drafts (batch_id, person_id, role_key, email_to, subject, "
                "body, payload_sha, status, updated_at) VALUES (?, ?, 'x:y:1', ?, 'Other role', "
                "'b', 's', 'drafted', ?)",
                (cur.lastrowid, row["person_id"], addr, store.now_s(sent.date)),
            )
        sp._sent(h, addr, "Other role", mid="sent-2")
        later = [m for d in (1, 8) for m in sp._offers(h.run_jobs(days=d))]
        assert not [m for m in later if name.split()[0] in m.text]
    finally:
        h.close()


# == independent review (2026-11-04): one regression test per finding =====================


def _offered(h):
    sent_to = sp._approved(h)
    name = sorted(sent_to)[0]
    addr, subject = sent_to[name]
    sent = sp._sent(h, addr, subject)
    h.clock[0] = sent.date.replace(hour=18) + timedelta(days=8)
    offers = [m for m in sp._offers(h.run_jobs()) if name.split()[0] in m.text]
    assert len(offers) == 1
    return name, addr, sent, offers[0]


# 1. Approve re-checks reply / DNC / chase right before drafting


def test_a_reply_just_before_the_tap_means_no_draft():
    h, _ = sp._h()
    try:
        name, addr, sent, offer = _offered(h)
        d0 = len(h.world.mail.drafts)
        sp._reply(h, sent, addr, "Yes, let's chat Thursday!", after=timedelta(days=8))
        h.clock[0] += timedelta(minutes=10)  # before any re-check tick
        out = h.asst.handle_button(OWNER, offer.buttons[0].data)
        assert len(h.world.mail.drafts) == d0
        assert out[0].text.startswith(f"{name} replied, so I didn't draft the follow-up")
    finally:
        h.close()


@pytest.mark.parametrize("case", ["dnc", "chase"])
def test_dnc_or_a_chase_job_after_the_offer_blocks_the_tap(case, monkeypatch):
    from jobpilot.assistant import jobs
    from jobpilot.recruiting import store
    from jobpilot.relationships import store as rel

    h, _ = sp._h()
    try:
        name, addr, sent, offer = _offered(h)
        conn = h.asst.tracker.conn
        if case == "dnc":
            rel.ensure(conn)
            conn.execute(
                "INSERT INTO rel_contacts (email, name, first_seen_at, do_not_contact, "
                "dnc_quote, updated_at) VALUES (?, ?, ?, 1, 'stop emailing me', ?)",
                (addr.lower(), name, store.now_s(h.clock[0]), store.now_s(h.clock[0])),
            )
        else:
            monkeypatch.setattr(jobs, "chase_block", lambda c, to, t: "job #3 chases them")
        d0 = len(h.world.mail.drafts)
        out = h.asst.handle_button(OWNER, offer.buttons[0].data)
        assert len(h.world.mail.drafts) == d0
        assert "didn't draft the follow-up" in out[0].text
    finally:
        h.close()


def test_a_reply_at_night_blocks_a_night_tap_and_is_reported_in_the_morning():
    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        addr, subject = sent_to[name]
        sent = sp._sent(h, addr, subject)
        h.clock[0] = (sent.date + timedelta(days=8)).replace(hour=5)  # 21:00 local
        (offer,) = [m for m in sp._offers(h.run_jobs()) if name.split()[0] in m.text]
        sp._reply(h, sent, addr, "Happy to chat, Casey.", after=timedelta(days=8, hours=1))
        night = h.run_jobs(hours=2)  # 23:00 local: quiet hours
        assert not any("withdrew" in m.text for m in night)
        d0 = len(h.world.mail.drafts)
        assert "didn't draft" in h.asst.handle_button(OWNER, offer.buttons[0].data)[0].text
        assert len(h.world.mail.drafts) == d0
    finally:
        h.close()


def test_a_reply_before_a_night_tap_is_reported_after_quiet_hours():
    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        addr, subject = sent_to[name]
        sent = sp._sent(h, addr, subject)
        h.clock[0] = (sent.date + timedelta(days=8)).replace(hour=5)  # 21:00 local
        assert [m for m in sp._offers(h.run_jobs()) if name.split()[0] in m.text]
        sp._reply(h, sent, addr, "Happy to chat, Casey.", after=timedelta(days=8, hours=1))
        texts = [m.text for hrs in range(12) for m in h.run_jobs(hours=1)]
        assert any("withdrew the follow-up" in t for t in texts)
    finally:
        h.close()


def test_gmail_failing_at_the_tap_fails_closed():
    h, _ = sp._h()
    try:
        _name, _addr, _sent, offer = _offered(h)

        def boom(*a, **k):
            raise RuntimeError("Gmail 503")

        h.world.mail.search = boom
        d0 = len(h.world.mail.drafts)
        out = h.asst.handle_button(OWNER, offer.buttons[0].data)
        assert len(h.world.mail.drafts) == d0 and "couldn't check Gmail" in out[0].text
    finally:
        h.close()


# 2. a reply from another address / a new thread / a colleague at the company


@pytest.mark.parametrize(
    ("frm", "from_name"),
    [
        ("dana@acme.example", "Dana"),  # an alias, new thread
        ("hiring@acme.example", "Acme Hiring"),  # anyone at the company's domain
        ("dana.okafor@gmail.com", "Dana Okafor"),  # a personal address, by name
    ],
)
def test_any_inbound_from_them_or_their_company_counts_as_a_reply(frm, from_name):
    from jobpilot.mail.models import Message

    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        addr, subject = sent_to["Dana Okafor"]
        sent = sp._sent(h, addr, subject)
        h.world.mail.messages["r-x"] = Message(
            id="r-x", thread_id="t-new", rfc822_message_id="<rx@x>", from_name=from_name,
            from_email=frm, to=["casey@example.com"], cc=[], subject="Your note",
            date=sent.date + timedelta(days=2), body_text="Got your email - let's talk.",
            labels=["INBOX"],
        )
        h.clock[0] = sent.date.replace(hour=18) + timedelta(days=8)
        assert not [o for o in sp._offers(h.run_jobs()) if "Dana" in o.text]
    finally:
        h.close()


# 3. the user wrote to them again outside the thread


def test_the_user_writing_again_in_a_new_thread_cancels():
    from jobpilot.mail.models import Message

    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        name = sorted(sent_to)[0]
        addr, subject = sent_to[name]
        sent = sp._sent(h, addr, subject)
        h.world.mail.messages["mine-2"] = Message(
            id="mine-2", thread_id="t-other", rfc822_message_id="<m2@x>", from_name="Casey",
            from_email="casey@example.com", to=[addr], cc=[], subject="Quick question",
            date=sent.date + timedelta(days=2), body_text="Hi again", labels=["SENT"],
        )
        h.clock[0] = sent.date.replace(hour=18) + timedelta(days=8)
        assert not [o for o in sp._offers(h.run_jobs()) if name.split()[0] in o.text]
        st = h.asst.tracker.conn.execute(
            "SELECT f.status FROM recruit_followups f JOIN recruit_drafts d ON d.id = "
            "f.draft_id WHERE d.email_to = ?", (addr,)
        ).fetchone()[0]
        assert st == "manual"
    finally:
        h.close()


def test_jobpilots_own_outreach_to_a_colleague_is_not_writing_again():
    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        (a, (a_addr, a_subj)), (_b, (b_addr, b_subj)) = sorted(sent_to.items())[:2]
        assert a_addr.split("@")[1] == b_addr.split("@")[1]  # both at Acme
        sent = sp._sent(h, a_addr, a_subj, mid="s-a")
        sp._sent(h, b_addr, b_subj, mid="s-b", after=timedelta(hours=2))
        h.clock[0] = sent.date.replace(hour=18) + timedelta(days=8)
        offers = [o.text for d in (0, 1) for o in sp._offers(h.run_jobs(days=d))]
        # one per company per day: both offered over two days, neither "wrote again"
        assert any(a.split()[0] in t for t in offers) and any(_b.split()[0] in t for t in offers)
    finally:
        h.close()


# 4. stop needs the search's name / number, or "all", in the user's own words


@pytest.mark.parametrize(
    ("text", "which"),
    [
        ("remove the Stripe role from my shortlist", "all"),
        ("I don't need the LinkedIn notes", "all"),
        ("stop the GTM search", "all"),
        ("stop that one", "GTM"),
        ("cancel the ML search", "GTM"),
    ],
)
def test_stop_is_refused_unless_the_user_names_it(text, which):
    from jobpilot.assistant.tools import ToolError

    h, _ = sp._h()
    try:
        conn = watch.ensure(h.asst.tracker.conn)
        watch.save(conn, "GTM roles", sp.GTM, NOW)
        watch.save(conn, "ML roles", {"keywords": "machine learning"}, NOW)
        with pytest.raises(ToolError, match="not stopped"):
            h.asst._tool_watch_roles(_tctx(text), {"action": "stop", "watch": which})
        assert len(watch.active(conn)) == 2
    finally:
        h.close()


@pytest.mark.parametrize(
    ("text", "which", "left"),
    [
        ("stop the GTM search", "GTM", 1),
        ("please stop search #1", "1", 1),
        ("stop all of my saved searches", "all", 0),
    ],
)
def test_stop_works_when_the_user_names_it(text, which, left):
    h, _ = sp._h()
    try:
        conn = watch.ensure(h.asst.tracker.conn)
        watch.save(conn, "GTM roles", sp.GTM, NOW)
        watch.save(conn, "ML roles", {"keywords": "machine learning"}, NOW)
        h.asst._tool_watch_roles(_tctx(text), {"action": "stop", "watch": which})
        assert len(watch.active(conn)) == left
    finally:
        h.close()


# 5. a repost (new posting id) or an ATS move is not texted again


def test_a_reposted_role_is_not_texted_twice():
    h, _ = sp._h([("watch_roles", sp.GTM)], "Tap Save.")
    try:
        sp._save(h)
        assert sp._digests(h.run_jobs())
        for j in h.world.boards.boards["ashby:quill"]["jobs"]:
            j["id"], j["jobUrl"] = j["id"] + "-r", j["jobUrl"] + "-r"
        assert sp._digests(h.run_jobs(days=1)) == []
        assert watch.signature("Quill", "GTM Engineer", "Remote") == watch.signature(
            "quill", "GTM  engineer!", "remote"
        )
    finally:
        h.close()


# 6. the template


def test_follow_up_template_edges():
    b = followup.body_for({"name": "Priya Raman", "role_title": None, "company": None}, "Casey")
    assert "the the" not in b and "about the role." in b
    b = followup.body_for({"name": "Dr. Jane Smith", "role_title": "", "company": "Acme"}, "")
    assert b.startswith("Hi Jane,") and "about the role at Acme" in b
    assert not b.rstrip().endswith("Thanks,") and b.endswith("Thanks!")
    assert "interested" not in b.lower()
    assert followup.body_for({"name": ""}, "Casey").startswith("Hi there,\n")


# 7. the cap holds in save itself (several proposals tapped one after another)


def test_tapping_several_pending_proposals_cannot_pass_the_cap():
    h, _ = sp._h()
    try:
        conn = watch.ensure(h.asst.tracker.conn)
        for i in range(watch.MAX_ACTIVE - 1):
            watch.save(conn, f"k{i}", {"keywords": f"word{i}"}, NOW)
        conv = h.asst.astore.conversation(OWNER, NOW)
        items = []
        for kw in ("alpha", "beta", "gamma"):
            t = _tctx(f"keep looking for {kw} roles")
            h.asst._tool_watch_roles(t, {"action": "save", "keywords": kw})
            items += t.confirmations
        replies = []
        for m in h.asst._offer_confirmations(conv, items, NOW):
            if m.buttons:
                replies += h.asst.handle_button(OWNER, m.buttons[0].data)
        assert len(watch.active(conn)) == watch.MAX_ACTIVE
        assert sum(r.text.startswith("Not saved:") for r in replies) == 2
        with pytest.raises(watch.TooMany):
            watch.save(conn, "x", {"keywords": "delta"}, NOW)
    finally:
        h.close()


# 8/9. spend: checked before each search; labels paid from the same day budget


def test_spend_cap_is_checked_before_each_search(monkeypatch):
    from jobpilot.recruiting import classify

    h, _ = sp._h()
    try:
        conn = watch.ensure(h.asst.tracker.conn)
        watch.save(conn, "GTM roles", sp.GTM, NOW)
        watch.save(conn, "ML roles", {"keywords": "machine learning"}, NOW)
        conn.execute("UPDATE recruit_watches SET baselined = 1")
        calls = []
        real = watch.matches

        def costly(ctx, args, now, **kw):
            calls.append(args)
            ctx.spent += ctx.rp.max_usd_per_sweep  # one search spends the whole cap
            return real(ctx, args, now, **kw)

        monkeypatch.setattr(watch, "matches", costly)
        h.run_jobs()
        assert len(calls) == 1  # the second search was skipped
        assert any("spend cap" in (w.last_note or "") for w in watch.active(conn))
        # posting labels reserve from discovery's per-day budget too
        assert "discover.reserve(self.conn, self.now, EST_USD)" in open(
            classify.__file__, encoding="utf-8").read()
    finally:
        h.close()


# 10. the baseline includes roles shown in chat, and fails closed


def test_baseline_includes_roles_shown_in_chat():
    from jobpilot.recruiting import roles

    save = {"action": "save", "name": "ML roles", "keywords": "machine learning"}
    h, _ = sp._h([("find_roles", {"refresh": True, "keywords": "machine learning"})],
                 "Here are some.", [("watch_roles", save)], "Tap Save.")  # fmt: skip
    try:
        h.asst.handle_message(OWNER, "find me machine learning roles")
        shown = h.asst._chat_shown_roles(h.asst.astore.conversation(OWNER, h.clock[0]))
        assert shown
        out = h.asst.handle_message(OWNER, "keep looking for machine learning roles")
        prop = next(m for m in out if m.buttons)
        h.asst.handle_button(OWNER, prop.buttons[0].data)
        conn = watch.ensure(h.asst.tracker.conn)
        keys, _sigs = watch._shown(conn)
        assert {roles.get_role(conn, r)[0].key for r in shown} <= keys
        assert [sp._digests(h.run_jobs(days=d)) for d in (0, 1)] == [[], []]
    finally:
        h.close()


def test_a_failed_baseline_means_no_digest_that_day(monkeypatch):
    h, _ = sp._h([("watch_roles", sp.GTM)], "Tap Save.")
    try:
        def boom(*a, **k):
            raise RuntimeError("boom")

        monkeypatch.setattr(watch, "baseline", boom)
        sp._save(h)
        (w,) = watch.active(watch.ensure(h.asst.tracker.conn))
        assert not w.baselined
        assert sp._digests(h.run_jobs()) == []  # that day: nothing
        monkeypatch.undo()
        assert sp._digests(h.run_jobs(days=1)) == []  # the baseline comes first: nothing
        (w,) = watch.active(watch.ensure(h.asst.tracker.conn))
        assert w.baselined
    finally:
        h.close()


# 11. once per person: by person row or name + company, not only the address


def test_one_follow_up_per_person_even_at_a_new_address():
    h, _ = sp._h()
    try:
        conn = followup.ensure(h.asst.tracker.conn)
        _name, addr, _sent, _offer = _offered(h)
        row = conn.execute("SELECT id FROM recruit_drafts WHERE email_to = ?", (addr,)).fetchone()
        d = {**followup._original(conn, row["id"]), "id": -1, "email_to": "new@else.example",
             "person_id": -5}  # fmt: skip
        assert followup._followed_up(conn, d)  # the same name at the same company
    finally:
        h.close()


# == follow-up review (2026-11-04, round 2) ===============================================


def _inbound(h, sent, *, frm, from_name, body, to=("casey@example.com",), cc=(), mid="in-1"):
    from jobpilot.mail.models import Message

    h.world.mail.messages[mid] = Message(
        id=mid, thread_id=f"t-{mid}", rfc822_message_id=f"<{mid}@x>", from_name=from_name,
        from_email=frm, to=list(to), cc=list(cc), subject="Re: your note",
        date=sent.date + timedelta(days=2), body_text=body, labels=["INBOX"],
    )


@pytest.mark.parametrize(
    ("frm", "from_name", "body", "cc"),
    [
        ("sam@talentagency.example", "Sam Agent",
         "Dana Okafor passed your note to me; happy to chat.", ()),
        ("no-reply@greenhouse-mail.io", "Acme Recruiting",
         "Thank you for your interest in Acme. We've decided to move forward with others.",
         ()),
        ("someone@other.example", "Someone", "Looping in the right people.",
         ("dana.okafor@acme.example",)),
    ],
)
def test_inbound_naming_them_or_their_company_or_copying_them_counts_as_a_reply(
    frm, from_name, body, cc
):
    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        addr, subject = sent_to["Dana Okafor"]
        sent = sp._sent(h, addr, subject)
        _inbound(h, sent, frm=frm, from_name=from_name, body=body, cc=cc)
        h.clock[0] = sent.date.replace(hour=18) + timedelta(days=8)
        assert not [o for o in sp._offers(h.run_jobs()) if "Dana" in o.text]
        st = h.asst.tracker.conn.execute(
            "SELECT f.status FROM recruit_followups f JOIN recruit_drafts d ON d.id = "
            "f.draft_id WHERE d.email_to = ?", (addr,)
        ).fetchone()[0]
        assert st == "replied"
    finally:
        h.close()


def test_unrelated_inbound_mail_does_not_cancel():
    h, _ = sp._h()
    try:
        sent_to = sp._approved(h)
        addr, subject = sent_to["Dana Okafor"]
        sent = sp._sent(h, addr, subject)
        _inbound(h, sent, frm="news@weekly.example", from_name="Weekly",
                 body="This week in tech: Globex raises money.")  # fmt: skip
        h.clock[0] = sent.date.replace(hour=18) + timedelta(days=8)
        offers = [o.text for d in (0, 1) for o in sp._offers(h.run_jobs(days=d))]
        assert any("Dana" in t for t in offers)
    finally:
        h.close()


@pytest.mark.parametrize(
    "text",
    [
        "don't stop the GTM search",
        "please do not cancel the GTM search",
        "never stop GTM",
        "no need to stop the GTM search",
        "stop the ML search, but don't stop the GTM one",
    ],
)
def test_negated_stops_are_refused(text):
    from jobpilot.assistant.tools import ToolError

    h, _ = sp._h()
    try:
        conn = watch.ensure(h.asst.tracker.conn)
        watch.save(conn, "GTM roles", sp.GTM, NOW)
        with pytest.raises(ToolError, match="not stopped"):
            h.asst._tool_watch_roles(_tctx(text), {"action": "stop", "watch": "GTM"})
        assert len(watch.active(conn)) == 1
    finally:
        h.close()


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("stop all", True),
        ("cancel all searches", True),
        ("stop them all", True),
        ("stop the GTM search, all of it is noise", False),
        ("all good, stop the GTM search", False),
        ("don't stop all of them", False),
    ],
)
def test_all_counts_only_next_to_the_stop_verb(text, ok):
    from jobpilot.assistant.tools import ToolError

    h, _ = sp._h()
    try:
        conn = watch.ensure(h.asst.tracker.conn)
        watch.save(conn, "GTM roles", sp.GTM, NOW)
        watch.save(conn, "ML roles", {"keywords": "machine learning"}, NOW)
        if ok:
            h.asst._tool_watch_roles(_tctx(text), {"action": "stop", "watch": "all"})
            assert watch.active(conn) == []
        else:
            with pytest.raises(ToolError, match="not stopped"):
                h.asst._tool_watch_roles(_tctx(text), {"action": "stop", "watch": "all"})
            assert len(watch.active(conn)) == 2
    finally:
        h.close()


def test_stop_two_named_in_one_message():
    h, _ = sp._h()
    try:
        conn = watch.ensure(h.asst.tracker.conn)
        watch.save(conn, "GTM roles", sp.GTM, NOW)
        h.asst._tool_watch_roles(_tctx("stop the ML and GTM searches"),
                                 {"action": "stop", "watch": "GTM"})  # fmt: skip
        assert watch.active(conn) == []
    finally:
        h.close()


@pytest.mark.parametrize(
    ("name", "hi"),
    [
        ("Smith, Jane", "Hi Jane,"),
        ("Dr. Jane Smith", "Hi Jane,"),
        ("Hiring Team", "Hi there,"),
        ("Recruiting", "Hi there,"),
        ("Acme Talent Acquisition", "Hi there,"),
        ("jane.smith@acme.example", "Hi there,"),
        ("J. Smith", "Hi there,"),
        ("", "Hi there,"),
        ("Priya Raman", "Hi Priya,"),
    ],
)
def test_greeting(name, hi):
    assert followup.body_for({"name": name}, "Casey").startswith(hi + "\n")


def test_role_and_company_wording():
    b = followup.body_for({"name": "Jane Doe", "role_title": "Founding Engineer Role",
                           "company": "Acme, Inc."}, "Casey")  # fmt: skip
    assert "the Founding Engineer Role at Acme, Inc. Happy" in b
    assert "role role" not in b.lower() and ".." not in b
    b = followup.body_for({"name": "Jane Doe", "company": "Acme Co."}, "Casey")
    assert "about the role at Acme Co. Happy" in b and ".." not in b


def test_repost_signature_ignores_level_tags_and_location_format():
    s = watch.signature
    assert s("Acme", "Software Engineer (New Grad)", "San Francisco, CA") == s(
        "Acme, Inc.", "Software Engineer", "San Francisco, California, United States")
    assert s("Quill", "GTM Engineer [Remote]", "Remote - US") == s(
        "Quill", "GTM Engineer", "Remote")
    assert s("Acme", "Software Engineer", "New York") != s("Acme", "Software Engineer", "Austin")


def test_fail_closed_text_reads_right():
    t = followup.refusal_text(4, followup.GMAIL_DOWN)
    assert t.startswith("I couldn't check Gmail for a reply just now, so I didn't draft")
    assert "tap Approve again" in t


def test_check_before_draft_uses_the_users_own_address(monkeypatch):
    """Passed cfg: the user's configured address counts as theirs even when the sent
    copy came from another of their addresses (a reply from them isn't 'a reply')."""
    from jobpilot.recruiting import outreach

    seen = {}
    real = followup.check_before_draft

    def spy(conn, mail, did, now, cfg=None):
        seen["cfg"] = cfg
        return real(conn, mail, did, now, cfg=cfg)

    monkeypatch.setattr(followup, "check_before_draft", spy)
    h, _ = sp._h()
    try:
        _name, _addr, _sent, offer = _offered(h)
        h.asst.handle_button(OWNER, offer.buttons[0].data)
        assert seen["cfg"] is h.asst.cfg and seen["cfg"].user_email == "casey@example.com"
        assert outreach  # the decide path ran
    finally:
        h.close()
