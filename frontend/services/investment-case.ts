import { apiRequest } from "@/lib/apiClient";
import { InvestmentCaseResponse } from "../types/investment-case";
import type { Claim } from "@/types";

// NOTE (Phase 0): not mounted by any page. The investment-case, assumptions,
// claim-links and conflicts endpoints do not exist in the backend yet; these
// components are kept for re-use in Phase 1 (TARGET_ARCHITECTURE section 14.2).
const API_BASE = "/api/v1";

export const InvestmentCaseService = {
  /**
   * Fetch the canonical investment case for a decision.
   */
  async getInvestmentCase(decisionId: string | number): Promise<InvestmentCaseResponse> {
    return apiRequest<InvestmentCaseResponse>(`${API_BASE}/decisions/${decisionId}/investment-case`);
  },

  /**
   * Get all claims for a decision (Claim Inventory)
   * This is an independent data source representing all extracted deal claims,
   * used for linked/unlinked discovery and analyst workflows.
   */
  async getClaimInventory(decisionId: string | number): Promise<Claim[]> {
    return apiRequest<Claim[]>(`${API_BASE}/decisions/${decisionId}/claims`);
  },

  /**
   * Create a new assumption for the deal.
   */
  async createAssumption(decisionId: string | number, statement: string, category: string = "Other"): Promise<{ id: number }> {
    return apiRequest<{ id: number }>(`${API_BASE}/decisions/${decisionId}/assumptions`, {
      method: "POST",
      body: { statement, category },
    });
  },

  /**
   * Update safe editable fields of an assumption.
   */
  async updateAssumption(decisionId: string | number, assumptionId: number, statement?: string, category?: string): Promise<void> {
    const payload: { statement?: string; category?: string } = {};
    if (statement) payload.statement = statement;
    if (category) payload.category = category;

    await apiRequest<void>(`${API_BASE}/decisions/${decisionId}/assumptions/${assumptionId}`, { method: "PATCH", body: payload });
  },

  /**
   * Link an existing claim to an assumption.
   */
  async linkClaimToAssumption(
    decisionId: string | number,
    assumptionId: number,
    claimId: number,
    relationship: "SUPPORTS" | "CONTRADICTS" | "CONTEXT"
  ): Promise<void> {
    await apiRequest<void>(`${API_BASE}/decisions/${decisionId}/assumptions/${assumptionId}/claim-links`, {
      method: "POST",
      body: { claim_id: claimId, relationship },
    });
  },

  /**
   * Log an analyst-identified conflict between two claims.
   */
  async logConflict(decisionId: string | number, claimAId: number, claimBId: number): Promise<{ id: number }> {
    return apiRequest<{ id: number }>(`${API_BASE}/decisions/${decisionId}/conflicts`, {
      method: "POST",
      body: { claim_a_id: claimAId, claim_b_id: claimBId },
    });
  },

  /**
   * Trigger diligence analysis to evaluate evidence conflicts and assumptions.
   */
  async runDiligenceAnalysis(decisionId: string | number): Promise<Record<string, unknown>> {
    return apiRequest<Record<string, unknown>>(`${API_BASE}/decisions/${decisionId}/evaluate_adaptive`, { method: "POST" });
  },

  /**
   * Get the current status of diligence analysis
   */
  async getDiligenceStatus(decisionId: string | number): Promise<{status: string, run_id?: number}> {
    return apiRequest<{ status: string; run_id?: number }>(`${API_BASE}/decisions/${decisionId}/status`);
  }
};
