"""Views. Every page is server-rendered; every state change is a POST with CSRF (except
the Telegram webhook, which is authenticated by its secret header instead).

Single-use links never change state on GET: ``/login/<token>`` and ``/connect`` render a
page, and only the POST from that page consumes or issues a token, so mail scanners and
link previews can't burn them. Pages and logs show ids, codes and counts only.
"""

from __future__ import annotations

import hmac
import json
import logging
import math
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from django.http import (
    Http404,
    HttpResponse,
    HttpResponseForbidden,
    HttpResponseNotAllowed,
    HttpResponseRedirect,
    JsonResponse,
)
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

from jobpilot.hosted import linking, oauth_web
from jobpilot.hosted.control import ControlDB
from jobpilot.hosted_web import auth

log = logging.getLogger("jobpilot.hosted.web")
CSS = (Path(__file__).parent / "templates" / "site.css").read_text(encoding="utf-8")
TESTING_EXPIRY = timedelta(days=7)  # Google "Testing" mode refresh tokens
WEBHOOK_SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
MAX_UPDATE_BYTES = 1_000_000


def _now() -> datetime:
    return datetime.now(UTC)


@contextmanager
def _control():
    ctrl = ControlDB.open()
    try:
        yield ctrl
    finally:
        ctrl.close()


def _bot_username() -> str:
    return (os.environ.get("TELEGRAM_BOT_USERNAME") or "").lstrip("@")


def _admins() -> set[str]:
    return {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()}


def _page(request, template: str, status: int = 200, **ctx):
    ctx.setdefault("bot_username", _bot_username())
    return render(request, template, ctx, status=status)


def _redirect(path: str, status: int = 303, *, note: bool = False) -> HttpResponse:
    # note=True: a one-line body for the rare client that doesn't follow redirects
    body = f'<!doctype html><title>JobPilot</title><a href="{path}">Continue to JobPilot</a>'
    resp = HttpResponseRedirect(path, content=body if note else b"")
    resp.status_code = status
    return resp


def _not_allowed(request, allowed: list[str]) -> HttpResponse:
    """A 405 in the site's style (QS-09): e.g. a friend refreshing a page reached by a
    button. Telegram's webhook keeps the bare one."""
    resp = _page(request, "error.html", 405, title="This page opens from a button",
                 message="This address only works when you tap its button. Go back to "
                 "JobPilot and try again from there.", home="/account")  # fmt: skip
    resp["Allow"] = ", ".join(allowed)
    return resp


# -- error pages (QS-09): JobPilot pages, never Django's bare defaults ---------------------------


def _error(request, status: int, title: str, message: str):
    try:
        return _page(request, "error.html", status, title=title, message=message,
                     show_help=status in (400, 403))  # fmt: skip
    except Exception:  # noqa: BLE001 - an error page must never raise
        return HttpResponse(f"<!doctype html><title>JobPilot</title><p>JobPilot: {title}.</p>",
                            status=status)  # fmt: skip


def bad_request(request, exception=None):
    return _error(request, 400, "That address doesn't work here",
                  "Open JobPilot from its usual address (the link the person who invited you "
                  "sent, or the one in the bot's messages) and try again.")


def permission_denied(request, exception=None):
    return _error(request, 403, "That isn't allowed", "Go back to JobPilot and try again.")


def not_found(request, exception=None):
    return _error(request, 404, "Page not found",
                  "There's nothing at this address. Check the link, or start from the "
                  "JobPilot home page.")


def server_error(request):
    return _error(request, 500, "Something went wrong on our side",
                  "Nothing you did caused this, and nothing was sent. Please try again in a "
                  "minute; if it keeps happening, tell the person who invited you.")


def csrf_failure(request, reason=""):
    """``CSRF_FAILURE_VIEW``: usually blocked cookies or an in-app browser."""
    return _error(request, 403, "Your browser blocked a cookie",
                  "JobPilot needs a cookie to keep this form safe. Open this page in Safari "
                  "or Chrome (not inside another app), allow cookies, and try again.")


