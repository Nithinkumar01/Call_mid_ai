import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "../../auth/session";
import {
  AGENT_ME,
  apiError,
  makeMe,
  mockApi,
  noContent,
  PLATFORM_ME,
  renderApp,
  signedIn,
} from "../../test/api";
import { jsonResponse } from "../../test/utils";
import type { Branch, Organization } from "../../types/organization";

afterEach(() => setAccessToken(null));

const ORG: Organization = {
  id: "o-1",
  name: "Acme BPO",
  slug: "acme-bpo",
  status: "trial",
  industry: "bpo",
  country: "IN",
  timezone: "Asia/Kolkata",
  default_language: "en",
  retention_days_audio: 30,
  retention_days_transcript: 30,
  max_retention_days: 30,
  has_logo: false,
  logo_updated_at: null,
  settings: {
    allowed_languages: ["en", "hi", "te"],
    agents_can_upload: false,
    stereo_agent_channel: "left",
    intent_taxonomy: ["billing", "complaint"],
    tracked_phrases: [],
    notifications: { evaluation_ready: true, processing_failed: true, weekly_summary: false, low_score: true, escalation: true },
    low_score_threshold: 60,
  },
  created_at: "2026-12-01T00:00:00Z",
};

const branch = (overrides: Partial<Branch> = {}): Branch => ({
  id: "b-1",
  name: "Hyderabad",
  code: "HYD",
  address: null,
  city: "Hyderabad",
  phone: null,
  timezone: null,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  employee_count: 4,
  team_count: 1,
  ...overrides,
});

describe("Navigation by role", () => {
  it("shows organization screens to admins only", async () => {
    mockApi(signedIn());
    renderApp("/");
    for (const name of ["Employees", "Teams", "Branches", "Organization settings"]) {
      expect(await screen.findByRole("link", { name })).toBeInTheDocument();
    }
    expect(screen.queryByRole("link", { name: "Organizations" })).not.toBeInTheDocument();
  });

  it("shows the platform admin the organizations list and no tenant screens", async () => {
    mockApi(signedIn(PLATFORM_ME));
    renderApp("/");
    expect(await screen.findByRole("link", { name: "Organizations" })).toBeInTheDocument();
    for (const name of ["Employees", "Teams", "Branches", "Organization settings"]) {
      expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
    }
  });

  it("agents see none of the management screens", async () => {
    mockApi(signedIn(AGENT_ME));
    renderApp("/organization");
    expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Teams" })).not.toBeInTheDocument();
  });
});

describe("OrganizationPage", () => {
  it("edits the AI analysis intents and tracked phrases as lists", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/organization": () => jsonResponse(ORG),
      "PATCH /api/v1/organization": ({ body }) =>
        jsonResponse({ ...ORG, settings: (body as Organization).settings }),
    });
    renderApp("/organization");
    const user = userEvent.setup();
    const intents = await screen.findByLabelText("Call reasons (intents)");
    expect(intents).toHaveValue("billing\ncomplaint");
    await user.type(intents, "\nnetwork_issue\n\n");
    await user.type(screen.getByLabelText("Tracked phrases"), "  cancel my account  \nthank you for calling");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({
      settings: {
        intent_taxonomy: ["billing", "complaint", "network_issue"],
        tracked_phrases: ["cancel my account", "thank you for calling"],
      },
    });
  });

  it("saves profile, languages, retention and notifications in one request", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/organization": () => jsonResponse(ORG),
      "PATCH /api/v1/organization": ({ body }) =>
        jsonResponse({ ...ORG, ...(body as object), settings: (body as Organization).settings }),
    });
    renderApp("/organization");
    const user = userEvent.setup();
    const name = await screen.findByLabelText("Organization name");
    await user.clear(name);
    await user.type(name, "Acme Contact Centre");
    await user.click(screen.getByLabelText("Tamil"));
    await user.click(screen.getByLabelText("Agents may upload their own call recordings"));
    await user.click(screen.getByLabelText("Weekly summary (coming in a later release)"));
    const keep = screen.getByLabelText("Keep recordings (days)");
    await user.clear(keep);
    await user.type(keep, "14");
    expect(screen.getByText(/Your plan allows at most 30 days/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({
      name: "Acme Contact Centre",
      retention_days_audio: 14,
      settings: {
        allowed_languages: ["en", "hi", "te", "ta"],
        agents_can_upload: true,
        notifications: { evaluation_ready: true, processing_failed: true, weekly_summary: true },
      },
    });
  });

  it("blocks removing the default language and shows plan errors from the server", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/organization": () => jsonResponse(ORG),
      "PATCH /api/v1/organization": () =>
        apiError(422, "retention_exceeds_plan", "Your plan keeps data for at most 30 days."),
    });
    renderApp("/organization");
    const user = userEvent.setup();
    await user.click(await screen.findByLabelText("English"));
    expect(screen.getByText("The default language must be one of these.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save settings" })).toBeDisabled();
    await user.click(screen.getByLabelText("English"));
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("at most 30 days");
  });
});

