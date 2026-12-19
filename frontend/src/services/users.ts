import { apiRequest, jsonBody } from "./api";
import type { AssignableRole, Page, User, UserStatus } from "../types/auth";

const USERS = "/api/v1/users";

export interface UserFilters {
  q?: string | undefined;
  status?: UserStatus | "" | undefined;
  role?: AssignableRole | "" | undefined;
  team_id?: string | undefined;
  branch_id?: string | undefined;
  page?: number | undefined;
  page_size?: number | undefined;
}

export interface InviteInput {
  email: string;
  full_name: string;
  role: AssignableRole;
  employee_code?: string;
  phone?: string;
  team_id?: string;
  branch_id?: string;
  languages?: string[];
  hire_date?: string;
}

export interface UserUpdateInput {
  full_name?: string;
  phone?: string | null;
  employee_code?: string | null;
  branch_id?: string | null;
  team_id?: string | null;
  languages?: string[];
  hire_date?: string | null;
}

function query(filters: UserFilters): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

const post = (path: string) =>
  apiRequest<User>(`${USERS}${path}`, { method: "POST" }, { auth: true });

export const usersApi = {
  list: (filters: UserFilters) =>
    apiRequest<Page<User>>(`${USERS}${query(filters)}`, {}, { auth: true }),
  invite: (input: InviteInput) => {
    // Optional fields are omitted rather than sent empty (the API validates their format).
    const body = Object.fromEntries(
      Object.entries(input).filter(
        ([, v]) => v !== "" && v != null && !(Array.isArray(v) && v.length === 0),
      ),
    );
    return apiRequest<User>(USERS, { method: "POST", body: jsonBody(body) }, { auth: true });
  },
  update: (id: string, input: UserUpdateInput) =>
    apiRequest<User>(`${USERS}/${id}`, { method: "PATCH", body: jsonBody(input) }, { auth: true }),
  setRoles: (id: string, roles: AssignableRole[]) =>
    apiRequest<User>(
      `${USERS}/${id}/roles`,
      { method: "PUT", body: jsonBody({ roles }) },
      { auth: true },
    ),
  deactivate: (id: string) => post(`/${id}/deactivate`),
  reactivate: (id: string) => post(`/${id}/reactivate`),
  resendInvite: (id: string) =>
    apiRequest<null>(`${USERS}/${id}/resend-invite`, { method: "POST" }, { auth: true }),
};
