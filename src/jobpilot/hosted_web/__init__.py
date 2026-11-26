"""The hosted web app (Django): landing, Google sign-in, Telegram linking, account, ops,
and the Telegram webhook. Plain server-rendered HTML; it writes only ``control.db``.

Run by ``jobpilot-hosted run`` (gunicorn ``jobpilot.hosted_web.wsgi``). Settings come from
the environment (see ``settings.py`` and ``railway.toml``); the local ``dashboard/`` is a
separate app and is untouched.
"""
