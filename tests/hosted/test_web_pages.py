"""Hosted web pages, the webhook inbox, /stop vs /delete, /ops, the admin CLI and the
``jobpilot-hosted`` supervisor. All offline: temp ``$JOBPILOT_DATA``, fakes only."""

from __future__ import annotations

import functools
import json
import sqlite3
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
from telegram_fakes import TOKEN, FakeTelegram
from typer.testing import CliRunner
from web_fakes import KEYS, NOW, WEBHOOK_SECRET, hosted_django, hosted_env

from jobpilot.hosted import admin, linking
from jobpilot.hosted.control import ControlDB, control_path

pytest.importorskip("django")
ALICE, BOB = "u_" + "a" * 26, "u_" + "b" * 26
TEMPLATES = Path(__file__).resolve().parents[2] / "src" / "jobpilot" / "hosted_web" / "templates"
HDR = {"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET}


@pytest.fixture
def ctrl(monkeypatch, tmp_path):
    hosted_env(monkeypatch, tmp_path)
    c = ControlDB.open(control_path())
    for uid, email in ((ALICE, "alice@example.com"), (BOB, "founder@example.com")):
        c.conn.execute("INSERT INTO users (user_id, google_email, status, created_at, "
                       "daily_usd_cap) VALUES (?, ?, 'active', ?, 5)",
                       (uid, email, NOW.isoformat()))  # fmt: skip
    yield c
    c.close()


@pytest.fixture
def web(ctrl, monkeypatch):
    from django.http import HttpResponse
    from django.test import Client

    from jobpilot.hosted_web import auth, views

    monkeypatch.setattr(views, "_now", lambda: NOW)
    with hosted_django():
        def client(user_id=None):
            c = Client()
            if user_id:
                resp = HttpResponse()
                auth.sign_in(resp, user_id)
                c.cookies["jp_session"] = resp.cookies["jp_session"].value
            return c

        yield client


def status(ctrl, uid=ALICE) -> str:
    return ctrl.get_user(uid).status


# -- public pages --------------------------------------------------------------------------------


def test_landing_states_the_promise_and_the_data_disclosures(web):
    resp = web().get("/")
    text = resp.content.decode()
    assert resp.status_code == 200 and "Nothing is ever sent without your tap" in text
    for line in ("Anthropic", "doesn't train", "operator", "7 days", "/delete"):
        assert line in text
    assert 'action="/oauth/start"' in text and "csrfmiddlewaretoken" in text
    csp = resp["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "script-src" not in csp
    assert resp["Cache-Control"] == "no-store" and resp["X-Frame-Options"] == "DENY"


def test_help_walks_through_the_unverified_app_warning(web):
    text = web().get("/help").content.decode()
    for step in ("Google hasn't verified this app", "Advanced", "Go to JobPilot (unsafe)",
                 "Tick every checkbox", "Access blocked", "7 days"):  # fmt: skip
        assert step in text, step


def test_templates_have_no_scripts_or_inline_styles():
    for path in TEMPLATES.glob("*.html"):
        text = path.read_text(encoding="utf-8").lower()
        assert "<script" not in text and "style=" not in text and "<style" not in text, path.name


def test_css_and_healthz(web):
    css = web().get("/site.css")
    assert css.status_code == 200 and css["Content-Type"].startswith("text/css")
    health = web().get("/healthz")
    assert health.status_code == 200 and health.json() == {"ok": True}


def test_healthz_reports_a_broken_volume(web, monkeypatch, tmp_path):
    monkeypatch.setenv("JOBPILOT_DATA", str(tmp_path / "missing" / "nowhere"))
    resp = web().get("/healthz")
    assert resp.status_code == 503 and resp.json()["ok"] is False


# -- account, /stop vs /delete ---------------------------------------------------------------------


def test_account_needs_a_session_and_shows_status_spend_and_reconnect_days(ctrl, web):
    assert web().get("/account").status_code == 303
    ctrl.conn.execute("INSERT INTO google_tokens (user_id, ciphertext, key_id, issued_at, scopes) "
                      "VALUES (?, x'00', 'k1', ?, 's')",
                      (ALICE, (NOW - timedelta(days=2)).isoformat()))  # fmt: skip
    ctrl.conn.execute("INSERT INTO spend_ledger (user_id, day, usd, calls) VALUES (?, ?, 1.25, 3)",
                      (ALICE, NOW.date().isoformat()))  # fmt: skip
    text = web(ALICE).get("/account").content.decode()
    assert "alice@example.com" in text and "reconnect in 5 days" in text
    assert "$1.25 of $5.00" in text and "Not linked" in text


def test_pause_from_the_web_pauses_and_unlinks(ctrl, web):
    linking.link_telegram(ctrl, ALICE, "5001", "5001", now=NOW)
    assert web(ALICE).post("/account/pause").status_code == 303
    assert status(ctrl) == "paused" and ctrl.chat_id_for(ALICE) is None


def test_web_delete_needs_the_confirm_button(ctrl, web):
    linking.link_telegram(ctrl, ALICE, "5001", "5001", now=NOW)
    c = web(ALICE)
    page = c.post("/account/delete")
    assert b"Delete everything" in page.content and b"Drafts JobPilot created" in page.content
    assert status(ctrl) == "active"
    done = c.post("/account/delete-confirm")
    assert done.status_code == 200 and status(ctrl) == "deleting"
    assert ctrl.chat_id_for(ALICE) is None
    assert c.get("/account").status_code == 303  # signed out, and a deleting user has no session
    assert web(ALICE).get("/account").status_code == 303


def test_account_actions_are_post_only_and_unknown_ones_404(ctrl, web):
    c = web(ALICE)
    assert c.get("/account/delete-confirm").status_code == 405
    assert c.post("/account/explode").status_code == 404
    assert status(ctrl) == "active"


def test_disconnect_google_is_a_request_the_worker_carries_out(ctrl, web):
    ctrl.conn.execute("INSERT INTO google_tokens (user_id, ciphertext, key_id, issued_at, scopes) "
                      "VALUES (?, x'00', 'k1', ?, 's')", (ALICE, NOW.isoformat()))  # fmt: skip
    c = web(ALICE)
    assert linking.disconnect_pending(ctrl) == []
    c.post("/account/disconnect")
    user = ctrl.get_user(ALICE)
    assert (user.status, user.auth_state) == ("paused", "revoked")
    # the web never deletes the token: the worker revokes it at Google, then deletes it
    assert ctrl.conn.execute("SELECT count(*) FROM google_tokens").fetchone()[0] == 1
    assert linking.disconnect_pending(ctrl) == [ALICE]
    assert ctrl.conn.execute("SELECT event FROM audit").fetchall()[-1][0] == \
        "google_disconnect_requested"  # fmt: skip
    assert c.get("/account").status_code == 303  # disconnect ends web sessions (QA-06)
    c = web(ALICE)  # signs in again
    page = c.get("/account").content.decode()
    assert "Disconnecting…" in page and 'http-equiv="refresh"' in page
    assert "Reconnect Google" not in page and "Disconnect Google" not in page
    # what the worker does (A): revoke, then delete under the lease -> final state shown
    ctrl.conn.execute("DELETE FROM google_tokens WHERE user_id = ?", (ALICE,))
    assert linking.disconnect_pending(ctrl) == []
    page = c.get("/account").content.decode()
    assert "Not connected" in page and "Disconnecting" not in page and "Reconnect Google" in page


def test_telegram_stop_pauses_and_unlinks_but_keeps_data(ctrl):
    linking.link_telegram(ctrl, ALICE, "5001", "5001", now=NOW)
    reply = linking.hosted_command(ctrl, ALICE, "5001", "/stop", now=NOW)
    assert reply.chat_id == "5001" and "Paused" in reply.messages[0].text
    assert status(ctrl) == "paused" and ctrl.chat_id_for(ALICE) is None


def test_telegram_delete_is_a_deterministic_button_that_expires(ctrl):
    linking.link_telegram(ctrl, ALICE, "5001", "5001", now=NOW)
    reply = linking.hosted_command(ctrl, ALICE, "5001", "/delete", now=NOW)
    assert status(ctrl) == "active"  # asking changes nothing
    (yes, keep) = reply.messages[0].buttons
    assert yes.label == "Delete everything" and len(yes.data.encode()) <= 64
    assert "Drafts I created" in reply.messages[0].text
    late = linking.hosted_button(ctrl, ALICE, "5001", yes.data, now=NOW + timedelta(minutes=16))
    assert late.messages[0].text == linking.DELETE_STALE and status(ctrl) == "active"
    assert linking.hosted_button(ctrl, ALICE, "5001", keep.data, now=NOW).messages
    assert status(ctrl) == "active"
    # Bob can't use Alice's button, and a forged one fails too
    assert linking.hosted_button(ctrl, BOB, "5002", yes.data, now=NOW).messages[0].text == \
        linking.DELETE_STALE  # fmt: skip
    assert linking.hosted_button(ctrl, ALICE, "5001", yes.data[:-1] + "0", now=NOW
                                 ).messages[0].text == linking.DELETE_STALE  # fmt: skip
    done = linking.hosted_button(ctrl, ALICE, "5001", yes.data, now=NOW + timedelta(minutes=14))
    assert "Deleting everything" in done.messages[0].text
    assert status(ctrl) == "deleting" and ctrl.chat_id_for(ALICE) is None
    assert linking.hosted_button(ctrl, ALICE, "5001", "act:approve:1:x", now=NOW) is None


def test_account_command_sends_a_working_magic_link(ctrl, web):
    reply = linking.hosted_command(ctrl, ALICE, "5001", "/account", now=NOW)
    url = reply.messages[0].text.rsplit(" ", 1)[1]
    assert url.startswith("https://jobpilot.example.test/login/")
    path = url.removeprefix("https://jobpilot.example.test")
    c = web()
    assert c.get(path).status_code == 200
    assert c.post(path).status_code == 303 and c.get("/account").status_code == 200


def test_other_text_is_not_a_hosted_command(ctrl):
    for text in ("send 17", "stop", "please /stop", "/trust", "what's up"):
        assert linking.hosted_command(ctrl, ALICE, "5001", text, now=NOW) is None
    assert linking.hosted_command(ctrl, ALICE, "5001", "/help@jobpilot_bot", now=NOW)


# -- ops -------------------------------------------------------------------------------------------


def test_ops_is_admin_only_and_shows_codes_and_counts_only(ctrl, web):
    ctrl.conn.execute("INSERT INTO user_schedule (user_id, last_error) VALUES (?, ?)",
                      (ALICE, "AuthExpiredError"))  # fmt: skip
    linking.store_update(ctrl, FakeTelegram().text("CANARY-ALICE secret plans"), now=NOW)
    assert web().get("/ops").status_code == 404
    assert web(ALICE).get("/ops").status_code == 404
    resp = web(BOB)  # founder@example.com is in ADMIN_EMAILS
    text = resp.get("/ops").content.decode()
    assert ALICE in text and "AuthExpiredError" in text and "new 1" in text
    assert "@" not in text.split("<footer")[0].split("</header>")[1]
    assert "CANARY" not in text


def test_ops_shows_each_tenants_chat_health_as_counts_only(ctrl, web):
    """Read-only from each tenant's own chat traces (monitor/turns.py); never their text."""
    from jobpilot.hosted import data_root
    from jobpilot.monitor import turns

    for uid, n, flagged in ((ALICE, 3, 1), (BOB, 1, 0)):
        home = data_root() / "users" / uid
        home.mkdir(parents=True)
        conn = sqlite3.connect(home / "jobpilot.db")
        turns.ensure_schema(conn)
        for i in range(n):
            conn.execute(
                "INSERT INTO chat_traces (at, chat, kind, input, reply, flags, cost_usd, "
                "latency_ms) VALUES (?, 'c', 'message', ?, 'CANARY reply', ?, 0.02, 1500)",
                ((NOW - timedelta(hours=i)).isoformat(timespec="seconds"), f"CANARY-{uid} ask",
                 json.dumps({"tool_error": "x"} if i < flagged else {})))  # fmt: skip
        conn.commit()
        conn.close()
    text = web(BOB).get("/ops").content.decode()
    assert "Chat health, last 7 days" in text and "4 (1 flagged)" in text
    assert "75%" in text  # 3 of 4 asks with no failure flag
    assert ALICE in text and "tool_error 1" in text
    assert "CANARY" not in text
    res = CliRunner().invoke(admin.admin_app, ["health", "--user", ALICE, "--days", "3650"])
    assert res.exit_code == 0, res.output
    assert "turns 3" in res.output and "CANARY" not in res.output


# -- the webhook inbox ----------------------------------------------------------------------------


def _post(c, body, headers=HDR):
    return c.post("/telegram/webhook", body if isinstance(body, str) else json.dumps(body),
                  content_type="application/json", headers=headers)  # fmt: skip


def test_webhook_checks_the_secret_and_stores_each_update_once(ctrl, web):
    linking.link_telegram(ctrl, ALICE, "5001", "5001", now=NOW)
    fake, c = FakeTelegram(), web()
    update = fake.text("hi", chat_id="5001")
    assert _post(c, update, headers={}).status_code == 403
    assert _post(c, update, headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code \
        == 403  # fmt: skip
    assert ctrl.conn.execute("SELECT count(*) FROM telegram_updates").fetchone()[0] == 0
    assert _post(c, update).status_code == 200
    assert _post(c, update).status_code == 200  # Telegram's retry: deduplicated
    rows = ctrl.conn.execute("SELECT * FROM telegram_updates").fetchall()
    assert len(rows) == 1 and rows[0]["user_id"] == ALICE and rows[0]["kind"] == "message"
    assert rows[0]["status"] == "new" and json.loads(rows[0]["payload"]) == update


def test_webhook_unknown_chat_malformed_and_wrong_method(ctrl, web):
    fake, c = FakeTelegram(), web()
    assert _post(c, fake.text("hello", chat_id="999")).status_code == 200
    assert ctrl.conn.execute("SELECT user_id FROM telegram_updates").fetchone()[0] is None
    assert _post(c, "{not json").status_code == 200  # dropped: a retry would never fix it
    assert _post(c, {"no": "update_id"}).status_code == 200
    assert ctrl.conn.execute("SELECT count(*) FROM telegram_updates").fetchone()[0] == 1
    assert c.get("/telegram/webhook").status_code == 405


def test_webhook_without_a_configured_secret_refuses_everything(ctrl, web, monkeypatch):
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET")
    assert _post(web(), FakeTelegram().text("hi"), headers={
        "X-Telegram-Bot-Api-Secret-Token": ""}).status_code == 403  # fmt: skip


def test_webhook_is_csrf_exempt_but_forms_are_not(ctrl, web):
    from django.test import Client

    strict = Client(enforce_csrf_checks=True)
    assert _post(strict, FakeTelegram().text("hi")).status_code == 200
    assert strict.post("/oauth/start").status_code == 403


# -- logs ------------------------------------------------------------------------------------------


def test_log_scrubbing():
    from jobpilot.hosted_web.logs import scrub

    line = (f"GET /login/AbCdEfGhIjKlMnOpQrStUvWxYz012345 /oauth/callback?code=4/0Aabc&state=xyz"
            f" bot{TOKEN} from alice@example.com")
    out = scrub(line)
    for secret in ("AbCdEfGhIjKl", "4/0Aabc", "xyz", TOKEN, "alice@example.com"):
        assert secret not in out


# -- admin CLI ------------------------------------------------------------------------------------


def test_invite_cli_lowercases_and_reminds_about_google_test_users(ctrl):
    runner = CliRunner()
    res = runner.invoke(admin.admin_app, ["invite", "Maya@Example.com", "sam@example.com"])
    assert res.exit_code == 0 and "Test users" in res.output
    assert ctrl.is_invited("maya@example.com") and ctrl.is_invited("SAM@example.com")
    again = runner.invoke(admin.admin_app, ["invite", "maya@example.com"])
    assert "already invited" in again.output
    assert runner.invoke(admin.admin_app, ["invite", "not-an-email"]).exit_code == 1


def _local_home(tmp_path) -> Path:
    home = tmp_path / "local-home"
    home.mkdir()
    db = sqlite3.connect(home / "jobpilot.db")
    db.execute("CREATE TABLE t (x)")
    db.execute("INSERT INTO t VALUES ('founder-row')")
    db.commit()
    db.close()
    (home / "config.toml").write_text('user_email = "founder@example.com"\n'
                                      'data_dir = "/Users/founder/.jobpilot"\n'
                                      'telegram_owner_chat_id = "4242"\n')  # fmt: skip
    (home / "profile.toml").write_text("[facts]\n")
    for secret in ("token.json", "telegram.toml", "credentials.json"):
        (home / secret).write_text("SECRET")
    return home


def test_import_home_copies_db_config_and_chat_but_no_secrets(ctrl, tmp_path):
    src = _local_home(tmp_path)
    ctrl.conn.execute("UPDATE users SET status = 'paused' WHERE user_id = ?", (BOB,))
    res = CliRunner().invoke(admin.admin_app, ["import-home", str(src), "--user", BOB])
    assert res.exit_code == 0, res.output
    home = tmp_path / "data" / "users" / BOB
    db = sqlite3.connect(home / "jobpilot.db")
    assert db.execute("SELECT x FROM t").fetchall() == [("founder-row",)]
    db.close()
    assert 'data_dir = ""' in (home / "config.toml").read_text()
    assert (home / "profile.toml").exists()
    assert not any((home / s).exists() for s in ("token.json", "telegram.toml", "credentials.json"))
    assert ctrl.chat_id_for(BOB) == "4242"
    assert oct((home / "jobpilot.db").stat().st_mode & 0o777) == "0o600"
    # an existing DB is never overwritten by accident
    again = CliRunner().invoke(admin.admin_app, ["import-home", str(src), "--user", BOB])
    assert again.exit_code == 1 and "--replace" in again.output


def test_import_home_refuses_unknown_and_unpaused_users(ctrl, tmp_path):
    src = _local_home(tmp_path)
    with pytest.raises(ValueError):
        admin.import_home(ctrl, "u_" + "c" * 26, src, now=NOW)
    with pytest.raises(ValueError, match="pause"):  # even with no tenant DB yet
        admin.import_home(ctrl, BOB, src, now=NOW)
    assert not (tmp_path / "data" / "users" / BOB / "jobpilot.db").exists()
    ctrl.conn.execute("UPDATE users SET status = 'paused' WHERE user_id = ?", (BOB,))
    admin.import_home(ctrl, BOB, src, now=NOW)
    admin.import_home(ctrl, BOB, src, now=NOW, replace=True)


def test_trust_report_is_counts_only_and_says_when_the_ledger_is_missing(ctrl, tmp_path):
    out = tmp_path / "trust.html"
    res = CliRunner().invoke(admin.admin_app, ["trust-report", "--html", str(out)])
    assert res.exit_code == 0
    html = out.read_text()
    assert "Trust report" in html and "independent" in html and "@" not in html


def test_trust_html_rows():
    rows = [{"job_kind": "schedule_meeting", "action_type": "invite", "n": 5, "clean": 5,
             "provisional": 2, "lower": 0.566, "upper": 1.0, "note": "not enough evidence yet"}]
    html = admin.trust_html(rows, [], now=NOW)
    assert "schedule_meeting" in html and "56.6%" in html and "not enough evidence" in html


def test_webhook_cli_sets_the_url_with_the_secret(ctrl, monkeypatch):
    from jobpilot.assistant.channels import telegram as tg

    fake = FakeTelegram()
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(admin, "_bot", lambda: tg.TelegramAPI(TOKEN, fake))
    res = CliRunner().invoke(admin.admin_app, ["webhook", "set"])
    assert res.exit_code == 0, res.output
    assert "url=https://jobpilot.example.test/telegram/webhook pending=0" in res.output
    method, payload = [c for c in fake.calls if c[0] == "setWebhook"][0]
    assert payload["secret_token"] == WEBHOOK_SECRET
    assert CliRunner().invoke(admin.admin_app, ["webhook", "delete"]).exit_code == 0
    assert fake.webhook_url == ""


# -- the supervisor -------------------------------------------------------------------------------


def test_supervisor_stops_the_other_child_when_one_dies():
    from jobpilot.hosted_web.supervise import supervise

    t0 = time.monotonic()
    code = supervise({"web": functools.partial(time.sleep, 60),
                      "worker": functools.partial(sys.exit, 3)}, grace=5)  # fmt: skip
    assert code == 1 and time.monotonic() - t0 < 30


def test_supervisor_stops_both_on_request():
    from jobpilot.hosted_web.supervise import supervise

    stop = threading.Event()
    threading.Timer(1.0, stop.set).start()
    code = supervise({"web": functools.partial(time.sleep, 60),
                      "worker": functools.partial(time.sleep, 60)}, grace=5, stop=stop)
    assert code == 0


def test_preflight_lists_what_is_missing(monkeypatch, tmp_path):
    from jobpilot.hosted_web.supervise import REQUIRED_ENV, preflight

    hosted_env(monkeypatch, tmp_path)
    problems = preflight({})
    assert all(any(k in p for p in problems) for k in REQUIRED_ENV)
    env = {k: "x" for k in REQUIRED_ENV} | {"JOBPILOT_HOSTED": "1",
                                             "PUBLIC_BASE_URL": "https://jp.example.test",
                                             "TOKEN_ENC_KEYS": KEYS}  # fmt: skip
    monkeypatch.setattr("jobpilot.hosted_web.supervise.worker_available", lambda: True)
    assert preflight(env) == []
    assert (tmp_path / "data" / "control.db").exists()


def test_without_the_worker_module_run_refuses_clearly_unless_web_only(monkeypatch, tmp_path):
    from jobpilot.hosted_web import supervise as sv

    hosted_env(monkeypatch, tmp_path)
    env = {k: "x" for k in sv.REQUIRED_ENV} | {"JOBPILOT_HOSTED": "1",
                                                "PUBLIC_BASE_URL": "https://jp.example.test",
                                                "TOKEN_ENC_KEYS": KEYS}  # fmt: skip
    monkeypatch.setattr(sv, "WORKER_MODULE", "jobpilot.hosted.no_such_worker")
    assert any("worker module missing" in p for p in sv.preflight(env))
    assert sv.preflight(env, worker=False) == []
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    started = {}
    monkeypatch.setattr(sv, "supervise", lambda children, stop: started.update(children) or 0)
    res = CliRunner().invoke(sv.hosted_app, ["run"])
    assert res.exit_code == 2 and started == {}  # refuses up front: no crash loop
    res = CliRunner().invoke(sv.hosted_app, ["run", "--web-only", "--port", "8123"])
    assert res.exit_code == 0 and set(started) == {"web"}
    assert CliRunner().invoke(sv.hosted_app, ["check"]).exit_code == 2
    assert CliRunner().invoke(sv.hosted_app, ["check", "--web-only"]).exit_code == 0


def test_gunicorn_access_log_is_off():
    from jobpilot.hosted_web.supervise import gunicorn_options

    opts = gunicorn_options(8080)
    assert opts["accesslog"] is None and opts["bind"] == "0.0.0.0:8080"


def test_handle_linked_update_routes_only_the_linked_chats_own_commands(ctrl):
    linking.link_telegram(ctrl, ALICE, "5001", "5001", now=NOW)
    fake = FakeTelegram()
    assert linking.handle_linked_update(ctrl, ALICE, fake.text("hi", chat_id="5001"),
                                        now=NOW) is None  # fmt: skip
    help_ = linking.handle_linked_update(ctrl, ALICE, fake.text("/help", chat_id="5001"), now=NOW)
    assert help_.chat_id == "5001" and "/delete" in help_.messages[0].text
    # another chat, a group, or a forwarded "/stop" never reaches the hosted commands
    assert linking.handle_linked_update(ctrl, ALICE, fake.text("/stop", chat_id="5002"),
                                        now=NOW) is None  # fmt: skip
    group = fake.text("/stop", chat_id="5001", chat_type="group")
    assert linking.handle_linked_update(ctrl, ALICE, group, now=NOW) is None
    assert linking.handle_linked_update(ctrl, ALICE, fake.forward("/stop", chat_id="5001"),
                                        now=NOW) is None  # fmt: skip
    assert status(ctrl) == "active"
    ask = linking.handle_linked_update(ctrl, ALICE, fake.text("/delete", chat_id="5001"), now=NOW)
    press = fake.press(ask.messages[0].buttons[0].data, chat_id="5001")
    assert linking.handle_linked_update(ctrl, ALICE, press, now=NOW).messages[0].text \
        == linking.DELETING  # fmt: skip
    assert status(ctrl) == "deleting"
    assert linking.handle_linked_update(ctrl, ALICE, fake.press("act:approve:1:x", chat_id="5001"),
                                        now=NOW) is None  # unlinked now  # fmt: skip


# -- CSRF in a real browser setup: HTTPS, an Origin header, SSL redirect on ---------------------


def test_https_form_posts_with_a_real_origin_pass_csrf_and_null_origin_fails(ctrl, monkeypatch):
    """Browsers send our real Origin on same-origin POSTs under Referrer-Policy:
    same-origin (under no-referrer they send "Origin: null" and Django refuses all of
    them). Production-like: enforce_csrf_checks, secure=True, SSL redirect on."""
    from django.test import Client
    from django.test.utils import override_settings
    from web_fakes import BASE

    from jobpilot.hosted_web import views

    host = BASE.removeprefix("https://")
    monkeypatch.setattr(views, "_now", lambda: NOW)
    linking.link_telegram(ctrl, BOB, "5002", "5002", now=NOW)
    with hosted_django(), override_settings(
            ALLOWED_HOSTS=[host], SECURE_SSL_REDIRECT=True, CSRF_TRUSTED_ORIGINS=[BASE],
            CSRF_COOKIE_SECURE=True, SESSION_COOKIE_SECURE=True):  # fmt: skip
        c = Client(enforce_csrf_checks=True, HTTP_HOST=host)
        page = c.get("/", secure=True)
        assert page.status_code == 200 and page["Referrer-Policy"] == "same-origin"
        assert b'<meta name="referrer" content="same-origin">' in page.content
        token = c.cookies["csrftoken"].value

        def post(path, origin=BASE):
            return c.post(path, {"csrfmiddlewaretoken": token}, secure=True,
                          HTTP_ORIGIN=origin)  # fmt: skip

        assert post("/oauth/start", origin="null").status_code == 403
        assert post("/oauth/start", origin="https://evil.example").status_code == 403
        assert post("/oauth/start").status_code == 302
        tok = linking.issue_link_token(ctrl, ALICE, "web_login", now=NOW)
        assert post(f"/login/{tok}").status_code == 303  # signs Alice in
        connect = post("/connect")
        assert connect.status_code == 200 and b"https://t.me/" in connect.content
        assert post("/account/delete").status_code == 200
        assert post("/account/delete-confirm").status_code == 200
        assert status(ctrl) == "deleting"
        assert post("/logout").status_code == 303


# -- web logs: A's scrubber first on every handler ----------------------------------------------


@pytest.fixture
def web_logging():
    """Apply the hosted LOGGING dict for real, with the console handler writing to a
    buffer; restore the loggers afterwards."""
    import copy
    import io
    import logging
    import logging.config

    from jobpilot.hosted_web import settings as hs

    buf = io.StringIO()
    conf = copy.deepcopy(hs.LOGGING)
    filters = conf["handlers"]["console"]["filters"]
    conf["handlers"]["console"] = {"()": lambda: logging.StreamHandler(buf), "filters": filters}
    names = list(conf["loggers"])
    saved = {n: (logging.getLogger(n).handlers[:], logging.getLogger(n).level,
                 logging.getLogger(n).propagate) for n in names}  # fmt: skip
    logging.config.dictConfig(conf)
    try:
        yield buf
    finally:
        for n, (handlers, level, propagate) in saved.items():
            lg = logging.getLogger(n)
            lg.handlers[:], lg.level, lg.propagate = handlers, level, propagate


def test_scrubber_is_the_first_filter_on_every_web_handler():
    from jobpilot.hosted_web import settings as hs

    for name, handler in hs.LOGGING["handlers"].items():
        assert handler["filters"][0] == "scrub", name
    assert hs.LOGGING["filters"]["scrub"]["()"] == "jobpilot.hosted.worker.HostedLogFilter"
    for name in ("django", "django.request", "django.server", "jobpilot"):
        assert hs.LOGGING["loggers"][name]["handlers"] == ["console"], name


def test_an_exception_message_never_reaches_the_web_logs(ctrl, web, web_logging, monkeypatch):
    import logging

    from django.test import Client

    from jobpilot.hosted_web import views

    canary = "CANARY-WEBLOG-7f3a subject: Offer from Acme for alice@example.com"

    def boom():
        raise RuntimeError(canary)

    monkeypatch.setattr(views, "_control", boom)
    resp = Client(raise_request_exception=False).get("/")
    assert resp.status_code == 500
    try:  # our own loggers, with exc_info and raw args
        raise ValueError(canary)
    except ValueError as e:
        logging.getLogger("jobpilot.hosted.web").exception("failed: %s", e)
    try:  # Django's own error logger, as its handler logs a crash
        raise KeyError(canary)
    except KeyError:
        logging.getLogger("django.request").error("Internal Server Error: /x", exc_info=True)
    out = web_logging.getvalue()
    assert "Internal Server Error" in out and "RuntimeError" in out  # the code survives
    assert "CANARY" not in out and "Acme" not in out and "alice@example.com" not in out


# -- time zone, import-home config, rotate-keys, D's trust report ---------------------------------


def test_signup_timezone_default_and_the_account_picker(ctrl, web):
    from jobpilot.hosted import oauth_web

    assert oauth_web.DEFAULT_TIMEZONE == "America/Los_Angeles"
    c = web(ALICE)
    page = c.get("/account").content.decode()
    assert '<option value="America/Los_Angeles" selected>' in page
    assert page.count("<option") == len(oauth_web.TIMEZONES) <= 15
    resp = c.post("/account/timezone", {"timezone": "America/New_York"})
    assert resp.status_code == 303 and ctrl.get_user(ALICE).timezone == "America/New_York"
    assert "Saved" in c.get("/account?tz=saved").content.decode()
    assert c.post("/account/timezone", {"timezone": "Mars/Olympus"}).status_code == 400
    assert c.post("/account/timezone", {"timezone": "'; DROP"}).status_code == 400
    assert ctrl.get_user(ALICE).timezone == "America/New_York"


def test_import_home_turns_on_hosted_jobs_and_the_founder_cap(ctrl, tmp_path):
    import tomllib

    from jobpilot.config import load_config

    src = _local_home(tmp_path)
    (src / "config.toml").write_text((src / "config.toml").read_text()
                                     + 'job_kinds_enabled = []\n[interview_hours]\n'
                                       'start = "09:00"\nend = "17:00"\n')  # fmt: skip
    ctrl.conn.execute("UPDATE users SET status = 'paused' WHERE user_id = ?", (BOB,))
    admin.import_home(ctrl, BOB, src, now=NOW)
    home = tmp_path / "data" / "users" / BOB
    raw = tomllib.loads((home / "config.toml").read_text())
    assert raw["hosted_mode"] is True and raw["job_kinds_enabled"] == ["schedule_meeting"]
    assert raw["daily_usd_cap"] == 25.0 and raw["data_dir"] == ""
    assert raw["interview_hours"]["start"] == "09:00"  # tables untouched
    assert ctrl.get_user(BOB).daily_usd_cap == 25.0
    cfg = load_config(home)
    assert cfg.job_kinds_enabled == ("schedule_meeting",) and cfg.daily_usd_cap == 25.0


def _rings():
    import base64
    import os

    from jobpilot.hosted.crypto import KeyRing

    old = KeyRing.parse("k1:" + base64.b64encode(os.urandom(32)).decode())
    new = KeyRing((("k2", os.urandom(32)), *old.keys))
    return old, new


def test_rotate_keys_reencrypts_under_the_current_key_and_is_idempotent(ctrl):
    from jobpilot.hosted.crypto import decrypt, encrypt

    old, new = _rings()
    tokens = {ALICE: b'{"refresh_token": "1//alice"}', BOB: b'{"refresh_token": "1//bob"}'}
    for uid, tok in tokens.items():
        kid, blob = encrypt(tok, user_id=uid, keys=old)
        ctrl.conn.execute("INSERT INTO google_tokens (user_id, ciphertext, key_id, issued_at, "
                          "scopes) VALUES (?, ?, ?, ?, 's')", (uid, blob, kid, NOW.isoformat()))
    assert admin.rotate_keys(ctrl, new, now=NOW) == {"rotated": 2, "current": 0,
                                                    "undecryptable": 0, "raced": 0}
    rows = {r["user_id"]: r for r in ctrl.conn.execute("SELECT * FROM google_tokens")}
    for uid, tok in tokens.items():
        assert rows[uid]["key_id"] == "k2"
        assert decrypt(bytes(rows[uid]["ciphertext"]), user_id=uid, key_id="k2", keys=new) == tok
    before = {u: bytes(r["ciphertext"]) for u, r in rows.items()}
    again = admin.rotate_keys(ctrl, new, now=NOW)  # idempotent: nothing to do
    assert again == {"rotated": 0, "current": 2, "undecryptable": 0, "raced": 0}
    after = {r["user_id"]: bytes(r["ciphertext"]) for r in ctrl.conn.execute(
        "SELECT * FROM google_tokens")}  # fmt: skip
    assert after == before
    # the old key can now leave the ring
    from jobpilot.hosted.crypto import KeyRing

    only_new = KeyRing((new.keys[0],))
    assert decrypt(after[ALICE], user_id=ALICE, key_id="k2", keys=only_new) == tokens[ALICE]


def test_rotate_keys_counts_a_row_no_key_opens_and_keeps_it(ctrl, monkeypatch):
    import base64
    import os

    old, new = _rings()
    ctrl.conn.execute("INSERT INTO google_tokens (user_id, ciphertext, key_id, issued_at, scopes) "
                      "VALUES (?, ?, 'gone', ?, 's')",
                      (ALICE, os.urandom(40), NOW.isoformat()))  # fmt: skip
    c = admin.rotate_keys(ctrl, new, now=NOW)
    assert c["undecryptable"] == 1 and ctrl.conn.execute(
        "SELECT count(*) FROM google_tokens").fetchone()[0] == 1  # fmt: skip
    monkeypatch.setenv("TOKEN_ENC_KEYS", "k2:" + base64.b64encode(new.keys[0][1]).decode())
    res = CliRunner().invoke(admin.admin_app, ["rotate-keys"])
    assert res.exit_code == 1 and "undecryptable 1" in res.output


def test_trust_report_uses_ds_report_once_it_lands(ctrl, tmp_path, monkeypatch):
    from jobpilot.evals import trust

    seen = {}
    monkeypatch.setattr(trust, "outcomes_from_db", lambda db: [], raising=False)
    monkeypatch.setattr(trust, "meter", lambda outcomes: ["cell"])
    monkeypatch.setattr(trust, "report_rows", lambda cells: seen.setdefault("cells", cells) and [
        {"job_kind": "schedule_meeting", "action_type": "invite", "tenants": 1, "n": 3,
         "clean": 3, "provisional": 0, "wilson_lower": 0.43, "wilson_upper": 1.0,
         "enough_evidence": False}], raising=False)  # fmt: skip
    monkeypatch.setattr(trust, "report_html", lambda rows: "<p>D's page</p>", raising=False)
    home = tmp_path / "data" / "users" / ALICE
    home.mkdir(parents=True)
    (home / "config.toml").write_text('user_email = "alice@example.com"\n')
    out = tmp_path / "t.html"
    res = CliRunner().invoke(admin.admin_app, ["trust-report", "--html", str(out)])
    assert res.exit_code == 0, res.output
    assert out.read_text() == "<p>D's page</p>" and "tenants=1" in res.output
    assert seen["cells"] == {ALICE: ["cell"]}  # Bob has no home: skipped, not an error


def test_pause_and_the_bots_stop_end_every_web_session(ctrl, web):
    a, b = web(ALICE), web(ALICE)
    assert a.get("/account").status_code == 200 and b.get("/account").status_code == 200
    linking.hosted_command(ctrl, ALICE, "5001", "/stop", now=NOW)
    assert a.get("/account").status_code == 303 and b.get("/account").status_code == 303
    c = web(ALICE)  # a new sign-in works again
    assert c.get("/account").status_code == 200
    c.post("/account/pause")
    assert c.get("/account").status_code == 303


def test_each_sign_in_gets_a_fresh_cookie(ctrl, web):
    a, b = web(ALICE), web(ALICE)
    assert a.cookies["jp_session"].value != b.cookies["jp_session"].value


# -- page copy and structure (the redesigned first-run pages) ------------------------------------



def _assert_page_basics(text: str) -> None:
    """Every page: one <main>, a language, every POST form carries a CSRF token, no
    scripts, no third-party assets (links out to Google/Telegram are plain anchors)."""
    import re

    assert '<html lang="en">' in text and text.count("<main") == 1
    assert "<script" not in text.lower() and "<iframe" not in text.lower()
    for form in re.finditer(r"<form\b[^>]*>(.*?)</form>", text, re.S | re.I):
        if 'method="post"' in form.group(0):
            assert "csrfmiddlewaretoken" in form.group(1), form.group(0)[:200]
    assert not re.search(r'<link[^>]+href="https?://', text) and " src=" not in text
    for url in re.findall(r'href="(https?://[^"]+)"', text):
        assert url.startswith(("https://t.me/", "https://myaccount.google.com/")), url


def test_landing_says_what_it_does_how_to_start_and_what_is_safe(web):
    text = web().get("/").content.decode()
    _assert_page_basics(text)
    for line in ("finds roles that fit you", "right people to reach", "in your voice",
                 "How it works", "Sign in with Google", "Link Telegram", "learn about me",
                 "What JobPilot can and can't do", "Only after your tap", "What it never does",
                 "Never sees your Google password", "No ads, trackers",
                 "What Google will ask for", "Read your email", "View and edit events",
                 "myaccount.google.com/permissions"):  # fmt: skip
        assert line in text, line
    assert text.count('action="/oauth/start"') == 2  # hero + "Ready?"


def test_landing_for_a_signed_in_friend_points_at_their_account(web):
    text = web(ALICE).get("/").content.decode()
    _assert_page_basics(text)
    assert 'href="/account"' in text and 'action="/oauth/start"' not in text
    assert "What Google will ask for" not in text  # only before sign-in


def test_connect_page_states_explain_the_telegram_step(ctrl, web):
    c = web(ALICE)
    start = c.get("/connect").content.decode()
    _assert_page_basics(start)
    assert "Step 2 of 2" in start and ">Link Telegram</button>" in start
    issued = c.post("/connect").content.decode()
    _assert_page_basics(issued)
    assert "Tap Start" in issued and "@jobpilot_test_bot" in issued
    assert "Telegram is on a different device?" in issued and 'class="code big">/start ' in issued
    linking.link_telegram(ctrl, ALICE, "5001", "5001", now=NOW)
    done = c.get("/connect").content.decode()
    _assert_page_basics(done)
    for tip in ("learn about me", "find GTM roles at startups posted this week",
                "what's happening with my applications?"):  # fmt: skip
        assert tip in done.replace("&#x27;", "'"), tip
    assert "Step 2 of 2" not in done


def test_account_explains_every_control_before_you_press_it(ctrl, web):
    ctrl.conn.execute("INSERT INTO google_tokens (user_id, ciphertext, key_id, issued_at, scopes) "
                      "VALUES (?, x'00', 'k1', ?, 's')", (ALICE, NOW.isoformat()))  # fmt: skip
    linking.link_telegram(ctrl, ALICE, "5001", "5001", now=NOW)
    text = web(ALICE).get("/account").content.decode()
    _assert_page_basics(text)
    for action, says in (("/account/pause", "Your data stays"),
                         ("/account/unlink", "Stops texts to this Telegram account"),
                         ("/account/disconnect", "Removes JobPilot's access"),
                         ("/logout", "on every device")):  # fmt: skip
        assert f'action="{action}"' in text and says in text, action
    assert 'href="/help#weekly"' in text and "safety cap" in text


def test_delete_confirm_lists_what_goes_and_what_stays(ctrl, web):
    text = web(ALICE).post("/account/delete").content.decode()
    _assert_page_basics(text)
    for line in ("What gets erased", "removes its access at Google", "7 days",
                 "stay in your Drafts folder", "can't be undone", 'href="/account"'):  # fmt: skip
        assert line in text, line
    assert status(ctrl) == "active"  # the confirm page changes nothing


def test_help_has_the_first_texts_and_the_weekly_reconnect_anchor(web):
    text = web().get("/help").content.decode()
    _assert_page_basics(text)
    assert 'id="weekly"' in text and 'id="first-text"' in text and "learn about me" in text
    assert "Telegram opened but nothing happened" in text


def test_short_pages_render_in_the_site_frame(ctrl, web):
    tok = linking.issue_link_token(ctrl, ALICE, "web_login", now=NOW)
    for resp in (web().get(f"/login/{tok}"), web().get("/login/" + "z" * 32),
                 web().get("/nope")):  # fmt: skip
        _assert_page_basics(resp.content.decode())


def test_welcome_is_short_warm_and_suggests_three_things():
    from datetime import UTC, datetime

    text = linking.welcome("America/New_York", datetime(2026, 11, 4, 17, 0, tzinfo=UTC))
    assert text.startswith("Hi, welcome to JobPilot!")
    for tip in ('"learn about me"', '"find GTM roles at startups posted this week"',
                "\"what's happening with my applications?\"",
                "Nothing is ever sent without your tap", "Eastern time"):  # fmt: skip
        assert tip in text, tip
    assert len(text) < 700 and "_" not in text  # one phone screen; no stray Markdown italics
