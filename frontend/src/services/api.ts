/**
 * API client.
 *
 * Every backend error uses one envelope: { error: { code, message, request_id, details? } }.
 * This client turns it into an ApiError so screens can show a friendly message plus the
 * request id (which support can match to server logs).
 *
 * Authenticated requests (`{ auth: true }`) carry the in-memory access token. On a 401 the
 * client asks the auth layer to refresh once and retries; a second 401 is final.
 */

export interface ApiErrorBody {
  code: string;
  message: string;
  request_id: string | null;
  details?: unknown;
}

export interface ValidationIssue {
  loc: (string | number)[];
  msg: string;
  type: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: unknown;
  /** The parsed body, when the server returned JSON (e.g. a 503 readiness report). */
  readonly body: unknown;
  /** Seconds to wait, from a 429's Retry-After header. */
  readonly retryAfter: number | null;

  constructor(
    status: number,
    error: ApiErrorBody,
    body: unknown = undefined,
    retryAfter: number | null = null,
  ) {
    super(error.message);
    this.name = "ApiError";
    this.status = status;
    this.code = error.code;
    this.requestId = error.request_id;
    this.details = error.details;
    this.body = body;
    this.retryAfter = retryAfter;
  }

  /** Field-level problems from a 422, with pydantic's "Value error, " prefix removed. */
  get issues(): string[] {
    if (!Array.isArray(this.details)) return [];
    return (this.details as ValidationIssue[])
      .map((d) => (typeof d?.msg === "string" ? d.msg.replace(/^Value error, /, "") : ""))
      .filter(Boolean);
  }
}

function isErrorEnvelope(value: unknown): value is { error: ApiErrorBody } {
  if (typeof value !== "object" || value === null || !("error" in value)) return false;
  const error = (value as { error: unknown }).error;
  return typeof error === "object" && error !== null && "code" in error && "message" in error;
}

export const CSRF_HEADER = "X-CallMind-CSRF";

export interface AuthHooks {
  getAccessToken(): string | null;
  /** Obtain a new access token; resolves to null when the session is over. */
  refresh(): Promise<string | null>;
  /** Called when a refresh could not restore the session. */
  onSessionEnded(): void;
}

let authHooks: AuthHooks | null = null;

export function configureAuth(hooks: AuthHooks | null): void {
  authHooks = hooks;
}

export interface RequestOptions {
  /** Attach the access token and refresh once on 401. */
  auth?: boolean;
}

async function send(path: string, init: RequestInit, token: string | null): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  // JSON bodies are strings; binary bodies (e.g. a logo image) keep the type they were given.
  if (typeof init.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token) headers.set("Authorization", `Bearer ${token}`);
  try {
    // same-origin: the refresh cookie (httpOnly, path /api/v1/auth) is sent automatically.
    return await fetch(path, { ...init, headers, credentials: "same-origin" });
  } catch {
    throw new ApiError(0, {
      code: "network_error",
      message: "Cannot reach the server. Check your connection and try again.",
      request_id: null,
    });
  }
}

async function parse<T>(response: Response): Promise<T> {
  const contentType = response.headers.get("Content-Type") ?? "";
  const body: unknown = contentType.includes("application/json") ? await response.json() : null;

  if (!response.ok) {
    const retryAfter = Number(response.headers.get("Retry-After")) || null;
    if (isErrorEnvelope(body)) throw new ApiError(response.status, body.error, body, retryAfter);
    throw new ApiError(
      response.status,
      {
        code: "http_error",
        message: `Request failed (${response.status}).`,
        request_id: response.headers.get("X-Request-ID"),
      },
      body,
      retryAfter,
    );
  }
  return body as T;
}

async function authorized(path: string, init: RequestInit, options: RequestOptions): Promise<Response> {
  const hooks = options.auth ? authHooks : null;
  let response = await send(path, init, hooks?.getAccessToken() ?? null);

  if (hooks && response.status === 401) {
    // The token expired, or another tab rotated the session. Try once with a fresh token.
    const fresh = await hooks.refresh().catch(() => null);
    if (fresh === null) {
      hooks.onSessionEnded();
    } else {
      response = await send(path, init, fresh);
    }
  }
  return response;
}

export async function apiRequest<T>(
  path: string,
  init: RequestInit = {},
  options: RequestOptions = {},
): Promise<T> {
  return parse<T>(await authorized(path, init, options));
}

/** A signed-in file download (e.g. a CSV report): fetched with the token, then saved. */
export async function apiDownload(path: string, fallbackName: string): Promise<void> {
  const response = await authorized(path, {}, { auth: true });
  if (!response.ok) await parse<never>(response); // throws the server's error
  const blob = await response.blob();
  const match = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "");
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = match?.[1] ?? fallbackName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

export function jsonBody(value: unknown): string {
  return JSON.stringify(value);
}
