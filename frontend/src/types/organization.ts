export interface NotificationPreferences {
  evaluation_ready: boolean;
  processing_failed: boolean;
  weekly_summary: boolean;
  low_score: boolean;
  escalation: boolean;
}

export interface OrganizationSettings {
  allowed_languages: string[];
  agents_can_upload: boolean;
  stereo_agent_channel: "left" | "right";
  intent_taxonomy: string[];
  tracked_phrases: string[];
  notifications: NotificationPreferences;
  low_score_threshold: number;
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  status: string;
  industry: string;
  country: string;
  timezone: string;
  default_language: string;
  retention_days_audio: number;
  retention_days_transcript: number;
  max_retention_days: number | null;
  settings: OrganizationSettings;
  has_logo: boolean;
  logo_updated_at: string | null;
  created_at: string;
}

export interface Branch {
  id: string;
  name: string;
  code: string;
  address: string | null;
  city: string | null;
  phone: string | null;
  timezone: string | null;
  created_at: string;
  updated_at: string;
  employee_count: number;
  team_count: number;
}

export type MemberRole = "agent" | "supervisor";

export interface TeamMember {
  user_id: string;
  full_name: string;
  email: string;
  employee_code: string | null;
  status: string;
  role: MemberRole;
  added_at: string;
}

export interface Team {
  id: string;
  name: string;
  description: string | null;
  branch_id: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  agent_count: number;
  supervisors: TeamMember[];
}

export interface TeamDetail extends Team {
  agents: TeamMember[];
}

export interface PlatformOrganization {
  id: string;
  name: string;
  slug: string;
  status: string;
  industry: string;
  country: string;
  created_at: string;
  suspended_at: string | null;
  suspended_reason: string | null;
  plan_code: string | null;
  plan_name: string | null;
  subscription_status: string | null;
  trial_ends_at: string | null;
  seats_used: number;
  seat_limit: number | null;
  last_activity_at: string | null;
}
