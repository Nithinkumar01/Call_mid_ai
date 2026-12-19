import { useQuery } from "@tanstack/react-query";

import { ApiError, apiRequest } from "../services/api";
import type { ReadinessReport } from "../types/health";

/**
 * Reads /health/ready. A 503 still carries a full readiness report (which dependency failed),
 * so it is returned as data rather than treated as a hard error.
 */
export async function fetchReadiness(): Promise<ReadinessReport> {
  try {
    return await apiRequest<ReadinessReport>("/health/ready");
  } catch (err) {
    if (err instanceof ApiError && err.status === 503 && isReport(err.body)) return err.body;
    throw err;
  }
}

function isReport(value: unknown): value is ReadinessReport {
  return typeof value === "object" && value !== null && "checks" in value && "status" in value;
}

export function useReadiness() {
  return useQuery({
    queryKey: ["health", "ready"],
    queryFn: fetchReadiness,
    refetchInterval: 15_000,
  });
}