class SecurityHeadersMiddleware:
    """A strict CSP (no scripts at all, styles from our own origin) and no caching of
    pages that can carry account state."""

    def __init__(self, get_response) -> None:
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'self'; img-src 'self' data:; "
            "form-action 'self' https://accounts.google.com https://t.me; "
            "base-uri 'none'; frame-ancestors 'none'",
        )
        if request.path != "/site.css":
            response.setdefault("Cache-Control", "no-store")
        return response


# -- public pages ---------------------------------------------------------------------------------


def landing(request):
    with _control() as ctrl:
        user = auth.session_user(request, ctrl)
    return _page(request, "landing.html", user=user)


def help_page(request):
    return _page(request, "help.html")


def site_css(request):
    resp = HttpResponse(CSS, content_type="text/css; charset=utf-8")
    resp["Cache-Control"] = "public, max-age=3600"
    return resp


def healthz(request):
    """200 when the control DB opens and answers; Railway's health check."""
    try:
        with _control() as ctrl:
            ctrl.conn.execute("SELECT 1 FROM users LIMIT 1").fetchall()
    except Exception as e:  # noqa: BLE001 - report a code, never a message
        log.error("healthz failed: %s", type(e).__name__)
        return JsonResponse({"ok": False, "error": type(e).__name__}, status=503)
    return JsonResponse({"ok": True})


# -- Google sign-in -------------------------------------------------------------------------------


def oauth_start(request):
    if request.method != "POST":
        return _not_allowed(request, ["POST"])
    try:
        client = oauth_web.GoogleClient.from_env()
    except oauth_web.OAuthError as e:
        return _page(request, "error.html", e.status, title="Sign-in is unavailable",
                     message=str(e))  # fmt: skip
    with _control() as ctrl:
        url, state = oauth_web.begin(ctrl, client, now=_now())
    resp = _redirect(url, status=302)
    auth.bind_oauth_state(resp, state)
    return resp


def oauth_callback(request):
    if request.method != "GET":
        return _not_allowed(request, ["GET"])
    if request.GET.get("error"):
        # e.g. access_denied: the person pressed Cancel, or isn't a Google test user yet
        return _page(request, "error.html", 400, title="Sign-in was cancelled",
                     message="Google didn't finish the sign-in. If you saw \"Access blocked\", "
                     "your address isn't on the beta list yet: ask the person who invited "
                     "you. Otherwise, start again.", show_help=True)  # fmt: skip
    state, code = request.GET.get("state", ""), request.GET.get("code", "")
    if not auth.oauth_state_matches(request, state):
        resp = _page(request, "error.html", 400, title="This sign-in link has expired",
                     message="Please start again from the JobPilot page, in the same browser.")
        auth.clear_oauth_state(resp)
        return resp
    try:
        client = oauth_web.GoogleClient.from_env()
        with _control() as ctrl:
            signed = oauth_web.finish(ctrl, client, code=code, state=state, now=_now())
            user = ctrl.get_user(signed.user_id)
    except oauth_web.OAuthError as e:
        log.info("sign-in refused: %s", e.code)
        titles = {"not_invited": "You're not on the invite list yet",
                  "missing_scopes": "A permission was left unticked",
                  "no_gmail": "This Google account has no Gmail",
                  "not_configured": "Sign-in is unavailable right now",
                  "deleting": "This account is being deleted"}  # fmt: skip
        resp = _page(request, "error.html", e.status, title=titles.get(e.code, "Sign-in failed"),
                     message=str(e),
                     show_help=e.code in ("missing_scopes", "no_gmail"))  # fmt: skip
        auth.clear_oauth_state(resp)
        return resp
    log.info("sign-in ok: %s (%s)", signed.user_id, "new" if signed.created else "returning")
    # a paused friend lands on the account page: Resume or Delete, their choice (QS-03)
    resp = _redirect("/account" if user is not None and user.status == "paused" else "/connect")
    auth.clear_oauth_state(resp)
    auth.sign_in(resp, signed.user_id)
    return resp


