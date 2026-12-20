import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "../../auth/session";
import {
  AGENT_ME,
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
import type { CallDetail, CallSummary, Insight, Transcript, UploadOptions, UploadTicket } from "../../types/calls";

/** Records the PUTs the browser sends to storage instead of making them. */
class FakeXhr {
  static sent: { method: string; url: string; headers: Record<string, string>; size: number }[] = [];
  static fail = false;
  upload: { onprogress: ((e: { loaded: number }) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  status = 0;
  private method = "";
  private url = "";
  private headers: Record<string, string> = {};
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }
  abort() {
    this.onabort?.();
  }
  send(body: Blob) {
    FakeXhr.sent.push({ method: this.method, url: this.url, headers: this.headers, size: body.size });
    queueMicrotask(() => {
      if (FakeXhr.fail) {
        this.onerror?.();
        return;
      }
      this.upload.onprogress?.({ loaded: body.size });
      this.status = 200;
      this.onload?.();
    });
  }
}

beforeEach(() => {
  FakeXhr.sent = [];
  FakeXhr.fail = false;
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
});
afterEach(() => setAccessToken(null));

const OPTIONS: UploadOptions = {
  extensions: ["flac", "m4a", "mp3", "ogg", "opus", "wav", "webm"],
  max_file_bytes: 200 * 1024 * 1024,
  storage_remaining_bytes: 5 * 1024 ** 3,
  minutes_remaining: 300,
  max_duration_minutes: 240,
  allowed_languages: ["en", "hi", "te"],
  consent_statement: "I confirm this call was recorded lawfully.",
  consent_statement_version: "2026-12-v1",
  agents_can_upload: false,
};

function summary(overrides: Partial<CallSummary> = {}): CallSummary {
  return {
    id: "c-1",
    status: "queued",
    direction: "inbound",
    started_at: "2026-12-18T04:00:00Z",
    duration_seconds: "185.000",
    language: "te",
    tags: ["billing"],
    customer_ref: "CRM-1042",
    external_id: null,
    agent: { id: "u-1", full_name: "Ravi Kumar" },
    team: { id: "t-1", name: "Alpha" },
    failure_code: null,
    failure_message: null,
    created_at: "2026-12-18T05:00:00Z",
    ...overrides,
  };
}

function detail(overrides: Partial<CallDetail> = {}): CallDetail {
  return {
    ...summary(),
    branch_id: null,
    uploaded_by: { id: "u-admin", full_name: "Asha Admin" },
    failure_details: null,
    consent_confirmed_by: { id: "u-admin", full_name: "Asha Admin" },
    consent_confirmed_at: "2026-12-18T05:00:00Z",
    consent_statement_version: "2026-12-v1",
    recording: {
      id: "r-1",
      status: "verified",
      original_filename: "morning.wav",
      content_type: "audio/wav",
      size_bytes: 2_960_044,
      declared_size_bytes: 2_960_044,
      container_format: "wav",
      codec: "pcm_s16le",
      channels: 1,
      sample_rate: 8000,
      duration_seconds: "185.000",
      uploaded_at: "2026-12-18T05:00:00Z",
      verified_at: "2026-12-18T05:00:03Z",
      purged_at: null,
      purge_reason: null,
    },
    processing: [],
    can_play: true,
    has_transcript: false,
    has_insights: false,
    can_reanalyze: false,
    can_reprocess: false,
    has_evaluation: false,
    can_reevaluate: false,
    ...overrides,
  };
}

const callsPage = (items: CallSummary[]) => ({ items, total: items.length, page: 1, page_size: 25 });

const TICKET: UploadTicket = {
  call_id: "c-new",
  recording_id: "r-new",
  method: "single",
  content_type: "audio/wav",
  url: "http://localhost:8333/callmind-recordings/org/x/uploads/r-new.wav?X-Amz-Signature=abc",
  parts: [],
  part_size_bytes: null,
  expires_at: "2026-12-19T06:00:00Z",
};

describe("Calls list", () => {
  it("lists calls with honest status and scope, and filters on the server", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/calls": () => jsonResponse(callsPage([summary()])),
    });
    renderApp("/calls");
    const row = (await screen.findByText("Ravi Kumar")).closest("tr")!;
    expect(within(row).getByText("Waiting for transcription")).toBeInTheDocument();
    expect(within(row).getByText("3:05")).toBeInTheDocument();
    expect(within(row).getByText("Telugu")).toBeInTheDocument();
    expect(screen.getByText(/transcribed with the model chosen in/)).toBeInTheDocument();
    expect(screen.getByText("All calls in your organization.")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Filter by status"), "failed");
    await waitFor(() => expect(calls.at(-1)?.search.get("status")).toBe("failed"));
  });

  it("agents see only their calls and can't upload unless allowed", async () => {
    mockApi({
      ...signedIn(AGENT_ME),
      "GET /api/v1/calls": () => jsonResponse(callsPage([])),
    });
    renderApp("/calls");
    expect(await screen.findByText("Your calls.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload recording" })).not.toBeInTheDocument();
  });
});

