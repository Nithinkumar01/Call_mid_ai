import { apiRequest } from "./api";
import { toQuery } from "./organization";
import type {
  AnalyticsFilters,
  Breakdown,
  NotificationItem,
  NotificationPage,
  Overview,
} from "../types/analytics";

const auth = { auth: true } as const;

function query(f: AnalyticsFilters): string {
  return toQuery({ ...f, include_test_data: f.include_test_data ? "true" : undefined });
}

export const analyticsApi = {
  overview: (f: AnalyticsFilters) => apiRequest<Overview>(`/api/v1/analytics/overview${query(f)}`, {}, auth),
  agents: (f: AnalyticsFilters) => apiRequest<Breakdown>(`/api/v1/analytics/agents${query(f)}`, {}, auth),
  teams: (f: AnalyticsFilters) => apiRequest<Breakdown>(`/api/v1/analytics/teams${query(f)}`, {}, auth),
};

export const notificationsApi = {
  list: (params: { unread_only?: boolean; page?: number; page_size?: number } = {}) =>
    apiRequest<NotificationPage>(
      `/api/v1/notifications${toQuery({ ...params, unread_only: params.unread_only ? "true" : undefined })}`,
      {},
      auth,
    ),
  unreadCount: () => apiRequest<{ unread: number }>("/api/v1/notifications/unread-count", {}, auth),
  markRead: (id: string) =>
    apiRequest<NotificationItem>(`/api/v1/notifications/${id}/read`, { method: "POST" }, auth),
  markAllRead: () => apiRequest<null>("/api/v1/notifications/read-all", { method: "POST" }, auth),
};
