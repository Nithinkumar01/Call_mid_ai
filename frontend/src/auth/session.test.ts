import { afterEach, describe, expect, it, vi } from "vitest";

import { jsonResponse } from "../test/utils";
import { safeNext } from "./redirect";
import { getAccessToken, refreshAccessToken, setAccessToken } from "./session";

afterEach(() => setAccessToken(null));

describe("refreshAccessToken", () => {
  it("is single-flight: concurrent callers share one request", async () => {
    let resolve!: (r: Response) => void;
    const fetchMock = vi.fn(() => new Promise<Response>((r) => (resolve = r)));
    vi.stubGlobal("fetch", fetchMock);

    const a = refreshAccessToken();
    const b = refreshAccessToken();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    resolve(jsonResponse({ access_token: "fresh", token_type: "bearer", expires_in: 900 }));
    await expect(Promise.all([a, b])).resolves.toEqual(["fresh", "fresh"]);
    expect(getAccessToken()).toBe("fresh");

    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(new Headers(init.headers).get("X-CallMind-CSRF")).toBe("1");
    expect(init.method).toBe("POST");
  });

  it("returns null (signed out) when the server rejects the cookie", async () => {
    setAccessToken("stale");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({ error: { code: "session_revoked", message: "Ended", request_id: "r" } }, 401),
      ),
    );
    await expect(refreshAccessToken()).resolves.toBeNull();
    expect(getAccessToken()).toBeNull();
  });

  it("does not sign out on a network failure", async () => {
    setAccessToken("keep");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    await expect(refreshAccessToken()).rejects.toMatchObject({ code: "network_error" });
    expect(getAccessToken()).toBe("keep");
  });

  it("serializes through the Web Locks API when available", async () => {
    const request = vi.fn((_name: string, cb: () => Promise<unknown>) => cb());
    vi.stubGlobal("navigator", { ...navigator, locks: { request } });
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(jsonResponse({ access_token: "t", token_type: "bearer", expires_in: 1 })),
    );
    await refreshAccessToken();
    expect(request).toHaveBeenCalledWith("callmind-auth-refresh", expect.any(Function));
  });
});

describe("safeNext", () => {
  it.each([
    [null, "/"],
    ["/users?page=2", "/users?page=2"],
    ["https://evil.example.com", "/"],
    ["//evil.example.com", "/"],
    ["/\\evil.example.com", "/"],
    ["users", "/"],
  ])("%s -> %s", (input, expected) => {
    expect(safeNext(input)).toBe(expected);
  });
});