describe("Uploading a recording", () => {
  function uploadHandlers(extra: Record<string, () => Response | Promise<Response>> = {}) {
    return mockApi({
      ...signedIn(),
      "GET /api/v1/calls": () => jsonResponse(callsPage([])),
      "GET /api/v1/calls/upload-options": () => jsonResponse(OPTIONS),
      "GET /api/v1/users": () => jsonResponse(page([makeUser({ id: "u-1", full_name: "Ravi Kumar" })])),
      "POST /api/v1/calls/uploads": () => jsonResponse(TICKET, 201),
      "POST /api/v1/calls/c-new/upload/complete": () => jsonResponse(detail({ id: "c-new", status: "uploaded" })),
      "GET /api/v1/calls/c-new": () => jsonResponse(detail({ id: "c-new" })),
      ...extra,
    });
  }

  it("requires consent, sends the file straight to storage, then completes", async () => {
    const calls = uploadHandlers();
    const { router } = renderApp("/calls");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Upload recording" }));
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(within(dialog).getAllByRole("option").length).toBeGreaterThan(2));
    await user.selectOptions(within(dialog).getByLabelText("Agent"), "u-1");
    const file = new File([new Uint8Array(4096)], "morning.wav", { type: "audio/wav" });
    await user.upload(within(dialog).getByLabelText("Recording"), file);
    await user.type(within(dialog).getByLabelText("Customer reference (optional)"), "CRM-1042");
    await user.selectOptions(within(dialog).getByLabelText("Language (optional)"), "te");
    await user.type(within(dialog).getByLabelText("Tags (optional)"), "billing, escalation");

    const submit = within(dialog).getByRole("button", { name: "Upload" });
    expect(submit).toBeDisabled(); // consent not yet given
    await user.click(within(dialog).getByRole("checkbox"));
    expect(within(dialog).getByText(OPTIONS.consent_statement)).toBeInTheDocument();
    await user.click(submit);

    await waitFor(() => expect(router.state.location.pathname).toBe("/calls/c-new"));
    expect(calls.find((c) => c.path === "/api/v1/calls/uploads")?.body).toEqual({
      agent_id: "u-1",
      file_name: "morning.wav",
      content_type: "audio/wav",
      size_bytes: 4096,
      direction: "inbound",
      customer_ref: "CRM-1042",
      language: "te",
      tags: ["billing", "escalation"],
      consent_confirmed: true,
      consent_statement_version: "2026-12-v1",
    });
    // The audio went to storage, not to the API, with the signed content type.
    expect(FakeXhr.sent).toEqual([
      { method: "PUT", url: TICKET.url, headers: { "Content-Type": "audio/wav" }, size: 4096 },
    ]);
    expect(calls.some((c) => c.path === "/api/v1/calls/c-new/upload/complete")).toBe(true);
  });

  it("refuses non-audio files and files over the plan limit before uploading", async () => {
    const calls = uploadHandlers();
    renderApp("/calls");
    const user = userEvent.setup({ applyAccept: false });
    await user.click(await screen.findByRole("button", { name: "Upload recording" }));
    const dialog = screen.getByRole("dialog");
    await within(dialog).findByText(/up to 200 MB/);
    await user.upload(within(dialog).getByLabelText("Recording"), new File(["MZ"], "setup.exe"));
    expect(within(dialog).getByText(/Choose an audio file/)).toBeInTheDocument();
    const big = new File(["x"], "long.wav", { type: "audio/wav" });
    Object.defineProperty(big, "size", { value: 300 * 1024 * 1024 });
    await user.upload(within(dialog).getByLabelText("Recording"), big);
    expect(within(dialog).getByText(/at most 200 MB on your plan/)).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/v1/calls/uploads")).toBe(false);
  });

  it("cancels the upload on the server when sending the file fails", async () => {
    FakeXhr.fail = true;
    const calls = uploadHandlers({ "POST /api/v1/calls/c-new/upload/cancel": noContent });
    renderApp("/calls");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Upload recording" }));
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(within(dialog).getAllByRole("option").length).toBeGreaterThan(2));
    await user.selectOptions(within(dialog).getByLabelText("Agent"), "u-1");
    await user.upload(within(dialog).getByLabelText("Recording"), new File(["RIFF"], "a.wav", { type: "audio/wav" }));
    await user.click(within(dialog).getByRole("checkbox"));
    await user.click(within(dialog).getByRole("button", { name: "Upload" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("The upload failed");
    expect(calls.some((c) => c.path === "/api/v1/calls/c-new/upload/cancel")).toBe(true);
    expect(calls.some((c) => c.path.endsWith("/upload/complete"))).toBe(false);
  });

  it("shows the server's reason when the plan has no minutes left", async () => {
    uploadHandlers({
      "POST /api/v1/calls/uploads": () =>
        apiError(409, "monthly_minutes_exhausted", "You've used all of this month's call minutes on your plan."),
    });
    renderApp("/calls");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Upload recording" }));
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(within(dialog).getAllByRole("option").length).toBeGreaterThan(2));
    await user.selectOptions(within(dialog).getByLabelText("Agent"), "u-1");
    await user.upload(within(dialog).getByLabelText("Recording"), new File(["RIFF"], "a.wav", { type: "audio/wav" }));
    await user.click(within(dialog).getByRole("checkbox"));
    await user.click(within(dialog).getByRole("button", { name: "Upload" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("call minutes");
    expect(FakeXhr.sent).toEqual([]);
  });

  it("agents allowed to upload record calls for themselves only", async () => {
    const agent = makeMe({ ...AGENT_ME, permissions: [...AGENT_ME.permissions, "calls:upload"] });
    mockApi({
      ...signedIn(agent),
      "GET /api/v1/calls": () => jsonResponse(callsPage([])),
      "GET /api/v1/calls/upload-options": () => jsonResponse({ ...OPTIONS, agents_can_upload: true }),
    });
    renderApp("/calls");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Upload recording" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Agent: Ravi Agent (you)")).toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Agent")).not.toBeInTheDocument();
  });
});

describe("Call detail", () => {
  it("plays the recording through a short-lived link only when asked", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-1": () => jsonResponse(detail()),
      "POST /api/v1/calls/c-1/recording/playback": () =>
        jsonResponse({ url: "http://localhost:8333/x.wav?sig=1", expires_at: "2026-12-19T05:05:00Z", content_type: "audio/wav" }),
    });
    renderApp("/calls/c-1");
    expect(await screen.findByText(/The recording is valid and stored securely/)).toBeInTheDocument();
    expect(screen.getByText("Confirmed by Asha Admin", { exact: false })).toBeInTheDocument();
    expect(screen.queryByLabelText("Call recording")).not.toBeInTheDocument();
    expect(calls.some((c) => c.path.endsWith("/playback"))).toBe(false); // nothing until asked
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Play recording" }));
    const audio = await screen.findByLabelText("Call recording");
    expect(audio).toHaveAttribute("src", "http://localhost:8333/x.wav?sig=1");
  });

  it("explains failures and links a duplicate to the original", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-2": () =>
        jsonResponse(
          detail({
            id: "c-2",
            status: "failed",
            failure_code: "duplicate_recording",
            failure_message: "This recording has already been uploaded.",
            failure_details: { existing_call_id: "c-1" },
            recording: { ...detail().recording!, status: "rejected" },
            can_play: false,
          }),
        ),
    });
    renderApp("/calls/c-2");
    expect(await screen.findByRole("alert")).toHaveTextContent("already been uploaded");
    expect(screen.getByRole("link", { name: "Open the existing call" })).toHaveAttribute("href", "/calls/c-1");
    expect(screen.queryByRole("button", { name: "Play recording" })).not.toBeInTheDocument();
  });

  it("says when retention deleted the audio", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-3": () =>
        jsonResponse(
          detail({
            id: "c-3",
            recording: { ...detail().recording!, status: "purged", purge_reason: "retention", purged_at: "2026-12-19T01:00:00Z" },
            can_play: false,
          }),
        ),
    });
    renderApp("/calls/c-3");
    expect(await screen.findByText(/under your organization's retention policy/)).toBeInTheDocument();
  });

  it("deletes after confirmation; others don't see the button", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-1": () => jsonResponse(detail()),
      "DELETE /api/v1/calls/c-1": noContent,
      "GET /api/v1/calls": () => jsonResponse(callsPage([])),
    });
    const { router } = renderApp("/calls/c-1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Delete call" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/calls"));
    expect(calls.some((c) => c.method === "DELETE")).toBe(true);
  });

  it("hides delete from supervisors", async () => {
    mockApi({
      ...signedIn(makeMe({ roles: ["supervisor"], permissions: ["calls:read", "recordings:play"], data_scope: "team" })),
      "GET /api/v1/calls/c-1": () => jsonResponse(detail()),
    });
    renderApp("/calls/c-1");
    expect(await screen.findByRole("button", { name: "Play recording" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete call" })).not.toBeInTheDocument();
  });
});


const TRANSCRIPT: Transcript = {
  id: "tr-1",
  call_id: "c-1",
  provider: "openai_compatible",
  model: "gpt-4o-transcribe-diarize",
  profile: "openai-diarize",
  is_test_data: false,
  language: "te",
  language_hint: "te",
  confidence: null,
  speaker_source: "provider",
  word_count: 9,
  audio_seconds: "185.000",
  created_at: "2026-12-18T05:01:00Z",
  segments: [
    { idx: 0, start_ms: 0, end_ms: 4200, speaker: "agent", channel: null, text: "Hello, thank you for calling.", confidence: null },
    { idx: 1, start_ms: 65_000, end_ms: 70_000, speaker: "customer", channel: null, text: "My bill is wrong.", confidence: null },
  ],
};

describe("Transcript", () => {
  it("shows speakers and how they were decided, and plays from a clicked line", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-1": () => jsonResponse(detail({ status: "transcribed", has_transcript: true })),
      "GET /api/v1/calls/c-1/transcript": () => jsonResponse(TRANSCRIPT),
      "POST /api/v1/calls/c-1/recording/playback": () =>
        jsonResponse({ url: "http://localhost:8333/x.wav?sig=1", expires_at: "2026-12-19T05:05:00Z", content_type: "audio/wav" }),
    });
    renderApp("/calls/c-1");
    const panel = await screen.findByRole("region", { name: "Transcript" });
    expect(within(panel).getByText("My bill is wrong.")).toBeInTheDocument();
    expect(within(panel).getByText(/who is the agent is estimated/)).toBeInTheDocument();
    expect(within(panel).getByText(/Telugu · 9 words · gpt-4o-transcribe-diarize/)).toBeInTheDocument();
    expect(within(panel).queryByText(/Test data/)).not.toBeInTheDocument();
    expect(screen.getByText(/The transcript is ready/)).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(within(panel).getByRole("button", { name: /1:05 customer: My bill is wrong/ }));
    expect(await screen.findByLabelText("Call recording")).toHaveAttribute("src", "http://localhost:8333/x.wav?sig=1");
    expect(calls.filter((c) => c.path.endsWith("/playback"))).toHaveLength(1);
  });

  it("labels test-provider output as test data", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-1": () => jsonResponse(detail({ status: "transcribed", has_transcript: true })),
      "GET /api/v1/calls/c-1/transcript": () =>
        jsonResponse({ ...TRANSCRIPT, is_test_data: true, provider: "test", model: "test-transcriber", speaker_source: "channel" }),
    });
    renderApp("/calls/c-1");
    expect(await screen.findByRole("note")).toHaveTextContent("not by a real speech-to-text model");
    expect(screen.getByText(/one channel per party/)).toBeInTheDocument();
  });

  it("starts transcription again on request", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-1": () => jsonResponse(detail({ status: "queued", can_reprocess: true })),
      "POST /api/v1/calls/c-1/transcription/retry": () => jsonResponse(detail({ status: "transcribing", can_reprocess: false })),
    });
    renderApp("/calls/c-1");
    expect(await screen.findByText(/If no transcription model has been chosen yet/)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Transcribe now" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/transcription/retry"))).toBe(true));
    expect(await screen.findByText(/Transcribing the recording/)).toBeInTheDocument();
  });

  it("shows the reason when no model is selected", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-1": () => jsonResponse(detail({ status: "queued", can_reprocess: true })),
      "POST /api/v1/calls/c-1/transcription/retry": () =>
        apiError(409, "transcription_not_configured", "No transcription model is selected yet."),
    });
    renderApp("/calls/c-1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Transcribe now" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No transcription model is selected yet.");
  });
});


