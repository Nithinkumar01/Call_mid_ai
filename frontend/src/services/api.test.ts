import { describe, expect, it, vi } from "vitest";

import { jsonResponse } from "../test/utils";
import { ApiError, apiRequest } from "./api";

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
