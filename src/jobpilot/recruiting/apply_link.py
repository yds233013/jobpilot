"""The application link for a saved role, and the auto-fill with the richer profile.

The link comes from the job board itself (the posting's own URL; Lever's form is at
``<posting>/apply``, Ashby's at ``<posting>/application``, Greenhouse's is on the posting
page). Auto-fill is the existing headless filler (:mod:`jobpilot.apply`): it types the
applicant's facts into the form, takes a screenshot and stops. It never submits: the
only submit is the user's own click on the page, after they've checked it.

"Richer profile": the applicant's facts are ``apply.toml`` (plus config/profile), and
gaps in it are filled from the structured profile the user saved (school, current
company, GitHub / LinkedIn links). Values in ``apply.toml`` always win."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from jobpilot.recruiting.ats import Role
from jobpilot.recruiting.structured import StructuredProfile


def apply_url(role: Role) -> str:
    u = (role.url or "").strip()
    if not u.startswith("https://"):
        return ""
    host = (urlsplit(u).hostname or "").lower()
    base = u.split("?")[0].split("#")[0].rstrip("/")
    if role.ats == "lever" or host.endswith("lever.co"):
        return base if base.endswith("/apply") else base + "/apply"
    if role.ats == "ashby" or host.endswith("ashbyhq.com"):
        return base if base.endswith("/application") else base + "/application"
    return u


def enrich(applicant, sp: StructuredProfile):
    """``applicant`` with its empty facts filled from the saved structured profile."""
    links = dict(applicant.links)
    for key, host in (("github", "github.com"), ("linkedin", "linkedin.com/in")):
        if not links.get(key) and (v := sp.link(host)):
            links[key] = v
    return replace(
        applicant,
        school=applicant.school or sp.school(),
        current_company=applicant.current_company or sp.current_company(),
        links=links,
    )


def filled_from_profile(before, after) -> list[str]:
    out = [k for k in ("school", "current_company") if getattr(before, k) != getattr(after, k)]
    out += [f"links.{k}" for k in after.links if before.links.get(k) != after.links[k]]
    return out


def run_fill(cfg, url: str, sp: StructuredProfile, *, filler=None, make_filler=None,
             timeout: float | None = None) -> tuple[list, str, list[str]]:  # fmt: skip
    """(replies, a short record for the conversation, facts taken from the profile).
    The same path as ``/apply`` (timeout, screenshot, never submits)."""
    from jobpilot.apply import assistant_cmd as cmd
    from jobpilot.apply.applicant import load_applicant
    from jobpilot.apply.filler import ApplyUnavailable
    from jobpilot.assistant.api import OutMessage
    from jobpilot.config import ensure_private_dir
    from jobpilot.errors import JobPilotError

    if not url.lower().startswith("https://") or not urlsplit(url).hostname:
        return [OutMessage("That role has no https:// application link.")], "", []
    if getattr(cfg, "hosted_mode", False):
        return [OutMessage(cmd.HOSTED)], "", []
    try:
        base = load_applicant(Path(cfg.home))
        applicant = enrich(base, sp)
        extra = filled_from_profile(base, applicant)
        out_dir = ensure_private_dir(Path(cfg.home) / "apply" / "screenshots", dedicated=True)
        report = cmd._with_timeout(filler, url, applicant, out_dir,
                                   timeout or cmd.APPLY_TIMEOUT, make_filler)  # fmt: skip
    except TimeoutError:
        return [OutMessage(cmd.TOO_SLOW)], "", []
    except ApplyUnavailable as e:
        return [OutMessage(f"Auto-fill isn't installed on this Mac yet. {e}")], "", []
    except JobPilotError as e:
        return [OutMessage(f"I couldn't start the auto-fill: {cmd._lit(e, 200)}")], "", []
    except Exception:  # noqa: BLE001 - a broken page must not break the chat
        import logging

        logging.getLogger(__name__).exception("auto-fill failed")
        return [OutMessage("Sorry, I couldn't open or read that page. Try /apply with the "
                           "link of the application form itself.")], "", []  # fmt: skip
    replies = cmd.format_reply(report)
    if extra:
        replies.insert(0, OutMessage("From your saved profile I also used: "
                                     + ", ".join(e.replace("_", " ") for e in extra) + "."))
    host = urlsplit(report.url).hostname or ""
    record = (f"auto-filled an application form on {host} (not submitted): "
              f"{len(report.filled)} filled, {len(report.unfilled)} left for the user, "
              f"{len(report.open_questions)} open questions left empty.")  # fmt: skip
    return replies, record, extra