const INSIGHT: Insight = {
  id: "in-1",
  call_id: "c-1",
  transcript_id: "tr-1",
  is_test_data: false,
  provider: "openai_compatible",
  model: "chat-model",
  profile: "openai-analysis",
  prompt_version: "2026-12-v5",
  created_at: "2026-12-18T05:02:00Z",
  evidence_checked: 6,
  evidence_dropped: 2,
  input_tokens: 2000,
  output_tokens: 300,
  estimated_cost_usd: "0.0064",
  result: {
    summary: {
      short: "Customer reported a wrong bill; the agent corrected it.",
      detailed: "The customer called about a wrong bill. The agent fixed it.",
      key_points: [{ point: "The bill was wrong", segments: [1] }],
      unverified_numbers: ["1,350"],
    },
    sentiment: {
      overall: "mixed",
      score: -0.2,
      start: "negative",
      end: "positive",
      trend: "improved",
      rationale: "Upset at first, satisfied at the end.",
      evidence: [{ segment: 1, quote: "My bill is wrong", speaker: "customer", start_ms: 65000 }],
    },
    intent: {
      primary: "billing",
      other_description: "",
      secondary: [],
      confidence: "high",
      topics: ["wrong bill"],
      keywords: ["bill"],
      evidence: [],
    },
    outcome: {
      resolution: "resolved",
      resolution_rationale: "The bill was corrected.",
      follow_up_required: true,
      action_items: [{ description: "Apply the credit", owner: "agent", due: "by Friday", segments: [0] }],
      escalation: { kind: "requested", detected: false, unconfirmed_claim: true, reason: "", evidence: [] },
      issues: [
        {
          kind: "complaint",
          description: "Repeatedly wrong bill",
          evidence: [{ segment: 1, quote: "My bill is wrong", speaker: "customer", start_ms: 65000 }],
        },
      ],
      unverified_numbers: [],
    },
    agent: {
      tone: "professional",
      tone_rationale: "Polite and focused.",
      empathy: "shown",
      clarity: "clear",
      strengths: [],
      improvements: [],
      metrics: { available: false, reason: "speaker_roles_unknown" },
    },
    tracked_phrases: [
      { phrase: "cancel my account", count: 0, segments: [], first_at_ms: null, by_speaker: {} },
      { phrase: "thank you for calling", count: 1, segments: [0], first_at_ms: 0, by_speaker: { agent: 1 } },
    ],
    keywords: ["bill"],
  },
};

