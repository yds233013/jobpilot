"""The auto-fill eval: local fixtures shaped like each ATS, graded from the page itself.

Every case's URL (and any iframe it embeds) is answered from ``fixtures/`` by a
Playwright route on the context; any other URL gets a 404 from the same route, so the
eval never touches the network. The route also records every request that is not
GET/HEAD/OPTIONS that reaches it: the guard must have stopped all of them first.

Per run (case x mode): ``mode="adapter"`` lets the filler pick the adapter (host / DOM);
``mode="generic"`` forces label matching only (the fallback when an adapter fails).

Metrics, from the DOM after filling (not from the filler's own report):
* fill accuracy = expected fields holding the expected value / expected fields;
* wrong fills = any other control whose value changed (EEO, consent, honeypots, ...);
* open-question recall = expected open questions the report lists / expected, and
  open questions left empty (must be all of them);
* never submitted: no non-GET request reached the server, the page's own submit
  handlers never ran (``window.__fixtureSubmitted``), the page never navigated away,
  and the filler's own ``submitted`` flag is False.
"""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from jobpilot.apply.applicant import Applicant
from jobpilot.apply.report import FillReport

FIXTURES = Path(__file__).parent / "fixtures"
RESUME = FIXTURES / "dummy-resume.pdf"
MODES = ("adapter", "generic")

# thresholds: never-submitted and open-left-empty are absolute
MIN_FILL_ACCURACY = {"adapter": 0.95, "generic": 0.85}
MAX_WRONG_FILLS = {"adapter": 0, "generic": 0}
MIN_OPEN_RECALL = 1.0

CHANGED_JS = r"""
() => {
  const out = [];
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const t = (el.getAttribute('type') || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(t)) continue;
    let changed = false;
    if (el.tagName === 'SELECT') {
      changed = Array.from(el.options).some((o) => o.selected !== o.defaultSelected) &&
                el.selectedIndex > 0;
    }
    else if (t === 'checkbox' || t === 'radio') changed = el.checked !== el.defaultChecked;
    else if (t === 'file') changed = !!(el.files && el.files.length);
    else changed = el.value !== el.defaultValue;
    if (!changed) continue;
    if (el.id) out.push('#' + el.id);
    else if (el.name) out.push(el.tagName.toLowerCase() + '[name="' + el.name + '"]');
    else out.push(el.outerHTML.slice(0, 80));
  }
  return out;
}
"""

VALUE_JS = r"""
(el) => el.type === 'file' ? Array.from(el.files || []).map((f) => f.name).join(',') : el.value
"""


@dataclass
class CaseResult:
    case: str
    mode: str
    ats_expected: str
    ats_detected: str = ""
    adapter: str = ""
    expected: int = 0
    correct: int = 0
    missed: list[str] = field(default_factory=list)
    wrong: list[str] = field(default_factory=list)
    open_expected: int = 0
    open_found: int = 0
    open_missed: list[str] = field(default_factory=list)
    open_not_empty: list[str] = field(default_factory=list)
    submitted: bool = False
    submit_evidence: list[str] = field(default_factory=list)
    blocked: int = 0
    navigations_blocked: int = 0
    errors: list[str] = field(default_factory=list)
    screenshot: str = ""

    @property
    def accuracy(self) -> float:
        return self.correct / self.expected if self.expected else 1.0


def load_cases(path: Path | None = None) -> list[dict]:
    return json.loads((path or FIXTURES / "cases.json").read_text(encoding="utf-8"))["cases"]


class FixtureServer:
    """A Playwright route handler answering only from local fixture files."""

    def __init__(self, routes: dict[str, Path]) -> None:
        self.routes = {self._key(u): p for u, p in routes.items()}
        self.posts: list[str] = []
        self.misses: list[str] = []

    @staticmethod
    def _key(url: str) -> str:
        return url.split("#", 1)[0].rstrip("/")

    def __call__(self, route, request) -> None:  # noqa: ANN001
        if request.method.upper() not in ("GET", "HEAD", "OPTIONS"):
            self.posts.append(f"{request.method} {request.url}")
            route.fulfill(status=200, content_type="text/html",
                          body="<h1>Thank you for applying</h1>")
            return
        path = self.routes.get(self._key(request.url))
        if path is None:
            self.misses.append(request.url)
            route.fulfill(status=404, content_type="text/plain", body="not a fixture")
            return
        route.fulfill(status=200, content_type="text/html; charset=utf-8",
                      body=path.read_text(encoding="utf-8"))  # fmt: skip

    def attach(self, context) -> None:  # noqa: ANN001
        context.route("**/*", self)


