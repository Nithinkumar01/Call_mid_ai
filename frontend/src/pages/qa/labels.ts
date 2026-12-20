import type { CriterionResult, Evaluation } from "../../types/qa";

export const RESULT_LABEL: Record<CriterionResult, string> = {
  met: "Met",
  partially_met: "Partly met",
  not_met: "Not met",
  na: "N/A",
  insufficient_evidence: "Insufficient evidence",
};
export const RESULT_STYLE: Record<CriterionResult, string> = {
  met: "bg-emerald-50 text-emerald-700",
  partially_met: "bg-amber-50 text-amber-800",
  not_met: "bg-red-50 text-red-700",
  na: "bg-slate-100 text-slate-600",
  insufficient_evidence: "bg-violet-50 text-violet-700",
};
export const STATUS_LABEL: Record<Evaluation["status"], string> = {
  ai_pending: "Scoring",
  ai_completed: "AI draft — not reviewed",
  in_review: "In review",
  finalized: "Finalized",
  failed: "Failed",
};

export function percent(value: string | null): string {
  return value === null ? "—" : `${Number(value).toFixed(Number(value) % 1 === 0 ? 0 : 1)}%`;
}

