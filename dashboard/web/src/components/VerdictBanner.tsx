import type { Comparison } from "../api";
import { pct, pp } from "../lib/format";

const TONE: Record<string, string> = {
  better: "good",
  worse: "bad",
  "no detectable difference": "neutral",
  "insufficient data": "warn",
};

export function verdictTone(verdict: string): string {
  return TONE[verdict] ?? "neutral";
}

export function VerdictBanner({ verdict, primary }: { verdict: string; primary: Comparison }) {
  const tone = verdictTone(verdict);
  const p = primary.p_value === null ? "–" : primary.p_value < 0.001 ? "<0.001" : primary.p_value.toFixed(3);
  return (
    <div className={`verdict verdict-${tone}`} role="status" data-testid="verdict">
      <div className="verdict-word">{verdict.toUpperCase()}</div>
      <div className="verdict-detail">
        <span>
          {primary.metric}: A {pct(primary.a)} → B {pct(primary.b)}
        </span>
        <span>diff {pp(primary.diff)}</span>
        <span>
          95% CI [{pp(primary.ci[0])}, {pp(primary.ci[1])}]
        </span>
        <span>p = {p}</span>
        <span>MDE {pp(primary.mde)}</span>
        <span className="muted">
          n = {primary.n}, {primary.test}
        </span>
      </div>
    </div>
  );
}
