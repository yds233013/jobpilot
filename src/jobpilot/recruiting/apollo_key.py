"""The Apollo API key: ``jobpilot recruit setup-apollo`` stores it, people.py reads it.

The key never goes through the chat or a log line. ``setup-apollo`` reads it with hidden
input (getpass) and stores it like the Telegram bot token: ``<JobPilot home>/apollo.toml``,
mode 600, written atomically (config.write_private_file; JobPilot keeps no secrets in the
macOS Keychain). ``APOLLO_API_KEY`` in the environment wins over the file. Hosted mode
reads the environment only (per-tenant keys are out of scope): no file, no setup.

``--check`` makes ONE authenticated Apollo call (a one-result People API Search, a read
send_guard already allows), only when the user runs it.

:func:`find_secret` spots a key pasted into the chat so the assistant can refuse it
without storing, sending or repeating it."""

from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path

from jobpilot.config import write_private_file

ENV = "APOLLO_API_KEY"
FILE_NAME = "apollo.toml"
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
SETUP_COMMAND = "jobpilot recruit setup-apollo"
NOT_SET = ("Apollo isn't set up, so no verified work emails: run "
           f"`{SETUP_COMMAND}` in a terminal on your Mac (typing is hidden). Never paste the "
           "key into this chat.")  # fmt: skip
NOT_SET_HOSTED = "APOLLO_API_KEY is not set"  # hosted: no per-user setup


def path(home: Path) -> Path:
    return Path(home) / FILE_NAME


def valid(key: str) -> bool:
    return bool(KEY_RE.match(key or ""))


def read_file(home: Path) -> str:
    p = path(home)
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    except (OSError, tomllib.TOMLDecodeError):
        return ""  # unreadable: treated as not set (setup-apollo rewrites it)
    key = str(data.get("api_key") or "").strip()
    return key if valid(key) else ""


def write_file(home: Path, key: str) -> Path:
    if not valid(key):
        raise ValueError("not an Apollo API key")
    p = path(home)
    write_private_file(p, "# JobPilot Apollo API key. Private (mode 600); do not share or "
                          f"commit.\napi_key = {json.dumps(key)}\n")  # fmt: skip
    return p


def resolve(cfg) -> tuple[str, str]:
    """(key, where): the environment first, then the stored file (local mode only)."""
    env = os.environ.get(ENV, "").strip()
    if env:
        return env, "env"
    if cfg is None or getattr(cfg, "hosted_mode", False):
        return "", ""
    key = read_file(cfg.home)
    return (key, "file") if key else ("", "")


def masked(key: str) -> str:
    return f"...{key[-4:]}" if len(key) >= 12 else "set"


def check(key: str, *, fetch=None) -> tuple[bool, str]:
    """One authenticated call. (ok, a message that never contains the key)."""
    from jobpilot.recruiting.http import FetchError, fetch_json
    from jobpilot.recruiting.people import APOLLO_BASE

    try:
        fetch_json(f"{APOLLO_BASE}/mixed_people/api_search", method="POST",
                   payload={"q_keywords": "recruiter", "page": 1, "per_page": 1},
                   headers={"x-api-key": key, "Cache-Control": "no-cache"},
                   fetch=fetch, attempts=1)  # fmt: skip
    except FetchError as e:
        if e.status in (401, 403):
            return False, f"Apollo refused the key (HTTP {e.status}). Copy it again from Apollo."
        if e.status == 429:
            return False, "Apollo is rate-limiting this key right now (HTTP 429); try later."
        return False, f"couldn't check the key ({redact(str(e), key)})"
    except Exception as e:  # noqa: BLE001 - blocked or broken network: say so, no key
        return False, f"couldn't reach Apollo ({redact(type(e).__name__ + ': ' + str(e), key)})"
    return True, "Apollo accepted the key."


def redact(text: str, key: str) -> str:
    return text.replace(key, "<apollo-key>") if key else text


# -- a key pasted into the chat ----------------------------------------------------------

_KNOWN = re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}|\bsk-[A-Za-z0-9_-]{32,}"
                    r"|\b\d{5,16}:[A-Za-z0-9_-]{30,64}\b")  # Anthropic, OpenAI-ish, Telegram
_TOKEN = re.compile(r"(?<![A-Za-z0-9_/.@%+-])[A-Za-z0-9_-]{20,128}(?![A-Za-z0-9_/.@-])")
# "_" counts as a separator here: APOLLO_API_KEY=... names a key too
_KEY_WORDS = re.compile(r"(?i)(?<![a-z])(?:apollo|api[\s_-]*key|key|token|secret|password)"
                        r"(?![a-z])")


def _keyish(tok: str) -> bool:
    digits = sum(c.isdigit() for c in tok)
    letters = sum(c.isalpha() for c in tok)
    return digits >= 2 and letters >= 4 and not tok.replace("-", "").replace("_", "").isalpha()


def find_secret(text: str) -> bool:
    """True when ``text`` carries something that looks like an API key or bot token: a
    known prefix anywhere, or a long random-looking token in a message that talks about a
    key (or is nothing but the token). URLs, emails and ordinary words never count."""
    t = (text or "").strip()
    if not t:
        return False
    if _KNOWN.search(t):
        return True
    toks = [m.group(0) for m in _TOKEN.finditer(t) if _keyish(m.group(0))]
    if not toks:
        return False
    return bool(_KEY_WORDS.search(t)) or t.strip("`'\" ") in toks


def pasted_reply(hosted: bool) -> str:
    if hosted:
        return ("That looks like an API key or token, so I didn't keep it, didn't pass it on, "
                "and won't repeat it. Please delete that message. Keys never go in this "
                "chat.")  # fmt: skip
    return ("That looks like an API key or token, so I didn't keep it, didn't pass it on, "
            "and won't repeat it. Please delete that message in Telegram. To connect Apollo "
            f"safely, run `{SETUP_COMMAND}` in a terminal on your Mac (typing is hidden). If "
            "you think the key leaked, make a new one in Apollo.")  # fmt: skip