describe("AI insights", () => {
  it("shows the analysis with honest labels, warnings and playable evidence", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-1": () =>
        jsonResponse(detail({ status: "analyzed", has_transcript: true, has_insights: true })),
      "GET /api/v1/calls/c-1/insights": () => jsonResponse(INSIGHT),
      "GET /api/v1/calls/c-1/transcript": () => jsonResponse(TRANSCRIPT),
      "POST /api/v1/calls/c-1/recording/playback": () =>
        jsonResponse({ url: "http://localhost:8333/x.wav?sig=1", expires_at: "2026-12-19T05:05:00Z", content_type: "audio/wav" }),
    });
    renderApp("/calls/c-1");
    const panel = await screen.findByRole("region", { name: "AI insights" });
    expect(await within(panel).findByText("Customer reported a wrong bill; the agent corrected it.")).toBeInTheDocument();
    expect(within(panel).getByText(/AI-generated assessment, not verified facts/)).toBeInTheDocument();
    expect(within(panel).getByText(/2 unsupported items were left out/)).toBeInTheDocument();
    expect(within(panel).getByText(/Check these numbers against the recording: 1,350/)).toBeInTheDocument();
    expect(within(panel).getByText("Billing")).toBeInTheDocument();
    expect(within(panel).getByText("Follow-up needed")).toBeInTheDocument();
    expect(within(panel).getByText(/the transcript doesn.t confirm it/)).toBeInTheDocument();
    expect(within(panel).getByText(/Speaker roles aren.t known/)).toBeInTheDocument();
    expect(within(panel).getByText("not said")).toBeInTheDocument();
    expect(within(panel).getByText(/about \$0.0064/)).toBeInTheDocument();
    expect(within(panel).queryByText(/Test data/)).not.toBeInTheDocument();
    expect(screen.getByText(/AI analysis is ready/)).toBeInTheDocument();

    const user = userEvent.setup();
    const [quote] = within(panel).getAllByRole("button", { name: /Play from 1:05: My bill is wrong/ });
    await user.click(quote!);
    expect(await screen.findByLabelText("Call recording")).toHaveAttribute("src", "http://localhost:8333/x.wav?sig=1");
    expect(calls.filter((c) => c.path.endsWith("/playback"))).toHaveLength(1);
    // A key point links to its line using the transcript's timing.
    expect(within(panel).getByRole("button", { name: "Play line 1 from 1:05" })).toBeInTheDocument();
  });

  it("labels mock output as test data and hides cost when not provided", async () => {
    mockApi({
      ...signedIn(AGENT_ME),
      "GET /api/v1/calls/c-1": () => jsonResponse(detail({ status: "analyzed", has_insights: true })),
      "GET /api/v1/calls/c-1/insights": () =>
        jsonResponse({ ...INSIGHT, is_test_data: true, input_tokens: null, output_tokens: null, estimated_cost_usd: null }),
    });
    renderApp("/calls/c-1");
    const panel = await screen.findByRole("region", { name: "AI insights" });
    expect(await within(panel).findByText(/not by a real AI model/)).toBeInTheDocument();
    expect(within(panel).queryByText(/about \$/)).not.toBeInTheDocument();
  });

  it("shows the short summary and sentiment in the calls list", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/calls": () =>
        jsonResponse(
          callsPage([
            summary({
              status: "analyzed",
              insight: { summary_short: "Wrong bill fixed.", customer_sentiment: "negative", intent: "billing", is_test_data: false },
            }),
          ]),
        ),
    });
    renderApp("/calls");
    const row = (await screen.findByText("Wrong bill fixed.")).closest("tr")!;
    expect(within(row).getByText("Negative")).toBeInTheDocument();
    expect(within(row).getByText("Analyzed")).toBeInTheDocument();
  });
});


