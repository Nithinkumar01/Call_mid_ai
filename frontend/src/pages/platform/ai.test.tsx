import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { setAccessToken } from "../../auth/session";
import { mockApi, PLATFORM_ME, renderApp, signedIn } from "../../test/api";
import { jsonResponse } from "../../test/utils";
import {
  ANALYSIS_PRESETS,
  PRESETS,
  type AnalysisSettings,
  type AnalysisSettingsResponse,
  type TranscriptionSettings,
  type TranscriptionSettingsResponse,
} from "../../types/ai";

afterEach(() => setAccessToken(null));

function response(settings: TranscriptionSettings, keys: string[] = []): TranscriptionSettingsResponse {
  return {
    settings,
    status: settings.profiles.map((p) => ({
      name: p.name,
      key_configured: p.api_key_env === null || keys.includes(p.api_key_env),
    })),
    available_key_names: keys,
    environment: "development",
    test_provider_allowed: true,
  };
}

const openai = PRESETS.find((p) => p.id === "openai-diarize")!.profile;

function analysisResponse(settings: AnalysisSettings, keys: string[] = []): AnalysisSettingsResponse {
  return {
    settings,
    status: settings.profiles.map((p) => ({
      name: p.name,
      key_configured: p.api_key_env === null || keys.includes(p.api_key_env),
    })),
    available_key_names: keys,
    environment: "development",
    test_provider_allowed: true,
  };
}

const EMPTY_ANALYSIS = {
  "GET /api/v1/platform/ai/analysis": () => jsonResponse(analysisResponse({ active_profile: null, profiles: [] })),
};

describe("AI settings", () => {
  it("is only in the platform admin's menu", async () => {
    mockApi({
      ...signedIn(PLATFORM_ME),
      ...EMPTY_ANALYSIS,
      "GET /api/v1/platform/ai/transcription": () => jsonResponse(response({ active_profile: null, profiles: [] })),
    });
    renderApp("/platform/ai");
    expect(await screen.findByRole("link", { name: "AI settings" })).toBeInTheDocument();
    expect(await screen.findByText(/None — transcription is off/)).toBeInTheDocument();
  });

  it("is hidden from organization admins", async () => {
    mockApi(signedIn());
    renderApp("/platform/ai");
    expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "AI settings" })).not.toBeInTheDocument();
  });

  it("adds a model from a preset, then selects it", async () => {
    let current: TranscriptionSettings = { active_profile: null, profiles: [] };
    const calls = mockApi({
      ...signedIn(PLATFORM_ME),
      ...EMPTY_ANALYSIS,
      "GET /api/v1/platform/ai/transcription": () => jsonResponse(response(current)),
      "PUT /api/v1/platform/ai/transcription": ({ body }) => {
        current = body as TranscriptionSettings;
        return jsonResponse(response(current));
      },
    });
    renderApp("/platform/ai");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add transcription model" }));
    await user.click(screen.getByRole("button", { name: /OpenAI — speakers \+ timestamps/ }));
    const dialog = screen.getByRole("dialog", { name: "Transcription model" });
    expect(within(dialog).getByLabelText("Model")).toHaveValue("gpt-4o-transcribe-diarize");
    expect(within(dialog).getByLabelText("API key variable")).toHaveValue("AI_KEY_OPENAI");
    await user.click(within(dialog).getByRole("button", { name: "Save model" }));

    const row = (await screen.findByText("OpenAI gpt-4o-transcribe-diarize")).closest("tr")!;
    expect(within(row).getByText("AI_KEY_OPENAI is missing")).toBeInTheDocument();
    expect(within(row).getByText(/switch-off 26 Feb 2027/)).toBeInTheDocument();
    await user.click(within(row).getByRole("radio"));
    await waitFor(() => expect(current.active_profile).toBe("openai-diarize"));
    const puts = calls.filter((c) => c.method === "PUT");
    expect(puts).toHaveLength(2);
    expect((puts[0]!.body as TranscriptionSettings).profiles[0]).toMatchObject({
      base_url: "https://api.openai.com/v1",
      response_format: "diarized_json",
      extra_params: { chunking_strategy: "auto" },
    });
  });

  it("tests a profile and shows the server's answer", async () => {
    mockApi({
      ...signedIn(PLATFORM_ME),
      ...EMPTY_ANALYSIS,
      "GET /api/v1/platform/ai/transcription": () =>
        jsonResponse(response({ active_profile: null, profiles: [openai] }, ["AI_KEY_OPENAI"])),
      "POST /api/v1/platform/ai/transcription/test": () =>
        jsonResponse({
          ok: false,
          latency_ms: 210,
          message: "The transcription service rejected the API key (401).",
          language: null,
          segments: 0,
        }),
    });
    renderApp("/platform/ai");
    const user = userEvent.setup();
    const row = (await screen.findByText("OpenAI gpt-4o-transcribe-diarize")).closest("tr")!;
    expect(within(row).getByText("AI_KEY_OPENAI is set")).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: /^Edit / }));
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Not working: The transcription service rejected the API key (401).");
  });

  it("refuses a duplicate model ID", async () => {
    mockApi({
      ...signedIn(PLATFORM_ME),
      ...EMPTY_ANALYSIS,
      "GET /api/v1/platform/ai/transcription": () => jsonResponse(response({ active_profile: null, profiles: [openai] })),
    });
    renderApp("/platform/ai");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add transcription model" }));
    await user.click(screen.getByRole("button", { name: /OpenAI — speakers \+ timestamps/ }));
    const dialog = screen.getByRole("dialog", { name: "Transcription model" });
    expect(within(dialog).getByText("Another model uses this ID")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Save model" })).toBeDisabled();
  });
});


