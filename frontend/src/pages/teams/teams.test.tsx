import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { setAccessToken } from "../../auth/session";
import {
  apiError,
  makeMe,
  makeUser,
  mockApi,
  page,
  PLATFORM_ME,
  renderApp,
  signedIn,
} from "../../test/api";
import { jsonResponse } from "../../test/utils";
import type { PlatformOrganization, TeamDetail, TeamMember } from "../../types/organization";

afterEach(() => setAccessToken(null));

const member = (overrides: Partial<TeamMember>): TeamMember => ({
  user_id: "u-x",
  full_name: "X",
  email: "x@acme.example.com",
  employee_code: null,
  status: "active",
  role: "agent",
  added_at: "2026-12-01T00:00:00Z",
  ...overrides,
});

const ALPHA: TeamDetail = {
  id: "t-1",
  name: "Alpha",
  description: "Inbound sales",
  branch_id: null,
  archived_at: null,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  agent_count: 1,
  supervisors: [member({ user_id: "u-sup", full_name: "Sam Sup", role: "supervisor" })],
  agents: [member({ user_id: "u-1", full_name: "Ravi Kumar" })],
};

const teamPage = (items: object[]) => ({ items, total: items.length, page: 1, page_size: 100 });

describe("Teams", () => {
  it("lists teams with supervisors and opens a team", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/teams": () => jsonResponse(teamPage([ALPHA])),
      "GET /api/v1/teams/t-1": () => jsonResponse(ALPHA),
      "GET /api/v1/users": () => jsonResponse(page([])),
    });
    renderApp("/teams");
    const user = userEvent.setup();
    const row = (await screen.findByRole("link", { name: "Alpha" })).closest("tr")!;
    expect(within(row).getByText("Sam Sup")).toBeInTheDocument();
    await user.click(within(row).getByRole("link", { name: "Alpha" }));
    expect(await screen.findByRole("heading", { name: "Alpha" })).toBeInTheDocument();
    expect(screen.getByText("Ravi Kumar")).toBeInTheDocument();
  });

  it("adds an agent from another team, warning that they will move", async () => {
    const priya = makeUser({ id: "u-2", full_name: "Priya Sharma", team: { id: "t-2", name: "Beta" } });
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/teams/t-1": () => jsonResponse(ALPHA),
      "GET /api/v1/users": () => jsonResponse(page([makeUser({ id: "u-1" }), priya])),
      "POST /api/v1/teams/t-1/members": () =>
        jsonResponse({
          ...ALPHA,
          agent_count: 2,
          agents: [...ALPHA.agents, member({ user_id: "u-2", full_name: "Priya Sharma" })],
        }),
    });
    renderApp("/teams/t-1");
    const user = userEvent.setup();
    const picker = await screen.findByLabelText("Employee");
    // Existing members aren't offered again.
    await waitFor(() => expect(within(picker).getAllByRole("option")).toHaveLength(2));
    await user.selectOptions(picker, "u-2");
    expect(screen.getByText(/Priya Sharma will move from Beta/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByText("Priya Sharma", { selector: "p" })).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/api/v1/teams/t-1/members")?.body).toEqual({
      user_id: "u-2",
      role: "agent",
    });
  });

  it("shows why a team with agents can't be archived", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/teams/t-1": () => jsonResponse(ALPHA),
      "GET /api/v1/users": () => jsonResponse(page([])),
      "POST /api/v1/teams/t-1/archive": () =>
        apiError(409, "team_not_empty", "Move this team's agents to another team before archiving it."),
    });
    renderApp("/teams/t-1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Archive team" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Move this team's agents");
  });

  it("removes a member", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/teams/t-1": () => jsonResponse(ALPHA),
      "GET /api/v1/users": () => jsonResponse(page([])),
      "DELETE /api/v1/teams/t-1/members/u-1": () =>
        jsonResponse({ ...ALPHA, agent_count: 0, agents: [] }),
    });
    renderApp("/teams/t-1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Remove Ravi Kumar" }));
    expect(await screen.findByText("No agents in this team yet.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "DELETE")).toBe(true);
  });

  it("supervisors see their team read-only", async () => {
    mockApi({
      ...signedIn(makeMe({ roles: ["supervisor"], permissions: ["teams:read", "users:read"], data_scope: "team" })),
      "GET /api/v1/teams/t-1": () => jsonResponse(ALPHA),
    });
    renderApp("/teams/t-1");
    expect(await screen.findByText("Ravi Kumar")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archive team" })).not.toBeInTheDocument();
    expect(screen.queryByText("Add to team")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Remove/ })).not.toBeInTheDocument();
  });

  it("creates a team and opens it", async () => {
    const calls = mockApi({
      ...signedIn(),
      "POST /api/v1/teams": ({ body }) =>
        jsonResponse({ ...ALPHA, id: "t-9", ...(body as object), agents: [], supervisors: [] }, 201),
      "GET /api/v1/teams/t-9": () => jsonResponse({ ...ALPHA, id: "t-9", name: "Gamma" }),
      "GET /api/v1/users": () => jsonResponse(page([])),
    });
    const { router } = renderApp("/teams");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Create team" }));
    await user.type(screen.getByLabelText("Team name"), "Gamma");
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Create team" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/teams/t-9"));
    expect(calls.find((c) => c.path === "/api/v1/teams" && c.method === "POST")?.body).toEqual({
      name: "Gamma",
    });
  });
});