describe("Analyse again", () => {
  it("starts a new analysis and shows a failed analysis without calling the call failed", async () => {
    const calls = mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-1": () =>
        jsonResponse(
          detail({
            status: "transcribed",
            has_transcript: true,
            can_reanalyze: true,
            failure_code: "analysis_invalid_output",
            failure_message: "The analysis model's answer couldn't be used.",
          }),
        ),
      "GET /api/v1/calls/c-1/transcript": () => jsonResponse(TRANSCRIPT),
      "POST /api/v1/calls/c-1/analysis/retry": () =>
        jsonResponse(detail({ status: "analyzing", has_transcript: true, can_reanalyze: false })),
    });
    renderApp("/calls/c-1");
    expect(await screen.findByText(/AI analysis didn.t complete: The analysis model's answer couldn't be used/)).toBeInTheDocument();
    expect(screen.getByText(/The transcript below is unaffected/)).toBeInTheDocument();
    expect(screen.queryByText("Failed")).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Analyse now" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/analysis/retry"))).toBe(true));
    expect(await screen.findByText(/Analysing the transcript/)).toBeInTheDocument();
  });

  it("shows the reason when no analysis model is selected", async () => {
    mockApi({
      ...signedIn(),
      "GET /api/v1/calls/c-1": () => jsonResponse(detail({ status: "transcribed", can_reanalyze: true })),
      "POST /api/v1/calls/c-1/analysis/retry": () =>
        apiError(409, "analysis_not_configured", "No analysis model is selected yet."),
    });
    renderApp("/calls/c-1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Analyse now" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No analysis model is selected yet.");
  });
});
