/**
 * Minimal API client.
 *
 * Every backend error uses one envelope: { error: { code, message, request_id, details? } }.
 * This client turns it into an ApiError so screens can show a friendly message plus the
 * request id (which support can match to server logs).
 */

export interface ApiErrorBody {
  code: string;
  message: string;
  request_id: string | null;
  details?: unknown;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: unknown;
  /** The parsed body, when the server returned JSON (e.g. a 503 readiness report). */
  readonly body: unknown;

  constructor(status: number, error: ApiErrorBody, body: unknown = undefined) {
    super(error.message);
    this.name = "ApiError";
    this.status = status;
    this.code = error.code;
    this.requestId = error.request_id;
    this.details = error.details;
    this.body = body;
  }
}

function isErrorEnvelope(value: unknown): value is { error: ApiErrorBody } {
  if (typeof value !== "object" || value === null || !("error" in value)) return false;
  const error = (value as { error: unknown }).error;
  return typeof error === "object" && error !== null && "code" in error && "message" in error;
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body !== undefined && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  let response: Response;
  try {
    response = await fetch(path, { ...init, headers, credentials: "same-origin" });
  } catch {
    throw new ApiError(0, {
      code: "network_error",
      message: "Cannot reach the server. Check your connection and try again.",
      request_id: null,
    });
  }

  const contentType = response.headers.get("Content-Type") ?? "";
  const body: unknown = contentType.includes("application/json") ? await response.json() : null;

  if (!response.ok) {
    if (isErrorEnvelope(body)) throw new ApiError(response.status, body.error, body);
    throw new ApiError(
      response.status,
      {
        code: "http_error",
        message: `Request failed (${response.status}).`,
        request_id: response.headers.get("X-Request-ID"),
      },
      body,
    );
  }
  return body as T;
}
