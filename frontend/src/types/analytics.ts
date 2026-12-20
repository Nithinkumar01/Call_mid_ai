// Mirrors app/schemas/analytics.py and app/schemas/notification.py. Decimals arrive as strings.

export interface AnalyticsFilters {
  date_from?: string | undefined;
  date_to?: string | undefined;
  team_id?: string | undefined;
  agent_id?: string | undefined;
  branch_id?: string | undefined;
  direction?: "inbound" | "outbound" | "" | undefined;
  language?: string | undefined;
  organization_id?: string | undefined;
  include_test_data?: boolean | undefined;
}

export interface RangeInfo {
  date_from: string;
  date_to: string;
  timezone: string;
  granularity: "day" | "week";
}

export interface QAPoint {
  period: string;
  evaluations: number;
  average_percent: string | null;
}

export interface SentimentPoint {
  period: string;
  positive: number;
  neutral: number;
  negative: number;
  mixed: number;
}

export interface EscalationPoint {
  period: string;
  analysed: number;
  escalated: number;
}

export interface CountItem {
  name: string;
  count: number;
}

export interface Overview {
  range: RangeInfo;
  calls: {
    total: number;
    processed: number;
    in_progress: number;
    failed: number;
    total_minutes: string;
    average_duration_seconds: string | null;
  };
  qa: {
    evaluations: number;
    finalized: number;
    average_percent: string | null;
    critical_failures: number;
    trend: QAPoint[];
  };
  sentiment: {
    analysed: number;
    distribution: Record<string, number>;
    average_score: string | null;
    trend: SentimentPoint[];
  };
  intents: CountItem[];
  complaints_by_reason: CountItem[];
  objections_by_reason: CountItem[];
  escalations: {
    analysed: number;
    escalated: number;
    rate_percent: string | null;
    trend: EscalationPoint[];
  };
  usage: {
    minutes_used: string;
    minutes_limit: number | null;
    storage_used_bytes: number;
    storage_limit_bytes: number | null;
  } | null;
  excluded_test_data: { insights: number; evaluations: number };
}

export interface BreakdownRow {
  id: string | null;
  name: string;
  calls: number;
  total_minutes: string;
  evaluations: number;
  average_qa_percent: string | null;
  critical_failures: number;
  analysed: number;
  average_sentiment: string | null;
  negative_calls: number;
  escalations: number;
}

export interface Breakdown {
  range: RangeInfo;
  rows: BreakdownRow[];
}

export type NotificationType =
  | "call_processed"
  | "call_failed"
  | "low_qa_score"
  | "escalation"
  | "usage_limit"
  | "trial_ending";

export interface NotificationItem {
  id: string;
  type: NotificationType;
  title: string;
  body: string;
  link: string | null;
  read_at: string | null;
  created_at: string;
}

export interface NotificationPage {
  items: NotificationItem[];
  total: number;
  unread: number;
  page: number;
  page_size: number;
}
