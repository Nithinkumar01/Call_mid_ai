import { afterEach, describe, expect, it, vi } from "vitest";

import { jsonResponse } from "../test/utils";
import { ApiError, apiRequest, configureAuth } from "./api";

describe("apiRequest", () => {
  it("returns parsed JSON on success", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ ok: true })));
    await expect(apiRequest("/x")).resolves.toEqual({ ok: true });
  });

  it("turns the backend error envelope into ApiError", async () => {
    const body = { error: { code: "email_taken", message: "Email already registered.", request_id: "r-1" } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(body, 409)));
    const err = await apiRequest("/x").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, code: "email_taken", requestId: "r-1", message: "Email already registered." });
  });

  it("handles non-JSON error responses", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response("Bad Gateway", { status: 502, headers: { "X-Request-ID": "r-2" } })),
    );
    const err = await apiRequest("/x").catch((e: unknown) => e);
    expect(err).toMatchObject({ status: 502, code: "http_error", requestId: "r-2" });
  });

  it("reports network failures as network_error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const err = await apiRequest("/x").catch((e: unknown) => e);
    expect(err).toMatchObject({ status: 0, code: "network_error" });
  });

  it("sends JSON content type only when there is a body", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({}));
    vi.stubGlobal("fetch", fetchMock);
    await apiRequest("/x", { method: "POST", body: JSON.stringify({ a: 1 }) });
    const headers = fetchMock.mock.calls[0]?.[1]?.headers as Headers;
    expect(headers.get("Content-Type")).toBe("application/json");
  });
});

describe("authenticated requests", () => {
  afterEach(() => configureAuth(null));

  function hooks(token: string | null, refreshed: string | null) {
    const value = {
      getAccessToken: vi.fn(() => token),
      refresh: vi.fn(async () => refreshed),
      onSessionEnded: vi.fn(),
    };
    configureAuth(value);
    return value;
  }

  const unauthorized = () =>
    jsonResponse({ error: { code: "token_expired", message: "Expired", request_id: "r" } }, 401);

  it("sends the bearer token only when asked", async () => {
    hooks("tok-1", null);
    const fetchMock = vi.fn().mockImplementation(async () => jsonResponse({}));
    vi.stubGlobal("fetch", fetchMock);
    await apiRequest("/public");
    await apiRequest("/private", {}, { auth: true });
    const auth = (i: number) => new Headers(fetchMock.mock.calls[i]?.[1].headers).get("Authorization");
    expect(auth(0)).toBeNull();
    expect(auth(1)).toBe("Bearer tok-1");
  });

  it("refreshes once on 401 and retries with the new token", async () => {
    const h = hooks("old", "new");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(unauthorized())
      .mockResolvedValueOnce(jsonResponse({ ok: 1 }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(apiRequest("/me", {}, { auth: true })).resolves.toEqual({ ok: 1 });
    expect(h.refresh).toHaveBeenCalledTimes(1);
    expect(new Headers(fetchMock.mock.calls[1]?.[1].headers).get("Authorization")).toBe("Bearer new");
    expect(h.onSessionEnded).not.toHaveBeenCalled();
  });

  it("ends the session when the refresh fails, without retrying", async () => {
    const h = hooks("old", null);
    const fetchMock = vi.fn().mockResolvedValue(unauthorized());
    vi.stubGlobal("fetch", fetchMock);
    const err = await apiRequest("/me", {}, { auth: true }).catch((e: unknown) => e);
    expect(err).toMatchObject({ status: 401 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(h.onSessionEnded).toHaveBeenCalledTimes(1);
  });

  it("never loops: a second 401 after refresh is final", async () => {
    const h = hooks("old", "new");
    const fetchMock = vi.fn().mockImplementation(async () => unauthorized());
    vi.stubGlobal("fetch", fetchMock);
    await expect(apiRequest("/me", {}, { auth: true })).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(h.refresh).toHaveBeenCalledTimes(1);
  });
});

describe("ApiError extras", () => {
  it("exposes validation issues and Retry-After", async () => {
    const body = {
      error: {
        code: "validation_error",
        message: "The request is invalid.",
        request_id: "r",
        details: [{ loc: ["body"], msg: "Value error, password is too common", type: "value_error" }],
      },
    };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(body, 422)));
    const err = (await apiRequest("/x").catch((e: unknown) => e)) as ApiError;
    expect(err.issues).toEqual(["password is too common"]);

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ error: { code: "rate_limited", message: "Slow down", request_id: "r" } }, 429, { "Retry-After": "42" })),
    );
    const limited = (await apiRequest("/x").catch((e: unknown) => e)) as ApiError;
    expect(limited.retryAfter).toBe(42);
  });
});
