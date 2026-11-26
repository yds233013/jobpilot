import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { EvalRun } from "../api";
import { AutoApplyCell, autoApplyExplanation } from "../pages/Evals";

afterEach(cleanup);

function run(n: number, correct: number, lo: number): EvalRun {
  return {
    id: "r1", suite: "triage", variant: "baseline", dataset: null, dataset_kind: "synthetic", status: "ok",
    started_at: "2026-10-28T00:00:00+00:00", finished_at: null, n: 80, k: 1, mode: "live", cost_usd: 0.1,
    primary_metric: "pass rate", primary_value: 0.9, n_errors: 0,
    auto_apply: { n, correct, precision: n ? correct / n : null, ci95: [lo, 1], target: 0.99 },
  } as EvalRun;
}

describe("auto-apply precision pill", () => {
  it("says the CI is below 99% when 100% rests on too few cases", () => {
    render(<AutoApplyCell r={run(12, 12, 0.757)} />);
    expect(screen.getByText("CI below 99%")).toBeTruthy();
    const why = autoApplyExplanation(run(12, 12, 0.757).auto_apply!);
    expect(why).toContain("point estimate 100.0%");
    expect(why).toContain("lower bound of the 95% CI is 75.7%, under the 99% target");
  });

  it("meets the target only when the lower bound does", () => {
    render(<AutoApplyCell r={run(500, 500, 0.992)} />);
    expect(screen.getByText("CI meets 99%")).toBeTruthy();
  });
});
