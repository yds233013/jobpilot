import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { Application } from "../api";
import { Kanban } from "../components/Kanban";
import { groupByStatus } from "../lib/kanban";

const STATUSES = ["interested", "applied", "assessment", "interviewing", "offer", "rejected", "ghosted"];

function app(id: number, company: string, status: string, latest: string | null = null, extra: Partial<Application> = {}): Application {
  return {
    id, company, role: "SWE", status, company_domain: null, applied_at: null, last_contact_at: null,
    next_action: null, next_action_due: null, source: null, job_url: null, notes: null,
    created_at: "2026-10-01T00:00:00+00:00", updated_at: "2026-10-01T00:00:00+00:00",
    latest_event: latest ? "email" : null, latest_event_at: latest, pending_suggestions: 0, unconfirmed: false,
    ...extra,
  };
}

const apps = [
  app(1, "Acme", "applied", "2026-10-20T10:00:00+00:00"),
  app(2, "Globex", "interviewing", "2026-10-25T10:00:00+00:00"),
  app(3, "Initech", "applied", "2026-10-27T10:00:00+00:00", { pending_suggestions: 2 }),
  app(4, "Hooli", "ghosted"),
  app(5, "Umbrella", "interested", null, { unconfirmed: true }),
  app(6, "Stark", "withdrawn"),
];

afterEach(cleanup);

describe("groupByStatus", () => {
  it("makes one column per status, in order, with counts", () => {
    const cols = groupByStatus(apps, STATUSES);
    expect(cols.map((c) => c.status)).toEqual(STATUSES);
    expect(Object.fromEntries(cols.map((c) => [c.status, c.count]))).toEqual({
      interested: 1, applied: 2, assessment: 0, interviewing: 1, offer: 0, rejected: 0, ghosted: 1,
    });
  });

  it("puts the most recently active application first", () => {
    const applied = groupByStatus(apps, STATUSES).find((c) => c.status === "applied")!;
    expect(applied.apps.map((a) => a.company)).toEqual(["Initech", "Acme"]);
  });

  it("drops statuses that are not columns, and shows them when they are", () => {
    expect(groupByStatus(apps, STATUSES).flatMap((c) => c.apps).some((a) => a.status === "withdrawn")).toBe(false);
    const withWithdrawn = groupByStatus(apps, [...STATUSES, "withdrawn"]);
    expect(withWithdrawn[withWithdrawn.length - 1].apps.map((a) => a.company)).toEqual(["Stark"]);
  });
});

describe("Kanban", () => {
  it("renders cards in their status column with badges", () => {
    render(<Kanban apps={apps} statuses={STATUSES} />);
    const applied = screen.getByTestId("col-applied");
    expect(within(applied).getByText("Acme")).toBeTruthy();
    expect(within(applied).getByText("Initech")).toBeTruthy();
    expect(within(applied).getByText("2 pending")).toBeTruthy();
    expect(within(applied).getByRole("heading").textContent).toContain("2");
    expect(within(screen.getByTestId("col-interested")).getByText("unconfirmed")).toBeTruthy();
    expect(within(screen.getByTestId("col-offer")).getByText("none")).toBeTruthy();
    const link = within(screen.getByTestId("col-interviewing")).getByRole("link");
    expect(link.getAttribute("href")).toBe("/pipeline/2");
  });

  it("shows the latest event in plain English, never the raw key", () => {
    const raw = "agent_note:follow_up:12:sim0042:1";
    render(
      <Kanban
        apps={[
          app(7, "Wayne", "applied", "2026-10-29T10:00:00+00:00", { latest_event: raw, latest_event_text: "Follow-up drafted" }),
          app(8, "Tyrell", "applied", "2026-10-28T10:00:00+00:00", { latest_event: raw }),
        ]}
        statuses={STATUSES}
      />,
    );
    const col = screen.getByTestId("col-applied");
    expect(within(col).getByText(/^Follow-up drafted · /)).toBeTruthy();
    expect(within(col).getByText(/^Agent note follow up · /)).toBeTruthy();
    expect(col.textContent).not.toContain("sim0042");
  });
});
