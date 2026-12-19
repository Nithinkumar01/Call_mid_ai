import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "../../auth/session";
import {
  apiError,
  makeMe,
  makeUser,
  mockApi,
  noContent,
  page,
  renderApp,
  signedIn,
} from "../../test/api";
import { jsonResponse } from "../../test/utils";

afterEach(() => setAccessToken(null));

const ADMIN = makeUser({ id: "u-admin", full_name: "Asha Admin", email: "asha@acme.example.com", roles: ["org_admin"], employee_code: null });
const RAVI = makeUser();
const INVITED = makeUser({ id: "u-2", full_name: "Priya Sharma", email: "priya@acme.example.com", status: "invited", employee_code: null });

describe("UsersPage", () => {
  it("lists employees with status and hides actions on your own row", async () => {
    mockApi({ ...signedIn(), "GET /api/v1/users": () => jsonResponse(page([ADMIN, RAVI, INVITED])) });
    renderApp("/users");
    await screen.findByText("Priya Sharma");
    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(4); // header + 3
    const [, self, active, invited] = rows as [HTMLElement, HTMLElement, HTMLElement, HTMLElement];
    expect(within(self).getByText("You")).toBeInTheDocument();
    expect(within(active).getByText("AG-1")).toBeInTheDocument();
    expect(within(active).getByText("Active")).toBeInTheDocument();
    expect(within(invited).getByText("Invited")).toBeInTheDocument();
    expect(within(invited).getByRole("button", { name: "Resend invite" })).toBeInTheDocument();
    expect(screen.getByText("3 employees · page 1 of 1")).toBeInTheDocument();
  });

  it("searches, filters and paginates through the API", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/users": ({ search }) =>
        jsonResponse(page([RAVI], 60, Number(search.get("page") ?? 1))),
    });
    renderApp("/users");
    const user = userEvent.setup();
    await screen.findByText("Ravi Kumar");

    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(calls.at(-1)?.search.get("page")).toBe("2"));

    await user.type(screen.getByLabelText("Search employees"), "ravi");
    await waitFor(() => expect(calls.at(-1)?.search.get("q")).toBe("ravi"));
    expect(calls.at(-1)?.search.get("page")).toBe("1"); // new search starts at page 1

    await user.selectOptions(screen.getByLabelText("Filter by status"), "disabled");
    await waitFor(() => expect(calls.at(-1)?.search.get("status")).toBe("disabled"));
  });

  it("validates the invite form, omits empty optional fields, and confirms", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/users": () => jsonResponse(page([ADMIN])),
      "POST /api/v1/users": ({ body }) =>
        jsonResponse(makeUser({ id: "u-new", ...(body as object), status: "invited" }), 201),
    });
    renderApp("/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Invite employee" }));
    const dialog = screen.getByRole("dialog", { name: "Invite employee" });

    await user.click(within(dialog).getByRole("button", { name: "Send invitation" }));
    expect(within(dialog).getByText("Enter a valid email address.")).toBeInTheDocument();
    expect(within(dialog).getByText("Enter the employee's name.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/users")).toBe(false);

    await user.type(within(dialog).getByLabelText("Work email"), "new@acme.example.com");
    await user.type(within(dialog).getByLabelText("Full name"), "New Person");
    await user.selectOptions(within(dialog).getByLabelText("Role"), "supervisor");
    await user.click(within(dialog).getByRole("button", { name: "Send invitation" }));

    expect(await screen.findByText("Invitation sent to new@acme.example.com.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/v1/users");
    expect(post?.body).toEqual({ email: "new@acme.example.com", full_name: "New Person", role: "supervisor" });
  });

  it("shows the seat-limit error from the server inside the dialog", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/users": () => jsonResponse(page([ADMIN])),
      "POST /api/v1/users": () =>
        apiError(409, "seat_limit_reached", "Your plan's seat limit has been reached."),
    });
    renderApp("/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Invite employee" }));
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Work email"), "x@acme.example.com");
    await user.type(within(dialog).getByLabelText("Full name"), "X");
    await user.click(within(dialog).getByRole("button", { name: "Send invitation" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("seat limit");
  });

  it("deactivates after confirmation and reports guard errors on the row", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/users": () => jsonResponse(page([ADMIN, RAVI])),
      "POST /api/v1/users/u-1/deactivate": () =>
        apiError(409, "last_admin", "The organization must keep at least one active admin."),
    });
    renderApp("/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Deactivate" }));
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining("Ravi Kumar"));
    expect(await screen.findByRole("alert")).toHaveTextContent("at least one active admin");
    expect(calls.some((c) => c.path === "/api/v1/users/u-1/deactivate")).toBe(true);
  });

  it("changes a role and resends an invitation", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/users": () => jsonResponse(page([ADMIN, RAVI, INVITED])),
      "PUT /api/v1/users/u-1/roles": () => jsonResponse({ ...RAVI, roles: ["supervisor"] }),
      "POST /api/v1/users/u-2/resend-invite": noContent,
    });
    renderApp("/users");
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("Role for Ravi Kumar"), "supervisor");
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ roles: ["supervisor"] }),
    );
    await user.click(screen.getByRole("button", { name: "Resend invite" }));
    expect(await screen.findByText("Invitation sent")).toBeInTheDocument();
  });

  it("is read-only for supervisors", async () => {
    mockApi({
      ...signedIn(
        makeMe({ roles: ["supervisor"], permissions: ["users:read"], data_scope: "team" }),
      ),
      "GET /api/v1/users": () => jsonResponse(page([RAVI])),
    });
    renderApp("/users");
    expect(await screen.findByText("Ravi Kumar")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Invite employee" })).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Actions" })).not.toBeInTheDocument();
  });
});
