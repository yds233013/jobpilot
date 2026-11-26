"""The one place auto-fill talks raw Chrome DevTools Protocol (CDP): the hand-off's
isolated world and its binding (see :class:`jobpilot.apply.guard.OwnerChannel`).

Playwright's CDP session names its call method ``send``, which ``tests/test_no_send.py``
bans everywhere else; this file is its single, narrow exception: :func:`cdp_call` is the
only caller, and only for the five methods in ``ALLOWED_CDP`` (all local to the browser,
none sends anything anywhere). The test pins that set.
"""

from __future__ import annotations

ALLOWED_CDP = frozenset({
    "Page.enable", "Runtime.enable", "Runtime.addBinding",
    "Page.addScriptToEvaluateOnNewDocument", "Page.getFrameTree",
})  # fmt: skip


def cdp_call(session, method: str, params: dict | None = None) -> dict:  # noqa: ANN001
    """One CDP command on a Playwright CDPSession, from the allow-list only."""
    if method not in ALLOWED_CDP:
        raise ValueError(f"CDP method {method!r} is not allowed")
    return session.send(method, params or {})
