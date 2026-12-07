import { apiDownload, apiRequest } from "@/lib/apiClient";

const v2 = "/api/v2";

export interface CollectionJob {
  id: string;
  phase: "discovery" | "collection";
  source: string;
  platform: string;
  target: string | null;
  competitor: string | null;
  query: string | null;
  actor_id: string | null;
  actor_run_id: string | null;
  dataset_id: string | null;
  mode: "live" | "mock";
  status: string;
  /** collected | blocked_by_policy | not_found | inaccessible | not_supported | collection_failed | not_run | pending | unclassified */
  coverage: string;
  attempts: number;
  retrieved: number;
  accepted: number;
  rejected: number;
  duplicates: number;
  usage_usd: string | null;
  reason: string | null;
}

export interface DiscoveryRun {
  id: string;
  brand: string;
  mode: "live" | "mock";
  status: string;
  stage: string | null;
  limits: Record<string, string | number>;
  spend_cap_usd: string;
  spend_usd: string;
  error: string | null;
  summary: Record<string, unknown> | null;
  inputs: Record<string, unknown>;
  discovered: Record<string, unknown> | null;
  live_verified: boolean;
  created_at: string;
  finished_at: string | null;
  jobs?: CollectionJob[];
}

export interface DiscoveryStatus {
  apify_token_configured: boolean;
  live_collection_verified: boolean;
  live_status_note: string;
  mock_available: boolean;
  actors: Record<string, { actor_id: string; purpose: string; platform: string; enabled: boolean }>;
  unsupported_sources: Record<string, string>;
  default_limits: Record<string, string | number>;
}

export interface ReviewRecord {
  id: number;
  platform: string;
  item_type: string;
  title: string | null;
  text: string | null;
  url: string | null;
  source_url: string | null;
  published_at: string | null;
  sentiment: string | null;
  rating: string | null;
  product: string | null;
  competitor: string | null;
  collection_method: string;
  verification_status: string;
  actor_run_id: string | null;
  duplicate_of: number | null;
}

export interface StartInput {
  brand: string;
  website?: string;
  products: string[];
  category?: string;
  competitors: string[];
  geography: string;
  date_from?: string;
  date_to?: string;
  mode: "live" | "mock";
  confirm_spend_usd?: string;
}

export const ConsumerDiscoveryService = {
  status: () => apiRequest<DiscoveryStatus>(`${v2}/consumer-discovery/status`),
  runs: (dealId: string) => apiRequest<{ items: DiscoveryRun[] }>(`${v2}/decisions/${dealId}/consumer-discovery/runs`),
  run: (runId: string) => apiRequest<DiscoveryRun>(`${v2}/consumer-discovery/runs/${runId}`),
  start: (dealId: string, body: StartInput) =>
    apiRequest<DiscoveryRun>(`${v2}/decisions/${dealId}/consumer-discovery/runs`, { method: "POST", body }),
  cancel: (runId: string) => apiRequest<DiscoveryRun>(`${v2}/consumer-discovery/runs/${runId}/cancel`, { method: "POST" }),
  rerun: (runId: string, confirm?: string) =>
    apiRequest<DiscoveryRun>(`${v2}/consumer-discovery/runs/${runId}/rerun`, { method: "POST", body: { confirm_spend_usd: confirm } }),
  reviews: (dealId: string, q: Record<string, string>) =>
    apiRequest<{ items: ReviewRecord[]; total: number; company_id: string }>(
      `${v2}/decisions/${dealId}/consumer-discovery/reviews?${new URLSearchParams(q).toString()}`),
  report: (dealId: string) => apiRequest<Record<string, unknown>>(`${v2}/decisions/${dealId}/consumer-discovery/report`),
  download: (dealId: string, format: "pdf" | "docx" | "markdown") =>
    apiDownload(`${v2}/decisions/${dealId}/consumer-discovery/report?format=${format}`,
      `consumer-intelligence.${format === "markdown" ? "md" : format}`),
};