describe("Organization logo", () => {
  it("uploads the image as-is with its own type and shows it", async () => {
    let logo: string | null = null;
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/organization": () => jsonResponse(ORG),
      "GET /api/v1/organization/logo-url": () =>
        jsonResponse({ url: logo, expires_at: null, updated_at: null }),
      "PUT /api/v1/organization/logo": () => {
        logo = "http://localhost:8333/logo.png?sig=1";
        return jsonResponse({ url: logo, expires_at: null, updated_at: null });
      },
    });
    renderApp("/organization");
    const user = userEvent.setup({ applyAccept: false });
    const input = await screen.findByLabelText("Logo image");
    await user.upload(input, new File(["GIF89a"], "logo.gif", { type: "image/gif" }));
    expect(screen.getByText("Choose a PNG, JPEG or WebP image.")).toBeInTheDocument();
    await user.upload(input, new File([new Uint8Array(10)], "logo.png", { type: "image/png" }));
    expect(await screen.findByAltText("Organization logo")).toHaveAttribute(
      "src",
      "http://localhost:8333/logo.png?sig=1",
    );
    const put = calls.find((c) => c.method === "PUT");
    expect(put?.headers.get("Content-Type")).toBe("image/png");
  });
});

describe("BranchesPage", () => {
  it("lists branches with counts and creates one after validation", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/branches": () =>
        jsonResponse({ items: [branch()], total: 1, page: 1, page_size: 100 }),
      "POST /api/v1/branches": ({ body }) => jsonResponse(branch({ id: "b-2", ...(body as object) }), 201),
    });
    renderApp("/branches");
    const row = (await screen.findByText("Hyderabad", { selector: "p" })).closest("tr")!;
    expect(within(row).getByText("4")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Add branch" }));
    const dialog = screen.getByRole("dialog", { name: "Add branch" });
    await user.type(within(dialog).getByLabelText("Name"), "Bengaluru");
    await user.type(within(dialog).getByLabelText("Code"), "B L R");
    await user.click(within(dialog).getByRole("button", { name: "Save branch" }));
    expect(within(dialog).getByText(/Letters, numbers/)).toBeInTheDocument();
    await user.clear(within(dialog).getByLabelText("Code"));
    await user.type(within(dialog).getByLabelText("Code"), "BLR");
    await user.click(within(dialog).getByRole("button", { name: "Save branch" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.find((c) => c.method === "POST" && c.path === "/api/v1/branches")?.body).toEqual({
      name: "Bengaluru",
      code: "BLR",
    });
  });

  it("explains why a branch in use can't be deleted", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mockApi({
      ...signedIn(),
      "GET /api/v1/branches": () =>
        jsonResponse({ items: [branch()], total: 1, page: 1, page_size: 100 }),
      "DELETE /api/v1/branches/b-1": () =>
        apiError(409, "branch_in_use", "Move this branch's employees and teams to another branch first."),
    });
    renderApp("/branches");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Move this branch's employees");
  });

  it("is read-only without branches:manage", async () => {
    mockApi({
      ...signedIn(makeMe({ roles: ["supervisor"], permissions: ["branches:read"], data_scope: "team" })),
      "GET /api/v1/branches": () =>
        jsonResponse({ items: [branch()], total: 1, page: 1, page_size: 100 }),
    });
    renderApp("/branches");
    expect(await screen.findByText("Hyderabad", { selector: "p" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add branch" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
  });

  it("deletes an unused branch", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/branches": () =>
        jsonResponse({ items: [branch({ employee_count: 0, team_count: 0 })], total: 1, page: 1, page_size: 100 }),
      "DELETE /api/v1/branches/b-1": noContent,
    });
    renderApp("/branches");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
  });
});