# -- Telegram linking -----------------------------------------------------------------------------


def connect(request):
    """GET: the page (linked or not). POST: a fresh single-use ``/start`` token and the
    ``t.me`` link carrying it; the bot consumes it."""
    if request.method not in ("GET", "POST"):
        return _not_allowed(request, ["GET", "POST"])
    with _control() as ctrl:
        user = auth.session_user(request, ctrl)
        if user is None:
            return _redirect("/")
        linked = ctrl.chat_id_for(user.user_id) is not None
        token = None
        if request.method == "POST" and not linked and user.status == "active":
            token = linking.issue_link_token(ctrl, user.user_id, "telegram_link", now=_now())
    deep_link = f"https://t.me/{_bot_username()}?start={token}" if token else None
    return _page(request, "connect.html", user=user, linked=linked, token=token,
                 deep_link=deep_link, tz_label=oauth_web.timezone_label(user.timezone),
                 timezones=_tz_options(user.timezone))  # fmt: skip


def _tz_options(current: str) -> list[tuple[str, str]]:
    """``(zone, label)`` for the picker; the user's own zone (from Google Calendar) is
    offered even when it isn't on the short list."""
    zones = list(oauth_web.TIMEZONES)
    if current and current not in zones:
        zones.insert(0, current)
    return [(z, oauth_web.timezone_label(z)) for z in zones]


def login(request, token: str):
    """Magic link from the bot (``/account``, reconnect nudges). GET renders a Continue
    button; only that POST consumes the token."""
    if request.method not in ("GET", "POST"):
        return _not_allowed(request, ["GET", "POST"])
    now = _now()
    with _control() as ctrl:
        if request.method == "GET":
            purpose = next((p for p in ("web_login", "reconnect")
                            if linking.peek_link_token(ctrl, token, p, now=now)), None)  # fmt: skip
            if purpose is None:
                return _page(request, "login_expired.html", 410)
            return _page(request, "login.html", reconnect=purpose == "reconnect")
        user_id, purpose = None, None
        for p in ("web_login", "reconnect"):
            user_id = linking.consume_link_token(ctrl, token, p, now=now)
            if user_id:
                purpose = p
                break
        user = ctrl.get_user(user_id) if user_id else None
    if user is None or user.status == "deleting":
        return _page(request, "login_expired.html", 410)
    resp = _page(request, "reconnect.html") if purpose == "reconnect" else _redirect("/account")
    auth.sign_in(resp, user.user_id)
    return resp


def logout(request):
    if request.method != "POST":
        return _not_allowed(request, ["POST"])
    with _control() as ctrl:
        user = auth.session_user(request, ctrl)
        if user is not None:  # ends this cookie AND every copy of it (QA-06)
            linking.end_web_sessions(ctrl, user.user_id)
            ctrl.audit(user.user_id, "signed_out", now=_now())
    resp = _redirect("/")
    auth.sign_out(resp)
    return resp


# -- account --------------------------------------------------------------------------------------


def _reconnect_days(issued_at: str | None, now: datetime) -> int | None:
    if not issued_at:
        return None
    left = datetime.fromisoformat(issued_at) + TESTING_EXPIRY - now
    return max(0, math.ceil(left.total_seconds() / 86400))  # 6 d 23 h is "7 days" (QS-14)


def account(request):
    with _control() as ctrl:
        user = auth.session_user(request, ctrl)
        if user is None:
            return _redirect("/")
        now = _now()
        tok = ctrl.conn.execute("SELECT issued_at FROM google_tokens WHERE user_id = ?",
                                (user.user_id,)).fetchone()  # fmt: skip
        ctx = {
            "user": user,
            "google_connected": tok is not None and user.auth_state in ("ok", "expiring"),
            # requested from the web, not yet revoked at Google + deleted by the worker
            "disconnecting": tok is not None and user.auth_state == "revoked",
            "reconnect_days": _reconnect_days(tok["issued_at"] if tok else None, now),
            "linked": ctrl.chat_id_for(user.user_id) is not None,
            "spend": ctrl.spend_today(user.user_id, now.date().isoformat()),
            "timezones": _tz_options(user.timezone),
            "tz_label": oauth_web.timezone_label(user.timezone),
            "tz_saved": request.GET.get("tz") == "saved",
        }
    return _page(request, "account.html", **ctx)


