"""JSON API views (plain JsonResponse, no DRF) and the prebuilt frontend.

Every GET is read-only. The POST actions exist only when the server was started
with ``--allow-actions``; they are CSRF-protected (Django's CsrfViewMiddleware: the
frontend echoes the ``csrftoken`` cookie in ``X-CSRFToken``) and call the same tracker
functions as the CLI.
"""

from __future__ import annotations

import functools
import json
import logging

from django.conf import settings
from django.http import FileResponse, HttpResponse, JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from django.views.static import serve

from jobpilot_dashboard import data
from jobpilot_dashboard.data import DashboardError

log = logging.getLogger(__name__)


def api(view):
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            return JsonResponse(view(request, *args, **kwargs), safe=False)
        except DashboardError as e:
            return JsonResponse({"error": str(e)}, status=e.status)
        except Exception:  # noqa: BLE001 - never leak a traceback (paths, mail data)
            log.exception("dashboard API error")
            return JsonResponse({"error": "internal error (see the server log)"}, status=500)

    return wrapper


def _int_param(request, name: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(request.GET.get(name, default))
    except ValueError as e:
        raise DashboardError(f"{name} must be an integer") from e
    if not lo <= v <= hi:
        raise DashboardError(f"{name} must be from {lo} to {hi}")
    return v


@require_GET
@ensure_csrf_cookie
@api
def meta(request):
    cfg = data.config()
    with data.product() as p, data.evals() as e:
        return {
            "allow_actions": settings.JOBPILOT_ALLOW_ACTIONS,
            "product_db": p is not None,
            "evals_db": e is not None,
            "monitor_tables": bool(p is not None and data.table_exists(p.conn, "monitor_findings")),
            "user_email": cfg.user_email or None,
            "timezone": cfg.timezone,
            "demo": (d := data.demo()) is not None,
            "demo_as_of": (d or {}).get("as_of"),
        }


@require_GET
@api
def today(request):
    hours = _int_param(request, "hours", 24, 1, 24 * 31)
    with data.product() as p:
        return data.today(p, hours=hours)


@require_GET
@api
def pipeline(request):
    with data.product() as p:
        return data.pipeline(p)


@require_GET
@api
def application(request, app_id: int):
    with data.product() as p:
        return data.application(p, app_id)


@require_GET
@api
def eval_runs(request):
    with data.evals() as store:
        return data.eval_runs(store)


@require_GET
@api
def eval_run(request, run_id: str):
    with data.evals() as store:
        return data.eval_run(store, run_id)


@require_GET
@api
def eval_compare(request):
    a, b = request.GET.get("a", ""), request.GET.get("b", "")
    if not a or not b:
        raise DashboardError("pass two runs: ?a=<baseline>&b=<candidate>")
    with data.evals() as store:
        return data.eval_compare(store, a, b)


@require_GET
@api
def monitor(request):
    days = _int_param(request, "days", 14, 2, 90)
    with data.product() as p:
        return data.monitor(p, days=days)


@require_GET
@api
def trace_runs(request):
    with data.product() as p:
        return data.trace_runs(p)


@require_GET
@api
def trace_run(request, run_id: str):
    with data.product() as p:
        return data.trace_run(p, run_id)


@require_GET
@api
def trace_message(request, run_id: str, message_id: str):
    with data.product() as p:
        return data.trace_message(p, run_id, message_id)


@require_GET
@api
def trace_task(request, run_id: str, task_key: str):
    with data.product() as p:
        return data.trace_task(p, run_id, task_key)


@require_GET
@api
def message_body(request, message_id: str):
    with data.product() as p:
        return data.message_body(p, message_id)


# -- write actions ---------------------------------------------------------------------


def _actions_enabled() -> None:
    if not settings.JOBPILOT_ALLOW_ACTIONS:
        raise DashboardError("read-only dashboard: restart with --allow-actions", 403)


def _body(request) -> dict:
    if request.content_type != "application/json" or not request.body:
        return {}
    try:
        body = json.loads(request.body)
    except ValueError as e:
        raise DashboardError("the request body must be JSON") from e
    if not isinstance(body, dict):
        raise DashboardError("the request body must be a JSON object")
    return body


def _opt_str(body: dict, key: str) -> str | None:
    v = body.get(key)
    if v is None or v == "":
        return None
    if not isinstance(v, str) or len(v) > 200:
        raise DashboardError(f"{key} must be a short string")
    return v.strip()


@require_POST
@api
def accept_suggestion(request, suggestion_id: int):
    _actions_enabled()
    body = _body(request)
    return data.accept(
        suggestion_id,
        company=_opt_str(body, "company"),
        role=_opt_str(body, "role"),
        confirm_domain=_opt_str(body, "confirm_domain"),
        no_domain=bool(body.get("no_domain")),
    )


@require_POST
@api
def reject_suggestion(request, suggestion_id: int):
    _actions_enabled()
    return data.reject(suggestion_id)


@require_POST
@api
def answer_question(request, question_id: int):
    _actions_enabled()
    body = _body(request)
    cancel = bool(body.get("cancel"))
    text = body.get("answer")
    if not cancel and (not isinstance(text, str) or not text.strip()):
        raise DashboardError("give an answer, or cancel")
    if isinstance(text, str) and len(text) > 2000:
        raise DashboardError("the answer is longer than 2000 characters")
    return data.answer(question_id, text=text if isinstance(text, str) else None, cancel=cancel)


@require_POST
@api
def accept_all_suggestions(request, app_id: int):
    _actions_enabled()
    return data.accept_all(app_id, confirm_domain=_opt_str(_body(request), "confirm_domain"))


@require_POST
@api
def confirm_application(request, app_id: int):
    _actions_enabled()
    return data.confirm(app_id)


# -- the frontend ----------------------------------------------------------------------


@require_GET
def asset(request, path: str):
    return serve(request, path, document_root=settings.WEB_DIST / "assets")


@require_GET
def index(request, path: str = ""):
    if path and "/" not in path and (settings.WEB_DIST / path).is_file():
        return serve(request, path, document_root=settings.WEB_DIST)  # favicon etc.
    page = settings.WEB_DIST / "index.html"
    if not page.exists():
        return HttpResponse(
            "The dashboard frontend is not built. Run: cd dashboard/web && npm ci && npm run build",
            content_type="text/plain",
            status=503,
        )
    return FileResponse(page.open("rb"), content_type="text/html; charset=utf-8")


def api_not_found(request, path: str = ""):
    return JsonResponse({"error": "no such endpoint"}, status=404)
