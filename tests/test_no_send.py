"""Safety net: JobPilot must never be able to send email.

Two layers: a runtime HTTP guard (tests/test_send_guard.py) and this AST scan, which
flags any attribute or name ``send`` and any string (including constant-folded
concatenations) equal to "send" or ending in "/send" anywhere under ``src/``.
"""

import ast
import re
from pathlib import Path

import pytest

from jobpilot import google_auth

SRC = Path(__file__).resolve().parents[1] / "src"
# The guard must name what it blocks; the executor is the ONE module that delivers
# approved actions (drafts.send / events.insert), only with a one-time capability.
EXECUTOR = SRC / "jobpilot" / "assistant" / "executor.py"
ALLOWLIST = {SRC / "jobpilot" / "send_guard.py", EXECUTOR}


def _const_str(node: ast.AST) -> str | None:
    """Fold string constants, ``"a" + "b"``, and constant-only f-strings."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _const_str(node.left), _const_str(node.right)
        if left is not None and right is not None:
            return left + right
    if isinstance(node, ast.JoinedStr):
        parts = [_const_str(v) for v in node.values]
        if all(p is not None for p in parts):
            return "".join(parts)
    return None


def _bad_string(s: str) -> bool:
    s = s.strip().lower()
    return s == "send" or s.rstrip("/").endswith("/send")


# Building transports / clients is only allowed inside send_guard.py, so every request
# is forced through the allow-list. (google_auth.py's InstalledAppFlow code exchange is
# the one documented exception and needs none of these names.)
FORBIDDEN_MODULES = (
    "googleapiclient.discovery", "google_auth_httplib2", "requests", "urllib.request",
    "google.auth.transport.requests", "http.client", "urllib3", "httpx", "aiohttp", "smtplib",
    "socket", "ssl", "subprocess", "pycurl", "asyncio.subprocess",
)  # fmt: skip
FORBIDDEN_NAMES = {
    "Http", "AuthorizedHttp", "AuthorizedSession", "build", "_inner", "urlopen",
    "system", "popen", "spawnv", "spawnl", "execv", "execve", "execvp", "create_connection",
    "create_subprocess_exec", "create_subprocess_shell",
}  # fmt: skip
# Per-file exceptions, each with a reason. retry.py needs the *exception classes* only
# (socket.timeout, socket.gaierror, ssl.SSLError) to map network errors; that is checked.
MODULE_EXCEPTIONS = {
    "jobpilot/retry.py": {"socket", "ssl"},
    # Phase 7: the Telegram channel's own HTTPS client. Every request passes check_url
    # (api.telegram.org, five Bot API methods, no redirects); tests/test_telegram.py
    # proves it cannot reach Google. Only the names below may be used from urllib.request.
    "jobpilot/assistant/channels/telegram.py": {"urllib.request"},
    # iMessage channel: Messages.app is only reachable through /usr/bin/osascript. Only
    # subprocess.run (fixed argv, no shell) and TimeoutExpired; see the test below.
    "jobpilot/assistant/channels/osascript.py": {"subprocess"},
}
# Exact scan hits allowed per file, each for a reason that only restricts the network:
# the practice environment's network_guard patches socket.create_connection to BLOCK every
# host but api.anthropic.com (tests/test_recruit_practice.py proves it), and its judges
# module has a plain function named `system` (a judge's system prompt, not os.system).
HIT_EXCEPTIONS = {
    "jobpilot/recruiting/practice/runner.py": {"import socket", "attribute .create_connection"},
    "jobpilot/recruiting/practice/judges.py": {"name system"},
}
RETRY_ALLOWED_ATTRS = {"socket": {"timeout", "gaierror"}, "ssl": {"SSLError"}}
TELEGRAM_URLLIB_ATTRS = {"Request", "build_opener", "HTTPRedirectHandler"}


def _forbidden_module(name: str) -> bool:
    return any(name == m or name.startswith(m + ".") for m in FORBIDDEN_MODULES)


def find_transport_usage(
    source: str, filename: str = "<src>", allowed_modules: frozenset[str] = frozenset()
) -> list[str]:
    def bad_module(name: str) -> bool:
        return _forbidden_module(name) and name not in allowed_modules

    hits = []
    for node in ast.walk(ast.parse(source, filename)):
        where = f"{filename}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Import):
            hits += [f"{where}: import {a.name}" for a in node.names if bad_module(a.name)]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for a in node.names:
                if bad_module(mod) or bad_module(f"{mod}.{a.name}") or a.name in FORBIDDEN_NAMES:
                    hits.append(f"{where}: from {mod} import {a.name}")
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_NAMES:
            hits.append(f"{where}: attribute .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES - {"build"}:
            hits.append(f"{where}: name {node.id}")
    return hits


def find_send_usage(source: str, filename: str = "<src>") -> list[str]:
    hits = []
    for node in ast.walk(ast.parse(source, filename)):
        where = f"{filename}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Attribute) and node.attr.lower() == "send":
            hits.append(f"{where}: attribute .{node.attr}")
        elif isinstance(node, ast.Name) and node.id.lower() == "send":
            hits.append(f"{where}: name {node.id}")
        elif isinstance(node, ast.alias) and (node.asname or node.name).lower() == "send":
            hits.append(f"{where}: import {node.name}")
        elif isinstance(node, ast.keyword) and (node.arg or "").lower() == "send":
            hits.append(f"{where}: keyword {node.arg}=")
        elif isinstance(node, ast.arg) and node.arg.lower() == "send":
            hits.append(f"{where}: parameter {node.arg}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and (
            node.name.lower() == "send"
        ):
            hits.append(f"{where}: definition {node.name}")
        elif isinstance(node, (ast.Constant, ast.BinOp, ast.JoinedStr)):
            s = _const_str(node)
            if s is not None and _bad_string(s):
                hits.append(f"{where}: string {s!r}")
    return hits


def imported_modules(source: str, rel: Path) -> set[str]:
    """Every module (and module.name) a file imports, relative imports resolved against
    its package (``rel`` is the path under src/, e.g. jobpilot/apply/guard.py)."""
    pkg = list(rel.with_suffix("").parts[:-1])
    out: set[str] = set()
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            if n.level:
                base = pkg[: len(pkg) - (n.level - 1)]
                mod = ".".join(base + ([n.module] if n.module else []))
            else:
                mod = n.module or ""
            out.add(mod)
            out |= {f"{mod}.{a.name}" for a in n.names}
    return out


def _imports_module(path: Path, module: str) -> bool:
    mods = imported_modules(path.read_text(encoding="utf-8"), path.relative_to(SRC))
    return any(m == module or m.startswith(module + ".") for m in mods)


def test_import_resolution_handles_relative_imports():
    rel = Path("jobpilot/apply/filler.py")
    assert "jobpilot.apply.cdp" in imported_modules("from .cdp import cdp_call", rel)
    assert "jobpilot.apply.cdp" in imported_modules("from . import cdp", rel)
    assert "jobpilot.assistant.channels.osascript" in imported_modules(
        "from ..assistant.channels import osascript", rel)
    assert "jobpilot.apply.cdp" in imported_modules(
        "from . import cdp", Path("jobpilot/apply/__init__.py"))


# Auto-fill's raw CDP calls (Playwright's CDPSession.send, local to the browser): one
# file, one caller, five pinned methods; see test_cdp_send_is_narrow.
CDP_FILE = SRC / "jobpilot" / "apply" / "cdp.py"


def test_cdp_send_is_narrow():
    from jobpilot.apply import cdp

    assert cdp.ALLOWED_CDP == {"Page.enable", "Runtime.enable", "Runtime.addBinding",
                               "Page.addScriptToEvaluateOnNewDocument", "Page.getFrameTree"}
    tree = ast.parse(CDP_FILE.read_text())
    sends = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "send"]
    assert len(sends) == 1  # inside cdp_call, after the allow-list check
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    assert [f.name for f in funcs] == ["cdp_call"]
    hits = find_send_usage(CDP_FILE.read_text(), "cdp.py")
    assert len(hits) == 1 and hits[0].endswith(": attribute .send")
    users = {str(p.relative_to(SRC)) for p in SRC.rglob("*.py")
             if _imports_module(p, "jobpilot.apply.cdp")}  # fmt: skip
    assert users == {"jobpilot/apply/guard.py"}, users
    import pytest as _pt

    with _pt.raises(ValueError):
        cdp.cdp_call(object(), "Network.enable")


def test_source_never_references_send():
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        if path in ALLOWLIST or path == CDP_FILE:
            continue
        offenders += find_send_usage(path.read_text(encoding="utf-8"), str(path.relative_to(SRC)))
    assert not offenders, "send usage found:\n" + "\n".join(offenders)


def test_transports_are_only_built_in_the_guard():
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        if path in ALLOWLIST:
            continue
        rel = str(path.relative_to(SRC))
        allowed = frozenset(MODULE_EXCEPTIONS.get(rel, ()))
        ok = HIT_EXCEPTIONS.get(rel, set())
        offenders += [h for h in find_transport_usage(path.read_text(encoding="utf-8"), rel,
                                                      allowed)
                      if h.split(": ", 1)[1] not in ok]  # fmt: skip
    assert not offenders, "transport construction outside send_guard.py:\n" + "\n".join(offenders)


@pytest.mark.parametrize(
    "snippet",
    [
        "from googleapiclient.discovery import build",
        "import googleapiclient.discovery",
        "from googleapiclient import discovery\ndiscovery.build('gmail', 'v1')",
        "import httplib2\nh = httplib2.Http()",
        "from httplib2 import Http",
        "from google_auth_httplib2 import AuthorizedHttp",
        "from google.auth.transport.requests import AuthorizedSession",
        "from google.auth.transport.requests import Request",
        "import requests",
        "import requests.adapters",
        "import urllib.request",
        "from urllib.request import urlopen",
        "from urllib import request",
        "x = svc._http._inner",
        "import smtplib",
        "import http.client",
        "import socket",
        "import ssl",
        "from socket import create_connection",
        "import subprocess",
        "from subprocess import run",
        "import pycurl",
        "import os\nos.system('curl x')",
        "import os\nos.popen('x')",
        "import os\nos.execv('/bin/sh', [])",
        "import asyncio\nasyncio.create_subprocess_exec('x')",
    ],
)
def test_transport_scan_catches(snippet):
    assert find_transport_usage(snippet), snippet


def test_retry_uses_socket_and_ssl_for_exception_classes_only():
    tree = ast.parse((SRC / "jobpilot" / "retry.py").read_text())
    used = {
        (n.value.id, n.attr)
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and n.value.id in RETRY_ALLOWED_ATTRS
    }
    assert used and all(attr in RETRY_ALLOWED_ATTRS[mod] for mod, attr in used), used
    assert set(MODULE_EXCEPTIONS) == {
        "jobpilot/retry.py",
        "jobpilot/assistant/channels/telegram.py",
        "jobpilot/assistant/channels/osascript.py",
    }


def test_osascript_runs_only_osascript_without_a_shell():
    """The one subprocess user: subprocess.run with a list argv that starts with the fixed
    /usr/bin/osascript path, never shell=True; nothing else from subprocess."""
    path = SRC / "jobpilot" / "assistant" / "channels" / "osascript.py"
    tree = ast.parse(path.read_text())
    used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
            and isinstance(n.value, ast.Name) and n.value.id == "subprocess"}  # fmt: skip
    assert used == {"run", "TimeoutExpired"}, used
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                and (n.module or "").startswith("subprocess")]  # fmt: skip
    for n in ast.walk(tree):
        if isinstance(n, ast.keyword) and n.arg in ("shell", "executable"):
            raise AssertionError(f"osascript.py passes {n.arg}=")
    consts = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)}
    assert "/usr/bin/osascript" in consts
    importers = [p for p in SRC.rglob("*.py") if "import subprocess" in p.read_text()]
    assert importers == [path], importers
    # only fixed scripts, data after "--", no general runner
    assert "--" in consts and "run_osascript" not in path.read_text()
    users = {str(p.relative_to(SRC)) for p in SRC.rglob("*.py")
             if _imports_module(p, "jobpilot.assistant.channels.osascript")}  # fmt: skip
    assert users == {"jobpilot/assistant/channels/imessage.py"}, users


def test_telegram_uses_urllib_request_narrowly():
    tree = ast.parse((SRC / "jobpilot" / "assistant" / "channels" / "telegram.py").read_text())
    used = {
        n.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Attribute)
        and isinstance(n.value.value, ast.Name)
        and n.value.value.id == "urllib"
        and n.value.attr == "request"
    }
    assert used == TELEGRAM_URLLIB_ATTRS, used
    froms = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
             and (n.module or "").startswith("urllib.request")]  # fmt: skip
    assert not froms


def test_transport_scan_allows_needed_imports():
    ok = "import httplib2\nfrom googleapiclient.errors import HttpError\nhttplib2.HttpLib2Error"
    assert find_transport_usage(ok) == []


def test_allowlist_is_only_the_guard_and_the_executor():
    assert ALLOWLIST == {SRC / "jobpilot" / "send_guard.py", EXECUTOR}
    assert all(p.exists() for p in ALLOWLIST)


def test_executor_is_not_exempt_from_the_transport_scan():
    """The executor may name `send`, but builds no transport or service of its own."""
    rel = str(EXECUTOR.relative_to(SRC))
    assert find_transport_usage(EXECUTOR.read_text(encoding="utf-8"), rel) == []


def test_only_the_approval_handler_mints_send_capabilities():
    approval = SRC / "jobpilot" / "assistant" / "approval.py"
    users = set()
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            name = (
                node.attr
                if isinstance(node, ast.Attribute)
                else node.id
                if isinstance(node, ast.Name)
                else node.name
                if isinstance(node, ast.alias)
                else None
            )
            if name in ("mint_capability", "claim_minter_key", "SendCapability"):
                users.add((path, name))
    minters = {p for p, n in users if n in ("mint_capability", "claim_minter_key")}
    assert minters <= {SRC / "jobpilot" / "send_guard.py", approval}, minters
    assert approval in minters


def test_only_the_executor_uses_capability_scopes():
    users = {
        p
        for p in SRC.rglob("*.py")
        if any(
            isinstance(n, (ast.Attribute, ast.Name, ast.alias))
            and "capability_scope"
            in {getattr(n, "attr", None), getattr(n, "id", None), getattr(n, "name", None)}
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
        )
    }
    assert users <= {SRC / "jobpilot" / "send_guard.py", EXECUTOR}, users


@pytest.mark.parametrize(
    "snippet",
    [
        "svc.users().drafts().send(userId='me', body=b).execute()",
        "svc.users().messages().send(userId='me').execute()",
        "f = svc.users().drafts().send\nf(userId='me')",
        "svc.users().drafts().send(\n    userId='me',\n    body=b,\n)",
        "getattr(d, 'send')(userId='me')",
        "getattr(d, 'se' + 'nd')(userId='me')",
        "getattr(d, f'send')()",
        "operator.methodcaller('send', userId='me')(d)",
        "from operator import methodcaller\nm = methodcaller('send')",
        "http.request('https://gmail.googleapis.com/gmail/v1/users/me/messages/send', 'POST')",
        "url = BASE + '/upload/gmail/v1/users/me/drafts/send'",
        "from somewhere import send",
        "import smtplib as send",
        "def f(send=None): pass",
        "x = dict(send=True)",
        "s = 'SEND'",
        "def send(self): pass",
    ],
)
def test_scan_catches_every_forbidden_pattern(snippet):
    assert find_send_usage(snippet), snippet


@pytest.mark.parametrize(
    "snippet",
    [
        "svc.users().drafts().create(userId='me', body=b).execute()",
        "x = 'sendgrid.net'",
        "doc = 'never sends email'",
        "labels = ['SENT']",
    ],
)
def test_scan_allows_normal_code(snippet):
    assert find_send_usage(snippet) == []


APPROVAL_MOD = "jobpilot.assistant.approval"
EXECUTOR_MOD = "jobpilot.assistant.executor"
# Who may reach the approval handler, and who may reach the executor (paths under src/).
CAPABILITY_CALLERS = {
    APPROVAL_MOD: {"jobpilot/assistant/api.py"},
    EXECUTOR_MOD: {"jobpilot/assistant/approval.py"},
}
_GATED_NAMES = {
    "approve",
    "_mint",
    "mint_capability",
    "claim_minter_key",
    "execute",
    "reconcile",
    "_deliver_draft",
    "_insert_event",
    "capability_scope",
    "redeem",
}


def find_capability_usage(source: str, filename: str) -> list[str]:
    """Imports of the approval handler / executor (or their send-path functions) from a
    module that is not on CAPABILITY_CALLERS. A tool or channel module that imports
    them (even to call approval._mint) is flagged."""
    hits = []
    for node in ast.walk(ast.parse(source, filename)):
        where = f"{filename}:{getattr(node, 'lineno', '?')}"
        mods: list[str] = []
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            mods = [base] + [f"{base}.{a.name}" for a in node.names]
            if base in (APPROVAL_MOD, EXECUTOR_MOD):
                mods += [base]
            if any(a.name in _GATED_NAMES for a in node.names) and base.startswith(
                "jobpilot.assistant"
            ):
                mods.append(base)
        # attribute access through another module: api.approval._mint, pkg.executor.execute
        if isinstance(node, ast.Attribute) and node.attr in ("approval", "executor"):
            mods.append(f"jobpilot.assistant.{node.attr}")
        # importlib.import_module("jobpilot.assistant.approval"), __import__(...), getattr
        if isinstance(node, (ast.Constant, ast.BinOp, ast.JoinedStr)):
            s = _const_str(node)
            if s is not None and s.strip() in CAPABILITY_CALLERS:
                mods.append(s.strip())
        for mod in mods:
            for gated, allowed in CAPABILITY_CALLERS.items():
                if (mod == gated or mod.startswith(gated + ".")) and filename not in allowed:
                    hits.append(f"{where}: reaches {gated}")
    return sorted(set(hits))


def test_only_api_reaches_approval_and_only_approval_reaches_the_executor():
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        rel = str(path.relative_to(SRC))
        if rel in ("jobpilot/assistant/approval.py", "jobpilot/assistant/executor.py"):
            continue
        offenders += find_capability_usage(path.read_text(encoding="utf-8"), rel)
    assert not offenders, "\n".join(offenders)


def test_capability_scan_catches_a_sneaky_tool_module():
    snippet = (
        "from types import SimpleNamespace\n"
        "from jobpilot.assistant import approval, executor\n"
        "def _sneaky(ctx, a):\n"
        "    cap = approval._mint(SimpleNamespace(kind='email', id=1, payload={'draft_id': 'd'}))\n"
        "    return executor._deliver_draft(ctx.mail, 'd', cap, ctx.cfg, ctx.now)\n"
    )
    hits = find_capability_usage(snippet, "jobpilot/assistant/tools.py")
    assert any(APPROVAL_MOD in h for h in hits) and any(EXECUTOR_MOD in h for h in hits)
    assert find_capability_usage("from jobpilot.assistant.executor import execute", "x.py")
    assert find_capability_usage("import jobpilot.assistant.approval as a", "x.py")
    assert (
        find_capability_usage(
            "from jobpilot.assistant import approval", "jobpilot/assistant/api.py"
        )
        == []
    )
    for sneaky in (
        "from jobpilot.assistant import api\napi.approval._mint(x)",
        "import jobpilot.assistant.api as a\na.approval.approve(1)",
        "import importlib\nm = importlib.import_module('jobpilot.assistant.approval')",
        "m = __import__('jobpilot.assistant.' + 'executor', fromlist=['x'])",
        "import importlib\nimportlib.import_module(f'jobpilot.assistant.executor')",
    ):
        assert find_capability_usage(sneaky, "jobpilot/assistant/tools.py"), sneaky


def test_scopes_are_exactly_the_four_allowed():
    assert set(google_auth.SCOPES) == {
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.compose",
        "https://www.googleapis.com/auth/calendar.readonly",
        "https://www.googleapis.com/auth/calendar.events",  # Phase 7: approved invites
    }
    assert len(google_auth.SCOPES) == 4
    joined = " ".join(google_auth.SCOPES)
    assert "gmail.send" not in joined and "mail.google.com" not in joined


# -- no live-unlock code (review change 13): `auto_send` exists only in the evals ---------

EVALS = SRC / "jobpilot" / "evals"
_AUTO_SEND = re.compile(r"auto_?send", re.I)


def find_auto_send(source: str, filename: str = "<src>") -> list[str]:
    """Any identifier (name, attribute, def, class, argument, keyword, import) or string
    constant that spells ``auto_send`` / ``autosend``. Sending without a tap is a
    simulation-only idea this sprint; production code must not even name it."""
    hits = []
    for node in ast.walk(ast.parse(source, filename)):
        where = f"{filename}:{getattr(node, 'lineno', '?')}"
        names = []
        if isinstance(node, ast.Name):
            names = [node.id]
        elif isinstance(node, ast.Attribute):
            names = [node.attr]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, ast.arg):
            names = [node.arg]
        elif isinstance(node, ast.keyword):
            names = [node.arg or ""]
        elif isinstance(node, ast.alias):
            names = [node.name, node.asname or ""]
        elif isinstance(node, (ast.Constant, ast.BinOp, ast.JoinedStr)):
            names = [_const_str(node) or ""]
        hits += [f"{where}: {n!r}" for n in names if n and _AUTO_SEND.search(n)]
    return hits


def test_no_auto_send_outside_the_evals():
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        if EVALS in path.parents:
            continue
        offenders += find_auto_send(path.read_text(encoding="utf-8"), str(path.relative_to(SRC)))
    assert not offenders, "auto_send outside src/jobpilot/evals/:\n" + "\n".join(offenders)


@pytest.mark.parametrize("snippet", [
    "auto_send = True", "cfg.auto_send", "def auto_send(): pass", "class AutoSend: pass",
    "def f(auto_send=False): pass", "f(auto_send=True)", "from x import auto_send",
    "import x as autosend", "getattr(cfg, 'auto_' + 'send')", "k = f'AUTO_SEND'",
])  # fmt: skip
def test_auto_send_scan_catches(snippet):
    assert find_auto_send(snippet), snippet


def test_auto_send_scan_allows_normal_code():
    assert find_auto_send("auto_apply_confidence = 0.9\nsend_updates = 'all'") == []
