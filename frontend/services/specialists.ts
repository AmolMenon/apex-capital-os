/**
 * v2 specialist reports (M6): five specialists built from a diligence run's validated stages, with citations,
 * confidence grades and review points. Review points are resolved, accepted or reopened with a reason.
 */
import { apiRequest } from "@/lib/apiClient";

const v2 = "/api/v2";

export type Grade = "high" | "medium" | "low" | "none";

export interface SpecialistSummary {
  specialist: string;
  title: string;
  status: "complete" | "partial" | "unavailable";
  overall_confidence: Grade;
  confidence: Record<string, number>;
  items: number;
  review_points: number;
  open_review_points: number;
  critical_open: number;
  summary: string;
}

export interface Citation { segment_id: number; quote: string; filename: string | null; anchor_label: string | null }

export interface SpecialistItem {
  id: string;
  kind: string;
  text: string;
  basis: string;
  confidence: Grade;
  confidence_reason: string;
  citations: Citation[];
  derived_from: string[];
  stage: string | null;
}

export interface ReviewPoint {
  key: string;
  rule: string;
  severity: "critical" | "high" | "medium";
  reason: string;
  item_ids: string[];
  inherited_from: string | null;
  state: "open" | "resolved" | "accepted";
  state_reason: string | null;
}

export interface SpecialistReport {
  schema_version: string;
  specialist: string;
  title: string;
  run_id: string;
  status: SpecialistSummary["status"];
  stages_used: string[];
  missing_stages: string[];
  summary: string;
  items: SpecialistItem[];
  review_points: ReviewPoint[];
  confidence: Record<string, number>;
  overall_confidence: Grade;
  inputs: { specialist: string; status: string; overall_confidence: Grade; open_review_points: number;
    critical_review_points: number }[];
  log: { step: string; detail: Record<string, unknown> }[];
}

export type ReviewAction = "resolved" | "accepted" | "reopened";

export const specialistsApi = {
  list: (runId: string) =>
    apiRequest<{ run_id: string; items: SpecialistSummary[] }>(`${v2}/diligence-runs/${runId}/specialists`),
  get: (runId: string, key: string) =>
    apiRequest<SpecialistReport>(`${v2}/diligence-runs/${runId}/specialists/${encodeURIComponent(key)}`),
  act: (runId: string, key: string, point: string, action: ReviewAction, reason: string) =>
    apiRequest<SpecialistReport>(
      `${v2}/diligence-runs/${runId}/specialists/${encodeURIComponent(key)}/review-points?point=${encodeURIComponent(point)}`,
      { method: "POST", body: { action, reason } }),
};
