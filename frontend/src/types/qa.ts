// QA scorecards and evaluations (Phase 8). Mirrors backend/app/schemas/qa.py.

export type CriterionKind = "scored" | "yes_no";
export type CriterionResult = "met" | "partially_met" | "not_met" | "na" | "insufficient_evidence";
export type CriticalMode = "zero" | "cap";
export type EvaluationStatus = "ai_pending" | "ai_completed" | "in_review" | "finalized" | "failed";

export interface Criterion {
  key: string;
  title: string;
  description: string;
  guidance: string;
  kind: CriterionKind;
  max_points: number;
  allow_na: boolean;
  critical: boolean;
  compliance: boolean;
}

export interface TemplateInput {
  name: string;
  description: string;
  criteria: Criterion[];
  critical_fail_mode: CriticalMode;
  cap_percent: number | null;
}

export interface TemplateVersionSummary {
  id: string;
  version: number;
  created_at: string;
  max_score: number;
}

export interface Template extends TemplateInput {
  id: string;
  status: "active" | "archived";
  is_default: boolean;
  current_version: number;
  version_id: string;
  max_score: number;
  created_at: string;
  updated_at: string;
  versions: TemplateVersionSummary[];
  evaluations: number;
}

export interface ScoreEvidence {
  segment: number;
  quote: string;
  speaker: string | null;
  start_ms: number | null;
}

export interface Score {
  criterion_key: string;
  title: string;
  kind: CriterionKind;
  max_points: number;
  allow_na: boolean;
  critical: boolean;
  compliance: boolean;
  ai_result: CriterionResult;
  ai_points: string | null;
  ai_explanation: string;
  evidence: ScoreEvidence[];
  final_result: CriterionResult;
  final_points: string | null;
  overridden: boolean;
}

export interface Correction {
  action: "override" | "finalize" | "reopen";
  criterion_key: string | null;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  reason: string;
  actor: string | null;
  created_at: string;
}

export interface Evaluation {
  id: string;
  call_id: string;
  template_id: string;
  template_name: string;
  template_version: number;
  status: EvaluationStatus;
  needs_review: boolean;
  ai_points: string | null;
  ai_max_points: string | null;
  ai_percent: string | null;
  ai_critical_failed: boolean;
  final_points: string | null;
  final_max_points: string | null;
  final_percent: string | null;
  final_critical_failed: boolean;
  critical_fail_mode: CriticalMode;
  cap_percent: number | null;
  reviewed_by: string | null;
  finalized_at: string | null;
  is_test_data: boolean;
  model: string;
  prompt_version: string;
  evidence_dropped: number;
  created_at: string;
  scores: Score[];
  history: Correction[];
  can_review: boolean;
  can_reopen: boolean;
  estimated_cost_usd?: string | null;
}

export interface EvaluationListItem {
  id: string;
  call_id: string;
  agent_name: string;
  template_name: string;
  status: EvaluationStatus;
  needs_review: boolean;
  final_percent: string | null;
  final_critical_failed: boolean;
  is_test_data: boolean;
  created_at: string;
}
