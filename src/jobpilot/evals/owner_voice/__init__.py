"""Owner-voice post-training: learn how the OWNER writes recruiting email (cold outreach,
follow-ups, replies), which no prompt to Claude can know.

* :mod:`.extract`: the owner's SENT mail -> cleaned, owner-written text only (quoted
  history, signatures and forwarded blocks stripped), deduped, split by thread. Reads a
  :class:`~jobpilot.mail.base.MailProvider`, read-only by code path (search / get /
  threads.get only; tests and the synthetic run use
  :class:`~jobpilot.mail.fake.FakeMailProvider`).
* :mod:`.synth`: a code-generated fake owner ("Sam") with a distinctive voice, as fake
  Gmail threads with real-world mess (quotes, signatures, forwards, template blasts,
  calendar auto-mail), plus a generic "AI-sounding" rewrite of each email. Validates the
  whole pipeline before any real mail is read.
* :mod:`.dataset`: SFT chat rows (context + intent + content brief -> the owner's email)
  and preference pairs (agent draft vs what the owner actually sent).
* :mod:`.train`: MLX LoRA SFT and an ORPO preference step (custom MLX loss: mlx-lm has
  no DPO/ORPO).
* :mod:`.proxy`: automatic style-similarity metrics: a PROXY, never the verdict.
* :mod:`.ab`: the blind A/B tool (``jobpilot eval voice-ab``): the owner is the judge.

Everything derived from mail lives in :func:`voice_home` (mode 700, ``.gitignore`` of
``*``), never in the repo and never in ``~/.jobpilot``.
"""

from __future__ import annotations

import os
from pathlib import Path


def voice_home() -> Path:
    """``$JOBPILOT_VOICE_HOME``; else ``~/jobpilot-voice-data``."""
    if v := os.environ.get("JOBPILOT_VOICE_HOME"):
        return Path(v).expanduser()
    return Path("~/jobpilot-voice-data").expanduser()


def forbid_jobpilot_home(path: Path) -> None:
    """Refuse any output under ``~/.jobpilot`` (or ``$JOBPILOT_HOME``): voice data is kept
    apart from the app's own state."""
    from jobpilot.errors import JobPilotError

    p = Path(os.path.abspath(Path(path).expanduser()))
    roots = [Path("~/.jobpilot").expanduser()]
    if v := os.environ.get("JOBPILOT_HOME"):
        roots.append(Path(v).expanduser())
    for r in roots:
        r = Path(os.path.abspath(r))
        if p == r or r in p.parents:
            raise JobPilotError(f"refusing to write voice data under {r}: {path}")


def write_private(path: Path, text: str) -> None:
    """Replace ``path`` with ``text``, mode 600 (derived from mail: never world-readable)."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
