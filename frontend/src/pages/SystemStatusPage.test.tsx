import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { jsonResponse, renderWithQuery } from "../test/utils";
import { SystemStatusPage } from "./SystemStatusPage";

const healthy = {
  status: "ok",
  version: "0.1.0",
  checks: {
    database: { status: "ok", latency_ms: 3 },
    redis: { status: "ok", latency_ms: 1 },
    storage: { status: "ok", latency_ms: 5 },
  },
};

describe("SystemStatusPage", () => {
  it("shows a loading state, then all services operational", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(healthy)));
    renderWithQuery(<SystemStatusPage />);
    expect(screen.getByText("Checking services…")).toBeInTheDocument();
    expect(await screen.findByText("All systems operational")).toBeInTheDocument();
    expect(screen.getAllByText("Operational")).toHaveLength(3);
    expect(screen.getByText("Database (PostgreSQL)")).toBeInTheDocument();
  });

  it("shows which service is down when readiness returns 503", async () => {
    const degraded = { ...healthy, status: "degraded", checks: { ...healthy.checks, redis: { status: "error", latency_ms: 2000 } } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(degraded, 503)));
    renderWithQuery(<SystemStatusPage />);
    expect(await screen.findByText("Some services are unavailable")).toBeInTheDocument();
    expect(screen.getByText("Unavailable")).toBeInTheDocument();
  });

  it("shows an error with a reference id when the API fails", async () => {
    const body = { error: { code: "internal_error", message: "An unexpected error occurred.", request_id: "req-42" } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(body, 500)));
    renderWithQuery(<SystemStatusPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("An unexpected error occurred.");
    expect(screen.getByText("Reference: req-42")).toBeInTheDocument();
  });

  it("re-checks when the user clicks Check now", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(jsonResponse(healthy)));
    vi.stubGlobal("fetch", fetchMock);
    renderWithQuery(<SystemStatusPage />);
    await screen.findByText("All systems operational");
    await userEvent.click(screen.getByRole("button", { name: "Check now" }));
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  });
});
