import { apiRequest, CSRF_HEADER, jsonBody } from "./api";
import type { Me, SessionInfo, TokenResponse } from "../types/auth";

const AUTH = "/api/v1/auth";

export interface RegisterInput {
  organization_name: string;
  industry: string;
  full_name: string;
  email: string;
  password: string;
  accept_terms: true;
}

export const authApi = {
  register: (input: RegisterInput) =>
    apiRequest<TokenResponse>(`${AUTH}/register`, { method: "POST", body: jsonBody(input) }),
  login: (email: string, password: string) =>
    apiRequest<TokenResponse>(`${AUTH}/login`, {
      method: "POST",
      body: jsonBody({ email, password }),
    }),
  logout: () =>
    apiRequest<null>(`${AUTH}/logout`, { method: "POST", headers: { [CSRF_HEADER]: "1" } }),
  logoutAll: () => apiRequest<null>(`${AUTH}/logout-all`, { method: "POST" }, { auth: true }),
  forgotPassword: (email: string) =>
    apiRequest<{ message: string }>(`${AUTH}/password/forgot`, {
      method: "POST",
      body: jsonBody({ email }),
    }),
  resetPassword: (token: string, new_password: string) =>
    apiRequest<null>(`${AUTH}/password/reset`, {
      method: "POST",
      body: jsonBody({ token, new_password }),
    }),
};

export const meApi = {
  get: () => apiRequest<Me>("/api/v1/me", {}, { auth: true }),
  update: (changes: { full_name?: string; phone?: string | null }) =>
    apiRequest<Me>("/api/v1/me", { method: "PATCH", body: jsonBody(changes) }, { auth: true }),
  changePassword: (current_password: string, new_password: string) =>
    apiRequest<null>(
      "/api/v1/me/password",
      { method: "POST", body: jsonBody({ current_password, new_password }) },
      { auth: true },
    ),
  sessions: () => apiRequest<SessionInfo[]>("/api/v1/me/sessions", {}, { auth: true }),
  revokeSession: (id: string) =>
    apiRequest<null>(`/api/v1/me/sessions/${id}`, { method: "DELETE" }, { auth: true }),
};
