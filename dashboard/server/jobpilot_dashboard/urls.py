from django.urls import path, re_path

from jobpilot_dashboard import views

urlpatterns = [
    path("api/meta", views.meta),
    path("api/today", views.today),
    path("api/pipeline", views.pipeline),
    path("api/applications/<int:app_id>", views.application),
    path("api/evals/runs", views.eval_runs),
    path("api/evals/runs/<str:run_id>", views.eval_run),
    path("api/evals/compare", views.eval_compare),
    path("api/monitor", views.monitor),
    path("api/traces/runs", views.trace_runs),
    path("api/traces/runs/<str:run_id>", views.trace_run),
    path("api/traces/runs/<str:run_id>/messages/<str:message_id>", views.trace_message),
    path("api/traces/runs/<str:run_id>/tasks/<path:task_key>", views.trace_task),
    path("api/messages/<str:message_id>/body", views.message_body),
    path("api/actions/suggestions/<int:suggestion_id>/accept", views.accept_suggestion),
    path("api/actions/suggestions/<int:suggestion_id>/reject", views.reject_suggestion),
    path("api/actions/applications/<int:app_id>/confirm", views.confirm_application),
    path("api/actions/applications/<int:app_id>/accept-all", views.accept_all_suggestions),
    path("api/actions/questions/<int:question_id>/answer", views.answer_question),
    re_path(r"^api/(?P<path>.*)$", views.api_not_found),
    re_path(r"^assets/(?P<path>.+)$", views.asset),
    re_path(r"^(?P<path>.*)$", views.index),
]
