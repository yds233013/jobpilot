import type { Application } from "../api";
import { groupByStatus } from "../lib/kanban";
import { day, eventText, label } from "../lib/format";
import { Link, Pill } from "./common";

export function Kanban({ apps, statuses }: { apps: Application[]; statuses: string[] }) {
  const cols = groupByStatus(apps, statuses);
  return (
    <div className="kanban">
      {cols.map((c) => (
        <div className={`col col-${c.status}`} key={c.status} data-testid={`col-${c.status}`}>
          <h3>
            {label(c.status)} <span className="count">{c.count}</span>
          </h3>
          {c.apps.map((a) => (
            <Link to={`/pipeline/${a.id}`} className="kcard" key={a.id}>
              <strong>{a.company}</strong>
              <span>{a.role}</span>
              <span className="muted small">
                {a.latest_event ? `${eventText(a.latest_event, a.latest_event_text)} · ${day(a.latest_event_at)}` : "no events"}
              </span>
              <span className="tags">
                {a.unconfirmed && <Pill tone="warn">unconfirmed</Pill>}
                {!!a.pending_suggestions && <Pill tone="accent">{a.pending_suggestions} pending</Pill>}
              </span>
            </Link>
          ))}
          {!c.apps.length && <p className="muted small">none</p>}
        </div>
      ))}
    </div>
  );
}
