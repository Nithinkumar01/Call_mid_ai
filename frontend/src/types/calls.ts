import type { TeamRef } from "./auth";

export type CallStatus =
  | "uploading"
  | "uploaded"
  | "queued"
  | "transcribing"
  | "transcribed"
  | "analyzing"
  | "analyzed"
  | "evaluating"
  | "completed"
  | "failed";
export type Direction = "inbound" | "outbound";

export interface PersonRef {
  id: string;
  full_name: string;
}

export interface CallSummary {
  id: string;
  status: CallStatus;
  direction: Direction;
  started_at: string | null;
  duration_seconds: string | null;
  language: string | null;
  tags: string[];
  customer_ref: string | null;
  external_id: string | null;
  agent: PersonRef;
  team: TeamRef | null;
  failure_code: string | null;
  failure_message: string | null;
  created_at: string;
  insight?: InsightBrief | null;
}

export interface InsightBrief {
  summary_short: string | null;
  customer_sentiment: Sentiment | null;
  intent: string | null;
  is_test_data: boolean;
}

export interface RecordingInfo {
  id: string;
  status: "pending" | "uploaded" | "verified" | "rejected" | "purged";
  original_filename: string;
  content_type: string;
  size_bytes: number | null;
  declared_size_bytes: number;
  container_format: string | null;
  codec: string | null;
  channels: number | null;
  sample_rate: number | null;
  duration_seconds: string | null;
  uploaded_at: string | null;
  verified_at: string | null;
  purged_at: string | null;
  purge_reason: string | null;
}

export interface ProcessingInfo {
  kind: string;
  status: "pending" | "running" | "succeeded" | "failed";
  attempts: number;
  max_attempts: number;
  error_code: string | null;
  error_message: string | null;
  updated_at: string;
}

export interface CallDetail extends CallSummary {
  branch_id: string | null;
  uploaded_by: PersonRef;
  failure_details: Record<string, unknown> | null;
  consent_confirmed_by: PersonRef;
  consent_confirmed_at: string;
  consent_statement_version: string;
  recording: RecordingInfo | null;
  processing: ProcessingInfo[];
  can_play: boolean;
  has_transcript: boolean;
  has_insights: boolean;
  can_reanalyze: boolean;
  can_reprocess: boolean;
  has_evaluation: boolean;
  can_reevaluate: boolean;
}

// --- AI insights (Phase 7) -----------------------------------------------------------------

export type Sentiment = "positive" | "neutral" | "negative" | "mixed";

export interface EvidenceQuote {
  segment: number;
  quote: string;
  speaker: string | null;
  start_ms: number | null;
}

export interface Observation {
  point: string;
  evidence: EvidenceQuote[];
}

export interface AgentMetrics {
  available: boolean;
  reason?: string;
  duration_ms?: number;
  talk_ms?: { agent: number; customer: number };
  agent_talk_share?: number | null;
  turns?: { agent: number; customer: number };
  longest_agent_monologue_ms?: number;
  silences?: { count: number; total_ms: number; longest_ms: number };
  agent_response_ms?: { average: number | null; longest: number | null };
  agent_interruptions?: number;
  agent_words_per_minute?: number | null;
}

export interface InsightResult {
  summary: {
    short: string;
    detailed: string;
    key_points: { point: string; segments: number[] }[];
    unverified_numbers: string[];
  };
  sentiment: {
    overall: Sentiment;
    score: number;
    start: Sentiment;
    end: Sentiment;
    trend: "improved" | "worsened" | "unchanged";
    rationale: string;
    evidence: EvidenceQuote[];
  };
  intent: {
    primary: string;
    other_description: string;
    secondary: string[];
    confidence: "high" | "medium" | "low";
    topics: string[];
    keywords: string[];
    evidence: EvidenceQuote[];
  };
  outcome: {
    resolution: "resolved" | "unresolved" | "partially_resolved" | "unknown";
    resolution_rationale: string;
    follow_up_required: boolean;
    action_items: { description: string; owner: string; due: string; segments: number[] }[];
    escalation: {
      kind: "none" | "requested" | "occurred" | "both";
      detected: boolean;
      unconfirmed_claim: boolean;
      reason: string;
      evidence: EvidenceQuote[];
    };
    issues: { kind: "complaint" | "objection"; description: string; evidence: EvidenceQuote[] }[];
    unverified_numbers: string[];
  };
  agent: {
    tone: string;
    tone_rationale: string;
    empathy: "shown" | "not_shown" | "not_needed";
    clarity: "clear" | "mixed" | "unclear";
    strengths: Observation[];
    improvements: Observation[];
    metrics: AgentMetrics;
  };
  tracked_phrases: {
    phrase: string;
    count: number;
    segments: number[];
    first_at_ms: number | null;
    by_speaker: Record<string, number>;
  }[];
  keywords: string[];
}

export interface Insight {
  id: string;
  call_id: string;
  transcript_id: string;
  is_test_data: boolean;
  provider: string;
  model: string;
  profile: string;
  prompt_version: string;
  created_at: string;
  result: InsightResult;
  evidence_checked: number;
  evidence_dropped: number;
  input_tokens: number | null;
  output_tokens: number | null;
  estimated_cost_usd: string | null;
}

export type SpeakerRole = "agent" | "customer" | "unknown";

export interface TranscriptSegment {
  idx: number;
  start_ms: number;
  end_ms: number;
  speaker: SpeakerRole;
  channel: number | null;
  text: string;
  confidence: string | null;
}

export interface Transcript {
  id: string;
  call_id: string;
  provider: string;
  model: string;
  profile: string;
  is_test_data: boolean;
  language: string | null;
  language_hint: string | null;
  confidence: string | null;
  speaker_source: "channel" | "provider" | "none";
  word_count: number;
  audio_seconds: string;
  created_at: string;
  segments: TranscriptSegment[];
}

export interface UploadOptions {
  extensions: string[];
  max_file_bytes: number | null;
  storage_remaining_bytes: number | null;
  minutes_remaining: number | null;
  max_duration_minutes: number;
  allowed_languages: string[];
  consent_statement: string;
  consent_statement_version: string;
  agents_can_upload: boolean;
}

export interface UploadPart {
  part_number: number;
  url: string;
  size_bytes: number;
}

export interface UploadTicket {
  call_id: string;
  recording_id: string;
  method: "single" | "multipart";
  content_type: string;
  url: string | null;
  parts: UploadPart[];
  part_size_bytes: number | null;
  expires_at: string;
}

export interface Playback {
  url: string;
  expires_at: string;
  content_type: string;
}

/** What each status means for the user, stated honestly for what exists today. */
export const STATUS_LABELS: Record<CallStatus, string> = {
  uploading: "Uploading",
  uploaded: "Checking audio",
  queued: "Waiting for transcription",
  transcribing: "Transcribing",
  transcribed: "Transcribed",
  analyzing: "Analyzing",
  analyzed: "Analyzed",
  evaluating: "Scoring",
  completed: "Completed",
  failed: "Failed",
};