describe("Analysis model settings", () => {
  const empty = { "GET /api/v1/platform/ai/transcription": () => jsonResponse(response({ active_profile: null, profiles: [] })) };

  it("adds a model from a preset only after a model name is entered, with prices", async () => {
    let current: AnalysisSettings = { active_profile: null, profiles: [] };
    const calls = mockApi({
      ...signedIn(PLATFORM_ME),
      ...empty,
      "GET /api/v1/platform/ai/analysis": () => jsonResponse(analysisResponse(current)),
      "PUT /api/v1/platform/ai/analysis": ({ body }) => {
        current = body as AnalysisSettings;
        return jsonResponse(analysisResponse(current));
      },
    });
    renderApp("/platform/ai");
    const user = userEvent.setup();
    expect(await screen.findByText(/AI analysis is off/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add analysis model" }));
    await user.click(screen.getByRole("button", { name: /^OpenAI/ }));
    const dialog = screen.getByRole("dialog", { name: "Analysis model" });
    // The preset deliberately leaves the model name for you to enter.
    expect(within(dialog).getByText("Enter the model name")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Save model" })).toBeDisabled();
    await user.type(within(dialog).getByLabelText("Model"), "my-chat-model");
    await user.type(within(dialog).getByLabelText("Input price (USD per 1M tokens)"), "0.40");
    await user.type(within(dialog).getByLabelText("Output price (USD per 1M tokens)"), "1.60");
    await user.click(within(dialog).getByRole("button", { name: "Save model" }));

    const table = await screen.findByRole("table", { name: "Analysis model" });
    const row = within(table).getByText("OpenAI").closest("tr")!;
    expect(within(row).getByText(/\$0.40 \/ \$1.60 per 1M tokens/)).toBeInTheDocument();
    expect(within(row).getByText("AI_KEY_OPENAI is missing")).toBeInTheDocument();
    await user.click(within(row).getByRole("radio"));
    await waitFor(() => expect(current.active_profile).toBe("openai-analysis"));
    const saved = (calls.filter((c) => c.method === "PUT").at(0)!.body as AnalysisSettings).profiles[0];
    expect(saved).toMatchObject({
      model: "my-chat-model",
      base_url: "https://api.openai.com/v1",
      structured_output: "json_schema",
      max_tokens_param: "max_completion_tokens",
      input_price_per_million: "0.40",
      output_price_per_million: "1.60",
    });
  });

  it("shows tokens and estimated cost from a connection test", async () => {
    const mock = ANALYSIS_PRESETS.find((p) => p.id === "mock")!.profile;
    mockApi({
      ...signedIn(PLATFORM_ME),
      ...empty,
      "GET /api/v1/platform/ai/analysis": () => jsonResponse(analysisResponse({ active_profile: null, profiles: [mock] })),
      "POST /api/v1/platform/ai/analysis/test": () =>
        jsonResponse({
          ok: true,
          latency_ms: 12,
          message: "Connected. The model returned valid JSON in the requested format.",
          model: "test-analyzer",
          input_tokens: 30,
          output_tokens: 5,
          estimated_cost_usd: null,
        }),
    });
    renderApp("/platform/ai");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit Mock analysis model" }));
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Working: Connected.");
    expect(status).toHaveTextContent("30 + 5 tokens");
    expect(status).toHaveTextContent("cost unknown (no prices entered)");
  });

  it("keeps transcription and analysis choices separate", async () => {
    mockApi({
      ...signedIn(PLATFORM_ME),
      "GET /api/v1/platform/ai/transcription": () =>
        jsonResponse(response({ active_profile: "openai-diarize", profiles: [openai] })),
      "GET /api/v1/platform/ai/analysis": () => jsonResponse(analysisResponse({ active_profile: null, profiles: [] })),
    });
    renderApp("/platform/ai");
    const stt = await screen.findByRole("table", { name: "Transcription model" });
    const llm = await screen.findByRole("table", { name: "Analysis model" });
    expect(within(stt).getByRole("radio", { name: "Use OpenAI gpt-4o-transcribe-diarize" })).toBeChecked();
    expect(within(llm).getByRole("radio", { name: "No analysis model (off)" })).toBeChecked();
  });
});
