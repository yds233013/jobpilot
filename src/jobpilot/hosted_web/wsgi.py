"""WSGI entry point: ``gunicorn jobpilot.hosted_web.wsgi:application``."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "jobpilot.hosted_web.settings")
application = get_wsgi_application()

# Django configured its own handlers from LOGGING (scrubber first); put the same scrubber
# first on everything else already configured, e.g. gunicorn's error log.
from jobpilot.hosted.worker import install_log_scrubber  # noqa: E402

install_log_scrubber()
