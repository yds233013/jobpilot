"""Hosted JobPilot: many users on one service, one SQLite home per user.

Layout on the volume (``$JOBPILOT_DATA``, default ``/data``): ``users/<user_id>/`` holds
that user's ``config.toml`` and ``jobpilot.db``; ``control.db`` holds cross-user state
(:mod:`jobpilot.hosted.control`). Only :mod:`jobpilot.hosted.tenancy` opens a tenant.

Local mode (``JOBPILOT_HOSTED`` unset) never imports this package's guards and behaves
exactly as before.
"""

from __future__ import annotations

import os
from pathlib import Path

HOSTED_ENV = "JOBPILOT_HOSTED"
DATA_ENV = "JOBPILOT_DATA"


def is_hosted() -> bool:
    """The process-level switch: ``JOBPILOT_HOSTED=1``."""
    return os.environ.get(HOSTED_ENV) == "1"


def data_root() -> Path:
    """``$JOBPILOT_DATA``, default ``/data`` (the Railway volume)."""
    return Path(os.environ.get(DATA_ENV) or "/data")
