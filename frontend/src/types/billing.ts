// Mirrors app/schemas/billing.py. Decimals arrive as strings.

export interface SubscriptionOverview {
  subscription: {
    status: string;
    plan_code: string | null;
    plan_name: string | null;
    trial_ends_at: string | null;
    current_period_start: string | null;
    current_period_end: string | null;
    cancel_at: string | null;
  } | null;
  limits: Record<string, number | null>;
  usage: {
    minutes_used: string;
    minutes_limit: number | null;
    storage_used_bytes: number;
    storage_limit_bytes: number | null;
    seats_used: number;
    seats_limit: number | null;
  };
  history: {
    month: string;
    transcribed_minutes: string;
    analysis_tokens: number;
    evaluation_tokens: number;
    cost_usd: string | null;
    test_events: number;
  }[];
  plans: {
    code: string;
    name: string;
    description: string | null;
    price_monthly_minor: number | null;
    currency: string;
    limits: Record<string, number | null>;
    current: boolean;
  }[];
  billing: { mode: "manual_invoicing" | "gateway"; gateway: string | null };
}

export interface CriterionReportRow {
  scorecard: string;
  criterion_key: string;
  criterion: string;
  evaluations: number;
  met: number;
  partially_met: number;
  not_met: number;
  not_applicable: number;
  insufficient_evidence: number;
  pass_rate_percent: string | null;
}

export interface PlatformJob {
  id: string;
  organization_id: string;
  organization_name: string;
  call_id: string;
  call_status: string;
  kind: "validate_recording" | "transcribe_call" | "analyze_call" | "evaluate_call";
  status: "pending" | "running" | "succeeded" | "failed";
  attempts: number;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  finished_at: string | null;
  retryable: boolean;
}

export interface PlatformJobPage {
  items: PlatformJob[];
  total: number;
  page: number;
  page_size: number;
  failed_by_error: Record<string, number>;
}

export interface ChangeSubscriptionInput {
  plan_code: string;
  status: "trialing" | "active" | "past_due" | "cancelled";
  period_end?: string | undefined;
  trial_ends_at?: string | undefined;
  reason: string;
}
