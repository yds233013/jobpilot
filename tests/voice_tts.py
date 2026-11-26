"""Synthesize the voice eval set (jobpilot.voice.tts_plan) with macOS ``say`` and convert
to .ogg/opus with ffmpeg, as Telegram sends voice notes, plus a pink-noise copy of each.
Lives outside src because src never spawns processes (tests/test_no_send.py).

    uv run python tests/voice_tts.py ~/jobpilot-voice/tts
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from jobpilot.voice import tts_plan

OPUS = ["-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "24k"]


def make_tts_set(out_dir: Path, *, noise: bool = True) -> list[dict]:
    if not (shutil.which("say") and shutil.which("ffmpeg")):
        raise RuntimeError("needs macOS say and ffmpeg")
    from jobpilot.evals.finetune.data import private_home

    out_dir = private_home(out_dir)  # 700 + a .gitignore of "*"
    rows = []
    for p in tts_plan():
        aiff, ogg = out_dir / f"{p['id']}.aiff", out_dir / f"{p['id']}.ogg"
        subprocess.run(["say", "-v", p["voice"], "-r", str(p["rate"]), "-o", str(aiff),
                        p["text"]], check=True)  # fmt: skip
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(aiff), *OPUS, str(ogg)],
                       check=True)  # fmt: skip
        rows.append({**p, "file": ogg.name, "noise": False})
        if noise:  # pink noise at amplitude 0.03 (roughly 20 dB below the speech)
            noisy = out_dir / f"{p['id']}-pink.ogg"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(aiff), "-f", "lavfi",
                            "-i", "anoisesrc=color=pink:amplitude=0.03", "-filter_complex",
                            "[0:a][1:a]amix=inputs=2:duration=first:normalize=0", *OPUS,
                            str(noisy)], check=True)  # fmt: skip
            rows.append({**p, "file": noisy.name, "noise": True})
        aiff.unlink()
    (out_dir / "manifest.json").write_text(json.dumps(rows, indent=1))
    return rows


if __name__ == "__main__":
    print(len(make_tts_set(Path(sys.argv[1]).expanduser())), "files")
