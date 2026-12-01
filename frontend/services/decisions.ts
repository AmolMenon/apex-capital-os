import { apiRequest } from "@/lib/apiClient";

export { ApiError as DecisionsServiceError } from "@/lib/apiClient";

export interface HumanDecisionInput {
  human_final_decision: string;
  human_rationale: string;
  override_reason?: string | null;
  approvers_json?: string | null;
  conditions_json?: string | null;
}

export interface HumanDecisionRecord extends HumanDecisionInput {
  id: number;
  decision_id: number;
  ai_recommendation?: string | null;
  ai_confidence?: number | null;
  created_at: string;
}

const base = "/api/v1/decisions";

export const DecisionsService = {
  getEvaluation: (decisionId: string | number) => apiRequest<Record<string, unknown> | null>(`${base}/${decisionId}/evaluate`),

  getHumanDecision: (decisionId: string | number) => apiRequest<HumanDecisionRecord>(`${base}/${decisionId}/human_decision`),

  recordHumanDecision: (decisionId: string | number, data: HumanDecisionInput) =>
    apiRequest<{ status: string; record_id: number }>(`${base}/${decisionId}/human_decision`, { method: "POST", body: data }),

  getFounderHome: (decisionId: string | number) => apiRequest<Record<string, unknown>>(`${base}/${decisionId}/founder-home`),
};
