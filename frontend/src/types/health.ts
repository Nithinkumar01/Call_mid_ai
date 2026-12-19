export type CheckStatus = "ok" | "error";

export interface HealthCheckResult {
  status: CheckStatus;
  latency_ms: number;
}

export interface ReadinessReport {
  status: "ok" | "degraded";
  version: string;
  checks: Record<string, HealthCheckResult>;
}
