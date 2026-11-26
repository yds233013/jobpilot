"""``/apply <url>`` in the assistant (Telegram, iMessage, ``jobpilot chat``).

Runs the headless auto-fill (never submits) and replies with the screenshot, what was
filled, what was left for the user and the open questions, plus the exact ``/answer``
commands that start the answer co-writer (built separately, in jobpilot.recruiting). Code
only: no LLM call, and the page's text never reaches the model (the conversation gets a
short record with counts and the link's host).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from jobpilot.apply.report import FillReport

log = logging.getLogger(__name__)

APPLY_CMD = re.compile(r"^/apply(?:@\w+)?(?:\s+(?P<url>\S+))?\s*$", re.I)
USAGE = "Use: /apply https://... (the job posting or its application page)"
HOSTED = ("Auto-fill runs on the JobPilot app on your Mac (it needs its own browser). "
          "Run `jobpilot apply fill <link>` there.")  # fmt: skip
MAX_ITEMS = 12
APPLY_TIMEOUT = 180.0  # seconds; a page that hangs the browser can't freeze the chat
TOO_SLOW = ("That page took too long (over 3 minutes), so I stopped waiting. Nothing was "
            "submitted. Try the link of the application form itself.")  # fmt: skip
ANSWER_OFFERS = 3


def is_apply_command(text: str) -> bool:
    return bool(APPLY_CMD.match((text or "").strip()))


def _lit(text: object, limit: int = 140) -> str:
    """Page text as literal light Markdown, one line, capped."""
    s = " ".join(str(text or "").split())
    s = s if len(s) <= limit else s[: limit - 1] + "…"
    return re.sub(r"([\\*_`])", r"\\\1", s)


def company_of(report: FillReport) -> str:
    m = re.search(r"\bat\s+(.+?)\s*$", report.title or "")
    if m and len(m.group(1)) <= 60:
        return m.group(1)
    parts = [p for p in urlsplit(report.url).path.split("/") if p]
    if parts and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,40}", parts[0]):
        return parts[0].replace("-", " ").title()
    return "Company"


def format_reply(report: FillReport) -> list:
    from jobpilot.assistant.api import OutMessage

    lines = [f"*{_lit(report.title or 'Application', 100)}* ({report.ats})"]
    if report.filled:
        lines.append(f"\n*Filled* ({len(report.filled)}):")
        lines += [f"• {_lit(f.label or f.key, 60)}: {_lit(f.value, 60)}"
                  for f in report.filled[:MAX_ITEMS]]  # fmt: skip
    if report.unfilled:
        lines.append(f"\n*Left for you* ({len(report.unfilled)}):")
        lines += [f"• {_lit(f.label or f.key, 70)}{' (required)' if f.required else ''}: "
                  f"{_lit(f.reason, 60)}" for f in report.unfilled[:MAX_ITEMS]]  # fmt: skip
        if len(report.unfilled) > MAX_ITEMS:
            lines.append(f"• …and {len(report.unfilled) - MAX_ITEMS} more")
    if report.open_questions:
        lines.append(f"\n*Open questions* ({len(report.open_questions)}, left empty):")
        lines += [f"{i}. {_lit(q.label, 200)}{' (required)' if q.required else ''}"
                  for i, q in enumerate(report.open_questions[:MAX_ITEMS], 1)]  # fmt: skip
    if report.errors:
        lines.append(f"\n(I worked around {len(report.errors)} problem(s) on the page.)")
    lines.append("\nNothing was submitted. Finish and submit it yourself: "
                 f"{report.url}")  # fmt: skip
    if not report.screenshot_path:
        lines.append("(No screenshot this time.)")
    out = [OutMessage("\n".join(lines), image=report.screenshot_path or "")]
    qs = [q for q in report.open_questions if q.kind != "additional_info"][:ANSWER_OFFERS]
    if qs:
        company = company_of(report)
        offers = "\n".join(f"/answer {company} | {' '.join(q.label.split())[:300]}" for q in qs)
        out.append(OutMessage("Want help writing the open answers? I'll ask you a few "
                              "questions first, then draft from your own words. Send:\n"
                              + offers))  # fmt: skip
    return out


def run_apply_command(
    cfg, text: str, *, filler: Callable[..., FillReport] | None = None,
    timeout: float = APPLY_TIMEOUT, make_filler: Callable[[], object] | None = None,
) -> tuple[list, str]:
    """(replies, a short record for the conversation)."""
    from jobpilot.assistant.api import OutMessage

    m = APPLY_CMD.match((text or "").strip())
    url = (m.group("url") or "").strip("<>") if m else ""
    if not url:
        return [OutMessage(USAGE)], ""
    if not url.lower().startswith("https://") or not urlsplit(url).hostname:
        return [OutMessage("Send the full https:// link of the posting.")], ""
    if getattr(cfg, "hosted_mode", False):
        return [OutMessage(HOSTED)], ""
    from jobpilot.apply.applicant import load_applicant, permission_warning
    from jobpilot.apply.filler import ApplyUnavailable
    from jobpilot.config import ensure_private_dir
    from jobpilot.errors import JobPilotError

    if warning := permission_warning(Path(cfg.home)):
        log.warning("%s", warning)
    try:
        applicant = load_applicant(Path(cfg.home))
        out_dir = ensure_private_dir(Path(cfg.home) / "apply" / "screenshots", dedicated=True)
        report = _with_timeout(filler, url, applicant, out_dir, timeout, make_filler)
    except TimeoutError:
        log.warning("/apply gave up after %.0fs", timeout)
        return [OutMessage(TOO_SLOW)], ""
    except ApplyUnavailable as e:
        return [OutMessage(f"Auto-fill isn't installed on this Mac yet. {e}")], ""
    except JobPilotError as e:
        return [OutMessage(f"I couldn't start the auto-fill: {_lit(e, 200)}")], ""
    except Exception:  # noqa: BLE001 - a broken page must not break the chat
        log.exception("/apply failed")
        return [OutMessage("Sorry, I couldn't open or read that page. Try the link of the "
                           "application form itself.")], ""  # fmt: skip
    if report.submitted:  # impossible by construction; say so loudly if it ever happens
        log.error("/apply: a non-GET request completed for %s", report.url)
    host = urlsplit(report.url).hostname or ""
    record = (f"/apply auto-filled an application form on {host} (not submitted): "
              f"{len(report.filled)} filled, {len(report.unfilled)} left for the user, "
              f"{len(report.open_questions)} open questions left empty.")  # fmt: skip
    return format_reply(report), record


def _with_timeout(filler, url: str, applicant, out_dir: Path, timeout: float,  # noqa: ANN001
                  make_filler=None) -> FillReport:  # noqa: ANN001
    """Run the fill on its own worker thread (Playwright's sync API gets a thread of its
    own) and wait at most ``timeout`` seconds. On a timeout the browser is closed from
    here (AutoFiller.abort), so the stuck call fails and Chromium exits instead of
    lingering on the daemon thread."""
    import threading

    from jobpilot.apply.filler import AutoFiller

    box: dict = {}

    def work() -> None:
        try:
            if filler is not None:
                box["report"] = filler(url, applicant, out_dir)
                return
            af = (make_filler or AutoFiller)()
            box["filler"] = af
            try:
                box["report"] = af.fill(url, applicant, out_dir)
            finally:
                af.close()
        except BaseException as e:  # noqa: BLE001 - re-raised on the caller's thread
            box["error"] = e

    t = threading.Thread(target=work, name="apply-fill", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        af = box.get("filler")
        if af is not None:
            af.abort()
            t.join(15)
            if t.is_alive():
                log.error("/apply: the browser did not close after the timeout")
        raise TimeoutError(f"auto-fill took over {timeout:.0f}s")
    if "error" in box:
        raise box["error"]
    return box["report"]