describe("Employee team and profile", () => {
  it("shows the team column and edits team, languages and hire date", async () => {
    const ravi = makeUser({ team: { id: "t-1", name: "Alpha" }, languages: ["te"] });
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/users": () => jsonResponse(page([ravi])),
      "GET /api/v1/teams": () => jsonResponse(teamPage([ALPHA, { ...ALPHA, id: "t-2", name: "Beta" }])),
      "PATCH /api/v1/users/u-1": ({ body }) => jsonResponse({ ...ravi, ...(body as object) }),
    });
    renderApp("/users");
    const user = userEvent.setup();
    const row = (await screen.findByText("Ravi Kumar")).closest("tr")!;
    expect(within(row).getByText("Alpha")).toBeInTheDocument();

    await user.click(within(row).getByRole("button", { name: "Edit Ravi Kumar" }));
    const dialog = screen.getByRole("dialog");
    await user.selectOptions(within(dialog).getByLabelText("Team"), "t-2");
    await user.click(within(dialog).getByLabelText("Hindi"));
    await user.type(within(dialog).getByLabelText("Hire date"), "2026-11-01");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({
      team_id: "t-2",
      languages: ["te", "hi"],
      hire_date: "2026-11-01",
      phone: null,
    });
  });

  it("filters by team and only offers a team when inviting an agent", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/users": () => jsonResponse(page([])),
      "GET /api/v1/teams": () => jsonResponse(teamPage([ALPHA])),
      "POST /api/v1/users": ({ body }) => jsonResponse(makeUser({ ...(body as object) }), 201),
    });
    renderApp("/users");
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("Filter by team"), "t-1");
    await waitFor(() => expect(calls.at(-1)?.search.get("team_id")).toBe("t-1"));

    await user.click(screen.getByRole("button", { name: "Invite employee" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByLabelText("Team")).toBeInTheDocument();
    await user.selectOptions(within(dialog).getByLabelText("Role"), "supervisor");
    expect(within(dialog).queryByLabelText("Team")).not.toBeInTheDocument();
    await user.selectOptions(within(dialog).getByLabelText("Role"), "agent");
    await user.selectOptions(within(dialog).getByLabelText("Team"), "t-1");
    await user.type(within(dialog).getByLabelText("Work email"), "n@acme.example.com");
    await user.type(within(dialog).getByLabelText("Full name"), "New Agent");
    await user.click(within(dialog).getByLabelText("Telugu"));
    await user.click(within(dialog).getByRole("button", { name: "Send invitation" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST" && c.path === "/api/v1/users")?.body).toEqual({
        email: "n@acme.example.com",
        full_name: "New Agent",
        role: "agent",
        team_id: "t-1",
        languages: ["te"],
      }),
    );
  });
});

describe("Platform organizations", () => {
  const ORG_ROW: PlatformOrganization = {
    id: "o-1",
    name: "Acme BPO",
    slug: "acme-bpo",
    status: "trial",
    industry: "bpo",
    country: "IN",
    created_at: "2026-12-01T00:00:00Z",
    suspended_at: null,
    suspended_reason: null,
    plan_code: "trial",
    plan_name: "Free Trial",
    subscription_status: "trialing",
    trial_ends_at: null,
    seats_used: 3,
    seat_limit: 5,
    last_activity_at: null,
  };

  it("lists organizations and suspends one with a reason", async () => {
    let suspended = false;
    const calls = mockApi({
      ...signedIn(PLATFORM_ME),
      "GET /api/v1/platform/organizations": () =>
        jsonResponse({
          items: [suspended ? { ...ORG_ROW, status: "suspended", suspended_reason: "Unpaid" } : ORG_ROW],
          total: 1,
          page: 1,
          page_size: 25,
        }),
      "POST /api/v1/platform/organizations/o-1/suspend": () => {
        suspended = true;
        return jsonResponse({ ...ORG_ROW, status: "suspended" });
      },
    });
    renderApp("/platform/organizations");
    const user = userEvent.setup();
    const row = (await screen.findByText("Acme BPO")).closest("tr")!;
    expect(within(row).getByText("3 / 5")).toBeInTheDocument();
    expect(within(row).getByText("Free Trial")).toBeInTheDocument();

    await user.click(within(row).getByRole("button", { name: "Suspend" }));
    const dialog = screen.getByRole("dialog", { name: "Suspend Acme BPO?" });
    const confirm = within(dialog).getByRole("button", { name: "Suspend organization" });
    expect(confirm).toBeDisabled(); // a reason is required
    await user.type(within(dialog).getByLabelText(/Reason/), "Unpaid");
    await user.click(confirm);

    expect(await screen.findByRole("button", { name: "Reactivate" })).toBeInTheDocument();
    expect(screen.getByText("Unpaid")).toBeInTheDocument();
    expect(calls.find((c) => c.path.endsWith("/suspend"))?.body).toEqual({ reason: "Unpaid" });
  });
});
