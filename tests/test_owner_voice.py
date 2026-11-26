"""Owner-voice post-training: extraction, data, proxy, A/B, spend gate. Synthetic mail only."""

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from jobpilot.errors import JobPilotError
from jobpilot.evals.owner_voice import ab, dataset, extract, generate, pipeline, proxy, synth
from jobpilot.mail.fake import FakeMailProvider, _message_from_dict
from jobpilot.mail.models import Message, Thread

OWNER = synth.OWNER


@pytest.fixture
def vhome(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_VOICE_HOME", str(tmp_path / "voice"))
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path / "jp"))
    for k in ("JOBPILOT_HOSTED", "JOBPILOT_DATA"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path / "voice"


def _m(i, frm, body, *, thread="t1", labels=("SENT",), subject="ML engineer role", hours=0,
       name=""):
    return _message_from_dict({"id": f"x{i}", "thread_id": thread, "from_email": frm,
                               "from_name": name, "to": ["dana@acme.example"],
                               "subject": subject, "body": body, "labels": list(labels),
                               "date": (datetime(2026, 1, 5, tzinfo=UTC)
                                        + timedelta(hours=hours)).isoformat()})


# -- cleaning ------------------------------------------------------------------------------------


def test_clean_body_strips_signature_mobile_and_forward_but_keeps_the_signoff():
    body = "hey dana,\n\nthursday works — see you then.\n\nthanks,\nsam" + synth.SIGNATURE
    assert extract.clean_body(body, owner_names=[synth.OWNER_NAME]) == \
        "hey dana,\n\nthursday works — see you then.\n\nthanks,\nsam"
    assert "iPhone" not in extract.clean_body("sure, tuesday at 2 works for me\n\nSent from my iPhone")
    fwd = "fwd — thought of you for this role\n\n---------- Forwarded message ---------\nFrom: x"
    assert extract.clean_body(fwd) == "fwd — thought of you for this role"
    assert extract.clean_body("---------- Forwarded message ---------\nFrom: x\nhi") is None
    inline = "> q1\nyes\n> q2\nno\n> q3\nmaybe"
    assert extract.clean_body(inline) is None
    assert extract.clean_body("ok thanks") is None  # too short to carry a voice


def test_rows_from_thread_keeps_only_owner_sent_mail_with_intent_and_context():
    msgs = [_m(1, OWNER, "hi dana — i'm sam, reaching out about the ML role at acme."),
            _m(2, OWNER, "bumping this one in case it got buried — still keen.", hours=48),
            _m(3, "dana@acme.example", "Hi Sam, happy to chat. When are you free?", hours=50,
               labels=("INBOX",), name="Dana Lee"),
            _m(4, OWNER, "thursday at 2pm works for me — thanks dana.\n\nOn Mon, Dana wrote:\n> Hi",
               hours=52),
            _m(5, OWNER, "Sam Rivera has accepted this invitation.", hours=53,
               subject="Accepted: Call with Acme"),
            _m(6, OWNER, "half written draft not sent yet", hours=54, labels=("DRAFT",))]
    rows = extract.rows_from_thread(Thread("t1", msgs), {OWNER})
    assert [r.intent for r in rows] == ["cold_outreach", "follow_up", "reply"]
    assert rows[2].context.startswith("Hi Sam, happy to chat") and rows[2].to_name == "Dana"
    assert "Dana wrote" not in rows[2].text and rows[0].context == ""


def test_dedupe_collapses_template_blasts_and_split_is_by_thread():
    a = "hi Dana — i saw the ML role at Acme Robotics and wanted to reach out. i built an eval " \
        "harness for agents last year. any chance you'd have 15 minutes next week? thanks, sam"
    b = a.replace("Dana", "Priya").replace("Acme Robotics", "Northwind")
    rows = [extract.VoiceRow("1", "t1", "cold_outreach", "s", "Dana", "", a, "2026-01-01"),
            extract.VoiceRow("2", "t2", "cold_outreach", "s", "Priya", "", b, "2026-01-02"),
            extract.VoiceRow("3", "t3", "cold_outreach", "s", "Ann", "", a, "2026-01-03")]
    kept, d = extract.dedupe(rows)
    assert [r.id for r in kept] == ["1"] and d["exact_duplicates"] + d["near_duplicates"] == 2
    assert extract.split_of("t9") == extract.split_of("t9")
    shares = [extract.split_of(f"t{i}") for i in range(2000)]
    assert 0.75 < shares.count("train") / 2000 < 0.85


def test_extract_end_to_end_on_the_synthetic_mailbox():
    msgs, _ = synth.mailbox(300)
    mail = FakeMailProvider([_message_from_dict(m) for m in msgs])
    parts, funnel = extract.extract(mail, [OWNER], owner_names=[synth.OWNER_NAME],
                                    max_messages=len(msgs))
    assert funnel["overlap"] == {"threads_in_two_splits": 0, "near_duplicate_texts": 0}
    assert funnel["final"] == sum(len(v) for v in parts.values()) > 100
    for rows in parts.values():
        for r in rows:
            assert not any(s in r.text for s in ("iPhone", "555-0137", "rivera.example",
                                                 "Forwarded", "wrote:", "accepted this"))
            assert not any(ln.startswith(">") for ln in r.text.split("\n"))
    ids = [r.id for rows in parts.values() for r in rows]
    assert len(ids) == len(set(ids))


def test_keyword_brief_drops_greeting_signoff_and_style_words():
    t = "hey dana,\n\nhappy to — thursday at 2pm works. no worries if not.\n\nthanks,\nsam"
    brief = dataset.keyword_brief(t)
    assert "thursday" in brief and "2pm" in brief
    for w in ("hey", "happy", "worries", "thanks", "sam", "dana,"):
        assert w not in brief.split()


# -- safety: where data goes, consent ----------------------------------------------------------


def test_data_home_is_private_and_refuses_jobpilot_home_and_hosted(vhome, monkeypatch, tmp_path):
    h = pipeline.data_home("synthetic")
    assert h == vhome / "synthetic" and oct(os.stat(vhome).st_mode)[-3:] == "700"
    assert (vhome / ".gitignore").read_text().split()[-1] == "*"
    monkeypatch.setenv("JOBPILOT_VOICE_HOME", str(tmp_path / "jp" / "voice"))
    with pytest.raises(JobPilotError, match="refusing"):
        pipeline.data_home("real")
    monkeypatch.setenv("JOBPILOT_VOICE_HOME", str(vhome))
    monkeypatch.setenv("JOBPILOT_HOSTED", "1")
    with pytest.raises(JobPilotError, match="hosted"):
        pipeline.data_home("real")


def test_real_build_needs_the_consent_phrase_and_never_reads_mail_without_it(vhome):
    class Boom:
        def search(self, *a, **k):
            raise AssertionError("mail was read without consent")

    with pytest.raises(JobPilotError, match="voice data approved"):
        pipeline.build_real(pipeline.data_home("real"), Boom(), [OWNER], owner_names=[],
                            consent="yes")


def test_cli_extract_refuses_without_consent_before_any_gmail_call(vhome, monkeypatch):
    from jobpilot import google_auth
    from jobpilot.cli import app

    monkeypatch.setattr(google_auth, "load_credentials",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("auth touched")))
    r = CliRunner().invoke(app, ["eval", "voice", "extract"])
    assert r.exit_code == 1 and "voice data approved" in r.output


