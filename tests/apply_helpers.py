"""Shared bits for the auto-fill tests: one headless Chromium per session, or a clean skip."""

from __future__ import annotations

import pytest


def _chromium_ok() -> str:
    """'' when Playwright + its Chromium can start, else the reason to skip."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "playwright not installed (uv sync --group apply)"
    try:
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
    except Exception as e:  # noqa: BLE001
        return f"chromium unavailable (uv run playwright install chromium): {str(e)[:80]}"
    return ""


_REASON: str | None = None


def need_chromium() -> None:
    global _REASON
    if _REASON is None:
        _REASON = _chromium_ok()
    if _REASON:
        pytest.skip(_REASON)
