import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { vi } from "vitest";

import { routes } from "../routes";
import type { Me, Page, User } from "../types/auth";
import { jsonResponse } from "./utils";

export interface Call {
  method: string;
  path: string;
  search: URLSearchParams;
  headers: Headers;
  body: unknown;
}

type Handler = (call: Call) => Response | Promise<Response>;

/**
 * Fake backend: handlers keyed by "METHOD /path" (no query string). Unmatched requests fail
 * the test loudly instead of hanging. Returns the list of calls for assertions.
 */
export function mockApi(handlers: Record<string, Handler>) {
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input), "http://localhost");
    const method = (init.method ?? "GET").toUpperCase();
    const call: Call = {
      method,
      path: url.pathname,
      search: url.searchParams,
      headers: new Headers(init.headers),
      body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
    };
    calls.push(call);
    const handler = handlers[`${method} ${url.pathname}`];
    if (!handler) throw new Error(`Unexpected request: ${method} ${url.pathname}`);
    return handler(call);
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

export const noContent = () => new Response(null, { status: 204 });

export const apiError = (status: number, code: string, message: string, details?: unknown) =>
  jsonResponse({ error: { code, message, request_id: "req-123", details } }, status);

export const tokens = (token = "access-1") =>
  jsonResponse({ access_token: token, token_type: "bearer", expires_in: 900 });

export function makeMe(overrides: Partial<Me> = {}): Me {
  return {
    id: "u-admin",
    email: "asha@acme.example.com",
    full_name: "Asha Admin",
    phone: null,
    employee_code: null,
    status: "active",
    is_platform_admin: false,
    roles: ["org_admin"],
    permissions: [
      "organization:read",
      "organization:update",
      "users:read",
      "users:manage",
      "teams:read",
      "teams:manage",
      "branches:read",
      "branches:manage",
      "calls:read",
      "calls:upload",
      "calls:delete",
      "recordings:play",
    ],
    data_scope: "organization",
    organization: {
      id: "o-1",
      name: "Acme BPO",
      slug: "acme-bpo",
      status: "trialing",
      industry: "bpo",
      timezone: "Asia/Kolkata",
    },
    subscription: {
      plan_code: "trial",
      plan_name: "Trial",
      status: "trialing",
      trial_ends_at: "2027-01-02T00:00:00Z",
      limits: { seats: 5 },
    },
    last_login_at: null,
    ...overrides,
  };
}

export const AGENT_ME = makeMe({
  id: "u-agent",
  full_name: "Ravi Agent",
  roles: ["agent"],
  permissions: ["organization:read", "calls:read"],
  data_scope: "own",
});

export function makeUser(overrides: Partial<User> = {}): User {
  return {
    id: "u-1",
    email: "ravi@acme.example.com",
    full_name: "Ravi Kumar",
    phone: null,
    employee_code: "AG-1",
    branch_id: null,
    team: null,
    languages: [],
    hire_date: null,
    status: "active",
    roles: ["agent"],
    last_login_at: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

export const page = (items: User[], total = items.length, pageNo = 1): Page<User> => ({
  items,
  total,
  page: pageNo,
  page_size: 25,
});

/** Signed-in handlers: the refresh cookie works and /me returns `me`. */
export function signedIn(me: Me = makeMe()): Record<string, Handler> {
  return {
    "POST /api/v1/auth/refresh": () => tokens(),
    "GET /api/v1/me": () => jsonResponse(me),
    // Picker options; tests override these when they matter.
    "GET /api/v1/teams": () => jsonResponse(emptyPage()),
    "GET /api/v1/branches": () => jsonResponse(emptyPage()),
    "GET /api/v1/organization/logo-url": () =>
      jsonResponse({ url: null, expires_at: null, updated_at: null }),
  };
}

export const emptyPage = () => ({ items: [], total: 0, page: 1, page_size: 100 });

export const PLATFORM_ME = makeMe({
  id: "u-root",
  full_name: "Root Admin",
  email: "root@callmind.example.com",
  is_platform_admin: true,
  roles: ["platform_admin"],
  permissions: ["platform:organizations.manage", "platform:config.manage", "organization:read"],
  data_scope: "platform",
  organization: null,
  subscription: null,
});

export const signedOut: Record<string, Handler> = {
  "POST /api/v1/auth/refresh": () => apiError(401, "session_missing", "Your session has ended."),
};

export function renderApp(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const result = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...result, router };
}
