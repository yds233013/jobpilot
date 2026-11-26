import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { Comparison } from "../api";
import { VerdictBanner, verdictTone } from "../components/VerdictBanner";

const base: Comparison = {
  metric: "pass rate",
  n: 40,
  a: 0.5,
  b: 0.95,
  diff: 0.45,
  ci: [0.28, 0.62],
  p_value: 0.0004,
  mde: 0.21,
  verdict: "better",
  test: "McNemar exact",
  discordant: [0, 9],
  higher_is_better: true,
  improved: true,
};

afterEach(cleanup);

describe("VerdictBanner", () => {
  it.each([
    ["better", "BETTER", "verdict-good"],
    ["worse", "WORSE", "verdict-bad"],
    ["no detectable difference", "NO DETECTABLE DIFFERENCE", "verdict-neutral"],
    ["insufficient data", "INSUFFICIENT DATA", "verdict-warn"],
  ])("shows %s as %s", (verdict, word, cls) => {
    render(<VerdictBanner verdict={verdict} primary={{ ...base, verdict }} />);
    const banner = screen.getByTestId("verdict");
    expect(banner.textContent).toContain(word);
    expect(banner.className).toContain(cls);
  });

  it("shows the diff, CI, p-value and MDE", () => {
    render(<VerdictBanner verdict="better" primary={base} />);
    const text = screen.getByTestId("verdict").textContent ?? "";
    expect(text).toContain("A 50.0% → B 95.0%");
    expect(text).toContain("diff +45.0pp");
    expect(text).toContain("95% CI [+28.0pp, +62.0pp]");
    expect(text).toContain("p = <0.001");
    expect(text).toContain("MDE +21.0pp");
    expect(text).toContain("n = 40");
  });

  it("handles a missing p-value and unknown verdicts", () => {
    render(<VerdictBanner verdict="insufficient data" primary={{ ...base, p_value: null }} />);
    expect(screen.getByTestId("verdict").textContent).toContain("p = –");
    expect(verdictTone("something else")).toBe("neutral");
  });
});
