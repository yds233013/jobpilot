import { label as human } from "../lib/format";

/** Confusion matrix: rows = expected label, columns = predicted. */
export function Heatmap({ labels, matrix }: { labels: string[]; matrix: number[][] }) {
  const max = Math.max(1, ...matrix.flat());
  return (
    <div className="table-wrap">
      <table className="heatmap">
        <thead>
          <tr>
            <th className="corner">expected ↓ / predicted →</th>
            {labels.map((l) => (
              <th key={l} className="rot"><span>{human(l)}</span></th>
            ))}
          </tr>
        </thead>
        <tbody>
          {matrix.map((row, i) => (
            <tr key={labels[i]}>
              <th>{human(labels[i])}</th>
              {row.map((v, j) => {
                const a = v / max;
                const diag = i === j;
                return (
                  <td key={j} className={diag ? "diag" : v ? "off" : ""}
                    style={{ ["--a" as string]: a.toFixed(3) }} title={`${labels[i]} → ${labels[j]}: ${v}`}>
                    {v || ""}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