def account_action(request, action: str):
    if request.method != "POST":
        if action == "delete":  # a refreshed or re-opened confirm page (QS-09)
            return _redirect("/account", status=302, note=True)
        return _not_allowed(request, ["POST"])
    now = _now()
    with _control() as ctrl:
        user = auth.session_user(request, ctrl)
        if user is None:
            return _redirect("/")
        uid = user.user_id
        if action == "unlink":
            linking.unlink_telegram(ctrl, uid)
            ctrl.audit(uid, "telegram_unlinked", now=now)
        elif action == "pause":
            linking.stop_user(ctrl, uid, now=now)
        elif action == "resume":
            linking.resume_user(ctrl, uid, now=now)
        elif action == "disconnect":
            linking.request_disconnect(ctrl, uid, now=now)
        elif action == "timezone":
            tz = request.POST.get("timezone", "")
            if tz not in oauth_web.TIMEZONES and tz != user.timezone:
                return _error(request, 400, "Unknown time zone",
                              "Pick a time zone from the list on your account page.")
            # control.db only: the worker carries it into the tenant's config (A)
            ctrl.conn.execute("UPDATE users SET timezone = ? WHERE user_id = ?", (tz, uid))
            ctrl.audit(uid, "timezone_changed", now=now)
            return _redirect("/account?tz=saved")
        elif action == "delete":
            return _page(request, "delete_confirm.html", user=user)
        elif action == "delete-confirm":
            linking.request_delete(ctrl, uid, now=now)
            resp = _page(request, "deleted.html")
            auth.sign_out(resp)
            return resp
        else:
            raise Http404
    return _redirect("/account")


# -- ops ------------------------------------------------------------------------------------------


def _ops_numbers(ctrl: ControlDB, now: datetime) -> dict:
    """Counts and codes only: no addresses, subjects or error text."""
    q = ctrl.conn.execute
    day = now.date().isoformat()
    oldest = q("SELECT min(received_at) FROM telegram_updates WHERE status = 'new'").fetchone()[0]
    return {
        "by_status": q("SELECT status, count(*) n FROM users GROUP BY status ORDER BY status"
                       ).fetchall(),  # fmt: skip
        "by_auth": q("SELECT auth_state, count(*) n FROM users GROUP BY auth_state "
                     "ORDER BY auth_state").fetchall(),  # fmt: skip
        "invites": q("SELECT count(*), count(accepted_at) FROM invites").fetchone(),
        "linked": q("SELECT count(*) FROM telegram_links").fetchone()[0],
        "queue": q("SELECT status, count(*) n FROM telegram_updates GROUP BY status "
                   "ORDER BY status").fetchall(),  # fmt: skip
        "inbox_lag_s": int((now - datetime.fromisoformat(oldest)).total_seconds()) if oldest
        else 0,
        "spend_total": ctrl.global_spend(day),
        "per_user": q(
            "SELECT u.user_id, u.status, u.auth_state, u.daily_usd_cap, "
            "coalesce(s.usd, 0) usd, coalesce(s.calls, 0) calls, sc.last_ok_at, sc.last_error, "
            "t.issued_at FROM users u "
            "LEFT JOIN spend_ledger s ON s.user_id = u.user_id AND s.day = ? "
            "LEFT JOIN user_schedule sc ON sc.user_id = u.user_id "
            "LEFT JOIN google_tokens t ON t.user_id = u.user_id ORDER BY u.created_at",
            (day,)).fetchall(),  # fmt: skip
        "monitors": q("SELECT detector, sum(count) n FROM monitor_rollup WHERE day = ? "
                      "GROUP BY detector ORDER BY detector", (day,)).fetchall(),  # fmt: skip
        "guard_rows": q("SELECT count(*) FROM guard_audit WHERE at >= ?", (day,)).fetchone()[0],
        "chat_health": _chat_health(q("SELECT user_id FROM users ORDER BY created_at").fetchall(),
                                    now),  # fmt: skip
    }


