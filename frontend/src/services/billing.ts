import { apiDownload, apiRequest, jsonBody } from "./api";
import { toQuery } from "./organization";
import type { AnalyticsFilters } from "../types/analytics";
import type {
  ChangeSubscriptionInput,
  CriterionReportRow,
  PlatformJobPage,
  SubscriptionOverview,
} from "../types/billing";
import type { PlatformOrganization } from "../types/organization";

const auth = { auth: true } as const;

function query(f: AnalyticsFilters): string {
  return toQuery({ ...f, include_test_data: f.include_test_data ? "true" : undefined });
}

export type ReportName = "agents" | "teams" | "calls" | "quality";

export const billingApi = {
  subscription: () => apiRequest<SubscriptionOverview>("/api/v1/subscription", {}, auth),
};

export const reportsApi = {
  quality: (f: AnalyticsFilters) =>
    apiRequest<{ rows: CriterionReportRow[] }>(`/api/v1/reports/quality${query(f)}`, {}, auth),
  download: (name: ReportName, f: AnalyticsFilters) =>
    apiDownload(`/api/v1/reports/${name}.csv${query(f)}`, `callmind-${name}.csv`),
};

export const platformJobsApi = {
  list: (params: {
    status?: string | undefined;
    kind?: string | undefined;
    organization_id?: string | undefined;
    page?: number;
    page_size?: number;
  }) =>
    apiRequest<PlatformJobPage>(`/api/v1/platform/jobs${toQuery(params)}`, {}, auth),
  retry: (id: string) =>
    apiRequest<{ job_id: string }>(`/api/v1/platform/jobs/${id}/retry`, { method: "POST" }, auth),
  changeSubscription: (organizationId: string, input: ChangeSubscriptionInput) =>
    apiRequest<PlatformOrganization>(
      `/api/v1/platform/organizations/${organizationId}/subscription`,
      { method: "PUT", body: jsonBody(input) },
      auth,
    ),
};
