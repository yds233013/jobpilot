export function Sparkline({ values, width = 120, height = 28, label }: { values: number[]; width?: number; height?: number; label?: string }) {
  if (!values.length) return null;
  const max = Math.max(1, ...values);
  const step = values.length > 1 ? width / (values.length - 1) : width;
  const pts = values.map((v, i) => `${(i * step).toFixed(1)},${(height - 2 - (v / max) * (height - 4)).toFixed(1)}`);
  const last = values[values.length - 1];
  return (
    <svg className="spark" width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img"
      aria-label={`${label ?? "trend"}: ${values.join(", ")}`}>
      <polyline points={pts.join(" ")} fill="none" stroke="var(--accent)" strokeWidth={1.6} />
      <circle cx={(values.length - 1) * step} cy={height - 2 - (last / max) * (height - 4)} r={2.4} fill="var(--accent)" />
    </svg>
  );
}