def _chat_health(users, now: datetime, days: int = 7) -> dict:
    """Each tenant's chat health over the last week, read-only from that tenant's own DB
    (monitor/turns.py): counts, rates, cost and latency only, never text."""
    from jobpilot.hosted.tenancy import read_tenant_db
    from jobpilot.monitor import turns

    rows, total = [], {"asks": 0, "flagged": 0, "approved": 0, "declined": 0, "cost": 0.0,
                       "turns": 0}  # fmt: skip
    for u in users:
        try:
            conn = read_tenant_db(u["user_id"])
        except Exception:  # noqa: BLE001 - a malformed id or a folder mid-delete: skip it
            continue
        if conn is None:
            continue
        try:
            h = turns.health(conn, since=now - timedelta(days=days))
        except Exception as e:  # noqa: BLE001 - one tenant's DB never breaks the page
            log.warning("chat health for %s failed: %s", u["user_id"], type(e).__name__)
            continue
        finally:
            conn.close()
        rows.append({"user_id": u["user_id"], **h})
        for k in ("asks", "flagged", "approved", "declined", "turns"):
            total[k] += h[k]
        total["cost"] += h["cost_usd"]
    decided = total["approved"] + total["declined"]
    return {
        "days": days, "rows": rows,
        "success": (total["asks"] - total["flagged"]) / total["asks"] if total["asks"] else None,
        "approve_rate": total["approved"] / decided if decided else None,
        "cost_per_turn": total["cost"] / total["turns"] if total["turns"] else 0.0,
        **total,
    }  # fmt: skip


def ops(request):
    with _control() as ctrl:
        user = auth.session_user(request, ctrl)
        if user is None or user.google_email not in _admins():
            raise Http404
        numbers = _ops_numbers(ctrl, _now())
    return _page(request, "ops.html", **numbers)


# -- Telegram webhook ------------------------------------------------------------------------------


@csrf_exempt
def telegram_webhook(request):
    """Verify the secret header (constant time), store the update once per update_id,
    and answer 200 only after the insert committed (Telegram retries anything else)."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET") or ""
    got = request.headers.get(WEBHOOK_SECRET_HEADER) or ""
    if not secret or not hmac.compare_digest(got.encode(), secret.encode()):
        log.warning("webhook: bad secret header")
        return HttpResponseForbidden()
    if len(request.body) > MAX_UPDATE_BYTES:
        return HttpResponse(status=413)
    try:
        update = json.loads(request.body or b"null")
    except (ValueError, UnicodeDecodeError, RecursionError):  # RecursionError: [[[[...
        update = None
    uid = update.get("update_id") if isinstance(update, dict) else None
    if not isinstance(uid, int) or isinstance(uid, bool) or not 0 <= uid < 2**53:
        update = None  # also keeps a 10**22 id from overflowing SQLite into a 500
    if not isinstance(update, dict):
        log.warning("webhook: dropped a malformed update")
        return HttpResponse(status=200)  # retrying would never fix it
    try:
        with _control() as ctrl:
            fresh = linking.store_update(ctrl, update, now=_now())
    except (RecursionError, OverflowError, ValueError, TypeError):
        # hostile but secret-bearing content we can't store: 200 so Telegram stops
        # retrying it; a DB outage (sqlite3.OperationalError) still 500s and is retried
        log.warning("webhook: dropped an unstorable update")
        return HttpResponse(status=200)
    if not fresh:
        log.info("webhook: duplicate or unusable update %s", update.get("update_id"))
    return HttpResponse(status=200)
