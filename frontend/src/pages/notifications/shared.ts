import { useMutation, useQueryClient } from "@tanstack/react-query";

import { notificationsApi } from "../../services/analytics";
import type { NotificationType } from "../../types/analytics";

export const TYPE_LABELS: Record<NotificationType, string> = {
  call_processed: "Call ready",
  call_failed: "Processing failed",
  low_qa_score: "Low QA score",
  escalation: "Escalation",
  usage_limit: "Plan usage",
  trial_ending: "Trial",
};

export const ALERT: NotificationType[] = ["call_failed", "low_qa_score", "escalation", "usage_limit"];

export function useMarkRead() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => notificationsApi.markRead(id),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["notifications"] }),
  });
}