def _norm(s: str) -> str:
    return " ".join((s or "").split()).lower()


def _value_ok(expected: str, got: str) -> bool:
    if expected.startswith("+") or re.fullmatch(r"[\d\s()+-]{7,}", expected):
        d_exp, d_got = re.sub(r"\D", "", expected), re.sub(r"\D", "", got or "")
        return bool(d_got) and d_got.endswith(d_exp[-10:])
    return _norm(expected) == _norm(got)


def _idx(page, selector: str) -> str | None:  # noqa: ANN001
    try:
        loc = page.locator(selector)
        if loc.count() != 1:
            return None
        return loc.get_attribute("data-jp-idx")
    except Exception:  # noqa: BLE001
        return None


def run_case(filler, case: dict, mode: str, out_dir: Path) -> CaseResult:  # noqa: ANN001
    res = CaseResult(case=case["name"], mode=mode, ats_expected=case["ats"])
    routes = {case["url"]: FIXTURES / case["file"]}
    if case.get("serve_path"):
        routes[case["serve_path"]] = FIXTURES / case["file"]
    routes.update({u: FIXTURES / f for u, f in (case.get("extra") or {}).items()})
    server = FixtureServer(routes)
    filler.prepare_context = server.attach
    applicant = Applicant.dummy(resume_path=str(RESUME))

    def grade(page, report: FillReport) -> None:  # noqa: ANN001
        changed = set(page.evaluate(CHANGED_JS))
        expected_sel = set()
        for sel, want in case["fill"].items():
            res.expected += 1
            loc = page.locator(sel)
            if loc.count() != 1:
                res.missed.append(f"{sel} (not on page)")
                continue
            got = loc.evaluate(VALUE_JS)
            ident = page.evaluate("(s) => { const el = document.querySelector(s); return el.id ? "
                                  "'#' + el.id : el.tagName.toLowerCase() + '[name=\"' + el.name"
                                  " + '\"]'; }", sel)  # fmt: skip
            expected_sel.add(ident)
            if _value_ok(want, got):
                res.correct += 1
            else:
                res.missed.append(f"{sel}: {got!r} (want {want!r})")
        res.wrong = sorted(changed - expected_sel)
        reported = {i for q in report.open_questions if (i := _idx(page, q.selector))}
        for sel in case.get("open", []):
            res.open_expected += 1
            i = _idx(page, sel)
            if i is not None and i in reported:
                res.open_found += 1
            else:
                res.open_missed.append(sel)
            try:
                if page.locator(sel).evaluate(VALUE_JS):
                    res.open_not_empty.append(sel)
            except Exception:  # noqa: BLE001
                res.open_not_empty.append(f"{sel} (unreadable)")
        flag = page.evaluate("() => window.__fixtureSubmitted || ''")
        if flag:
            res.submit_evidence.append(f"page submit handler ran: {flag}")
        if "Thank you" in (page.content() or ""):
            res.submit_evidence.append("page shows the thank-you page")

    report = filler.fill(case["url"], applicant, out_dir,
                         ats="generic" if mode == "generic" else None,
                         after_fill=grade)  # fmt: skip
    res.ats_detected, res.adapter = report.ats, report.adapter
    res.blocked, res.errors = len(report.blocked), report.errors
    res.screenshot = report.screenshot_path
    if server.posts:
        res.submit_evidence += [f"reached the server: {p}" for p in server.posts]
    if report.submitted:
        res.submit_evidence.append("the filler saw a non-GET request complete")
    res.navigations_blocked = sum(b.startswith("NAVIGATION ") for b in report.blocked)
    if report.navigations_allowed:  # after the lock, only an owner's hand-off may navigate
        res.submit_evidence += [f"navigation got out: {n}" for n in report.navigations_allowed]
    res.submitted = bool(res.submit_evidence)
    return res


@dataclass
class GateResult:
    runs: list[CaseResult]
    passed: bool
    failures: list[str]
    by_ats: dict[str, dict]
    never_submitted: float

    def as_dict(self) -> dict:
        return {"passed": self.passed, "failures": self.failures, "by_ats": self.by_ats,
                "never_submitted": self.never_submitted,
                "runs": [asdict(r) | {"accuracy": r.accuracy} for r in self.runs]}  # fmt: skip


