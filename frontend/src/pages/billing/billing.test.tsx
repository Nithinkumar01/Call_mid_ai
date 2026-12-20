import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { setAccessToken } from "../../auth/session";
import { PLATFORM_ME, emptyPage, makeMe, mockApi, renderApp, signedIn } from "../../test/api";
import { jsonResponse } from "../../test/utils";
import type { PlatformJobPage, SubscriptionOverview } from "../../types/billing";

afterEach(() => setAccessToken(null));

const ADMIN = makeMe({ permissions: [...makeMe().permissions, "subscription:read", "reports:export", "analytics:read"] });

const SUB: SubscriptionOverview = {
  subscription: {
    status: "expired",
    plan_code: "trial",
    plan_name: "Free Trial",
    trial_ends_at: "2026-12-19T00:00:00Z",
    current_period_start: "2026-12-05T00:00:00Z",
    current_period_end: "2026-12-19T00:00:00Z",
    cancel_at: null,
  },
  limits: { seats: 5 },
  usage: { minutes_used: "120.5", minutes_limit: 300, storage_used_bytes: 1024, storage_limit_bytes: 5 * 1024 ** 3, seats_used: 5, seats_limit: 5 },
  history: [{ month: "2026-12", transcribed_minutes: "120.5", analysis_tokens: 9000, evaluation_tokens: 4000, cost_usd: null, test_events: 2 }],
  plans: [
    { code: "trial", name: "Free Trial", description: null, price_monthly_minor: null, currency: "INR", limits: { seats: 5 }, current: true },
    { code: "growth", name: "Growth", description: null, price_monthly_minor: 4_999_900, currency: "INR", limits: { seats: 75 }, current: false },
  ],
  billing: { mode: "manual_invoicing", gateway: null },
};

describe("Subscription", () => {
  it("shows an ended trial, usage against limits and the plans", async () => {
    mockApi({ ...signedIn(ADMIN), "GET /api/v1/subscription": () => jsonResponse(SUB) });
    renderApp("/subscription");
    expect(await screen.findByText(/Your free trial has ended/)).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Seats (active and invited users)" })).toHaveAttribute("aria-valuenow", "100");
    expect(screen.getAllByText("Price on request").length).toBeGreaterThan(0); // card and table view
    expect(screen.getAllByText("₹49,999 / month").length).toBeGreaterThan(0);
    expect(screen.getByText(/nothing is charged here/)).toBeInTheDocument();
  }, 20_000);
});

describe("Reports", () => {
  it("downloads a CSV with the chosen filters", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      ...signedIn(ADMIN),
      "GET /api/v1/teams": () => jsonResponse(emptyPage()),
      "GET /api/v1/reports/quality": () => jsonResponse({ rows: [] }),
      "GET /api/v1/reports/calls.csv": () =>
        new Response("\ufeffAgent\nRavi\n", {
          headers: { "Content-Type": "text/csv", "Content-Disposition": 'attachment; filename="callmind-calls.csv"' },
        }),
    });
    URL.createObjectURL = () => "blob:x";
    URL.revokeObjectURL = () => undefined;
    renderApp("/reports");
    expect(await screen.findByText("No QA evaluations in this period.")).toBeInTheDocument();
    await user.click(screen.getByLabelText("Include test data"));
    const buttons = screen.getAllByRole("button", { name: "Download CSV" });
    await user.click(buttons[2]!); // Call list
    await waitFor(() => {
      const csv = calls.find((c) => c.path === "/api/v1/reports/calls.csv");
      expect(csv?.search.get("include_test_data")).toBe("true");
    });
  });
});

describe("Processing jobs", () => {
  it("lists failures by error and retries one", async () => {
    const user = userEvent.setup();
    const page: PlatformJobPage = {
      items: [
        {
          id: "j-1", organization_id: "o-2", organization_name: "Beta BPO", call_id: "c-9", call_status: "transcribed",
          kind: "analyze_call", status: "failed", attempts: 1, error_code: "analysis_invalid_output",
          error_message: "Unusable answer", created_at: "2026-12-20T05:00:00Z", finished_at: "2026-12-20T05:01:00Z", retryable: true,
        },
      ],
      total: 1, page: 1, page_size: 25, failed_by_error: { analysis_invalid_output: 1 },
    };
    const calls = mockApi({
      ...signedIn(makeMe({ ...PLATFORM_ME, permissions: [...PLATFORM_ME.permissions, "platform:jobs.manage"] })),
      "GET /api/v1/platform/jobs": () => jsonResponse(page),
      "POST /api/v1/platform/jobs/j-1/retry": () => jsonResponse({ job_id: "j-2" }, 202),
    });
    renderApp("/platform/jobs");
    expect(await screen.findByText("Beta BPO")).toBeInTheDocument();
    expect(screen.getAllByText("analysis_invalid_output")).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/Started again/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/api/v1/platform/jobs")?.search.get("status")).toBe("failed");
  });
});
