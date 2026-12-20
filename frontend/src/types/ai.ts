export type ProviderKind = "openai_compatible" | "test";
export type ResponseFormat = "diarized_json" | "verbose_json" | "json";
export type LanguageParam = "language" | "languages" | "none";

export interface TranscriptionProfile {
  name: string;
  label: string;
  provider: ProviderKind;
  base_url: string;
  model: string;
  api_key_env: string | null;
  response_format: ResponseFormat;
  language_param: LanguageParam;
  supports_timestamps: boolean;
  supports_speakers: boolean;
  max_upload_mb: number;
  chunk_minutes: number;
  timeout_seconds: number;
  extra_params: Record<string, string>;
  notes: string;
}

export interface TranscriptionSettings {
  active_profile: string | null;
  profiles: TranscriptionProfile[];
}

export interface TranscriptionSettingsResponse {
  settings: TranscriptionSettings;
  status: { name: string; key_configured: boolean }[];
  available_key_names: string[];
  environment: string;
  test_provider_allowed: boolean;
}

export interface ProfileTestResult {
  ok: boolean;
  latency_ms: number;
  message: string;
  language: string | null;
  segments: number;
}

const BASE: Omit<TranscriptionProfile, "name" | "label" | "base_url" | "model"> = {
  provider: "openai_compatible",
  api_key_env: null,
  response_format: "verbose_json",
  language_param: "language",
  supports_timestamps: true,
  supports_speakers: false,
  max_upload_mb: 25,
  chunk_minutes: 20,
  timeout_seconds: 300,
  extra_params: {},
  notes: "",
};

/**
 * Starting points that fill in the form. Facts as stated in each provider's documentation
 * (checked December 2026); confirm current details with the provider before relying on them.
 */
export const PRESETS: { id: string; title: string; summary: string; profile: TranscriptionProfile }[] = [
  {
    id: "openai-diarize",
    title: "OpenAI — speakers + timestamps",
    summary: "gpt-4o-transcribe-diarize · $0.006/min · separates speakers · deprecated, switch-off 26 Feb 2027",
    profile: {
      ...BASE,
      name: "openai-diarize",
      label: "OpenAI gpt-4o-transcribe-diarize",
      base_url: "https://api.openai.com/v1",
      model: "gpt-4o-transcribe-diarize",
      api_key_env: "AI_KEY_OPENAI",
      response_format: "diarized_json",
      language_param: "none",
      supports_speakers: true,
      extra_params: { chunking_strategy: "auto" },
      notes: "Deprecated by OpenAI: switch-off 26 Feb 2027.",
    },
  },
  {
    id: "openai-transcribe",
    title: "OpenAI — newest, text only",
    summary: "gpt-transcribe · $0.0045/min · no timestamps or speakers (one block per chunk)",
    profile: {
      ...BASE,
      name: "openai-transcribe",
      label: "OpenAI gpt-transcribe",
      base_url: "https://api.openai.com/v1",
      model: "gpt-transcribe",
      api_key_env: "AI_KEY_OPENAI",
      response_format: "json",
      language_param: "languages",
      supports_timestamps: false,
    },
  },
  {
    id: "openai-whisper",
    title: "OpenAI — Whisper",
    summary: "whisper-1 · $0.006/min · timestamps, no speakers · deprecated, switch-off 26 Feb 2027",
    profile: {
      ...BASE,
      name: "openai-whisper",
      label: "OpenAI whisper-1",
      base_url: "https://api.openai.com/v1",
      model: "whisper-1",
      api_key_env: "AI_KEY_OPENAI",
      notes: "Deprecated by OpenAI: switch-off 26 Feb 2027.",
    },
  },
  {
    id: "huggingface",
    title: "Hugging Face router",
    summary: "openai/whisper-large-v3 · paid credits (free accounts get none) · check the model is served",
    profile: {
      ...BASE,
      name: "huggingface-whisper",
      label: "Hugging Face whisper-large-v3",
      base_url: "https://router.huggingface.co/v1",
      model: "openai/whisper-large-v3",
      api_key_env: "AI_KEY_HUGGINGFACE",
      response_format: "json",
      supports_timestamps: false,
    },
  },
  {
    id: "self-hosted",
    title: "Self-hosted Whisper server (free)",
    summary: "Any OpenAI-compatible server you run (e.g. faster-whisper). No key; speed depends on its hardware",
    profile: {
      ...BASE,
      name: "self-hosted-whisper",
      label: "Self-hosted Whisper",
      base_url: "http://localhost:8001/v1",
      model: "Systran/faster-whisper-small",
      timeout_seconds: 1800,
    },
  },
  {
    id: "test",
    title: "Test provider (development only)",
    summary: "Fake transcripts labelled as test data, to try the screens without a key",
    profile: {
      ...BASE,
      name: "dev-test",
      label: "Test provider",
      provider: "test",
      base_url: "",
      model: "",
      response_format: "diarized_json",
      supports_speakers: true,
    },
  },
];
