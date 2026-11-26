"""Demo mode: a complete, fully synthetic JOBPILOT_HOME for showing JobPilot to people.

``jobpilot demo build`` runs the eval lab's simulated job search (fictional companies,
the user "Casey Candidate", example-style domains) through the real pipeline into a
fresh home, so the dashboard can be shown without the real inbox. A ``DEMO`` marker file
in the home makes the dashboard show a "DEMO DATA" badge and pins its clock.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

DEMO_MARKER = "DEMO"


def demo_info(home: Path) -> dict | None:
    """The ``DEMO`` marker's contents, or None when ``home`` is not a demo home."""
    path = Path(home) / DEMO_MARKER
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def demo_clock(home: Path) -> datetime | None:
    """The moment the demo data was built "as of" (the dashboard's frozen now)."""
    info = demo_info(home)
    try:
        return datetime.fromisoformat(info["as_of"]) if info and info.get("as_of") else None
    except (TypeError, ValueError):
        return None
