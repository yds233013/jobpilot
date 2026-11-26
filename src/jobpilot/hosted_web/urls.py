from django.urls import path

from jobpilot.hosted_web import views

urlpatterns = [
    path("", views.landing, name="landing"),
    path("help", views.help_page, name="help"),
    path("site.css", views.site_css, name="css"),
    path("healthz", views.healthz, name="healthz"),
    path("oauth/start", views.oauth_start, name="oauth_start"),
    path("oauth/callback", views.oauth_callback, name="oauth_callback"),
    path("connect", views.connect, name="connect"),
    path("account", views.account, name="account"),
    path("account/<str:action>", views.account_action, name="account_action"),
    path("login/<str:token>", views.login, name="login"),
    path("logout", views.logout, name="logout"),
    path("ops", views.ops, name="ops"),
    path("telegram/webhook", views.telegram_webhook, name="telegram_webhook"),
]

# QS-09: error pages in the site's style, never Django's bare defaults
handler400 = views.bad_request
handler403 = views.permission_denied
handler404 = views.not_found
handler500 = views.server_error
