/**
 * v2 governed research API (M5): connector catalogue, research runs, the source register and analyst review.
 * Thin typed wrappers; every failure surfaces as an ApiError for the caller to render.
 */
import { apiRequest } from "@/lib/apiClient";

const v2 = "/api/v2";

export interface Connector {
  key: string;
  status: "implemented" | "delegated" | "not_implemented";
  mode: "offline" | "live";
  cost_per_item_usd: number | null;
  source_types: string[];
  description: string;
}

export interface ResearchRun {
  id: string;
  connector: string;
  mode: string;
  query: Record<string, unknown>;
  status: string;
  max_items: number;
  budget_usd: string;
  cost_usd: string;
  counts: Record<string, number>;
  log: { at: string; event: string; [k: string]: unknown }[];
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface Conflict {
  metric: string;
  period: string;
  value: string;
  other_value: string;
  other_classification: string;
  other_text: string;
  research_claim_disputed: boolean;
}

export interface ResearchSource {
  id: string;
  connector: string;
  source_type: string;
  url: string | null;
  title: string | null;
  publisher: string | null;
  author: string | null;
  published_at: string | null;
  retrieved_at: string;
  provenance: string;
  quality: string;
  quality_basis: string;
  stale: boolean;
  data_status: string;
  licence: string | null;
  status: "stored" | "duplicate" | "failed";
  duplicate_of: string | null;
  document: { id: string; filename: string; excluded: boolean } | null;
  claims: number;
  claims_pending: number;
  conflicts: Conflict[];
  error: string | null;
  review: { action: string; reason: string; at: string } | null;
}

export const ResearchService = {
  connectors: () => apiRequest<{ items: Connector[] }>(`${v2}/research/connectors`),
  runs: (dealId: string) => apiRequest<{ items: ResearchRun[]; spent_usd: string }>(`${v2}/decisions/${dealId}/research-runs`),
  start: (dealId: string, body: { connector: string; query: Record<string, unknown>; max_items: number; budget_usd: number }) =>
    apiRequest<ResearchRun>(`${v2}/decisions/${dealId}/research-runs`, { method: "POST", body }),
  sources: (dealId: string) => apiRequest<{ items: ResearchSource[] }>(`${v2}/decisions/${dealId}/research-sources`),
  review: (sourceId: string, action: "accepted" | "rejected" | "reopened", reason: string) =>
    apiRequest<ResearchSource>(`${v2}/research-sources/${sourceId}/review`, { method: "POST", body: { action, reason } }),
  recordClaims: (sourceId: string) => apiRequest<{ recorded: number }>(`${v2}/research-sources/${sourceId}/claims`, { method: "POST" }),
};
