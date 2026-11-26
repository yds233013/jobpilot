import type { Comparison } from "../api";
import { pp } from "../lib/format";

/** The diff (B − A) with its 95% CI on a symmetric axis around zero; the shaded band is
 * ± the minimum detectable effect (differences inside it are never called). */
export function CiBar({ c, width = 420 }: { c: Comparison; width?: number }) {
  const span = Math.max(Math.abs(c.ci[0]), Math.abs(c.ci[1]), Math.abs(c.diff), c.mde, 0.05) * 1.15;
  const h = 46;
  const x = (v: number) => ((v + span) / (2 * span)) * width;
  const good = c.higher_is_better ? c.ci[0] > 0 : c.ci[1] < 0;
  const bad = c.higher_is_better ? c.ci[1] < 0 : c.ci[0] > 0;
  const tone = good ? "var(--good)" : bad ? "var(--bad)" : "var(--fg-muted)";
  return (
    <svg className="cibar" viewBox={`0 0 ${width} ${h}`} width="100%" role="img"
      aria-label={`difference ${pp(c.diff)}, 95% CI ${pp(c.ci[0])} to ${pp(c.ci[1])}`}>
      <rect x={x(-c.mde)} y={6} width={x(c.mde) - x(-c.mde)} height={22} fill="var(--band)" />
      <line x1={x(0)} x2={x(0)} y1={2} y2={32} stroke="var(--fg-muted)" strokeDasharray="3 3" />
      <line x1={x(c.ci[0])} x2={x(c.ci[1])} y1={17} y2={17} stroke={tone} strokeWidth={3} />
      <line x1={x(c.ci[0])} x2={x(c.ci[0])} y1={11} y2={23} stroke={tone} strokeWidth={2} />
      <line x1={x(c.ci[1])} x2={x(c.ci[1])} y1={11} y2={23} stroke={tone} strokeWidth={2} />
      <circle cx={x(c.diff)} cy={17} r={5} fill={tone} />
      <text x={2} y={44} className="axis">{pp(-span)}</text>
      <text x={x(0)} y={44} className="axis" textAnchor="middle">0</text>
      <text x={width - 2} y={44} className="axis" textAnchor="end">{pp(span)}</text>
    </svg>
  );
}
