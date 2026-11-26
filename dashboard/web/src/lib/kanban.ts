import type { Application } from "../api";

export interface Column {
  status: string;
  count: number;
  apps: Application[];
}

/** One column per status, in the given order; apps of a status not listed are dropped
 * (the server adds e.g. "withdrawn" to the order only when something has it). Within a
 * column the most recently touched application comes first. */
export function groupByStatus(apps: Application[], statuses: string[]): Column[] {
  const by = new Map<string, Application[]>(statuses.map((s) => [s, []]));
  for (const a of apps) by.get(a.status)?.push(a);
  const recency = (a: Application) => a.latest_event_at ?? a.last_contact_at ?? a.updated_at ?? "";
  return statuses.map((status) => {
    const list = [...(by.get(status) ?? [])].sort((x, y) => recency(y).localeCompare(recency(x)));
    return { status, count: list.length, apps: list };
  });
}
