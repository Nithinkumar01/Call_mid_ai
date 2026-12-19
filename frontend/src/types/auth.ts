export type DataScope = "platform" | "organization" | "team" | "own";
export type AssignableRole = "org_admin" | "supervisor" | "agent";
export type UserStatus = "invited" | "active" | "disabled";

export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
}

export interface OrganizationSummary {
  id: string;
  name: string;
  slug: string;
  status: string;
  industry: string;
  timezone: string;
}

export interface SubscriptionSummary {
  plan_code: string;
  plan_name: string;
  status: string;
  trial_ends_at: string | null;
  limits: Record<string, number | null>;
}

export interface Me {
  id: string;
  email: string;
  full_name: string;
  phone: string | null;
  employee_code: string | null;
  status: UserStatus;
  is_platform_admin: boolean;
  roles: string[];
  permissions: string[];
  data_scope: DataScope;
  organization: OrganizationSummary | null;
  subscription: SubscriptionSummary | null;
  last_login_at: string | null;
}

export interface SessionInfo {
  id: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  ip_address: string | null;
  user_agent: string | null;
  current: boolean;
}

export interface User {
  id: string;
  email: string;
  full_name: string;
  phone: string | null;
  employee_code: string | null;
  branch_id: string | null;
  team: TeamRef | null;
  languages: string[];
  hire_date: string | null;
  status: UserStatus;
  roles: string[];
  last_login_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface TeamRef {
  id: string;
  name: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export const ROLE_LABELS: Record<string, string> = {
  platform_admin: "Platform admin",
  org_admin: "Organization admin",
  supervisor: "Supervisor",
  agent: "Agent",
};

export const INDUSTRIES: { value: string; label: string }[] = [
  { value: "bpo", label: "BPO" },
  { value: "customer_support", label: "Customer support" },
  { value: "healthcare", label: "Healthcare" },
  { value: "education", label: "Education" },
  { value: "banking_finance", label: "Banking & finance" },
  { value: "real_estate", label: "Real estate" },
  { value: "other", label: "Other" },
];

// Mirrors backend app/core/locale.py SUPPORTED_LANGUAGES (the API validates the codes).
export const LANGUAGES: Record<string, string> = {
  en: "English",
  hi: "Hindi",
  te: "Telugu",
  ta: "Tamil",
  kn: "Kannada",
  ml: "Malayalam",
  mr: "Marathi",
  bn: "Bengali",
  gu: "Gujarati",
  pa: "Punjabi",
  or: "Odia",
  ur: "Urdu",
};
