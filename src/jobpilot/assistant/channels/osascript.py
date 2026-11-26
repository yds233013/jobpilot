"""The one place JobPilot starts a process: ``/usr/bin/osascript``, for the iMessage
channel (Messages.app has no other API).

Only three fixed AppleScripts exist, defined here; nothing else can be run:
:func:`send_text`, :func:`send_png` (one PNG file) and :func:`probe` (posts nothing).
The argv is ``/usr/bin/osascript -e <line> ... -- <data> ...``: the ``--`` ends option
parsing, so message text that starts with ``-e`` / ``-s`` / ``- `` is DATA, never an
osascript option (without it, ``-e 'property p : (do shell script ...)'`` in a message
would run as script). The data reaches the script through ``on run argv``; it is never
spliced into AppleScript source. No shell. ``tests/test_no_send.py`` allows
``subprocess`` here only (``subprocess.run`` / ``TimeoutExpired``), and only
``channels/imessage.py`` may import this module.
"""

from __future__ import annotations

import subprocess

OSASCRIPT = "/usr/bin/osascript"
TIMEOUT = 30.0

TEXT_SCRIPT = (
    "on run argv",
    'tell application "Messages"',
    "set svc to 1st account whose service type = iMessage",
    "set target to participant (item 2 of argv) of svc",
    "send (item 1 of argv) to target",
    "end tell",
    "end run",
)
PNG_SCRIPT = (
    "on run argv",
    'tell application "Messages"',
    "set svc to 1st account whose service type = iMessage",
    "set target to participant (item 2 of argv) of svc",
    "send (POSIX file (item 1 of argv)) to target",
    "end tell",
    "end run",
)
PROBE_SCRIPT = (
    'tell application "Messages"',
    "return (count of (accounts whose service type = iMessage)) as text",
    "end tell",
)


def argv_for(lines: tuple[str, ...], data: tuple[str, ...]) -> list[str]:
    """The exact argv: script lines as ``-e`` options, then ``--``, then the data."""
    argv = [OSASCRIPT]
    for line in lines:
        argv += ["-e", line]
    return argv + ["--", *(str(d) for d in data)]


def _run(lines: tuple[str, ...], data: tuple[str, ...]) -> tuple[int, str, str]:
    try:
        done = subprocess.run(argv_for(lines, data), capture_output=True, text=True,
                              timeout=TIMEOUT, check=False)  # fmt: skip
    except subprocess.TimeoutExpired:
        return -1, "", f"osascript timed out after {TIMEOUT:.0f}s"
    return done.returncode, done.stdout or "", done.stderr or ""


def send_text(handle: str, text: str) -> tuple[int, str, str]:
    """Post ``text`` to ``handle`` in Messages. (return code, stdout, stderr)"""
    return _run(TEXT_SCRIPT, (str(text), str(handle)))


def send_png(handle: str, path: str) -> tuple[int, str, str]:
    """Attach one PNG file (the caller checks it) to ``handle``."""
    return _run(PNG_SCRIPT, (str(path), str(handle)))


def probe() -> tuple[int, str, str]:
    """How many iMessage accounts Messages has (Automation permission check). Posts nothing."""
    return _run(PROBE_SCRIPT, ())
