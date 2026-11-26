"""Log hygiene for the web process: no OAuth codes, states or magic-link tokens in logs.

gunicorn's access log is off (``jobpilot-hosted run``); this filter covers Django's own
``django.request`` / ``django.server`` lines, which name the request path.
"""

from __future__ import annotations

import logging
import re

from jobpilot.assistant.channels.telegram import redact

_PATTERNS = (
    (re.compile(r"/login/[^\s/?\"']+"), "/login/<token>"),
    (re.compile(r"(?i)\b(code|state|token|start)=[^&\s\"']+"), r"\1=<redacted>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
)


def scrub(text: str) -> str:
    text = redact(text)
    for rx, repl in _PATTERNS:
        text = rx.sub(repl, text)
    return text


class RedactSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        clean = scrub(msg)
        if clean != msg:
            record.msg, record.args = clean, None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        return True
