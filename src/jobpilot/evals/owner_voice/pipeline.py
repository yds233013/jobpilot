"""Orchestration: build a data home, score the proxy, write the report.

A *data home* is ``voice_home()/synthetic`` (the code-generated owner, safe to run any
time) or ``voice_home()/real`` (the owner's own mail: only after the owner's consent).
Each holds ``rows-*.jsonl``, ``sft/``, ``prefs/``, ``adapters/``, ``gen-*.jsonl``,
``ab/``, ``proxy.json`` and ``report.md``. The spend ledger is ``voice_home()/spend.json``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from jobpilot.errors import JobPilotError
from jobpilot.evals.owner_voice import forbid_jobpilot_home, voice_home, write_private
from jobpilot.evals.owner_voice.dataset import (pairs_from_drafts, read_jsonl, write_pairs,
                                                write_splits)  # fmt: skip
from jobpilot.evals.owner_voice.extract import extract, split_of

CONSENT_PHRASE = "voice data approved"
# A second, separate consent: real-mail samples go to the Anthropic API (Claude drafts)
API_CONSENT_PHRASE = "send samples to Anthropic"


def data_home(kind: str) -> Path:
    """``voice_home()/<kind>``, created mode 700 with a ``.gitignore`` of ``*``, after
    the same refusals as the triage experiment (hosted mode, tenant paths, the repo, an
    un-ignored git tree) plus ``~/.jobpilot``."""
    from jobpilot.evals.finetune.data import private_home, refuse_unsafe

    if kind not in ("synthetic", "real"):
        raise JobPilotError(f"unknown data kind {kind!r} (synthetic | real)")
    root = voice_home()
    forbid_jobpilot_home(root)
    refuse_unsafe(inputs=[root], output=None)  # hosted mode / tenant paths, before mkdir
    private_home(root)  # .gitignore of "*": no enclosing git tree can add it
    refuse_unsafe(inputs=[], output=root)  # the repo, an un-ignored git tree
    home = private_home(root / kind)
    os.chmod(root, 0o700)
    return home


def build_synthetic(home: Path, n_threads: int = 900, seed: int = 7) -> dict:
    from jobpilot.evals.owner_voice import synth
    from jobpilot.mail.fake import FakeMailProvider, _message_from_dict

    msgs, generic = synth.mailbox(n_threads, seed)
    mail = FakeMailProvider([_message_from_dict(m) for m in msgs])
    parts, funnel = extract(mail, [synth.OWNER], owner_names=[synth.OWNER_NAME],
                            max_messages=len(msgs))  # fmt: skip
    counts = write_splits(home, parts)
    rows = [r for name in parts for r in read_jsonl(home / f"rows-{name}.jsonl")]
    pairs = pairs_from_drafts(rows, generic, "synthetic_generic_draft")
    funnel["prefs"] = write_pairs(home, pairs, split_of=split_of)
    funnel["written"] = counts
    write_private(home / "build.json", json.dumps(funnel, indent=1))
    return funnel


def build_real(home: Path, mail, owner: list[str], *, owner_names: list[str], consent: str,
               query: str = "in:sent", max_messages: int = 2000, scope: str = "job",
               db_path: Path | None = None, log=print) -> dict:  # fmt: skip
    """The owner's sent mail (read-only by code path: search / get / threads.get) -> splits; plus edit pairs from the
    app's draft-outcome monitor when ``db_path`` is given (read-only)."""
    from jobpilot.evals.owner_voice.dataset import pairs_from_outcomes

    if consent.strip().lower() != CONSENT_PHRASE:
        raise JobPilotError(f"reading the owner's sent mail needs the consent phrase "
                            f"{CONSENT_PHRASE!r} (given by the owner/CTO, not by default)")  # fmt: skip
    parts, funnel = extract(mail, owner, owner_names=owner_names, query=query,
                            max_messages=max_messages, scope=scope, log=log)  # fmt: skip
    funnel["written"] = write_splits(home, parts)
    if db_path is not None:
        pairs, pstats = pairs_from_outcomes(db_path, owner_names=owner_names)
        funnel["prefs_source"] = pstats
        funnel["prefs"] = write_pairs(home, pairs, split_of=split_of)
    write_private(home / "build.json", json.dumps(funnel, indent=1))
    return funnel


