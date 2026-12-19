/**
 * Access-token store and refresh.
 *
 * The access token lives only in memory (never localStorage), so a script injected into the
 * page cannot read a long-lived credential. The refresh token is an httpOnly cookie the page
 * never sees. Reloading the page restores the session through one refresh call.
 *
 * Refreshes are single-flight: within a tab through a shared promise, and across tabs through
 * the Web Locks API. That matters because the server rotates the refresh token on every use
 * and treats a rotated token presented again as theft (it revokes the whole session family).
 * With the lock, a second tab waits and then sends the already-rotated cookie.
 */

import { ApiError, apiRequest, CSRF_HEADER } from "../services/api";
import type { TokenResponse } from "../types/auth";

const REFRESH_LOCK = "callmind-auth-refresh";

let accessToken: string | null = null;
let inflight: Promise<string | null> | null = null;

export function getAccessToken(): string | null {
  return accessToken;
}

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

async function requestRefresh(): Promise<string | null> {
  try {
    const tokens = await apiRequest<TokenResponse>("/api/v1/auth/refresh", {
      method: "POST",
      headers: { [CSRF_HEADER]: "1" },
    });
    accessToken = tokens.access_token;
    return accessToken;
  } catch (error) {
    if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
      accessToken = null;
      return null; // no session (or it ended): the caller signs out
    }
    throw error; // network / server problem: not a reason to sign the user out
  }
}

export function refreshAccessToken(): Promise<string | null> {
  if (!inflight) {
    const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
    const run = locks ? locks.request(REFRESH_LOCK, requestRefresh) : requestRefresh();
    inflight = run.finally(() => {
      inflight = null;
    });
  }
  return inflight;
}
