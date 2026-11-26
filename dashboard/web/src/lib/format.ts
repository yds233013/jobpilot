export function pct(v: number | null | undefined, digits = 1): string {
  return v === null || v === undefined ? "–" : `${(100 * v).toFixed(digits)}%`;
}

export function pp(v: number): string {
  return `${v >= 0 ? "+" : ""}${(100 * v).toFixed(1)}pp`;
}

export function usd(v: number | null | undefined): string {
  return v === null || v === undefined ? "–" : `$${v.toFixed(4)}`;
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "–";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function day(iso: string | null | undefined): string {
  if (!iso) return "–";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function label(s: string | null | undefined): string {
  return (s ?? "–").replace(/_/g, " ");
}

/** Plain English for an event: the server's text, else the key's words without ids
 * ("agent_note:follow_up:12:sim0042:1" -> "Agent note follow up"). */
export function eventText(raw: string | null | undefined, text?: string | null): string {
  if (text) return text;
  if (!raw) return "No events";
  const words = raw
    .split(":")
    .filter((p) => p && !/^(\d+|[0-9a-f]{8,}|[A-Za-z]*\d[\w-]*)$/.test(p))
    .map((p) => p.replace(/_/g, " "))
    .join(" ")
    .trim();
  return words ? words[0].toUpperCase() + words.slice(1) : "Update";
}