def drafts_by_system(home: Path) -> dict[str, dict[str, str]]:
    from jobpilot.evals.owner_voice.generate import load_system

    out = {}
    for p in sorted(home.glob("gen-*.jsonl")):
        name = p.stem[len("gen-"):]
        out[name] = load_system(home, name)
    return out


def score_proxy(home: Path) -> dict:
    """Proxy metrics for every system with drafts, on the test items they all share."""
    from jobpilot.evals.owner_voice.proxy import OwnerStyle, paired_diff, summarize

    train = read_jsonl(home / "rows-train.jsonl")
    test = {r["id"]: r for r in read_jsonl(home / "rows-test.jsonl")}
    every = {k: v for k, v in drafts_by_system(home).items() if k != "owner"}
    # a system still generating would shrink the shared item set for everyone: leave it out
    drafts = {k: v for k, v in every.items() if sum(bool(v.get(i)) for i in test) >= 0.9 * len(test)}
    style = OwnerStyle([r["text"] for r in train])
    common = [i for i in test if all(d.get(i) for d in drafts.values())]
    scores = {s: [style.score(d[i], test[i]["text"]) for i in common] for s, d in drafts.items()}
    # the ceiling: another of the owner's own emails vs this one (same intent, from train)
    by_intent: dict[str, list[str]] = {}
    for r in train:
        by_intent.setdefault(r["intent"], []).append(r["text"])
    import random

    rng = random.Random(0)
    scores["owner-other-email"] = [style.score(rng.choice(by_intent.get(test[i]["intent"]) or
                                                          [r["text"] for r in train]),
                                               test[i]["text"]) for i in common]  # fmt: skip
    out = {"n_items": len(common), "systems": summarize(scores), "paired": {},
           "left_out_incomplete": sorted(set(every) - set(drafts))}
    names = list(drafts)
    for a in names:
        for b in names:
            if a < b:
                out["paired"][f"{a} - {b}"] = {m: paired_diff(scores[a], scores[b], m)
                                               for m in ("char_cosine", "style_distance")}  # fmt: skip
    write_private(home / "proxy.json", json.dumps(out, indent=1))
    return out


def reclean(home: Path, owner_names: list[str]) -> dict:
    """Re-apply :func:`~.extract.clean_body` to the stored rows (every cleaning step only
    cuts a tail or drops a row, so this equals a fresh extraction with the newer cleaner,
    without reading Gmail again), then dedupe and split again."""
    from jobpilot.evals.owner_voice.extract import (VoiceRow, clean_body, cross_split_overlap,
                                                    dedupe, split)  # fmt: skip

    rows, dropped = [], 0
    for name in ("train", "valid", "test"):
        for r in read_jsonl(home / f"rows-{name}.jsonl"):
            text = clean_body(r["text"], owner_names=owner_names)
            if text is None:
                dropped += 1
                continue
            r["text"] = text
            r.pop("brief", None)
            rows.append(VoiceRow(**r))
    rows, dups = dedupe(rows)
    parts = split(rows)
    build = json.loads((home / "build.json").read_text()) if (home / "build.json").exists() else {}
    build["reclean"] = {"dropped": dropped, **dups, "final": len(rows),
                        **{k: len(v) for k, v in parts.items()},
                        "overlap": cross_split_overlap(parts)}  # fmt: skip
    build["written"] = write_splits(home, parts)
    write_private(home / "build.json", json.dumps(build, indent=1))
    return build["reclean"]


GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"


def readonly_credentials(cfg, *, refresh=None):
    """An access token for ``gmail.readonly`` only, minted in memory from the existing
    refresh token (which has broader scopes); the token file is read, never written.
    Raises unless Google confirms the narrowed scope."""
    from google.oauth2.credentials import Credentials

    from jobpilot import google_auth

    if google_auth.hosted(cfg):
        raise JobPilotError("refused in hosted mode: only the owner's own machine")
    path = cfg.token_path
    if not path.exists():
        raise JobPilotError(f"Not signed in (no {path}). Run `jobpilot auth`.")
    creds = Credentials.from_authorized_user_file(str(path), scopes=[GMAIL_READONLY])
    creds.token = None  # never reuse the stored, broader access token
    (refresh or (lambda c: google_auth._refresh(c, "Run `jobpilot auth`.")))(creds)
    granted = set(getattr(creds, "granted_scopes", None) or [])
    if granted and granted != {GMAIL_READONLY}:
        raise JobPilotError(f"Google returned broader scopes than gmail.readonly: {sorted(granted)}")
    return creds
