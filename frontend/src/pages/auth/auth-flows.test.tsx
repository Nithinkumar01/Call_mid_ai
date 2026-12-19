import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { setAccessToken } from "../../auth/session";
import {
  AGENT_ME,
  apiError,
  makeMe,
  mockApi,
  noContent,
  page,
  renderApp,
  signedIn,
  signedOut,
  tokens,
} from "../../test/api";
import { jsonResponse } from "../../test/utils";

afterEach(() => setAccessToken(null));

describe("session bootstrap and guards", () => {
  it("sends anonymous visitors to sign in, then back where they were going", async () => {
    let loggedIn = false;
    const calls = mockApi({
      "POST /api/v1/auth/refresh": () =>
        loggedIn ? tokens() : apiError(401, "session_missing", "No session"),
      "POST /api/v1/auth/login": () => {
        loggedIn = true;
        return tokens("access-after-login");
      },
      "GET /api/v1/me": () => jsonResponse(makeMe()),
      "GET /api/v1/users": () => jsonResponse(page([])),
    });
    const { router } = renderApp("/users");

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(router.state.location.search).toBe("?next=%2Fusers");

    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Work email"), "asha@acme.example.com");
    await user.type(screen.getByLabelText("Password"), "Correct-Horse-Battery-42");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Employees" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/users");
    const login = calls.find((c) => c.path === "/api/v1/auth/login");
    expect(login?.body).toEqual({ email: "asha@acme.example.com", password: "Correct-Horse-Battery-42" });
    const me = calls.find((c) => c.path === "/api/v1/me");
    expect(me?.headers.get("Authorization")).toBe("Bearer access-after-login");
  });

  it("restores the session from the refresh cookie on reload", async () => {
    mockApi(signedIn());
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Welcome, Asha" })).toBeInTheDocument();
    expect(screen.getByText("Acme BPO", { selector: "p.text-lg" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Employees" })).toBeInTheDocument();
  });

  it("shows the server's message and reference on failed sign-in, and clears the password", async () => {
    mockApi({
      ...signedOut,
      "POST /api/v1/auth/login": () =>
        apiError(401, "invalid_credentials", "Invalid email or password."),
    });
    renderApp("/login");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Work email"), "asha@acme.example.com");
    await user.type(screen.getByLabelText("Password"), "wrong-password-1");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Invalid email or password.");
    expect(alert).toHaveTextContent("Reference: req-123");
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });

  it("hides and blocks employee management for agents", async () => {
    mockApi(signedIn(AGENT_ME));
    renderApp("/users");
    expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Employees" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "My account" })).toBeInTheDocument();
  });

  it("signs out: calls the API with the CSRF header and returns to sign-in", async () => {
    const calls = mockApi({ ...signedIn(), "POST /api/v1/auth/logout": noContent });
    renderApp("/");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    const logout = calls.find((c) => c.path === "/api/v1/auth/logout");
    expect(logout?.headers.get("X-CallMind-CSRF")).toBe("1");
  });
});

describe("register", () => {
  it("requires accepting the terms and shows server validation details", async () => {
    const calls = mockApi({
      ...signedOut,
      "POST /api/v1/auth/register": () =>
        apiError(422, "validation_error", "The request is invalid.", [
          { loc: ["body"], msg: "Value error, password is too common", type: "value_error" },
        ]),
    });
    renderApp("/register");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Organization name"), "Acme BPO");
    await user.type(screen.getByLabelText("Your full name"), "Asha Admin");
    await user.type(screen.getByLabelText("Work email"), "asha@acme.example.com");
    await user.type(screen.getByLabelText("Password"), "short");
    expect(screen.getByText("Use at least 10 characters.")).toBeInTheDocument();
    await user.clear(screen.getByLabelText("Password"));
    await user.type(screen.getByLabelText("Password"), "password1234");

    const submit = screen.getByRole("button", { name: "Create organization" });
    expect(submit).toBeDisabled();
    await user.click(screen.getByLabelText(/I accept the terms/));
    await user.click(submit);

    expect(await screen.findByRole("alert")).toHaveTextContent("password is too common");
    expect(calls.find((c) => c.path === "/api/v1/auth/register")?.body).toMatchObject({
      organization_name: "Acme BPO",
      industry: "bpo",
      accept_terms: true,
    });
  });
});

describe("password reset and invitations", () => {
  it("forgot password always shows the same confirmation", async () => {
    const calls = mockApi({
      ...signedOut,
      "POST /api/v1/auth/password/forgot": () =>
        jsonResponse({ message: "If an account exists…" }, 202),
    });
    renderApp("/forgot-password");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Work email"), "who@acme.example.com");
    await user.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "If an account exists for who@acme.example.com",
    );
    expect(calls.at(-1)?.body).toEqual({ email: "who@acme.example.com" });
  });

  it("a link without a token explains what to do", async () => {
    mockApi(signedOut);
    renderApp("/accept-invite");
    expect(await screen.findByRole("alert")).toHaveTextContent("Ask your admin to resend it");
  });

  it("accepting an invitation sets the password with the emailed token", async () => {
    const calls = mockApi({ ...signedOut, "POST /api/v1/auth/password/reset": noContent });
    renderApp("/accept-invite?token=tok_abcdefghijklmnopqrstuvwxyz");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("New password"), "Correct-Horse-Battery-42");
    await user.type(screen.getByLabelText("Confirm password"), "Correct-Horse-Battery-4");
    expect(screen.getByText("Passwords don't match.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Activate account" })).toBeDisabled();
    await user.type(screen.getByLabelText("Confirm password"), "2");
    await user.click(screen.getByRole("button", { name: "Activate account" }));

    expect(await screen.findByText(/Your account is active/)).toBeInTheDocument();
    expect(calls.at(-1)?.body).toEqual({
      token: "tok_abcdefghijklmnopqrstuvwxyz",
      new_password: "Correct-Horse-Battery-42",
    });
  });

  it("an expired or used reset link offers a new one", async () => {
    mockApi({
      ...signedOut,
      "POST /api/v1/auth/password/reset": () =>
        apiError(400, "invalid_token", "This link is invalid or has expired."),
    });
    renderApp("/reset-password?token=tok_abcdefghijklmnopqrstuvwxyz");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("New password"), "Correct-Horse-Battery-42");
    await user.type(screen.getByLabelText("Confirm password"), "Correct-Horse-Battery-42");
    await user.click(screen.getByRole("button", { name: "Set new password" }));
    await waitFor(() =>
      expect(screen.getByRole("link", { name: "Request a new link" })).toBeInTheDocument(),
    );
  });
});
