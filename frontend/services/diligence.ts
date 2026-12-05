import { apiRequest } from "@/lib/apiClient";

export type Provenance = "record" | "third_party" | "company_narrative" | "presentation";

export interface DocVersion {
  id: string;
  document_id: string;
  filename: string;
  version_no: number;
  status: string;
  error_code: string | null;
  format: string | null;
  size_bytes: number;
  segment_count?: number;
}

export interface DataRoomDocument {
  document_id: string;
  filename: string;
  provenance: string | null;
  latest: DocVersion | null;
}

export interface StageView {
  stage: string;
  title: string;
  status: "completed" | "running" | "pending";
  model: string | null;
  counts: Record<string, number>;
}

export interface RunView {
  id: string;
  decision_id: number;
  playbook: string;
  status: string;
  current_stage: string | null;
  company_name: string | null;
  recommendation: string | null;
  error_code: string | null;
  created_at: string;
  completed_at: string | null;
  stages: StageView[];
}

export interface ConsumerExample {
  item_id: number;
  platform: string;
  url: string | null;
  published_at: string | null;
  text: string;
  sentiment: string;
}

export interface ConsumerBlock {
  items: number;
  independent_authors: number;
  examples: ConsumerExample[];
  favours?: Record<string, number>;
  sentiment?: Record<string, number>;
  to?: Record<string, number>;
}

export interface ConsumerInsights {
  method: string;
  sample: { analysed_items: number; independent_authors: number; by_platform: Record<string, number> };
  sentiment: { counts: Record<string, number>; net_sentiment: number | null };
  complaints: Record<string, ConsumerBlock>;
  competitors: Record<string, ConsumerBlock>;
  campaigns: Record<string, ConsumerBlock>;
  products: Record<string, ConsumerBlock>;
  purchase_intent: ConsumerBlock;
  repurchase: ConsumerBlock;
  switching: ConsumerBlock;
  flags: string[];
  not_yet_built: string[];
}

export interface DealConsumerIntel {
  company: { id: string; name: string } | null;
  insights?: ConsumerInsights;
}

const v2 = "/api/v2";

export const DiligenceService = {
  documents: (dealId: string) => apiRequest<{ items: DataRoomDocument[] }>(`${v2}/decisions/${dealId}/documents`),
  upload: (dealId: string, file: File, provenance: Provenance) => {
    const form = new FormData();
    form.append("file", file);
    form.append("provenance", provenance);
    return apiRequest<DocVersion>(`${v2}/decisions/${dealId}/documents`, { method: "POST", body: form });
  },
  runs: (dealId: string) => apiRequest<RunView[]>(`${v2}/decisions/${dealId}/diligence-runs`),
  startRun: (dealId: string) =>
    apiRequest<RunView>(`${v2}/decisions/${dealId}/diligence-runs`, { method: "POST", body: { playbook: "consumer" } }),
  run: (runId: string) => apiRequest<RunView>(`${v2}/diligence-runs/${runId}`),
  memo: async (runId: string): Promise<string> =>
    (await apiRequest<{ markdown: string }>(`${v2}/diligence-runs/${runId}/memo?format=json`)).markdown,
  consumer: (dealId: string) => apiRequest<DealConsumerIntel>(`${v2}/consumer-intel/deals/${dealId}`),
};