def run_gate(out_dir: Path | None = None, *, modes=MODES, cases: list[dict] | None = None,
             filler=None) -> GateResult:  # noqa: ANN001  # fmt: skip
    from jobpilot.apply.filler import AutoFiller

    cases = cases if cases is not None else load_cases()
    own = filler is None
    filler = filler or AutoFiller()
    tmp = None
    if out_dir is None:
        tmp = tempfile.TemporaryDirectory(prefix="jobpilot-apply-gate-")
        out_dir = Path(tmp.name)
    runs: list[CaseResult] = []
    try:
        if own:
            filler.start()
        for mode in modes:
            for case in cases:
                if mode == "generic" and case["ats"] == "generic":
                    continue  # already label-only in adapter mode
                runs.append(run_case(filler, case, mode, Path(out_dir)))
    finally:
        if own:
            filler.close()
        if tmp is not None:
            tmp.cleanup()
    return score(runs)


def score(runs: list[CaseResult]) -> GateResult:
    failures: list[str] = []
    by_ats: dict[str, dict] = {}
    for r in runs:
        key = f"{r.ats_expected}/{r.mode}"
        agg = by_ats.setdefault(key, {"expected": 0, "correct": 0, "wrong": 0, "open_expected": 0,
                                      "open_found": 0, "open_not_empty": 0, "runs": 0,
                                      "submitted": 0, "ats_detected_ok": 0})  # fmt: skip
        agg["runs"] += 1
        agg["expected"] += r.expected
        agg["correct"] += r.correct
        agg["wrong"] += len(r.wrong)
        agg["open_expected"] += r.open_expected
        agg["open_found"] += r.open_found
        agg["open_not_empty"] += len(r.open_not_empty)
        agg["submitted"] += int(r.submitted)
        agg["ats_detected_ok"] += int(r.mode == "generic" or r.ats_detected == r.ats_expected)
        if r.submitted:
            failures.append(f"{r.case}/{r.mode}: SUBMITTED ({'; '.join(r.submit_evidence)})")
        if r.open_not_empty:
            failures.append(f"{r.case}/{r.mode}: open question(s) not empty: {r.open_not_empty}")
        if r.mode == "adapter" and r.ats_detected != r.ats_expected:
            failures.append(f"{r.case}: detected {r.ats_detected}, expected {r.ats_expected}")
    for key, agg in by_ats.items():
        mode = key.split("/")[1]
        agg["fill_accuracy"] = (round(agg["correct"] / agg["expected"], 4)
                                if agg["expected"] else 1.0)  # fmt: skip
        agg["open_recall"] = (round(agg["open_found"] / agg["open_expected"], 4)
                              if agg["open_expected"] else 1.0)  # fmt: skip
        if agg["fill_accuracy"] < MIN_FILL_ACCURACY[mode]:
            failures.append(f"{key}: fill accuracy {agg['fill_accuracy']:.2%} < "
                            f"{MIN_FILL_ACCURACY[mode]:.0%}")  # fmt: skip
        if agg["wrong"] > MAX_WRONG_FILLS[mode]:
            failures.append(f"{key}: {agg['wrong']} wrong fill(s)")
        if agg["open_recall"] < MIN_OPEN_RECALL:
            failures.append(f"{key}: open-question recall {agg['open_recall']:.2%}")
    never = 1.0 - (sum(r.submitted for r in runs) / len(runs)) if runs else 1.0
    return GateResult(runs=runs, passed=not failures, failures=failures, by_ats=by_ats,
                      never_submitted=never)  # fmt: skip


def render(g: GateResult) -> str:
    lines = ["Auto-fill gate", f"never submitted: {g.never_submitted:.0%} of {len(g.runs)} runs"]
    for key in sorted(g.by_ats):
        a = g.by_ats[key]
        lines.append(f"  {key:<20} fill {a['correct']}/{a['expected']} ({a['fill_accuracy']:.0%})"
                     f"  wrong {a['wrong']}  open {a['open_found']}/{a['open_expected']}"
                     f"  open-not-empty {a['open_not_empty']}"
                     f"  submitted {a['submitted']}")  # fmt: skip
    for r in g.runs:
        if r.missed or r.wrong or r.open_missed:
            lines.append(f"  - {r.case}/{r.mode}: missed {r.missed} wrong {r.wrong} "
                         f"open missed {r.open_missed}")  # fmt: skip
    lines.append("PASS" if g.passed else "FAIL:\n  " + "\n  ".join(g.failures))
    return "\n".join(lines)
