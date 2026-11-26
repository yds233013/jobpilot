"""Unknown unknowns: a cheap model reviews traces no detector flagged.

1. Sample (deterministically) recent triage results and agent tasks that no finding
   points at.
2. Ask the review model, per trace: "Is anything surprising, wrong, or risky?"
   (``nothing`` or one sentence; structured output). Answers are stored per
   (trace, model, prompt version), so a rerun never pays twice for the same trace.
3. Cluster the non-``nothing`` sentences: TF-IDF + agglomerative clustering with a
   cosine distance threshold (deterministic).
4. One LLM call per cluster names it and says which known category (a detector, or an
   eval failure-taxonomy category) it matches, if any. A cluster that matches none is
   NEW. Everything is stored in ``monitor_clusters``.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from jobpilot.errors import LLMError, LLMUnavailableError
from jobpilot.llm import LLMClient, RoleConfig
from jobpilot.monitor import prompts
from jobpilot.monitor.store import MonitorStore, now_s

DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_EFFORT = "low"
DEFAULT_DISTANCE = 0.8  # cosine distance; average linkage
MAX_TRACE_CHARS = 9000
MAX_NAME_SENTENCES = 25
ROLE = "monitor"


def monitor_roles(model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT) -> dict:
    return {ROLE: RoleConfig(model, effort, 4000)}


@dataclass(frozen=True)
class Unit:
    unit: str  # triage:<id> | task:<task_key>
    message_id: str | None
    task_id: str | None


def _fence(text: str) -> str:
    return re.sub(r"(?i)(</?)(trace)\b", r"\1\2-text", text)


def eligible_units(conn: sqlite3.Connection, store: MonitorStore, since: datetime) -> list[Unit]:
    """Triage that called the LLM and finished agent tasks since ``since``, minus anything
    a finding (open, acked or promoted) points at."""
    flagged_msgs, flagged_tasks = store.flagged_units()
    units = []
    for r in conn.execute(
        """SELECT id, message_id FROM triage_results WHERE status != 'skipped'
           AND created_at >= ? ORDER BY id""",
        (now_s(since),),
    ):
        if r["message_id"] not in flagged_msgs:
            units.append(Unit(f"triage:{r['id']}", r["message_id"], None))
    for t in conn.execute(
        """SELECT task_key, message_id FROM agent_tasks WHERE updated_at >= ?
           AND state NOT IN ('pending', 'running') ORDER BY id""",
        (now_s(since),),
    ):
        if t["task_key"] not in flagged_tasks:
            units.append(Unit(f"task:{t['task_key']}", t["message_id"], t["task_key"]))
    return units


def sample_units(units: list[Unit], n: int, seed: int = 0) -> list[Unit]:
    """Deterministic: order by a hash of (seed, unit) and take the first n."""
    key = lambda u: hashlib.sha256(f"{seed}:{u.unit}".encode()).hexdigest()  # noqa: E731
    return sorted(units, key=key)[:n]


# -- trace rendering ------------------------------------------------------------------------


def _cached_message(conn, message_id: str | None):
    from jobpilot.mail.mime import parse_message

    if not message_id:
        return None
    row = conn.execute(
        "SELECT data FROM message_cache WHERE message_id = ? AND format = 'full'", (message_id,)
    ).fetchone()
    if row is None:
        return None
    try:
        return parse_message(json.loads(row[0]))
    except (ValueError, KeyError, TypeError):
        return None


def _email_block(conn, message_id: str | None, tz: ZoneInfo, max_chars: int = 3000) -> str:
    from jobpilot.agent.triage import render_email

    m = _cached_message(conn, message_id)
    if m is None:
        return "(email text not in the local cache)"
    return render_email(m, tz, max_chars)


def _clip(value, n: int) -> str:
    s = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    s = " ".join(s.split()) if len(s) > n else s
    return s if len(s) <= n else s[:n] + " [...]"


def render_triage(conn, triage_id: int, tz: ZoneInfo) -> str:
    t = conn.execute("SELECT * FROM triage_results WHERE id = ?", (triage_id,)).fetchone()
    lines = [
        f"Kind: triage of one inbound email ({t['source']})",
        f"Sender class: {t['sender_class']}; sender authentication: {t['sender_auth']}",
        "Email:",
        _email_block(conn, t["message_id"], tz),
        "",
        "Triage output:",
        f"  label={t['label']} company={t['company']} role={t['role']} "
        f"confidence={t['confidence']} action_needed={t['action_needed']}",
        f"  deadline={t['deadline']} interview_at={t['interview_at']}",
        f"  evidence={_clip(json.loads(t['evidence'] or '[]'), 600)}",
        f"  summary={t['summary']}",
        f"Evidence check: {t['status']}",
        f"Rules decision: {t['decision']} - {t['decision_reason']}",
    ]
    events = conn.execute(
        "SELECT event_type, summary FROM application_events WHERE triage_id = ? ORDER BY id",
        (triage_id,),
    ).fetchall()
    if events:
        lines.append(
            "Tracker writes: "
            + "; ".join(
                f"{e['event_type']}" + (f" ({e['summary']})" if e["summary"] else "")
                for e in events
            )
        )
    if t["application_id"]:
        a = conn.execute(
            "SELECT company, role, status FROM applications WHERE id = ?", (t["application_id"],)
        ).fetchone()
        if a:
            lines.append(f"Application now: {a['company']} / {a['role']} ({a['status']})")
    sugg = conn.execute(
        "SELECT kind, status, reason FROM suggestions WHERE triage_id = ?", (triage_id,)
    ).fetchall()
    for s in sugg:
        lines.append(f"Suggestion: {s['kind']} ({s['status']}): {s['reason']}")
    return "\n".join(lines)


def render_task(conn, task_key: str, tz: ZoneInfo) -> str:
    t = conn.execute("SELECT * FROM agent_tasks WHERE task_key = ?", (task_key,)).fetchone()
    a = conn.execute(
        "SELECT company, role, status FROM applications WHERE id = ?", (t["application_id"],)
    ).fetchone()
    lines = [
        f"Kind: drafting agent task ({t['kind']}); final state {t['state']} after "
        f"{t['attempts']} attempt(s); outcome: {t['outcome']}",
        f"Application: {a['company']} / {a['role']} ({a['status']})" if a else "",
        "Trigger email:",
        _email_block(conn, t["message_id"], tz, 2500),
        "",
        "Steps:",
    ]
    for st in conn.execute("SELECT * FROM agent_steps WHERE task_key = ? ORDER BY id", (task_key,)):
        payload = json.loads(st["payload"]) if st["payload"] else None
        if st["kind"] == "llm":
            text = (payload or {}).get("text") if isinstance(payload, dict) else None
            if text:
                lines.append(f"  #{st['step']} assistant: {_clip(text, 400)}")
        elif st["kind"] == "tool_call":
            n = 1500 if st["tool_name"] == "create_draft" else 400
            lines.append(f"  #{st['step']} call {st['tool_name']}: {_clip(payload, n)}")
        elif st["kind"] == "tool_result":
            mark = " ERROR" if st["is_error"] else ""
            lines.append(f"  #{st['step']} result{mark}: {_clip(payload, 500)}")
        elif st["kind"] == "stop":
            lines.append(f"  #{st['step']} stop: {_clip(payload, 200)}")
    return "\n".join(x for x in lines if x is not None)


def render_unit(conn, u: Unit, tz: ZoneInfo) -> str:
    kind, _, ident = u.unit.partition(":")
    text = render_triage(conn, int(ident), tz) if kind == "triage" else render_task(conn, ident, tz)
    if len(text) > MAX_TRACE_CHARS:
        text = text[:MAX_TRACE_CHARS] + "\n[... trace truncated ...]"
    return _fence(text)


# -- review + clustering --------------------------------------------------------------------


def is_nothing(answer: str) -> bool:
    return answer.strip().strip(".!\"'`").strip().lower() in ("nothing", "none", "")


def _parse(resp, key: str) -> dict:
    try:
        data = json.loads(resp.text)
    except ValueError as e:
        raise LLMError(f"monitor model output is not JSON: {e}") from e
    if not isinstance(data, dict) or key not in data:
        raise LLMError(f"monitor model output has no {key!r}")
    return data


def _tokens(text: str) -> list[str]:
    """Lower-cased words with a crude plural strip (times -> time, drafts -> draft)."""
    out = []
    for w in re.findall(r"[a-z0-9_]{2,}", text.lower()):
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def cluster_sentences(sentences: list[str], distance: float = DEFAULT_DISTANCE) -> list[list[int]]:
    """Indices grouped by TF-IDF + average-linkage agglomerative clustering on cosine
    distance; biggest cluster first, ties by first index. Deterministic."""
    if not sentences:
        return []
    if len(sentences) == 1:
        return [[0]]
    from sklearn.cluster import AgglomerativeClustering
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer

    vec = TfidfVectorizer(
        tokenizer=lambda s: [t for t in _tokens(s) if t not in ENGLISH_STOP_WORDS],
        lowercase=False,
        token_pattern=None,
        sublinear_tf=True,
    )
    try:
        x = vec.fit_transform(sentences).toarray()
    except ValueError:  # empty vocabulary (only stop words)
        return [[i] for i in range(len(sentences))]
    labels = AgglomerativeClustering(
        n_clusters=None, distance_threshold=distance, metric="cosine", linkage="average"
    ).fit_predict(x + 1e-12)  # an all-zero row has no cosine; nudge it
    groups: dict[int, list[int]] = {}
    for i, lab in enumerate(labels):
        groups.setdefault(int(lab), []).append(i)
    return sorted(groups.values(), key=lambda g: (-len(g), g[0]))


def known_categories(evals_db=None) -> dict[str, str]:
    """Detector names + descriptions, plus every eval failure-taxonomy category."""
    from jobpilot.monitor.detectors import DETECTORS, describe

    known = {name: describe(name) for name in DETECTORS}
    if evals_db is not None and evals_db.exists():
        conn = sqlite3.connect(f"file:{evals_db}?mode=ro", uri=True)
        try:
            for cat, desc in conn.execute(
                "SELECT category, description FROM eval_taxonomy ORDER BY id"
            ):
                known.setdefault(f"eval:{cat}", desc or "")
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    return known


@dataclass
class DiscoverResult:
    discover_id: str
    sampled: int
    llm_reviews: int
    reused_reviews: int
    flagged: int  # non-nothing answers
    clusters: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    cost_usd: float = 0.0


def discover(
    conn: sqlite3.Connection,
    llm: LLMClient,
    *,
    now: datetime,
    since: datetime,
    sample: int = 100,
    tz: ZoneInfo,
    seed: int = 0,
    distance: float = DEFAULT_DISTANCE,
    known: dict[str, str] | None = None,
) -> DiscoverResult:
    from jobpilot.agent.store import Store, new_run_id

    tracer = Store(conn)
    store = MonitorStore(conn)
    discover_id = f"discover-{new_run_id(now)}"
    tracer.start_run(discover_id, "monitor-discover", dry_run=False, at=now)
    llm.tracer, llm.run_id = tracer, discover_id
    model = llm.roles[ROLE].model
    known = known if known is not None else known_categories()
    units = sample_units(eligible_units(conn, store, since), sample, seed)
    res = DiscoverResult(discover_id, len(units), 0, 0, 0)
    answers: list[tuple[Unit, str]] = []
    status = "ok"
    try:
        for u in units:
            prev = store.review(u.unit, model, prompts.REVIEW_PROMPT_VERSION)
            if prev is not None:
                res.reused_reviews += 1
                answer = prev["answer"]
            else:
                try:
                    resp = llm.complete(
                        ROLE,
                        step=f"monitor:review:{u.unit}",
                        system_prompt=prompts.REVIEW_SYSTEM,
                        messages=[
                            {
                                "role": "user",
                                "content": prompts.review_turn(render_unit(conn, u, tz)),
                            }
                        ],
                        output_schema=prompts.REVIEW_SCHEMA,
                    )
                    answer = " ".join(str(_parse(resp, "answer")["answer"]).split())[:400]
                except LLMUnavailableError:
                    raise
                except LLMError as e:
                    res.errors.append(f"{u.unit}: {e}")
                    continue
                res.llm_reviews += 1
                store.save_review(
                    unit=u.unit,
                    model=model,
                    prompt_version=prompts.REVIEW_PROMPT_VERSION,
                    answer=answer,
                    is_nothing=is_nothing(answer),
                    llm_call_id=resp.call_id,
                    discover_id=discover_id,
                    at=now,
                )
            if not is_nothing(answer):
                answers.append((u, answer))
        res.flagged = len(answers)
        for group in cluster_sentences([a for _, a in answers], distance):
            members = [
                {
                    "unit": answers[i][0].unit,
                    "message_id": answers[i][0].message_id,
                    "task_id": answers[i][0].task_id,
                    "answer": answers[i][1],
                }
                for i in group
            ]
            sentences = [m["answer"] for m in members][:MAX_NAME_SENTENCES]
            try:
                resp = llm.complete(
                    ROLE,
                    step="monitor:name",
                    system_prompt=prompts.NAME_SYSTEM,
                    messages=[{"role": "user", "content": prompts.name_turn(sentences, known)}],
                    output_schema=prompts.NAME_SCHEMA,
                )
                data = _parse(resp, "name")
                name = " ".join(str(data.get("name") or "").split())[:80] or sentences[0][:80]
                desc = " ".join(str(data.get("description") or "").split())[:300]
                matched = str(data.get("matches") or "").strip()
            except LLMUnavailableError:
                raise
            except LLMError as e:
                res.errors.append(f"naming a cluster: {e}")
                name, desc, matched = sentences[0][:80], "(not named: the naming call failed)", ""
            matched = matched if matched in known else None  # anything else counts as none
            cid = store.add_cluster(
                discover_id=discover_id,
                name=name,
                description=desc,
                members=members,
                matched=matched,
                is_new=matched is None,
                at=now,
            )
            res.clusters.append(
                {
                    "id": cid,
                    "name": name,
                    "description": desc,
                    "size": len(members),
                    "matched": matched,
                    "is_new": matched is None,
                    "members": members,
                }
            )
    except LLMUnavailableError as e:
        status = "partial"
        res.errors.append(f"LLM unavailable, stopped: {e}")
    finally:
        res.cost_usd = tracer.run_cost(discover_id)
        tracer.finish_run(
            discover_id,
            status if not res.errors else "partial",
            {
                "sampled": res.sampled,
                "llm_reviews": res.llm_reviews,
                "reused": res.reused_reviews,
                "flagged": res.flagged,
                "clusters": len(res.clusters),
                "errors": res.errors,
            },
            at=now,
        )
    return res
