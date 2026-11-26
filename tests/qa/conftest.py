"""QA red-team suite (tests/qa). Reuses the hosted harnesses (tests/hosted: World,
web_fakes, telegram_fakes) and the hosted real-home write guard, so a run of only
``pytest tests/qa`` is as safe as the full suite. Fakes only: no Google, Telegram or
Anthropic traffic."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

HOSTED = Path(__file__).resolve().parents[1] / "hosted"
if str(HOSTED) not in sys.path:
    sys.path.insert(0, str(HOSTED))

_spec = importlib.util.spec_from_file_location("qa_hosted_conftest", HOSTED / "conftest.py")
_hosted = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_hosted)

no_writes_to_the_real_home = _hosted.no_writes_to_the_real_home


def pytest_configure(config) -> None:
    _hosted.pytest_configure(config)
