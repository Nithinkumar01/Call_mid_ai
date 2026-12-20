import type { TeamRef } from "./auth";

export type CallStatus =
  | "uploading"
  | "uploaded"
  | "queued"
  | "transcribing"
  | "transcribed"
  | "analyzing"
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
  can_reprocess: boolean;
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
  evaluating: "Scoring",
  completed: "Completed",
  failed: "Failed",
};
