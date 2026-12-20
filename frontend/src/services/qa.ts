import { apiRequest, jsonBody } from "./api";
import { toQuery } from "./organization";
import type { Page } from "../types/auth";
import type { CallDetail } from "../types/calls";
import type {
  CriterionResult,
  Evaluation,
  EvaluationListItem,
  Template,
  TemplateInput,
} from "../types/qa";

const auth = { auth: true } as const;
const TEMPLATES = "/api/v1/qa/templates";
const EVALUATIONS = "/api/v1/evaluations";

export interface EvaluationFilters {
  status?: "ai_completed" | "in_review" | "finalized" | "" | undefined;
  needs_review?: "true" | "false" | "" | undefined;
  page?: number | undefined;
  page_size?: number | undefined;
}

export const qaApi = {
  templates: (status?: "active" | "archived") =>
    apiRequest<Template[]>(`${TEMPLATES}${toQuery({ status })}`, {}, auth),
  template: (id: string) => apiRequest<Template>(`${TEMPLATES}/${id}`, {}, auth),
  create: (input: TemplateInput) =>
    apiRequest<Template>(TEMPLATES, { method: "POST", body: jsonBody(input) }, auth),
  update: (id: string, input: TemplateInput) =>
    apiRequest<Template>(`${TEMPLATES}/${id}`, { method: "PUT", body: jsonBody(input) }, auth),
  setDefault: (id: string) =>
    apiRequest<Template>(`${TEMPLATES}/${id}/default`, { method: "POST" }, auth),
  archive: (id: string) =>
    apiRequest<Template>(`${TEMPLATES}/${id}/archive`, { method: "POST" }, auth),
  unarchive: (id: string) =>
    apiRequest<Template>(`${TEMPLATES}/${id}/unarchive`, { method: "POST" }, auth),

  evaluations: (filters: EvaluationFilters = {}) =>
    apiRequest<Page<EvaluationListItem>>(`${EVALUATIONS}${toQuery({ ...filters })}`, {}, auth),
  forCall: (callId: string) =>
    apiRequest<Evaluation>(`/api/v1/calls/${callId}/evaluation`, {}, auth),
  reevaluate: (callId: string) =>
    apiRequest<CallDetail>(`/api/v1/calls/${callId}/evaluation/retry`, { method: "POST" }, auth),
  override: (id: string, key: string, body: { result: CriterionResult; points?: number | null; reason: string }) =>
    apiRequest<Evaluation>(
      `${EVALUATIONS}/${id}/scores/${encodeURIComponent(key)}/override`,
      { method: "POST", body: jsonBody(body) },
      auth,
    ),
  finalize: (id: string, note: string) =>
    apiRequest<Evaluation>(`${EVALUATIONS}/${id}/finalize`, { method: "POST", body: jsonBody({ note }) }, auth),
  reopen: (id: string, reason: string) =>
    apiRequest<Evaluation>(`${EVALUATIONS}/${id}/reopen`, { method: "POST", body: jsonBody({ reason }) }, auth),
};
