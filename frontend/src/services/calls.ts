import { ApiError, apiRequest, jsonBody } from "./api";
import { toQuery } from "./organization";
import type { Page } from "../types/auth";
import type {
  CallDetail,
  CallStatus,
  CallSummary,
  Direction,
  Insight,
  Playback,
  Transcript,
  UploadOptions,
  UploadTicket,
} from "../types/calls";

const CALLS = "/api/v1/calls";
const auth = { auth: true } as const;

export interface CallFilters {
  q?: string | undefined;
  status?: CallStatus | "" | undefined;
  direction?: Direction | "" | undefined;
  agent_id?: string | undefined;
  team_id?: string | undefined;
  page?: number | undefined;
  page_size?: number | undefined;
}

export interface UploadInput {
  agent_id: string;
  file_name: string;
  content_type: string;
  size_bytes: number;
  direction: Direction;
  started_at?: string | undefined;
  customer_ref?: string | undefined;
  external_id?: string | undefined;
  language?: string | undefined;
  tags?: string[] | undefined;
  consent_confirmed: true;
  consent_statement_version: string;
}

function compact(input: object): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(input).filter(
      ([, v]) => v !== undefined && v !== "" && !(Array.isArray(v) && v.length === 0),
    ),
  );
}

export const callsApi = {
  options: () => apiRequest<UploadOptions>(`${CALLS}/upload-options`, {}, auth),
  list: (filters: CallFilters = {}) =>
    apiRequest<Page<CallSummary>>(`${CALLS}${toQuery({ ...filters })}`, {}, auth),
  get: (id: string) => apiRequest<CallDetail>(`${CALLS}/${id}`, {}, auth),
  startUpload: (input: UploadInput) =>
    apiRequest<UploadTicket>(
      `${CALLS}/uploads`,
      { method: "POST", body: jsonBody(compact(input)) },
      auth,
    ),
  complete: (id: string) =>
    apiRequest<CallDetail>(`${CALLS}/${id}/upload/complete`, { method: "POST" }, auth),
  cancel: (id: string) =>
    apiRequest<null>(`${CALLS}/${id}/upload/cancel`, { method: "POST" }, auth),
  playback: (id: string) =>
    apiRequest<Playback>(`${CALLS}/${id}/recording/playback`, { method: "POST" }, auth),
  remove: (id: string) => apiRequest<null>(`${CALLS}/${id}`, { method: "DELETE" }, auth),
  transcript: (id: string) => apiRequest<Transcript>(`${CALLS}/${id}/transcript`, {}, auth),
  insights: (id: string) => apiRequest<Insight>(`${CALLS}/${id}/insights`, {}, auth),
  reanalyze: (id: string) =>
    apiRequest<CallDetail>(`${CALLS}/${id}/analysis/retry`, { method: "POST" }, auth),
  reprocess: (id: string) =>
    apiRequest<CallDetail>(`${CALLS}/${id}/transcription/retry`, { method: "POST" }, auth),
};

export class UploadAbortedError extends Error {
  constructor() {
    super("The upload was cancelled.");
  }
}

/** PUT one body to a signed storage URL, reporting progress. No credentials are sent. */
function putToStorage(
  url: string,
  body: Blob,
  contentType: string | null,
  onProgress: (loaded: number) => void,
  signal: AbortSignal,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    if (contentType) xhr.setRequestHeader("Content-Type", contentType);
    xhr.upload.onprogress = (e) => onProgress(e.loaded);
    const fail = (code: string, message: string) =>
      reject(new ApiError(xhr.status, { code, message, request_id: null }));
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : fail(
            "storage_rejected",
            xhr.status === 403
              ? "The upload link has expired. Start the upload again."
              : `Storage refused the upload (${xhr.status}). Please try again.`,
          );
    xhr.onerror = () =>
      fail("upload_failed", "The upload failed. Check your connection and try again.");
    xhr.onabort = () => reject(new UploadAbortedError());
    signal.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(body);
  });
}

/**
 * Send the file straight to storage with the ticket's signed URLs (the API never sees the
 * audio). Multipart uploads send one part at a time, which keeps memory and retries small.
 */
export async function sendFile(
  ticket: UploadTicket,
  file: Blob,
  onProgress: (fraction: number) => void,
  signal: AbortSignal,
): Promise<void> {
  const total = file.size || 1;
  if (ticket.method === "single") {
    await putToStorage(
      ticket.url ?? "",
      file,
      ticket.content_type,
      (loaded) => onProgress(loaded / total),
      signal,
    );
    onProgress(1);
    return;
  }
  const partSize = ticket.part_size_bytes ?? 0;
  let done = 0;
  for (const part of ticket.parts) {
    if (signal.aborted) throw new UploadAbortedError();
    const start = (part.part_number - 1) * partSize;
    const chunk = file.slice(start, start + part.size_bytes);
    // Part URLs are signed without a content type.
    await putToStorage(part.url, chunk, null, (loaded) => onProgress((done + loaded) / total), signal);
    done += part.size_bytes;
  }
  onProgress(1);
}
