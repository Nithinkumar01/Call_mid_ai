import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { setAccessToken } from "../../auth/session";
import { emptyPage, makeMe, mockApi, noContent, renderApp, signedIn } from "../../test/api";
import { jsonResponse } from "../../test/utils";
import type { Breakdown, NotificationItem, Overview } from "../../types/analytics";

afterEach(() => setAccessToken(null));

const ME = makeMe({ permissions: [...makeMe().permissions, "analytics:read", "notifications:read"] });
const RANGE = { date_from: "2026-12-01", date_to: "2026-12-03", timezone: "Asia/Kolkata", granularity: "day" as const };
const days = ["2026-12-01", "2026-12-02", "2026-12-03"];

const OVERVIEW: Overview = {
  range: RANGE,
  calls: { total: 20, processed: 17, in_progress: 2, failed: 1, total_minutes: "61.5", average_duration_seconds: "184.5" },
  qa: {
    evaluations: 12,
    finalized: 4,
    average_percent: "71.25",
    critical_failures: 2,
    trend: days.map((period, i) => ({ period, evaluations: i, average_percent: i ? "70.00" : null })),
  },
  sentiment: {
    analysed: 15,
    distribution: { positive: 6, neutral: 5, negative: 3, mixed: 1 },
    average_score: "0.12",
    trend: days.map((period) => ({ period, positive: 2, neutral: 1, negative: 1, mixed: 0 })),
  },
  intents: [{ name: "billing", count: 7 }],
  complaints_by_reason: [{ name: "billing", count: 3 }],
  objections_by_reason: [],
  escalations: { analysed: 15, escalated: 3, rate_percent: "20.00", trend: days.map((period) => ({ period, analysed: 5, escalated: 1 })) },
  usage: { minutes_used: "250", minutes_limit: 300, storage_used_bytes: 1024, storage_limit_bytes: 5 * 1024 ** 3 },
  excluded_test_data: { insights: 2, evaluations: 0 },
};

const row = (id: string, name: string, qa: string | null) => ({
  id, name, calls: 5, total_minutes: "15.0", evaluations: 3, average_qa_percent: qa, critical_failures: 0,
  analysed: 5, average_sentiment: "0.20", negative_calls: 1, escalations: 0,
});
const AGENTS: Breakdown = { range: RANGE, rows: [row("u-ravi", "Ravi Kumar", "82.00"), row("u-priya", "Priya", null)] };
const TEAMS: Breakdown = { range: RANGE, rows: [row("t-1", "Alpha", "75.00")] };

const NOTE: NotificationItem = {
  id: "n-1",
  type: "low_qa_score",
  title: "Low QA score: 40%",
  body: "Ravi's call scored 40%.",
  link: "/calls/c-1",
  read_at: null,
  created_at: "2026-12-20T05:00:00Z",
};

function handlers(extra = {}) {
  return {
    ...signedIn(ME),
    "GET /api/v1/analytics/overview": () => jsonResponse(OVERVIEW),
    "GET /api/v1/analytics/agents": () => jsonResponse(AGENTS),
    "GET /api/v1/analytics/teams": () => jsonResponse(TEAMS),
    "GET /api/v1/teams": () => jsonResponse(emptyPage()),
    "GET /api/v1/branches": () => jsonResponse(emptyPage()),
    "GET /api/v1/notifications/unread-count": () => jsonResponse({ unread: 1 }),
    ...extra,
  };
}

describe("Dashboard", () => {
  it("shows the KPIs, charts, usage, leaderboard and team comparison", async () => {
    mockApi(handlers());
    renderApp("/");
    expect(await screen.findByText("71.3%")).toBeInTheDocument(); // average QA
    expect(screen.getByText("17 processed · 2 in progress · 1 failed")).toBeInTheDocument();
    expect(screen.getByText("20.0%")).toBeInTheDocument(); // escalation rate
    expect(screen.getByText(/2 analyses and 0 QA scores came from the test model/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Average QA score" })).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Call minutes" })).toHaveAttribute("aria-valuenow", "83");
    expect(screen.getByText(/nearly used/)).toBeInTheDocument();
    const board = (await screen.findByText("Agent leaderboard (by average QA score)")).closest("section")!;
    expect(within(board).getAllByRole("row")).toHaveLength(3);
    expect(await screen.findByText("Team comparison")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Notifications, 1 unread" })).toBeInTheDocument();
  }, 20_000); // the first render imports the whole app

  it("sends filters and drills down to one agent", async () => {
    const user = userEvent.setup();
    const calls = mockApi(handlers());
    renderApp("/");
    await user.click(await screen.findByRole("button", { name: "Ravi Kumar" }));
    expect(await screen.findByText("Ravi Kumar", { selector: "strong" })).toBeInTheDocument();
    await user.click(screen.getByLabelText("Include test data"));
    await waitFor(() => {
      const last = calls.filter((c) => c.path === "/api/v1/analytics/overview").at(-1)!;
      expect(last.search.get("agent_id")).toBe("u-ravi");
      expect(last.search.get("include_test_data")).toBe("true");
    });
    expect(screen.queryByText("Agent leaderboard (by average QA score)")).not.toBeInTheDocument();
  });
});

describe("Notifications", () => {
  it("lists them, marks one read on open and all read", async () => {
    const user = userEvent.setup();
    const calls = mockApi(
      handlers({
        "GET /api/v1/notifications": () => jsonResponse({ items: [NOTE], total: 1, unread: 1, page: 1, page_size: 25 }),
        "POST /api/v1/notifications/n-1/read": () => jsonResponse({ ...NOTE, read_at: "2026-12-20T06:00:00Z" }),
        "POST /api/v1/notifications/read-all": noContent,
        "GET /api/v1/calls/c-1": () => new Response(null, { status: 404 }),
      }),
    );
    renderApp("/notifications");
    expect(await screen.findByText("Low QA score: 40%")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Mark all as read" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/v1/notifications/read-all")).toBe(true));
    await user.click(screen.getByText("Low QA score: 40%"));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/v1/notifications/n-1/read")).toBe(true));
  });
});