def test_synthetic_build_writes_splits_prefs_and_private_files(vhome):
    h = pipeline.data_home("synthetic")
    f = pipeline.build_synthetic(h, 200)
    assert f["overlap"]["threads_in_two_splits"] == 0
    rows = dataset.read_jsonl(h / "sft" / "train.jsonl")
    assert rows and [m["role"] for m in rows[0]["messages"]] == ["system", "user", "assistant"]
    p = dataset.read_jsonl(h / "prefs" / "train.jsonl")[0]
    assert "hope this email finds you well" in p["rejected"].lower()
    assert "hope this email" not in p["chosen"].lower()
    for path in [h / "build.json", h / "rows-train.jsonl", h / "sft" / "train.jsonl"]:
        assert oct(os.stat(path).st_mode)[-3:] == "600"


def test_pairs_from_outcomes_reads_edits_only_and_never_writes(tmp_path):
    db = tmp_path / "jobpilot.db"
    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE monitor_draft_outcomes (thread_id TEXT, sent_message_id TEXT,
                    outcome TEXT, draft_body TEXT, sent_body TEXT)""")
    draft = "Dear Dana,\n\nI hope this email finds you well! I am available Thursday at 2pm."
    rows = [("t1", "s1", "sent", draft, "hey dana,\n\nthursday at 2pm works — see you then.\n\nsam"),
            ("t2", "s2", "sent", draft, draft),  # sent as-is: no preference signal
            ("t3", "s3", "sent", draft, "totally unrelated note about the weekend plans and a "
                                        "dinner reservation for six people on saturday"),
            ("t4", "s4", "pending", draft, None)]
    conn.executemany("INSERT INTO monitor_draft_outcomes VALUES (?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    before = db.stat().st_mtime_ns
    pairs, stats = dataset.pairs_from_outcomes(db)
    assert [p["id"] for p in pairs] == ["s1"] and pairs[0]["rejected"] == draft
    assert stats == {"outcomes_table": True, "sent": 3, "sent_unchanged": 1,
                     "rewritten_entirely": 1, "pairs": 1}
    assert db.stat().st_mtime_ns == before


# -- proxy -------------------------------------------------------------------------------------


def test_proxy_scores_the_owner_closer_than_the_generic_register():
    import random

    rng = random.Random(1)
    facts = [synth._facts(rng) for _ in range(40)]
    owner = [synth.owner_text("cold", f, rng) for f in facts]
    style = proxy.OwnerStyle(owner[:30])
    ref = owner[30]
    mine = style.score(owner[31], ref)
    generic = style.score(synth.generic_text("cold", facts[30], rng), ref)
    assert mine["style_distance"] < generic["style_distance"]
    assert generic["ai_isms"] > 0 == mine["ai_isms"]
    assert mine["greeting_match"] == 1.0 and generic["greeting_match"] == 0.0


# -- the blind A/B -----------------------------------------------------------------------------


def test_binomial_p():
    assert ab.binom_two_sided(0, 5) == pytest.approx(0.0625)
    assert ab.binom_two_sided(5, 10) == 1.0
    assert ab.binom_two_sided(9, 10) == pytest.approx(22 / 1024)


def _ab_home(tmp_path):
    items = [{"id": f"i{k}", "intent": "reply", "subject": "s", "to_name": "Dana",
              "context": "Hi Sam", "text": f"owner {k}"} for k in range(6)]
    drafts = {"owner": {i["id"]: i["text"] for i in items},
              "student": {i["id"]: f"student {i['id']}" for i in items},
              "claude-voiceprompt": {i["id"]: f"claude {i['id']}" for i in items}}
    return items, drafts


def test_ab_hides_sources_shuffles_sides_records_and_resumes(tmp_path):
    items, drafts = _ab_home(tmp_path)
    trials = ab.make_trials(tmp_path, items, drafts, pairings=(("student", "claude-voiceprompt"),))
    assert len(trials) == 6 and {t["a"] for t in trials} == {"student", "claude-voiceprompt"}
    shown = []
    answers = iter(["x", "a", "b", "t", "q"])  # an invalid answer is asked again
    n = ab.run_session(tmp_path, {i["id"]: i for i in items}, drafts, ask=lambda q: next(answers),
                       show=shown.append)
    assert n == 3
    text = "\n".join(shown)
    assert "student" in text and "claude" in text  # the emails' own text, by construction here
    assert "claude-voiceprompt" not in text and "pairing" not in text  # never the source labels
    # resume: the 3 answered trials are not asked again
    answers = iter(["a", "a", "a"])
    assert ab.run_session(tmp_path, {i["id"]: i for i in items}, drafts,
                          ask=lambda q: next(answers), show=lambda s: None) == 3
    js = dataset.read_jsonl(tmp_path / "ab" / "judgments.jsonl")
    assert len(js) == 6 and len({j["trial"] for j in js}) == 6
    rep = ab.report(tmp_path)["student|claude-voiceprompt"]
    assert rep["decided"] == 5 and rep["ties"] == 1 and rep["trials"] == 6
    assert 0 <= rep["ci95"][0] <= rep["win_rate"] <= rep["ci95"][1] <= 1


def test_voice_ab_cli_report_only(vhome):
    from jobpilot.cli import app

    h = pipeline.data_home("synthetic")
    items, drafts = _ab_home(h)
    dataset.write_jsonl(h / "rows-test.jsonl", items)
    for s, d in drafts.items():
        dataset.write_jsonl(h / f"gen-{s}.jsonl", [{"id": k, "text": v} for k, v in d.items()])
    ab.make_trials(h, items, drafts)
    r = CliRunner().invoke(app, ["eval", "voice-ab", "--report"])
    assert r.exit_code == 0, r.output
    out = " ".join(r.output.split())
    assert "fine-tuned model (SFT) vs Claude with your examples: first wins 0/0" in out
    assert "Too few answers" in out


# -- spend gate --------------------------------------------------------------------------------


def test_claude_drafts_need_a_cap_and_are_metered(vhome, monkeypatch):
    h = pipeline.data_home("synthetic")
    rows = [{"id": f"i{k}", "intent": "reply", "subject": "s", "to_name": "D", "context": "",
             "brief": "thursday 2pm", "text": "hey d, thursday works. sam"} for k in range(3)]
    with pytest.raises(ValueError, match="approved cap"):
        generate.claude(h, rows, rows, cap_usd=0)
    calls = []

    def fake(req):
        calls.append(req)
        return {"model": req["model"], "content": [{"type": "text", "text": "hey d — sure.\n\nsam"}],
                "usage": {"input_tokens": 1000, "output_tokens": 50}}

    monkeypatch.setattr(generate, "TRANSPORT", fake)
    out = generate.claude(h, rows, rows, cap_usd=1.0)
    assert out["calls"] == 3 and out["cost_usd"] > 0 and out["stopped"] is None
    ledger = json.loads((vhome / "spend.json").read_text())
    assert ledger["by_step"]["voice-claude-drafts"] == pytest.approx(out["cost_usd"])
    assert "Real emails I wrote" in calls[0]["system"]
    # a tiny cap stops before the call that could exceed it
    (h / "gen-claude-voiceprompt.jsonl").unlink()
    stopped = generate.claude(h, rows, rows, cap_usd=out["cost_usd"] + 0.0001)
    assert stopped["stopped"] and stopped["calls"] == 0


def test_voice_prompt_uses_same_intent_examples_first():
    train = [{"intent": "reply", "text": f"reply {k}"} for k in range(3)] + \
            [{"intent": "cold_outreach", "text": f"cold {k}"} for k in range(10)]
    s = generate.voice_system(train, "reply", k=5)
    assert all(f"reply {k}" in s for k in range(3)) and s.count("<example>") == 5


# -- ORPO (only where the darwin finetune group is installed) ----------------------------------


def test_orpo_loss_prefers_the_chosen_side():
    mx = pytest.importorskip("mlx.core")
    nn = pytest.importorskip("mlx.nn")
    from jobpilot.evals.owner_voice import train

    class Tiny(nn.Module):
        def __init__(self):
            super().__init__()
            self.emb = nn.Embedding(8, 8)
            self.out = nn.Linear(8, 8)

        def __call__(self, x):
            return self.out(self.emb(x))

    mx.random.seed(0)
    model = Tiny()
    data = [([1, 2, 3, 4, 4, 4], 3, [1, 2, 3, 5, 5, 5], 3)] * 4
    batches = list(train.iterate_pairs(data, 2, 64, loop=False, seed=0))
    assert len(batches) == 2 and batches[0][0].shape[0] == 2
    loss = train.orpo_loss_fn(0.5)
    before = loss(model, *batches[0])[0].item()
    optim = pytest.importorskip("mlx.optimizers")

    opt = optim.Adam(learning_rate=0.05)
    vg = nn.value_and_grad(model, lambda m, *b: loss(m, *b)[0])
    for _ in range(30):
        _, g = vg(model, *batches[0])
        opt.update(model, g)
    after = loss(model, *batches[0])[0].item()
    lc, _, _ = train._seq_logp(model, batches[0][0], batches[0][1])
    lr, _, _ = train._seq_logp(model, batches[0][2], batches[0][3])
    assert after < before and (lc > lr).all().item()


def test_report_says_no_human_judgments_and_labels_the_proxy(vhome):
    from jobpilot.evals.owner_voice import report

    h = pipeline.data_home("synthetic")
    pipeline.build_synthetic(h, 120)
    test = dataset.read_jsonl(h / "rows-test.jsonl")
    generate.owner_file(h, test)
    dataset.write_jsonl(h / "gen-student.jsonl", [{"id": r["id"], "text": r["text"] + " ok"}
                                                  for r in test])
    dataset.write_jsonl(h / "gen-base-voiceprompt.jsonl",
                        [{"id": r["id"], "text": "Dear X,\n\nI hope this email finds you well!"}
                         for r in test])
    px = pipeline.score_proxy(h)
    assert set(px["systems"]) == {"student", "base-voiceprompt", "owner-other-email"}
    md = report.write_report(h).read_text()
    assert "SYNTHETIC mail" in md and "0 human judgments" in md and "NOT the verdict" in md
    assert oct(os.stat(h / "report.md").st_mode)[-3:] == "600"


def test_clean_body_cuts_wrapped_attributions_and_tracker_footers():
    wrapped = ("sounds good, thursday works for me.\n\nBest,\nSam\n\nOn Mon, Oct 12, 2026 at "
               "9:41 AM Dana Lee <dana@acme.example>\nwrote:")
    assert extract.clean_body(wrapped) == "sounds good, thursday works for me.\n\nBest,\nSam"
    tracked = ("attached is my resume, thanks for the chat today.\n\nSam\n[image: Mailtrack]\n"
               "Sender notified by Mailtrack 10/12/26, 10:41:22 AM")
    assert extract.clean_body(tracked) == "attached is my resume, thanks for the chat today.\n\nSam"
    keep = "I sent via email the forms you asked for yesterday, thanks again"
    assert extract.clean_body(keep) == keep


def test_reclean_is_a_tail_cut_and_resplits(vhome):
    h = pipeline.data_home("synthetic")
    pipeline.build_synthetic(h, 120)
    rows = dataset.read_jsonl(h / "rows-train.jsonl")
    rows[0]["text"] += "\n\nSender notified by Mailtrack 10/12/26, 10:41:22 AM"
    dataset.write_jsonl(h / "rows-train.jsonl", rows)
    out = pipeline.reclean(h, [synth.OWNER_NAME])
    assert out["overlap"]["threads_in_two_splits"] == 0
    texts = [r["text"] for n in ("train", "valid", "test")
             for r in dataset.read_jsonl(h / f"rows-{n}.jsonl")]
    assert not any("Mailtrack" in t for t in texts)


def test_fit_to_length_drops_rows_whose_prompt_fills_the_window(vhome):
    from jobpilot.evals.owner_voice import train

    h = pipeline.data_home("synthetic")
    rows = [dataset.sft_example({"intent": "reply", "subject": "s", "to_name": "D",
                                 "context": "x " * n, "brief": "b", "text": "ok then"})
            for n in (10, 2000)]
    (h / "sft").mkdir(parents=True, exist_ok=True)
    for name in ("train", "valid", "test"):
        dataset.write_jsonl(h / "sft" / f"{name}.jsonl", rows)

    class Tok:  # one token per word
        def apply_chat_template(self, msgs, **k):
            return {"input_ids": " ".join(m["content"] for m in msgs).split()}

    stats = train.fit_to_length(h, Tok())
    assert stats["train"] == {"kept": 1, "dropped_long_prompt": 1}
    assert len(dataset.read_jsonl(h / "sft-fit" / "train.jsonl")) == 1


def _four_way(n=12):
    items = [{"id": f"i{k}", "intent": "reply", "subject": "s", "to_name": "D", "context": "",
              "text": f"owner {k}"} for k in range(n)]
    drafts = {s: {i["id"]: f"{s} {i['id']}" for i in items}
              for s in ("student", "student-orpo", "claude-voiceprompt")}
    drafts["owner"] = {i["id"]: i["text"] for i in items}
    return items, drafts


def test_short_session_prefix_is_balanced_and_seeded(tmp_path):
    from collections import Counter

    items, drafts = _four_way()
    drafts["base-voiceprompt"] = {i["id"]: f"base {i['id']}" for i in items}  # extras go last
    trials = ab.make_trials(tmp_path, items, drafts)
    first = trials[: ab.SESSION]
    assert Counter(t["pairing"] for t in first) == {f"{x}|{y}": 4 for x, y in ab.CORE}
    for r in range(4):  # each round of 6 uses 6 different situations
        assert len({t["item"] for t in first[6 * r: 6 * r + 6]}) == 6
    shown = Counter(s for t in first for s in (t["a"], t["b"]))
    assert set(shown) == {"student", "student-orpo", "claude-voiceprompt", "owner"}
    assert max(shown.values()) - min(shown.values()) == 0
    again = ab.make_trials(tmp_path / "other", items, drafts)
    assert [(t["item"], t["a"]) for t in again] == [(t["item"], t["a"]) for t in trials]


def test_trials_rebuilt_when_new_drafts_arrive_but_never_after_answers(tmp_path):
    items, drafts = _four_way()
    no_orpo = {k: v for k, v in drafts.items() if k != "student-orpo"}
    t1 = ab.make_trials(tmp_path, items, no_orpo)
    assert not any("orpo" in t["pairing"] for t in t1)
    t2 = ab.make_trials(tmp_path, items, drafts)  # ORPO drafts arrived, nothing answered
    assert any("orpo" in t["pairing"] for t in t2)
    answers = iter(["a"])
    ab.run_session(tmp_path, {i["id"]: i for i in items}, drafts, ask=lambda q: next(answers),
                   show=lambda s: None, limit=1)
    drafts["base-voiceprompt"] = {i["id"]: "base" for i in items}
    assert ab.make_trials(tmp_path, items, drafts) == dataset.read_jsonl(tmp_path / "ab" / "trials.jsonl")
    assert not any("base" in t["pairing"] for t in dataset.read_jsonl(tmp_path / "ab" / "trials.jsonl"))


def test_verdict_lines():
    from jobpilot.evals.trust import wilson

    def r(w, n):
        return {"wins": w, "decided": n, "win_rate": w / n if n else None, "ci95": list(wilson(w, n))}

    assert ab.verdict({"student|claude-voiceprompt": r(2, 3)}).startswith("Too few")
    # one short session: 4 + 4 decided pairs against Claude, pooled
    v = ab.verdict({"student|claude-voiceprompt": r(4, 4), "student-orpo|claude-voiceprompt": r(4, 4),
                    "owner|student": r(3, 4)})
    assert "a fine-tuned model sounds more like you than Claude (8/8" in v and "not independent" in v
    assert "real email" not in v  # 4 owner trials: too few to quote
    v = ab.verdict({"student|claude-voiceprompt": r(4, 8), "owner|student": r(6, 8)})
    assert "picked over your real email 2/8 times (95% CI" in v
    assert "Claude sounds more like you" in ab.verdict({"student-orpo|claude-voiceprompt": r(1, 12)})
    assert "no clear winner" in ab.verdict({"student|claude-voiceprompt": r(5, 10)})


def test_voice_ab_cli_defaults_to_a_short_session_and_prints_a_verdict(vhome):
    from jobpilot.cli import app

    h = pipeline.data_home("real")
    items, drafts = _four_way(20)
    dataset.write_jsonl(h / "rows-test.jsonl", items)
    for s, d in drafts.items():
        dataset.write_jsonl(h / f"gen-{s}.jsonl", [{"id": k, "text": v} for k, v in d.items()])
    r = CliRunner().invoke(app, ["eval", "voice-ab", "--data", "real"], input="a\n" * 60)
    assert r.exit_code == 0, r.output
    assert "24 answers saved" in r.output and ("Verdict" in r.output or "Too few" in r.output)
    assert len(dataset.read_jsonl(h / "ab" / "judgments.jsonl")) == 24
    r2 = CliRunner().invoke(app, ["eval", "voice-ab", "--data", "real", "--limit", "3"],
                            input="b\n" * 5)
    assert "3 answers saved" in r2.output
    assert len(dataset.read_jsonl(h / "ab" / "judgments.jsonl")) == 27


def test_ab_refuses_to_freeze_a_half_generated_system_into_the_queue(tmp_path):
    items, drafts = _four_way(20)
    drafts["student-orpo"] = dict(list(drafts["student-orpo"].items())[:5])  # still generating
    with pytest.raises(ValueError, match="student-orpo 5/20"):
        ab.make_trials(tmp_path, items, drafts)
    assert not (tmp_path / "ab" / "trials.jsonl").exists()


def test_claude_on_real_mail_needs_the_separate_api_consent(vhome, monkeypatch):
    from jobpilot.cli import app

    h = pipeline.data_home("real")
    rows = [{"id": "i1", "intent": "reply", "subject": "s", "to_name": "D", "context": "",
             "brief": "b", "text": "t t t t"}]
    dataset.write_jsonl(h / "rows-test.jsonl", rows)
    dataset.write_jsonl(h / "rows-train.jsonl", rows)
    monkeypatch.setattr(generate, "TRANSPORT", lambda req: (_ for _ in ()).throw(
        AssertionError("API called without consent")))
    r = CliRunner().invoke(app, ["eval", "voice", "generate", "--data", "real", "--systems",
                                 "claude-voiceprompt", "--cap", "1"])
    assert r.exit_code == 1 and "send samples to Anthropic" in " ".join(r.output.split())
    calls = []
    monkeypatch.setattr(generate, "TRANSPORT", lambda req: calls.append(req) or {
        "model": req["model"], "content": [{"type": "text", "text": "hi"}],
        "usage": {"input_tokens": 10, "output_tokens": 5}})
    r = CliRunner().invoke(app, ["eval", "voice", "generate", "--data", "real", "--systems",
                                 "claude-voiceprompt", "--cap", "1", "--api-consent",
                                 "send samples to Anthropic"])
    assert r.exit_code == 0, r.output
    assert len(calls) == 1
    sent = dataset.read_jsonl(h / "api_sends.jsonl")
    assert sent[0]["requests"] == 1 and "training emails" in sent[0]["per_request"]


def test_readonly_credentials_narrow_scope_in_memory_and_never_write(tmp_path):
    from types import SimpleNamespace

    tok = tmp_path / "token.json"
    tok.write_text(json.dumps({"client_id": "c", "client_secret": "s", "refresh_token": "r",
                               "token": "broad-old-token", "scopes": ["https://mail.google.com/"]}))
    before = tok.read_bytes()
    cfg = SimpleNamespace(token_path=tok, hosted_mode=False)
    seen = {}

    def fake_refresh(c):
        seen["token_before"], seen["scopes"] = c.token, c.scopes
        c.token, c._granted_scopes = "narrow", [pipeline.GMAIL_READONLY]

    c = pipeline.readonly_credentials(cfg, refresh=fake_refresh)
    assert seen == {"token_before": None, "scopes": [pipeline.GMAIL_READONLY]}
    assert c.token == "narrow" and tok.read_bytes() == before

    def broad(c):
        c.token, c._granted_scopes = "x", [pipeline.GMAIL_READONLY, "https://mail.google.com/"]

    with pytest.raises(JobPilotError, match="broader"):
        pipeline.readonly_credentials(cfg, refresh=broad)


def test_orpo_loss_matches_a_hand_computation():
    mx = pytest.importorskip("mlx.core")
    import math

    import numpy as np

    from jobpilot.evals.owner_voice import train

    V = 4
    rng = np.random.default_rng(0)
    logits = rng.normal(size=(1, 4, V)).astype(np.float32)

    def model(x):  # fixed logits, whatever the input: 1 sequence of 5 tokens -> 4 steps
        return mx.array(np.repeat(logits, x.shape[0], axis=0))

    chosen = mx.array([[0, 1, 2, 3, 1]])
    rejected = mx.array([[0, 1, 3, 0, 2]])
    lengths = mx.array([[2, 5]])  # answer = target steps 2..4 (tokens at positions 2, 3, 4)

    def logp(seq):
        out = []
        for t in range(1, 4):  # target step s = t + 1 in 2..4 -> logits row t
            row = logits[0, t]
            lse = math.log(sum(math.exp(v) for v in row))
            out.append(row[seq[t + 1]] - lse)
        return out

    lc, lr = logp([0, 1, 2, 3, 1]), logp([0, 1, 3, 0, 2])
    mc, mr = sum(lc) / 3, sum(lr) / 3
    odds = (mc - math.log1p(-math.exp(mc))) - (mr - math.log1p(-math.exp(mr)))
    lam = 0.5
    hand = -sum(lc) / 3 + lam * -math.log(1 / (1 + math.exp(-odds)))
    got, ntok = train.orpo_loss_fn(lam)(model, chosen, lengths, rejected, lengths)
    assert ntok.item() == 3
    assert got.item() == pytest.approx(hand, rel=1e-4)


def test_prefacc_caveats_state_construction_and_mcnemar():
    from jobpilot.evals.owner_voice import report

    def pa(hits):
        return {"k": sum(hits), "n": len(hits), "rate": sum(hits) / len(hits), "ci95": [0, 1],
                "split": "valid", "rejected_source": ["base_draft"], "hits": hits}

    r = {"orpo": {"iters": 30}, "prefacc": {"base (valid pairs)": pa([0] * 14),
                                            "sft (valid pairs)": pa([1] * 8 + [0] * 6),
                                            "orpo (valid pairs)": pa([1] * 14)}}
    text = "\n".join(report.prefacc_caveats(r))
    assert "ORPO's validation set" in text and "by construction" in text
    assert "McNemar p = 0.031" in text and "does NOT show" in text
