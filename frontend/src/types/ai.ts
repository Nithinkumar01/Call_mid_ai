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

// --- Analysis models (LLM, Phase 7) --------------------------------------------------------

export type StructuredOutput = "json_schema" | "json_object" | "none";

export interface AnalysisProfile {
  name: string;
  label: string;
  provider: ProviderKind;
  base_url: string;
  model: string;
  api_key_env: string | null;
  structured_output: StructuredOutput;
  max_tokens_param: "max_tokens" | "max_completion_tokens";
  max_output_tokens: number;
  temperature: number;
  context_window_tokens: number;
  timeout_seconds: number;
  extra_params: Record<string, string | number | boolean>;
  /** US dollars per million tokens, as you enter them from the provider's pricing. */
  input_price_per_million: string | null;
  output_price_per_million: string | null;
  notes: string;
}

export interface AnalysisSettings {
  active_profile: string | null;
  profiles: AnalysisProfile[];
}

export interface AnalysisSettingsResponse {
  settings: AnalysisSettings;
  status: { name: string; key_configured: boolean }[];
  available_key_names: string[];
  environment: string;
  test_provider_allowed: boolean;
}

export interface AnalysisTestResult {
  ok: boolean;
  latency_ms: number;
  message: string;
  model: string | null;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: string | null;
}

const ANALYSIS_BASE: Omit<AnalysisProfile, "name" | "label" | "base_url"> = {
  provider: "openai_compatible",
  model: "",
  api_key_env: null,
  structured_output: "json_schema",
  max_tokens_param: "max_tokens",
  max_output_tokens: 4096,
  temperature: 0,
  context_window_tokens: 32000,
  timeout_seconds: 120,
  extra_params: {},
  input_price_per_million: null,
  output_price_per_million: null,
  notes: "",
};

/**
 * Starting points for analysis models. Model names and prices are left for you to enter from
 * your provider account, so nothing here can be out of date.
 */
export const ANALYSIS_PRESETS: { id: string; title: string; summary: string; profile: AnalysisProfile }[] = [
  {
    id: "openai",
    title: "OpenAI",
    summary: "Enter a chat model from your OpenAI account and its prices from OpenAI's pricing page",
    profile: {
      ...ANALYSIS_BASE,
      name: "openai-analysis",
      label: "OpenAI",
      base_url: "https://api.openai.com/v1",
      api_key_env: "AI_KEY_OPENAI",
      max_tokens_param: "max_completion_tokens",
    },
  },
  {
    id: "huggingface",
    title: "Hugging Face router",
    summary: "Open models through Hugging Face (paid credits); enter a model that supports JSON output",
    profile: {
      ...ANALYSIS_BASE,
      name: "huggingface-analysis",
      label: "Hugging Face",
      base_url: "https://router.huggingface.co/v1",
      api_key_env: "AI_KEY_HUGGINGFACE",
    },
  },
  {
    id: "ollama",
    title: "Self-hosted — Ollama (free)",
    summary: "A model you run with Ollama; JSON mode; no key. Speed depends on its hardware",
    profile: {
      ...ANALYSIS_BASE,
      name: "ollama-analysis",
      label: "Self-hosted Ollama",
      base_url: "http://localhost:11434/v1",
      structured_output: "json_object",
      timeout_seconds: 600,
    },
  },
  {
    id: "vllm",
    title: "Self-hosted — vLLM (free)",
    summary: "A model you serve with vLLM's OpenAI-compatible server; JSON schema; no key",
    profile: {
      ...ANALYSIS_BASE,
      name: "vllm-analysis",
      label: "Self-hosted vLLM",
      base_url: "http://localhost:8002/v1",
      timeout_seconds: 600,
    },
  },
  {
    id: "mock",
    title: "Mock model (development only)",
    summary: "Fake insights labelled as test data, to try the screens without a key",
    profile: { ...ANALYSIS_BASE, name: "dev-mock", label: "Mock analysis model", provider: "test", base_url: "" },
  },
];
