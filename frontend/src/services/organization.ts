import { apiRequest, jsonBody } from "./api";
import type { Page } from "../types/auth";
import type {
  AnalysisProfile,
  AnalysisSettings,
  AnalysisSettingsResponse,
  AnalysisTestResult,
  ProfileTestResult,
  TranscriptionProfile,
  TranscriptionSettings,
  TranscriptionSettingsResponse,
} from "../types/ai";
import type {
  Branch,
  MemberRole,
  Organization,
  PlatformOrganization,
  Team,
  TeamDetail,
} from "../types/organization";

const auth = { auth: true } as const;

export function toQuery(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/** PATCH bodies: drop keys left undefined; empty strings become null (clear the field). */
export function patchBody(values: Record<string, unknown>): string {
  const body: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined) continue;
    body[key] = typeof value === "string" && value.trim() === "" ? null : value;
  }
  return jsonBody(body);
}

export interface LogoUrl {
  url: string | null;
  expires_at: string | null;
  updated_at: string | null;
}

export const organizationApi = {
  get: () => apiRequest<Organization>("/api/v1/organization", {}, auth),
  logoUrl: () => apiRequest<LogoUrl>("/api/v1/organization/logo-url", {}, auth),
  // The image is the raw body; the server checks its signature before storing it.
  uploadLogo: (file: File) =>
    apiRequest<LogoUrl>(
      "/api/v1/organization/logo",
      { method: "PUT", body: file, headers: { "Content-Type": file.type } },
      auth,
    ),
  removeLogo: () => apiRequest<null>("/api/v1/organization/logo", { method: "DELETE" }, auth),
  update: (changes: Record<string, unknown>) =>
    apiRequest<Organization>(
      "/api/v1/organization",
      { method: "PATCH", body: jsonBody(changes) },
      auth,
    ),
};

export interface BranchInput {
  name: string;
  code: string;
  city?: string;
  address?: string;
  phone?: string;
  timezone?: string;
}

export const branchesApi = {
  list: (params: { q?: string; page?: number; page_size?: number } = {}) =>
    apiRequest<Page<Branch>>(`/api/v1/branches${toQuery(params)}`, {}, auth),
  create: (input: BranchInput) => {
    const body = Object.fromEntries(Object.entries(input).filter(([, v]) => v !== "" && v != null));
    return apiRequest<Branch>("/api/v1/branches", { method: "POST", body: jsonBody(body) }, auth);
  },
  update: (id: string, input: Partial<BranchInput>) =>
    apiRequest<Branch>(`/api/v1/branches/${id}`, { method: "PATCH", body: patchBody(input) }, auth),
  remove: (id: string) => apiRequest<null>(`/api/v1/branches/${id}`, { method: "DELETE" }, auth),
};

export interface TeamFilters {
  q?: string;
  status?: "active" | "archived" | "all";
  branch_id?: string;
  page?: number;
  page_size?: number;
}

export const teamsApi = {
  list: (filters: TeamFilters = {}) =>
    apiRequest<Page<Team>>(`/api/v1/teams${toQuery({ ...filters })}`, {}, auth),
  get: (id: string) => apiRequest<TeamDetail>(`/api/v1/teams/${id}`, {}, auth),
  create: (input: { name: string; description?: string; branch_id?: string }) => {
    const body = Object.fromEntries(Object.entries(input).filter(([, v]) => v !== "" && v != null));
    return apiRequest<TeamDetail>("/api/v1/teams", { method: "POST", body: jsonBody(body) }, auth);
  },
  update: (id: string, input: { name?: string; description?: string; branch_id?: string }) =>
    apiRequest<TeamDetail>(
      `/api/v1/teams/${id}`,
      { method: "PATCH", body: patchBody(input) },
      auth,
    ),
  archive: (id: string) =>
    apiRequest<TeamDetail>(`/api/v1/teams/${id}/archive`, { method: "POST" }, auth),
  unarchive: (id: string) =>
    apiRequest<TeamDetail>(`/api/v1/teams/${id}/unarchive`, { method: "POST" }, auth),
  addMember: (id: string, user_id: string, role: MemberRole) =>
    apiRequest<TeamDetail>(
      `/api/v1/teams/${id}/members`,
      { method: "POST", body: jsonBody({ user_id, role }) },
      auth,
    ),
  removeMember: (id: string, user_id: string) =>
    apiRequest<TeamDetail>(`/api/v1/teams/${id}/members/${user_id}`, { method: "DELETE" }, auth),
};

export const platformApi = {
  list: (params: { q?: string; status?: string; page?: number; page_size?: number }) =>
    apiRequest<Page<PlatformOrganization>>(
      `/api/v1/platform/organizations${toQuery(params)}`,
      {},
      auth,
    ),
  suspend: (id: string, reason: string) =>
    apiRequest<PlatformOrganization>(
      `/api/v1/platform/organizations/${id}/suspend`,
      { method: "POST", body: jsonBody({ reason }) },
      auth,
    ),
  reactivate: (id: string) =>
    apiRequest<PlatformOrganization>(
      `/api/v1/platform/organizations/${id}/reactivate`,
      { method: "POST" },
      auth,
    ),
};

export const aiSettingsApi = {
  transcription: () =>
    apiRequest<TranscriptionSettingsResponse>("/api/v1/platform/ai/transcription", {}, auth),
  saveTranscription: (settings: TranscriptionSettings) =>
    apiRequest<TranscriptionSettingsResponse>(
      "/api/v1/platform/ai/transcription",
      { method: "PUT", body: jsonBody(settings) },
      auth,
    ),
  analysis: () => apiRequest<AnalysisSettingsResponse>("/api/v1/platform/ai/analysis", {}, auth),
  saveAnalysis: (settings: AnalysisSettings) =>
    apiRequest<AnalysisSettingsResponse>(
      "/api/v1/platform/ai/analysis",
      { method: "PUT", body: jsonBody(settings) },
      auth,
    ),
  testAnalysis: (profile: AnalysisProfile) =>
    apiRequest<AnalysisTestResult>(
      "/api/v1/platform/ai/analysis/test",
      { method: "POST", body: jsonBody({ profile }) },
      auth,
    ),
  testProfile: (profile: TranscriptionProfile) =>
    apiRequest<ProfileTestResult>(
      "/api/v1/platform/ai/transcription/test",
      { method: "POST", body: jsonBody({ profile }) },
      auth,
    ),
};
