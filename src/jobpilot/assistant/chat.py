"""`jobpilot chat`: the same Assistant in a terminal, for local testing without Telegram.

Buttons are pressed with a slash: ``/2`` presses button 2 of the latest reply. A Send
button needs more: type ``/send <number>`` (the action number) or its full label
("Send email"). Everything else, bare digits included, is sent to the assistant as a
normal message, so answering "1" to a numbered question never presses anything.
``/quit`` (or Ctrl-D) leaves.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from jobpilot.assistant.api import (
    TERMINAL_CHAT_ID,
    Assistant,
    Button,
    OutMessage,
    delivered_action_ids,
)

_APPROVE = re.compile(r"^act:approve:(\d{1,9}):")
_SLASH_N = re.compile(r"^/(\d{1,3})$")
# No string constant in src/ may end in "/send" (tests/test_no_send.py): keep the {}.
SEND_COMMAND = "/send {}"
_SLASH_SEND = re.compile(r"^/send\s+#?(\d{1,9})$", re.I)


def _approve_id(b: Button) -> int | None:
    m = _APPROVE.match(b.data)
    return int(m.group(1)) if m else None


def render(messages: list[OutMessage], start: int = 1) -> tuple[str, list[Button]]:
    lines, buttons = [], []
    for m in messages:
        if getattr(m, "image", ""):
            lines.append(f"[screenshot: {m.image}]")
        lines.append(m.text)
        for b in m.buttons:
            buttons.append(b)
            n = start + len(buttons) - 1
            aid = _approve_id(b)
            key = SEND_COMMAND.format(aid) if aid is not None else f"/{n}"
            lines.append(f"  [{key}] {b.label}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n", buttons


def pick_button(text: str, live: list[Button]) -> Button | str | None:
    """The button ``text`` presses, a hint string, or None (then it is a normal message)."""
    if m := _SLASH_N.match(text):
        n = int(m.group(1))
        if not 1 <= n <= len(live):
            return "No such button."
        b = live[n - 1]
        if _approve_id(b) is not None:
            return f"To send, type {SEND_COMMAND.format(_approve_id(b))} or “{b.label}”."
        return b
    if m := _SLASH_SEND.match(text):
        hit = [b for b in live if _approve_id(b) == int(m.group(1))]
        return hit[0] if hit else "That one isn't on screen; ask me to show it again."
    labelled = [
        b for b in live if _approve_id(b) is not None and b.label.lower() == text.strip().lower()
    ]
    if len(labelled) == 1:
        return labelled[0]
    return None


def run_repl(asst: Assistant, *, read: Callable[[str], str] = input,
             write: Callable[[str], object] = print) -> None:  # fmt: skip
    write("JobPilot chat. /2 presses button 2; /send N sends; /quit leaves.")
    live: list[Button] = []
    while True:
        try:
            text = read("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            write("")
            return
        if not text:
            continue
        if text in ("/quit", "/exit"):
            return
        picked = pick_button(text, live)
        if isinstance(picked, str):
            write(picked)
            continue
        if picked is not None:
            reply = asst.handle_button(TERMINAL_CHAT_ID, picked.data)
        else:
            reply = asst.handle_message(TERMINAL_CHAT_ID, text)
        shown, live = render(reply)
        write(shown)
        asst.mark_delivered(delivered_action_ids(reply))  # printed: the user has seen it
